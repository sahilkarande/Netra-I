"""ID-card check at the start of an exam (Dec 2026).

The student holds their college ID card next to their face. From one webcam
frame this reads the card and compares it with the account:

  * PRN    the card's digits against the account's 12-digit PRN, allowing a
           couple of misread digits (a webcam reading small print);
  * name   the words on the card against the account's name;
  * photo  the face printed on the card against the live face beside it
           (both in the same frame).

Models (Intel Open Model Zoo, Apache-2.0, in ai_models/, fetched by
scripts/download_models.py --id-card):
  horizontal-text-detection-0001   finds words (704x704 in, boxes out), ~50 ms
  text-recognition-0014            reads one word (32x128 grey in, 16 steps
                                   x 37 symbols out, CTC; digits 1-9 then 0)
  face-reidentification-retail-0095  a face as 256 numbers (cosine similarity)
  face-detection-adas-0001         the faces in the frame (already used)

The outcome is advice, never a verdict: 'verified' when the PRN matches and
nothing contradicts it, otherwise 'review' with reasons, for the invigilator
to approve or reject from the live console. Verified needs the PRN and the
card's photo matching the face (or a fair photo match and the name). Nobody
is turned away by a webcam misreading a card.

Runs inside the vision worker processes (vision_worker op 'id_card'), so the
web server never stalls on it.
"""
import logging
import os
import re
import threading

import cv2
import numpy as np

log = logging.getLogger(__name__)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_DIR = os.getenv('NETRA_MODEL_DIR', os.path.join(PROJECT_ROOT, 'ai_models'))

TEXT_DET = 'horizontal-text-detection-0001'
TEXT_REC = 'text-recognition-0014'
FACE_REID = 'face-reidentification-retail-0095'
FACE_DET = 'face-detection-adas-0001'
DET_SIZE = 704
WORD_MIN_SCORE = 0.3
# The recognizer's symbols: CTC blank first, digits 1-9 then 0, then a-z
ALPHABET = '#1234567890abcdefghijklmnopqrstuvwxyz'

PRN_LENGTH = 12
PRN_MAX_WRONG = 2          # misread digits allowed in a 12-digit PRN
# Card photo vs live face (cosine). Same student measured 0.46-0.77, different
# students mostly about 0.2 but up to 0.8 in a small sample: so only clear
# values decide, the middle goes to the invigilator.
FACE_MATCH = 0.6
FACE_MISMATCH = 0.3

_lock = threading.Lock()
_models = None


def available(model_dir=MODEL_DIR):
    return all(os.path.isfile(os.path.join(model_dir, f'{m}.{ext}'))
               for m in (TEXT_DET, TEXT_REC, FACE_REID, FACE_DET) for ext in ('xml', 'bin'))


def _load():
    global _models
    if _models is None:
        with _lock:
            if _models is None:
                import openvino as ov
                core = ov.Core()

                def c(name):
                    return core.compile_model(os.path.join(MODEL_DIR, f'{name}.xml'), 'CPU')
                _models = {'det': c(TEXT_DET), 'rec': c(TEXT_REC), 'reid': c(FACE_REID), 'face': c(FACE_DET)}
    return _models


# ── Reading the card ───────────────────────────────────────────────────────

def _ctc(ids):
    out, prev = [], -1
    for i in ids:
        if i != prev and ALPHABET[i] != '#':
            out.append(ALPHABET[i])
        prev = i
    return ''.join(out)


def read_words(frame):
    """[(text, (x1, y1, x2, y2), score)] for every word found, lower case."""
    m = _load()
    h, w = frame.shape[:2]
    blob = cv2.resize(frame, (DET_SIZE, DET_SIZE)).transpose(2, 0, 1)[None].astype(np.float32)
    boxes = m['det']([blob])[m['det'].output('boxes')]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    words = []
    for b in boxes:
        if b[4] < WORD_MIN_SCORE:
            continue
        x1, y1, x2, y2 = (b[:4] * [w / DET_SIZE, h / DET_SIZE, w / DET_SIZE, h / DET_SIZE]).astype(int)
        crop = gray[max(0, y1 - 2):y2 + 2, max(0, x1 - 2):x2 + 2]
        if crop.size == 0 or crop.shape[0] < 6 or crop.shape[1] < 6:
            continue
        logits = m['rec']([cv2.resize(crop, (128, 32))[None, None].astype(np.float32)])[m['rec'].output(0)]
        text = _ctc(logits[:, 0, :].argmax(1))
        if text:
            words.append((text, (int(x1), int(y1), int(x2), int(y2)), float(b[4])))
    return words


# ── Matching ───────────────────────────────────────────────────────────────

# Letters a webcam often reads for digits in a number
_LOOKALIKE = str.maketrans({'o': '0', 'l': '1', 'i': '1', 's': '5', 'z': '2', 'b': '8', 'g': '9', 'q': '9'})


def _digits(text):
    """The digits of a word; in a word that is mostly digits, lookalike
    letters count as their digit ('2s0840128o06' -> '250840128006')."""
    n = sum(ch.isdigit() for ch in text)
    if n and n >= 0.6 * len(text):
        text = text.translate(_LOOKALIKE)
    return re.sub(r'\D', '', text)


