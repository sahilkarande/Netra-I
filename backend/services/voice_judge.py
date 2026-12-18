"""Talking detection, judged on the server from numbers only (step 4).

No audio ever leaves the student's computer. Every 2 seconds the exam page
sends four numbers describing that stretch of sound (exam_voice.js):

    voiced  share of 100 ms frames that look like speech: energy mostly in the
            speech band (300-3400 Hz), tonal rather than noise-like, and well
            above this room's own background level
    mod     how much the loudness rises and falls (dB standard deviation);
            speech moves with syllables, a fan or air conditioner does not
    snr     how far above the room's background the window was, in dB
    peak    the loudest frame above the background, in dB

A window counts as speech when all three tests pass for the exam's
sensitivity. Talking is flagged only when most recent windows are speech
(about 6 s in the last 10 s), and then not again for a minute, so a
cough, a sneeze or a chair scraping does not raise anything.

The flag carries the student's current camera snapshot as evidence, so a
teacher sees who was talking, never hears anything.
"""
import logging
import threading
import time
from collections import deque

log = logging.getLogger(__name__)

WINDOW_KEEP = 5          # recent 2-second windows considered
NEEDED = 3               # speech windows among them to flag
COOLDOWN_SEC = 60

# Calibrated on synthetic sound (tests/js/voice_sim.js): speech with syllable
# gaps scores voiced ~0.6, mod ~18 dB, snr ~22 dB; a loud fan, mains hum, a
# clap and a quiet room all score voiced 0.
THRESHOLDS = {
    #          voiced  mod   snr
    'low':    (0.40,   5.0,  12.0),
    'medium': (0.30,   4.0,  10.0),
    'high':   (0.20,   3.0,   8.0),
}

_state = {}              # attempt id -> {'windows': deque, 'last_flag': float}
_lock = threading.Lock()


def _num(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:           # NaN
        return None
    return max(lo, min(hi, v))


def parse(payload):
    """Validated features from the page, or None if they are not usable."""
    if not isinstance(payload, dict):
        return None
    voiced = _num(payload.get('voiced'), 0.0, 1.0)
    mod = _num(payload.get('mod'), 0.0, 60.0)
    snr = _num(payload.get('snr'), -60.0, 90.0)
    if voiced is None or mod is None or snr is None:
        return None
    return {'voiced': voiced, 'mod': mod, 'snr': snr,
            'peak': _num(payload.get('peak'), -60.0, 90.0) or 0.0}


def is_speech(features, sensitivity='low'):
    v, m, s = THRESHOLDS.get(sensitivity, THRESHOLDS['low'])
    return features['voiced'] >= v and features['mod'] >= m and features['snr'] >= s


def observe(attempt_id, features, sensitivity='low', now=None):
    """Record one window. Returns True when talking should be flagged now."""
    now = now or time.time()
    with _lock:
        st = _state.setdefault(attempt_id, {'windows': deque(maxlen=WINDOW_KEEP), 'last_flag': 0.0})
        st['windows'].append(is_speech(features, sensitivity))
        if sum(st['windows']) < NEEDED or now - st['last_flag'] < COOLDOWN_SEC:
            return False
        st['last_flag'] = now
        st['windows'].clear()
        return True


def forget(attempt_id):
    with _lock:
        _state.pop(attempt_id, None)
