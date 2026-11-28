"""Vision worker processes (step 5): routing, back-pressure, crash recovery,
and the point of it all: the eventlet server is not blocked while frames are
analysed."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest

from backend.services import vision_pool, vision_worker

ROOT = Path(__file__).resolve().parents[1]


def _jpeg(seed=0):
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)
    return cv2.imencode('.jpg', img)[1].tobytes()


def _cfg(attempt_id, tmp):
    return {'attempt_id': attempt_id, 'warnings': 0, 'evidence_dir': str(tmp),
            'flags': {'camera_enabled': True, 'face_detection': True, 'object_detection': False,
                      'head_pose': False, 'sensitivity': 'medium', 'max_warnings': 25}}


def test_wire_format_round_trip():
    a, b = socket.socketpair()
    try:
        vision_worker.send_msg(a, {'op': 'frame', 'jpeg': b'\xff\xd8' * 1000, 'id': 3})
        assert vision_worker.recv_msg(b) == {'op': 'frame', 'jpeg': b'\xff\xd8' * 1000, 'id': 3}
    finally:
        a.close(); b.close()


def test_configured_workers(monkeypatch):
    monkeypatch.setenv('NETRA_VISION_WORKERS', '0')
    assert vision_pool.configured_workers() == 0
    monkeypatch.setenv('NETRA_VISION_WORKERS', '3')
    assert vision_pool.configured_workers() == 3
    monkeypatch.setenv('NETRA_VISION_WORKERS', 'auto')
    assert 1 <= vision_pool.configured_workers() <= 8
    monkeypatch.setenv('NETRA_VISION_WORKERS', 'lots')
    assert vision_pool.configured_workers() == 0


def test_inline_mode_matches_workers(tmp_path):
    pool = vision_pool.VisionPool(0)
    status, details = pool.check_frame(_cfg(1, tmp_path), _jpeg())
    assert status and status != 'ERROR' and isinstance(details, dict)


@pytest.fixture
def pool():
    p = vision_pool.VisionPool(2)
    yield p
    p.stop()


def test_real_workers_analyse_frames_and_keep_students_apart(pool, tmp_path):
    results = [pool.check_frame(_cfg(a, tmp_path), _jpeg(a)) for a in (10, 11, 12, 13)]
    assert all(r and r[0] and r[0] != 'ERROR' and isinstance(r[1], dict) for r in results), results
    stats = pool.stats()
    assert stats['started'] and [w['served'] for w in stats['per_worker']] == [2, 2]   # even/odd ids
    pings = [pool.call(a, {'op': 'ping'}) for a in (10, 11)]
    assert pings[0]['pid'] != pings[1]['pid'] != os.getpid()
    assert pings[0]['attempts'] == 2 and pings[1]['attempts'] == 2
    pool.forget(10)
    assert pool.call(10, {'op': 'ping'})['attempts'] == 1


def test_bad_frame_does_not_kill_the_worker(pool, tmp_path):
    assert pool.check_frame(_cfg(4, tmp_path), b'not a jpeg')[0] == 'ERROR'
    assert pool.check_frame(_cfg(4, tmp_path), _jpeg())[0] != 'ERROR'
    assert pool.call(4, {'op': 'ping'})['ok']


def test_crashed_worker_is_restarted(pool, tmp_path):
    first = pool.call(6, {'op': 'ping'})['pid']
    pool.workers[0].proc.kill()
    pool.workers[0].proc.wait()
    second = pool.call(6, {'op': 'ping'})
    assert second.get('error') or second['pid'] != first        # the call that noticed may fail
    assert pool.call(6, {'op': 'ping'})['pid'] != first          # and the next one is served


def test_one_frame_in_flight_per_student(pool, tmp_path):
    """A second frame from the same student while the first is analysed is dropped."""
    pool.start()
    results = []
    threads = [threading.Thread(target=lambda: results.append(pool.check_frame(_cfg(8, tmp_path), _jpeg())))
               for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert results.count(None) >= 1 and pool.dropped >= 1
    assert any(r is not None for r in results)


EVENTLET_SCRIPT = r'''
import eventlet; eventlet.monkey_patch()
import json, sys, time, tempfile
sys.path.insert(0, sys.argv[1])
import cv2, numpy as np
from backend.services import vision_pool
jpeg = cv2.imencode('.jpg', np.random.default_rng(1).integers(0, 255, (480, 640, 3), dtype=np.uint8))[1].tobytes()
pool = vision_pool.VisionPool(int(sys.argv[2])); pool.start()
cfg = lambda a: {'attempt_id': a, 'warnings': 0, 'evidence_dir': tempfile.gettempdir(),
                 'flags': {'camera_enabled': True, 'face_detection': True, 'object_detection': True,
                           'head_pose': True, 'sensitivity': 'medium', 'max_warnings': 25}}
for a in range(8): pool.check_frame(cfg(a), jpeg)              # load models in every worker
gaps, last, done = [], [time.perf_counter()], []
def ticker():
    while not done:
        eventlet.sleep(0.01)
        now = time.perf_counter(); gaps.append(now - last[0]); last[0] = now
def student(a):
    for _ in range(5): pool.check_frame(cfg(a), jpeg)
t = eventlet.spawn(ticker)
start = time.perf_counter()
pile = eventlet.GreenPool(200)
for a in range(40): pile.spawn(student, a)
pile.waitall(); done.append(1); t.wait()
print(json.dumps({'frames': 200, 'seconds': round(time.perf_counter() - start, 2),
                  'max_gap_ms': round(max(gaps) * 1000, 1), 'stats': pool.stats()}))
pool.stop()
'''


@pytest.mark.parametrize('workers', [2])
def test_server_stays_responsive_under_eventlet(workers):
    """200 frames from 40 students while a 10 ms timer keeps ticking: with the
    work in other processes the event loop never stalls for long."""
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as f:
        f.write(EVENTLET_SCRIPT)
    out = subprocess.run([sys.executable, f.name, str(ROOT), str(workers)], capture_output=True,
                         text=True, timeout=300, cwd=str(ROOT))
    assert out.returncode == 0, out.stderr[-2000:]
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert all(w['served'] > 0 for w in r['stats']['per_worker'])
    # In-process analysis blocked the loop for the whole of each frame (tens
    # of ms, one after another). Now only message passing runs on it.
    assert r['max_gap_ms'] < 250, r


def test_schema_upgrades_translate_for_postgresql():
    from app import portable_ddl
    assert portable_ddl('BOOLEAN DEFAULT 0', 'sqlite') == 'BOOLEAN DEFAULT 0'
    assert portable_ddl('BOOLEAN DEFAULT 0', 'postgresql') == 'BOOLEAN DEFAULT false'
    assert portable_ddl('BOOLEAN DEFAULT 1', 'postgresql') == 'BOOLEAN DEFAULT true'
    assert portable_ddl('DATETIME', 'postgresql') == 'TIMESTAMP'
    assert portable_ddl('INTEGER DEFAULT 0', 'postgresql') == 'INTEGER DEFAULT 0'


def test_frame_interval_stretches_with_load(monkeypatch):
    pool = vision_pool.VisionPool(1)
    assert pool.frame_interval(4.0) == 4.0                    # nothing measured yet
    pool.workers[0].recent_ms = 20.0                          # 50 frames/s
    pool._active = {a: __import__('time').time() for a in range(100)}
    assert pool.frame_interval(4.0) == 4.0                    # 100 students: 25/s needed
    pool._active = {a: __import__('time').time() for a in range(400)}
    assert 9.0 < pool.frame_interval(4.0) < 9.8               # 400/(50*0.85)
    pool._active = {a: __import__('time').time() for a in range(5000)}
    assert pool.frame_interval(4.0) == vision_pool.MAX_FRAME_INTERVAL


def test_stale_frames_are_skipped_not_judged(tmp_path):
    import time as _t
    eng = vision_worker.Engines()
    req = {'op': 'frame', 'cfg': _cfg(1, tmp_path), 'jpeg': _jpeg(), 'sent_at': _t.time() - 10, 'max_age': 3}
    assert eng.handle(req)['status'] == 'SKIPPED'
    req['sent_at'] = _t.time()
    assert eng.handle(req)['status'] != 'SKIPPED'
