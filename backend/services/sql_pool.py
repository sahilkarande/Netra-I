"""Hands SQL checks to worker processes (see sql_worker, sql_judge).

    NETRA_SQL_WORKERS   number of worker processes (default 2; 0 = run in this
                        process, as in the tests)

Students' Run button works in their own browser, so the server only checks
an answer when it is marked (once per question at submit) and when a teacher
saves or tries a question: a few milliseconds each. Two workers are plenty;
they exist so a bad query can never stall or crash the exam server.

Talking to a worker is over its pipes, cooperatively under eventlet, like the
vision workers. A worker that dies or hangs is replaced.
"""
import json
import logging
import os
import subprocess
import sys
import threading

from backend.services import sql_judge
from backend.services.vision_pool import PROJECT_ROOT, _event

log = logging.getLogger(__name__)


def configured_workers():
    try:
        return max(0, min(8, int(os.getenv('NETRA_SQL_WORKERS', '2'))))
    except ValueError:
        return 2


def _timeout(jobs):
    per_job = sql_judge.SETUP_TIME_LIMIT + sql_judge.TIME_LIMIT
    return min(60.0, 5.0 + per_job * max(1, len(jobs)))


class _Worker:
    def __init__(self, index):
        self.index = index
        self.proc = None
        self.pending = {}
        self.lock = threading.Lock()
        self.alive = False

    def start(self):
        env = dict(os.environ, PYTHONPATH=PROJECT_ROOT + os.pathsep + os.environ.get('PYTHONPATH', ''))
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'backend.services.sql_worker'],
            cwd=PROJECT_ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            close_fds=True, bufsize=0)
        self.alive = True
        threading.Thread(target=self._read, name=f'sql-reader-{self.index}', daemon=True).start()
        log.info('SQL worker %d started (pid %s)', self.index, self.proc.pid)

    def _read(self):
        rd = self.proc.stdout
        while True:
            try:
                line = rd.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            waiter = self.pending.pop(reply.get('id'), None)
            if waiter:
                waiter.set(reply.get('results') or [])
        self.alive = False
        for waiter in list(self.pending.values()):
            waiter.set(None)
        self.pending.clear()

    def run(self, req_id, jobs):
        if not self.alive or self.proc.poll() is not None:
            self.stop()
            self.start()
        waiter = _event()
        self.pending[req_id] = waiter
        try:
            with self.lock:
                self.proc.stdin.write((json.dumps({'id': req_id, 'jobs': jobs}) + '\n').encode())
                self.proc.stdin.flush()
        except (OSError, ValueError):
            self.pending.pop(req_id, None)
            self.stop()
            raise RuntimeError('SQL worker unreachable')
        results = waiter.wait(_timeout(jobs))
        if results is None:
            self.pending.pop(req_id, None)
            log.warning('SQL worker %d did not answer; replacing it', self.index)
            self.stop()
            raise RuntimeError('SQL worker did not answer')
        return results

    def stop(self):
        self.alive = False
        if self.proc is None:
            return
        for f in (self.proc.stdin, self.proc.stdout):
            try:
                f.close()
            except (OSError, ValueError):
                pass
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass


class SqlPool:
    def __init__(self, workers):
        self.workers = [_Worker(i) for i in range(workers)]
        self._ids = 0
        self._lock = threading.Lock()

    def run(self, jobs):
        """Run jobs (see sql_judge.execute_job); one result per job, in order."""
        jobs = list(jobs)
        if not jobs:
            return []
        if not self.workers:
            return sql_judge.run_jobs(jobs)
        with self._lock:
            self._ids += 1
            req_id = self._ids
            worker = min(self.workers, key=lambda w: (len(w.pending), w.index))
        return worker.run(req_id, jobs)

    def stop(self):
        for w in self.workers:
            w.stop()


_pool = None
_pool_lock = threading.Lock()


def get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = SqlPool(configured_workers())
    return _pool


def run(jobs):
    return get_pool().run(jobs)


def reset_pool():
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.stop()
        _pool = None
