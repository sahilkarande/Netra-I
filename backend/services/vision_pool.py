"""Hands camera frames to vision worker processes (server side; step 5).

    NETRA_VISION_WORKERS   number of worker processes. 'auto' (default) = one
                           per 8 CPU threads, at least 1, at most 8; 0 = analyse
                           in this process (tests).
    NETRA_OV_THREADS       OpenVINO threads per worker (default: cores / workers)

Why so few: OpenVINO already spreads one frame over every core. Measured on
an 8-thread laptop with real 320x240 frames, one worker did 69 frames/s
(face checks) and four workers only 40, because they fought over the same
CPU. More workers help only on servers with more cores. What matters most is
that the analysis is out of the web process: its event loop now never stalls
for more than a few tens of milliseconds, where it used to stop for every
frame.

Each attempt always goes to the same worker (attempt id modulo workers), so
its calibration and warning history live in one place. Talking to a worker is
over its stdin/stdout pipes; under eventlet that is cooperative, so the server
keeps serving pages, autosaves and other frames while a frame is analysed.

When there is more work than CPU, it slows down evenly instead of queueing:
  * a student has at most one frame in flight; another arriving meanwhile
    is dropped;
  * a frame that waited in a worker's queue longer than MAX_FRAME_AGE is
    skipped, not judged late;
  * frame_interval() stretches the per-student check interval to what the
    workers can really do (measured), e.g. every 6 s instead of every 4 s for
    a very full hall, so every student is still checked regularly.

A worker that dies is restarted on the next frame for it; its students start
again with a fresh calibration, the same as after a server restart.
"""
import logging
import os
import subprocess
import sys
import threading
import time

from backend.services import vision_worker

log = logging.getLogger(__name__)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPLY_TIMEOUT = float(os.getenv('NETRA_VISION_TIMEOUT', '20'))
MAX_FRAME_AGE = float(os.getenv('NETRA_MAX_FRAME_AGE', '3'))
MAX_FRAME_INTERVAL = 15.0           # never check a student less often than this
ACTIVE_WINDOW = 30.0                # a student counts as active this long after a frame


