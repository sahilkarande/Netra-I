"""Phone and book detection (step 4), loaded once and shared by every student.

Model, first one found in ai_models/ (or NETRA_OBJECT_MODEL):
    yolox_nano.onnx    YOLOX-Nano, Apache-2.0, ~1 GFLOP: about 5 ms a frame on
                       a laptop CPU through OpenVINO. The default.
    yolox_tiny.onnx    YOLOX-Tiny, Apache-2.0, ~6.5 GFLOPs: more accurate, more CPU.
    yolov4-tiny.cfg + yolov4-tiny.weights   older Darknet model through OpenCV.
With none present, detection is off and the exam settings say so.

Only items that matter in an exam hall are reported: a mobile phone, a book,
and a laptop or tablet (a second device; the student's own computer does not
see itself through its webcam). Keyboards, mice and monitors are left out: in
a lab they are always in view, on every desk.

detect() returns [{label, kind, score, box}] for one frame. The decision to
flag (seen in 2 of the last 3 checks) lives in the vision engine, so a single
misread frame never raises anything.
"""
import logging
import os
import threading

import cv2
import numpy as np

log = logging.getLogger(__name__)

# COCO-80 class index -> (what we call it, violation type)
WATCHED = {
    67: ('Mobile phone', 'mobile_phone'),
    73: ('Book', 'book'),
    63: ('Laptop or tablet', 'laptop'),
}

# Minimum score per exam sensitivity. Phones held up to a webcam in a real
# hall scored 0.40-0.65 (rehearsal, Dec 2026), so even 'low' must reach 0.40.
# A misread frame is filtered by the confirmation rule in the vision engine
# (2 of 3 checks, or one clear sighting), not by a high threshold.
THRESHOLDS = {'low': 0.35, 'medium': 0.30, 'high': 0.25}

# Kinds that need more than the sensitivity's score: in a lab, the back of
# the next desk's cubicle panel scored 0.45 as a "laptop" (rehearsal, Dec 2026)
KIND_MIN = {'laptop': 0.6}

# A second, closer look at the middle of the frame (where hands and a held
# phone are) when the whole frame showed nothing: phones there score higher
# when they fill more of the model's input. About 7 ms more on a laptop CPU.
ZOOM_BOX = (1 / 6, 1 / 8, 5 / 6, 1.0)      # x1, y1, x2, y2 as fractions of the frame

# Lower bar at calibration, when the student is looking at the screen with a
# clear desk: anything even faintly phone-like then is background (a PC
# tower's lit fans scored 0.31-0.56, intermittently, in a real hall).
LEARN_THRESHOLD = 0.15

INPUT_SIZE = 416
NMS_IOU = 0.45

_lock = threading.Lock()
_loaded = None            # (Detector or None,) once tried


class Detector:
    """One loaded model. Thread-safe for inference."""

    def __init__(self, kind, name, runner):
        self.kind = kind          # 'yolox' or 'darknet'
        self.name = name          # file name, shown to staff
        self._run = runner

    def detect(self, frame_bgr, sensitivity='medium', threshold=None, zoom=True):
        if threshold is None:
            threshold = THRESHOLDS.get(sensitivity, THRESHOLDS['medium'])
        try:
            found = [d for d in self._run(frame_bgr, threshold) if d['score'] >= max(threshold, KIND_MIN.get(d['kind'], 0))]
            if not found and zoom:
                found = [d for d in self._zoomed(frame_bgr, threshold)
                         if d['score'] >= max(threshold, KIND_MIN.get(d['kind'], 0))]
        except Exception:
            log.warning('Object detection failed on a frame', exc_info=True)
            return []
        return found

    def _zoomed(self, frame_bgr, threshold):
        h, w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = (int(ZOOM_BOX[0] * w), int(ZOOM_BOX[1] * h), int(ZOOM_BOX[2] * w), int(ZOOM_BOX[3] * h))
        out = []
        for d in self._run(frame_bgr[y1:y2, x1:x2], threshold):
            if d['score'] < threshold:
                continue
            bx1, by1, bx2, by2 = d['box']
            out.append(dict(d, box=(bx1 + x1, by1 + y1, bx2 + x1, by2 + y1), zoomed=True))
        return out


# ── YOLOX ──────────────────────────────────────────────────────────────────

def letterbox(frame_bgr, size=INPUT_SIZE):
    """YOLOX input: resized to fit, padded with grey (114), BGR, 0-255, NCHW.
    Returns (blob, scale)."""
    h, w = frame_bgr.shape[:2]
    r = min(size / h, size / w)
    nh, nw = int(round(h * r)), int(round(w * r))
    padded = np.full((size, size, 3), 114, dtype=np.uint8)
    padded[:nh, :nw] = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    blob = padded.transpose(2, 0, 1)[np.newaxis].astype(np.float32)
    return blob, r


_GRIDS = {}


def _grids(size=INPUT_SIZE, strides=(8, 16, 32)):
    if size not in _GRIDS:
        grids, expanded = [], []
        for s in strides:
            n = size // s
            xv, yv = np.meshgrid(np.arange(n), np.arange(n))
            grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
            expanded.append(np.full((n * n, 1), s))
        _GRIDS[size] = (np.concatenate(grids).astype(np.float32), np.concatenate(expanded).astype(np.float32))
    return _GRIDS[size]


