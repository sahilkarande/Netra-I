"""Camera-frame analysis, run in worker processes (step 5: scale).

The web server is a single eventlet process. Analysing a frame takes 15-30 ms
of CPU, and during that time the whole server stood still: no other frame,
page or autosave was served. With a few hundred students that queue is the
limit. Now each frame goes to one of several worker processes, which hold the
vision models and every student's proctoring state; the server only waits,
cooperatively, for the answer.

This module is both
  * the worker program:  python -m backend.services.vision_worker <threads>
    talking over its stdin/stdout (plain Python, no Flask, no eventlet, no
    database; logs go to stderr), and
  * the request handler, also used in-process when workers are off
    (NETRA_VISION_WORKERS=0, as in the tests).

Requests and replies are small dicts. A student's frames always go to the
same worker, so their calibration and warning history stay in one place.
"""
import logging
import os
import pickle
import struct
import sys
import time

log = logging.getLogger(__name__)

_HEADER = struct.Struct('!I')
MAX_MESSAGE = 16 * 1024 * 1024


# ── Wire format: 4-byte length + pickle (both ends are this program) ────────

def send_msg(conn, obj):
    """conn: a socket, or a binary file such as a pipe."""
    data = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    payload = _HEADER.pack(len(data)) + data
    if hasattr(conn, 'sendall'):
        conn.sendall(payload)
    else:
        conn.write(payload)
        conn.flush()


def recv_exact(conn, n):
    read = conn.recv if hasattr(conn, 'recv') else conn.read
    buf = bytearray()
    while len(buf) < n:
        chunk = read(n - len(buf))
        if not chunk:
            raise EOFError('connection closed')
        buf += chunk
    return bytes(buf)


def recv_msg(sock):
    (size,) = _HEADER.unpack(recv_exact(sock, _HEADER.size))
    if size > MAX_MESSAGE:
        raise ValueError('message too large')
    return pickle.loads(recv_exact(sock, size))


def _plain(value, check=False):
    """Results cross a process boundary: keep plain numbers and text only."""
    if hasattr(value, 'item') and not isinstance(value, (str, bytes)):
        try:
            value = value.item()                     # numpy scalar
        except (ValueError, AttributeError):
            return False if check else None
    ok = isinstance(value, (str, int, float, bool, type(None)))
    return ok if check else value


THUMB_WIDTH = 240


def make_thumb(frame, width=THUMB_WIDTH):
    """Small JPEG of a decoded frame for the live console, or None."""
    import cv2
    try:
        h, w = frame.shape[:2]
        if w > width:
            frame = cv2.resize(frame, (width, max(1, int(h * width / w))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 65])
        return buf.tobytes() if ok else None
    except Exception:
        return None


# Calibration kept in the database and handed back after a restart
CALIB_FIELDS = ('baseline_yaw', 'baseline_pitch', 'baseline_roll',
                'baseline_cx', 'baseline_cy', 'baseline_w', 'baseline_h')


def calibration_state(state):
    out = {k: (None if getattr(state, k) is None else float(getattr(state, k))) for k in CALIB_FIELDS}
    out['start_objects'] = [[str(k), [int(v) for v in box]] for k, box in (state.start_objects or [])]
    return out


def restore_calibration(state, saved):
    if not isinstance(saved, dict):
        return
    for k in CALIB_FIELDS:
        v = saved.get(k)
        if isinstance(v, (int, float)):
            setattr(state, k, float(v))
    objs = saved.get('start_objects')
    if isinstance(objs, list):
        state.start_objects = [(str(k), tuple(int(v) for v in box)) for k, box in objs
                               if isinstance(box, (list, tuple)) and len(box) == 4]


# ── The engines ─────────────────────────────────────────────────────────────