def configured_workers():
    raw = (os.getenv('NETRA_VISION_WORKERS') or 'auto').strip().lower()
    if raw == 'auto':
        return max(1, min(8, (os.cpu_count() or 8) // 8))
    try:
        return max(0, min(32, int(raw)))
    except ValueError:
        return 0


def _event():
    """A one-shot wait/notify that is cooperative under eventlet."""
    try:
        from eventlet.event import Event as GreenEvent
        import eventlet.patcher
        if eventlet.patcher.is_monkey_patched('socket'):
            return _GreenWaiter(GreenEvent())
    except ImportError:
        pass
    return _ThreadWaiter()


class _GreenWaiter:
    def __init__(self, ev):
        self.ev = ev

    def set(self, value):
        if not self.ev.ready():
            self.ev.send(value)

    def wait(self, timeout):
        import eventlet
        with eventlet.Timeout(timeout, False):
            return self.ev.wait()
        return None


class _ThreadWaiter:
    def __init__(self):
        self._e = threading.Event()
        self._v = None

    def set(self, value):
        self._v = value
        self._e.set()

    def wait(self, timeout):
        return self._v if self._e.wait(timeout) else None


class _Worker:
    def __init__(self, index, threads):
        self.index = index
        self.threads = threads
        self.proc = None
        self.wr = self.rd = None
        self.pending = {}            # request id -> waiter
        self.lock = threading.Lock()
        self.alive = False
        self.served = 0
        self.busy_ms = 0.0
        self.recent_ms = None        # moving average of analysis time

    def start(self):
        env = dict(os.environ, PYTHONPATH=PROJECT_ROOT + os.pathsep + os.environ.get('PYTHONPATH', ''))
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'backend.services.vision_worker', str(self.threads)],
            cwd=PROJECT_ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            close_fds=True, bufsize=0)
        self.wr, self.rd = self.proc.stdin, self.proc.stdout
        self.alive = True
        t = threading.Thread(target=self._read, name=f'vision-reader-{self.index}', daemon=True)
        t.start()
        log.info('Vision worker %d started (pid %s, %d OpenVINO threads)', self.index, self.proc.pid, self.threads)

    def _read(self):
        rd = self.rd
        while True:
            try:
                reply = vision_worker.recv_msg(rd)
            except EOFError:
                break
            except Exception:
                if self.alive:
                    log.exception('Vision worker %d: reading its reply failed', self.index)
                break
            self.served += 1
            ms = reply.get('ms', 0)
            self.busy_ms += ms
            if reply.get('status') not in (None, 'SKIPPED') and ms:
                self.recent_ms = ms if self.recent_ms is None else 0.9 * self.recent_ms + 0.1 * ms
            waiter = self.pending.pop(reply.get('id'), None)
            if waiter:
                waiter.set(reply)
        # The worker went away: fail everything still waiting
        self.alive = False
        for waiter in list(self.pending.values()):
            waiter.set({'error': 'vision worker stopped'})
        self.pending.clear()
        log.warning('Vision worker %d stopped', self.index)

    def request(self, req, timeout=REPLY_TIMEOUT):
        if not self.alive or (self.proc and self.proc.poll() is not None):
            self.stop()
            self.start()
        waiter = _event()
        self.pending[req['id']] = waiter
        try:
            with self.lock:
                vision_worker.send_msg(self.wr, req)
        except OSError:
            self.pending.pop(req['id'], None)
            self.alive = False
            return {'error': 'vision worker unreachable'}
        reply = waiter.wait(timeout)
        if reply is None:
            self.pending.pop(req['id'], None)
            return {'error': 'vision worker timed out'}
        return reply

    def stop(self):
        self.alive = False
        for f in (getattr(self, 'wr', None), getattr(self, 'rd', None)):
            try:
                if f:
                    f.close()
            except (OSError, ValueError):
                pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class VisionPool:
    def __init__(self, workers):
        self.n = workers
        self._ids = 0
        self._ids_lock = threading.Lock()
        self._in_flight = set()       # attempt ids with a frame being analysed
        self._active = {}             # attempt id -> time of its last frame
        self.dropped = 0
        self.skipped = 0
        self.judged = 0
        self._last_report = time.time()
        self._inline = vision_worker.Engines() if workers == 0 else None
        threads = int(os.getenv('NETRA_OV_THREADS') or max(1, (os.cpu_count() or 2) // max(1, workers)))
        self.workers = [_Worker(i, threads) for i in range(workers)]
        self._started = False
        self._start_lock = threading.Lock()

    def start(self):
        with self._start_lock:
            if not self._started:
                for w in self.workers:
                    w.start()
                self._started = True

    def _next_id(self):
        with self._ids_lock:
            self._ids += 1
            return self._ids

    def call(self, attempt_id, req):
        if self._inline is not None:
            return self._inline.handle(req)
        self.start()
        req['id'] = self._next_id()
        return self.workers[attempt_id % self.n].request(req)

    # ── What the routes use ─────────────────────────────────────────────

    def overloaded(self):
        """True when the workers cannot keep up with every active student
        even at the longest interval: new students should wait."""
        if self._inline is not None:
            return False
        ms = [w.recent_ms for w in self.workers if w.recent_ms]
        if not ms:
            return False
        capacity = sum(1000.0 / m for m in ms) * self.n / len(ms)
        return len(self._active) / (capacity * 0.85) > MAX_FRAME_INTERVAL

    def frame_interval(self, base):
        """Seconds between checks of one student: `base`, stretched when the
        workers cannot keep up with every active student at that rate."""
        now = time.time()
        for a, t in list(self._active.items()):
            if now - t > ACTIVE_WINDOW:
                self._active.pop(a, None)
        if self._inline is not None:
            return base
        ms = [w.recent_ms for w in self.workers if w.recent_ms]
        if not ms:
            return base
        capacity = sum(1000.0 / m for m in ms) * self.n / len(ms)      # frames per second
        needed = len(self._active) / (capacity * 0.85)                   # keep 15% headroom
        return min(MAX_FRAME_INTERVAL, max(base, needed))

    def check_frame(self, cfg, jpeg, thumb=False):
        """(status, details) for one frame, or None when it was dropped or skipped.
        With thumb=True, details['thumb'] holds a small JPEG for the live console."""
        attempt_id = cfg['attempt_id']
        self._active[attempt_id] = time.time()
        if attempt_id in self._in_flight:
            self.dropped += 1
            return None
        self._in_flight.add(attempt_id)
        try:
            reply = self.call(attempt_id, {'op': 'frame', 'cfg': cfg, 'jpeg': jpeg, 'thumb': thumb,
                                           'sent_at': time.time(), 'max_age': MAX_FRAME_AGE})
        finally:
            self._in_flight.discard(attempt_id)
        self._maybe_report()
        if reply.get('status') == 'SKIPPED':
            self.skipped += 1
            return None
        self.judged += 1
        if 'error' in reply:
            log.warning('Frame for attempt %s not analysed: %s', attempt_id, reply['error'])
            return 'ERROR', {'message': reply['error']}
        details = reply.get('details') or {}
        if reply.get('thumb'):
            details['thumb'] = reply['thumb']
        return reply['status'], details

    def _maybe_report(self, every=60):
        """Once a minute: how the camera checks are keeping up (for the log)."""
        now = time.time()
        if now - self._last_report < every:
            return
        self._last_report = now
        ms = [w.recent_ms for w in self.workers if w.recent_ms]
        log.info('Vision: %d students active, each checked every %.1f s; analysis %s ms; '
                 'last minute judged %d, skipped as stale %d, dropped while busy %d',
                 len(self._active), self.frame_interval(1.0) if ms else 0,
                 '/'.join(f'{m:.0f}' for m in ms) or '-', self.judged, self.skipped, self.dropped)
        self.judged = self.skipped = self.dropped = 0

    def calibrate(self, cfg, jpeg):
        """(ok, kinds of phone/book-like things already in view, face) where
        face is {'ref': bytes} at the first calibration, {'sim': cosine with
        that first face} at a later one, or {} without the identity model."""
        reply = self.call(cfg['attempt_id'], {'op': 'calibrate', 'cfg': cfg, 'jpeg': jpeg})
        face = {}
        if reply.get('face_ref'):
            face['ref'] = reply['face_ref']
        if reply.get('face_sim') is not None:
            face['sim'] = reply['face_sim']
        if reply.get('state'):
            face['state'] = reply['state']
        return bool(reply.get('ok')), reply.get('start_objects') or [], face

    def id_card(self, attempt_id, jpeg, prn, name):
        """Read an ID card held up to the camera (services/id_card.py)."""
        return self.call(attempt_id, {'op': 'id_card', 'jpeg': jpeg, 'prn': prn, 'name': name})

    def forget(self, attempt_id):
        if self._inline is not None:
            self._inline.handle({'op': 'forget', 'attempt_id': attempt_id})
            return
        if not self._started:
            return
        w = self.workers[attempt_id % self.n]
        if w.alive:
            try:                       # fire and forget: no need to wait for the answer
                with w.lock:
                    vision_worker.send_msg(w.wr, {'op': 'forget', 'attempt_id': attempt_id, 'id': 0})
            except OSError:
                pass

    def stats(self):
        return {'workers': self.n, 'started': self._started, 'dropped': self.dropped,
                'skipped': self.skipped, 'active': len(self._active),
                'interval': round(self.frame_interval(1.0), 2),
                'per_worker': [{'alive': w.alive, 'served': w.served,
                                'avg_ms': round(w.busy_ms / w.served, 1) if w.served else None,
                                'waiting': len(w.pending)} for w in self.workers]}

    def stop(self):
        for w in self.workers:
            w.stop()
        self._started = False


_pool = None
_pool_lock = threading.Lock()


def get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = VisionPool(configured_workers())
    return _pool


def reset_pool():
    """Stop workers and forget the pool (tests, shutdown)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.stop()
        _pool = None
