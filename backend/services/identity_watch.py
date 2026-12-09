"""Is the person writing still the registered student? Checked on every
camera frame.

Before, the exam page computed a face fingerprint and posted it every 45 s,
and the server flagged after two misses in a row: a stand-in could write for
a minute and a half before anyone knew. Now the page attaches the fingerprint
(a face-api.js descriptor, 128 numbers, computed in the student's browser) to
the camera frame it already sends every few seconds, and this module compares
it with the registered face here, in memory: no extra request, no extra model
on the server, about 50 microseconds a check.

Rules
    * mismatch = distance to the closest registered sample above
      POSE_MATCH_THRESHOLD (0.68, the off-pose bar: mid-exam the student looks
      at the questions, not into the camera);
    * a frame without a clear single face sends no fingerprint and counts
      neither way, so a hand or a phone in front of the face is not a
      "different person";
    * flagged when 2 of the last 3 fingerprints mismatch: one odd angle is
      forgiven, a different person is caught within two checks (6-9 s);
    * after a flag, the next one needs a fresh 2 of 3 and at least
      FLAG_EVERY seconds, so a stand-in is reported again but not every frame.

The registered samples are read once per student and kept for CACHE_SECONDS.
"""
import struct
import threading
import time
from collections import deque

import numpy as np

from backend.services.face_service import POSE_MATCH_THRESHOLD, DESCRIPTOR_DIM

WINDOW = 3
NEEDED = 2
FLAG_EVERY = 30.0
CACHE_SECONDS = 300.0

_lock = threading.Lock()
_enrolled = {}       # user id -> (time loaded, np.ndarray [n,128] or None)
_history = {}        # attempt id -> deque of bools (True = mismatch)
_last_flag = {}      # attempt id -> time


def parse_descriptor(value):
    """128 floats from the page (Float32Array bytes or a list), or None."""
    try:
        if isinstance(value, (bytes, bytearray, memoryview)):
            raw = bytes(value)
            if len(raw) != DESCRIPTOR_DIM * 4:
                return None
            arr = np.array(struct.unpack(f'<{DESCRIPTOR_DIM}f', raw), dtype=np.float32)
        elif isinstance(value, (list, tuple)) and len(value) == DESCRIPTOR_DIM:
            arr = np.asarray(value, dtype=np.float32)
        else:
            return None
    except (struct.error, TypeError, ValueError):
        return None
    if not np.all(np.isfinite(arr)) or np.abs(arr).max() > 2.0:
        return None
    return arr


def _registered(user_id):
    now = time.time()
    hit = _enrolled.get(user_id)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    from backend.models import FaceEnrollment
    from backend.services.face_service import unpack_descriptors
    record = FaceEnrollment.query.filter_by(user_id=user_id, is_active=True).first()
    samples = None
    if record is not None and record.descriptors:
        rows = unpack_descriptors(record.descriptors)
        samples = np.asarray(rows, dtype=np.float32) if rows else None
    _enrolled[user_id] = (now, samples)
    return samples


def observe(attempt_id, user_id, descriptor, now=None):
    """Judge one fingerprint. Returns None when there is nothing to compare
    with, else {'distance', 'match', 'flag'}."""
    samples = _registered(user_id)
    if samples is None or descriptor is None:
        return None
    now = time.time() if now is None else now
    distance = float(np.min(np.linalg.norm(samples - descriptor, axis=1)))
    mismatch = distance > POSE_MATCH_THRESHOLD
    with _lock:
        hist = _history.setdefault(attempt_id, deque(maxlen=WINDOW))
        hist.append(mismatch)
        flag = (mismatch and sum(hist) >= NEEDED
                and now - _last_flag.get(attempt_id, 0) >= FLAG_EVERY)
        if flag:
            _last_flag[attempt_id] = now
            hist.clear()
    return {'distance': round(distance, 3), 'match': not mismatch, 'flag': flag}


def note_flag(attempt_id, now=None):
    """The server's own face check flagged: no second flag from here now."""
    with _lock:
        _last_flag[attempt_id] = time.time() if now is None else now
        _history.pop(attempt_id, None)


def recently_flagged(attempt_id, now=None):
    now = time.time() if now is None else now
    return now - _last_flag.get(attempt_id, 0) < FLAG_EVERY


def forget(attempt_id):
    with _lock:
        _history.pop(attempt_id, None)
        _last_flag.pop(attempt_id, None)


def forget_user(user_id):
    """After an enrolment is reset or replaced."""
    _enrolled.pop(user_id, None)