class Engines:
    """Proctoring state and models for the attempts this process looks after."""

    def __init__(self):
        self.instances = {}          # attempt id -> (ProctorState, OpenVINOProctor)

    def _get(self, cfg):
        from backend.services.proctor_vision.openvino_vision import OpenVINOProctor, ProctorState
        attempt_id = cfg['attempt_id']
        inst = self.instances.get(attempt_id)
        if inst is None:
            state = ProctorState(session_id=f'exam-{attempt_id}',
                                 max_warnings=cfg['flags'].get('max_warnings', 25),
                                 evidence_dir=cfg['evidence_dir'])
            state.warning_count = int(cfg.get('warnings') or 0)
            vision = OpenVINOProctor(state, device='CPU', feature_flags=cfg['flags'])
            restore_calibration(state, cfg.get('calibration'))
            if cfg.get('face_ref'):
                vision.set_face_ref(cfg['face_ref'])   # after a restart: the face from the first calibration
            inst = (state, vision)
            self.instances[attempt_id] = inst
        return inst

    @staticmethod
    def _decode(jpeg):
        import cv2
        import numpy as np
        return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

    def handle(self, req):
        op = req.get('op')
        if op == 'frame':
            # A frame that waited too long in the queue is skipped: judging a
            # moment that has passed only makes every later frame later too.
            max_age = req.get('max_age')
            if max_age and time.time() - req.get('sent_at', time.time()) > max_age:
                return {'status': 'SKIPPED', 'details': {}}
            frame = self._decode(req['jpeg'])
            if frame is None:
                return {'status': 'ERROR', 'details': {'message': 'Unreadable frame'}}
            _, vision = self._get(req['cfg'])
            status, details = vision.check_frame(frame)
            details = dict(details or {})
            # Something phone-like seen but not confirmed yet: look again soon
            details['suspect'] = bool(getattr(vision.state, 'object_suspect', False))
            details = {k: _plain(v) for k, v in details.items() if _plain(v, check=True)}
            reply = {'status': status, 'details': details}
            if req.get('thumb'):
                reply['thumb'] = make_thumb(frame)     # the live console's snapshot, from the same decode
            return reply
        if op == 'calibrate':
            frame = self._decode(req['jpeg'])
            if frame is None:
                return {'ok': False}
            _, vision = self._get(req['cfg'])
            boxes = vision._detect_faces(frame)
            if len(boxes) != 1:
                return {'ok': False}
            vision.calibrate([frame] * 5)
            reply = {'ok': True, 'start_objects': vision.learn_start_objects(frame)}
            reply['state'] = calibration_state(vision.state)
            # Identity: the first calibration's face becomes the reference for
            # the whole attempt; a later one (page reloaded) is compared with it.
            emb = vision.face_embedding(frame, boxes[0])
            if emb is not None:
                refs = vision.state.face_refs
                if refs:
                    reply['face_sim'] = round(float(max(float(r @ emb) for r in refs)), 3)
                else:
                    vision.state.face_refs = [emb]
                    reply['face_ref'] = emb.astype('float32').tobytes()
            return reply
        if op == 'id_card':
            frame = self._decode(req['jpeg'])
            if frame is None:
                return {'ok': False, 'error': 'Unreadable picture'}
            from backend.services import id_card
            if not id_card.available():
                return {'ok': False, 'error': 'The ID-card models are not installed on this server.'}
            result = id_card.assess(frame, req.get('prn'), req.get('name'))
            return dict(ok=True, **{k: _plain(v) if not isinstance(v, list) else [_plain(x) for x in v]
                                    for k, v in result.items()})
        if op == 'forget':
            self.instances.pop(req['attempt_id'], None)
            return {'ok': True}
        if op == 'ping':
            return {'ok': True, 'pid': os.getpid(), 'attempts': len(self.instances)}
        return {'error': f'unknown op {op!r}'}


# ── Worker program ──────────────────────────────────────────────────────────

def serve(inp, out):
    engines = Engines()
    while True:
        try:
            req = recv_msg(inp)
        except (EOFError, ConnectionError, OSError):
            return                                   # the server went away
        started = time.perf_counter()
        try:
            reply = engines.handle(req)
        except Exception as exc:                     # one bad frame must not kill the worker
            log.exception('Vision request failed')
            reply = {'error': str(exc)[:200]}
        reply['id'] = req.get('id')
        reply['ms'] = round((time.perf_counter() - started) * 1000, 1)
        try:
            send_msg(out, reply)
        except (ConnectionError, OSError):
            return


def main():
    threads = int(sys.argv[1])
    # Several workers share the CPU: each OpenVINO runtime gets a fair slice
    # instead of every one of them grabbing all cores.
    os.environ['NETRA_OV_THREADS'] = str(threads)
    logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO'),
                        format='%(asctime)s %(levelname)-7s [vision %(process)d] %(name)s: %(message)s')
    # Replies go on a private copy of stdout; anything else that writes to
    # stdout (a print, or a native library) lands on stderr instead of
    # corrupting the reply stream.
    reply_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    with os.fdopen(reply_fd, 'wb') as out:
        serve(sys.stdin.buffer, out)


if __name__ == '__main__':
    main()