def _hamming_best(candidate, prn):
    """Fewest differing digits of `prn` against any 12-digit window of candidate."""
    if len(candidate) < PRN_LENGTH - 1:
        return None
    best = None
    padded = candidate if len(candidate) >= PRN_LENGTH else candidate + '?'
    for i in range(len(padded) - PRN_LENGTH + 1):
        window = padded[i:i + PRN_LENGTH]
        wrong = sum(1 for a, b in zip(window, prn) if a != b)
        best = wrong if best is None else min(best, wrong)
    return best


def match_prn(words, prn):
    """(found, wrong_digits). A PRN may be read as one word or split in
    two; the digits of neighbouring words are joined as well."""
    prn = re.sub(r'\D', '', prn or '')
    if len(prn) != PRN_LENGTH:
        return False, None
    by_line = sorted(words, key=lambda w: ((w[1][1] + w[1][3]) // 2, w[1][0]))
    candidates = [_digits(w[0]) for w in by_line]
    candidates += [a + b for a, b in zip(candidates, candidates[1:])]
    scores = [s for s in (_hamming_best(c, prn) for c in candidates) if s is not None]
    best = min(scores) if scores else None
    return (best is not None and best <= PRN_MAX_WRONG), best


def _close(a, b):
    """Same word, allowing one wrong letter for longer words."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return any(longer[:i] + longer[i + 1:] == shorter for i in range(len(longer)))


def match_name(words, full_name):
    """Share of the account's name parts (2+ letters) found on the card."""
    parts = [p for p in re.sub(r'[^a-z ]', ' ', (full_name or '').lower()).split() if len(p) >= 2]
    if not parts:
        return None
    seen = [re.sub(r'[^a-z]', '', w[0]) for w in words]
    found = sum(1 for p in parts if any(_close(p, s) for s in seen if s))
    return found / len(parts)


# ── Faces ──────────────────────────────────────────────────────────────────

def _faces(frame, min_conf=0.5):
    m = _load()
    h, w = frame.shape[:2]
    out = m['face']([cv2.resize(frame, (672, 384)).transpose(2, 0, 1)[None].astype(np.float32)])[m['face'].output(0)][0, 0]
    boxes = []
    for d in out:
        if d[2] < min_conf:
            continue
        x1, y1, x2, y2 = int(d[3] * w), int(d[4] * h), int(d[5] * w), int(d[6] * h)
        if x2 - x1 >= 12 and y2 - y1 >= 12:
            boxes.append((max(0, x1), max(0, y1), min(w, x2), min(h, y2)))
    return boxes


def _embedding(frame, box):
    m = _load()
    x1, y1, x2, y2 = box
    crop = frame[y1:y2, x1:x2]
    v = m['reid']([cv2.resize(crop, (128, 128)).transpose(2, 0, 1)[None].astype(np.float32)])[m['reid'].output(0)]
    v = v.reshape(-1).astype(np.float64)
    return v / (np.linalg.norm(v) or 1.0)


def _gap(a, b):
    """Distance between two boxes (0 when they touch or overlap)."""
    dx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def compare_faces(frame, words=()):
    """The live face is the largest. The card photo is the other face nearest
    the card's words: in a lecture hall a classmate behind can be larger than
    a printed photo. Returns (similarity or None, faces found)."""
    boxes = sorted(_faces(frame), key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))
    if len(boxes) < 2:
        return None, len(boxes)
    live, others = boxes[0], boxes[1:]
    if words:
        card = min(others, key=lambda f: min(_gap(f, w[1]) for w in words))
    else:
        card = others[0]
    return float(_embedding(frame, live) @ _embedding(frame, card)), len(boxes)


# ── The check ──────────────────────────────────────────────────────────────

def assess(frame, prn, full_name):
    """Read a frame with an ID card in it. Returns a plain dict:
    {status: verified|review, reasons: [...], prn_found, prn_wrong_digits,
     name_share, face_similarity, faces, words: [text...]}"""
    words = read_words(frame)
    prn_found, wrong = match_prn(words, prn)
    name_share = match_name(words, full_name)
    similarity, faces = compare_faces(frame, words)

    reasons = []
    if not words:
        reasons.append('No text could be read: the card may be too far, blurred or turned away.')
    elif not prn and name_share is None:
        reasons.append('The account has no PRN or name to compare with.')
    elif not prn_found:
        reasons.append('The PRN on the card could not be matched to this account.')
    if name_share is not None and words and name_share < 0.5:
        reasons.append('The name on the card does not clearly match the account.')
    if similarity is None:
        reasons.append('The photo on the card and the face beside it were not both found.')
    elif similarity < FACE_MISMATCH:
        reasons.append('The photo on the card does not look like the person at the camera.')
    elif similarity < FACE_MATCH:
        reasons.append('The photo on the card and the person at the camera are only a partial match.')

    # Verified only with the photo: a card whose photo is covered or not
    # found (someone else's card, a thumb over the face) goes to a person.
    face_ok = similarity is not None and similarity >= FACE_MATCH
    face_unsure = similarity is not None and FACE_MISMATCH <= similarity < FACE_MATCH
    name_ok = name_share is not None and name_share >= 0.5
    verified = prn_found and (face_ok or (face_unsure and name_ok))
    return {
        'status': 'verified' if verified else 'review',
        'reasons': [] if verified else reasons,
        'prn_found': bool(prn_found),
        'prn_wrong_digits': wrong,
        'name_share': None if name_share is None else round(name_share, 2),
        'face_similarity': None if similarity is None else round(similarity, 2),
        'faces': faces,
        'words': [w[0] for w in words][:30],
    }
