"""SQL checker worker: python -m backend.services.sql_worker

Reads one JSON request per line on stdin, writes one JSON reply per line on
stdout: {"id": n, "jobs": [...]} -> {"id": n, "results": [...]}. JSON, not
pickle: the replies come from code that ran a student's query, so nothing in
them may be able to run code in the server.

The process caps its own memory and runs at a lower priority, so a query
that tries to build a huge result can only take this worker down (the pool
starts a new one), never the exam server.
"""
import json
import os
import sys

MEMORY_LIMIT = int(os.getenv('NETRA_SQL_MEMORY_MB', '512')) * 1024 * 1024


def _confine():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    except (ImportError, ValueError, OSError):
        pass
    try:
        os.nice(5)
    except (AttributeError, OSError):
        pass


def main():
    _confine()
    from backend.services.sql_judge import run_jobs
    import sqlite3
    try:
        sqlite3.connect(':memory:').execute('PRAGMA hard_heap_limit = %d' % (MEMORY_LIMIT // 2))
    except sqlite3.Error:
        pass
    out = sys.stdout
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        results = run_jobs(req.get('jobs') or [])
        out.write(json.dumps({'id': req.get('id'), 'results': results}) + '\n')
        out.flush()


if __name__ == '__main__':
    main()