def decode_yolox(raw, scale, threshold, size=INPUT_SIZE):
    """Raw YOLOX output [N, 85] -> watched detections in original pixels."""
    raw = np.asarray(raw, dtype=np.float32).reshape(-1, 85)
    grids, strides = _grids(size)
    if raw.shape[0] != grids.shape[0]:
        raise ValueError(f'unexpected YOLOX output with {raw.shape[0]} rows')
    xy = (raw[:, :2] + grids) * strides
    wh = np.exp(np.clip(raw[:, 2:4], -10, 10)) * strides
    obj = raw[:, 4:5]
    out = []
    for cls, (label, kind) in WATCHED.items():
        scores = (obj[:, 0] * raw[:, 5 + cls])
        keep = np.where(scores >= threshold)[0]
        if not len(keep):
            continue
        boxes = np.concatenate([xy[keep] - wh[keep] / 2, wh[keep]], axis=1) / scale   # x, y, w, h
        idx = cv2.dnn.NMSBoxes(boxes.tolist(), scores[keep].tolist(), threshold, NMS_IOU)
        for i in np.array(idx).reshape(-1):
            x, y, w, h = boxes[i]
            out.append({'label': label, 'kind': kind, 'score': float(scores[keep][i]),
                        'box': (int(x), int(y), int(x + w), int(y + h))})
    return out


def _load_yolox(path, device):
    from backend.services.proctor_vision.openvino_vision import _get_core
    core = _get_core()
    if core is None:
        raise RuntimeError('OpenVINO is not available')
    compiled = core.compile_model(core.read_model(path), device)
    output = compiled.output(0)

    def run(frame, threshold):
        blob, scale = letterbox(frame)
        return decode_yolox(compiled([blob])[output][0], scale, threshold)
    return run


# ── Darknet YOLOv4-tiny (older format) ─────────────────────────────────────

def _load_darknet(cfg, weights):
    net = cv2.dnn.readNetFromDarknet(cfg, weights)
    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    layers = net.getUnconnectedOutLayersNames()
    net_lock = threading.Lock()          # cv2.dnn nets are not safe to share across threads

    def run(frame, threshold):
        h, w = frame.shape[:2]
        blob = cv2.dnn.blobFromImage(frame, 1 / 255.0, (INPUT_SIZE, INPUT_SIZE), swapRB=True, crop=False)
        with net_lock:
            net.setInput(blob)
            outs = net.forward(layers)
        out = []
        for cls, (label, kind) in WATCHED.items():
            boxes, scores = [], []
            for o in outs:
                for d in o:
                    # OpenCV's region layer already folds objectness into the class score
                    s = float(d[5 + cls]) if len(d) > 5 + cls else 0.0
                    if s >= threshold:
                        cx, cy, bw, bh = d[0] * w, d[1] * h, d[2] * w, d[3] * h
                        boxes.append([cx - bw / 2, cy - bh / 2, bw, bh])
                        scores.append(s)
            for i in np.array(cv2.dnn.NMSBoxes(boxes, scores, threshold, NMS_IOU)).reshape(-1):
                x, y, bw, bh = boxes[i]
                out.append({'label': label, 'kind': kind, 'score': scores[i],
                            'box': (int(x), int(y), int(x + bw), int(y + bh))})
        return out
    return run


# ── Loading ────────────────────────────────────────────────────────────────

def _model_dir():
    from backend.services.proctor_vision.openvino_vision import DEFAULT_MODEL_DIR
    return DEFAULT_MODEL_DIR


def find_model(model_dir=None):
    """(kind, path or (cfg, weights)) of the first model present, or None."""
    model_dir = model_dir or _model_dir()
    explicit = os.getenv('NETRA_OBJECT_MODEL')
    if explicit:
        return ('yolox', explicit) if os.path.isfile(explicit) else None
    for name in ('yolox_nano.onnx', 'yolox_tiny.onnx'):
        path = os.path.join(model_dir, name)
        if os.path.isfile(path):
            return 'yolox', path
    cfg, weights = os.path.join(model_dir, 'yolov4-tiny.cfg'), os.path.join(model_dir, 'yolov4-tiny.weights')
    if os.path.isfile(cfg) and os.path.isfile(weights):
        return 'darknet', (cfg, weights)
    return None


def get_detector(device='CPU'):
    """The shared detector, loaded on first use; None when no model is installed."""
    global _loaded
    if _loaded is not None:
        return _loaded[0]
    with _lock:
        if _loaded is not None:
            return _loaded[0]
        detector = None
        found = find_model()
        try:
            if found and found[0] == 'yolox':
                detector = Detector('yolox', os.path.basename(found[1]), _load_yolox(found[1], device))
            elif found:
                detector = Detector('darknet', 'yolov4-tiny', _load_darknet(*found[1]))
        except Exception:
            log.exception('Could not load the object detection model %s', found)
            detector = None
        if detector:
            log.info('Object detection ready: %s', detector.name)
        else:
            log.warning('Object detection unavailable: no model in %s', _model_dir())
        _loaded = (detector,)
        return detector


def status():
    """For staff screens: {'available': bool, 'model': name or None}."""
    found = find_model()
    if not found:
        return {'available': False, 'model': None}
    name = os.path.basename(found[1]) if found[0] == 'yolox' else 'yolov4-tiny'
    return {'available': True, 'model': name}


def reset():
    """Forget the loaded model (tests, or after installing one)."""
    global _loaded
    with _lock:
        _loaded = None
