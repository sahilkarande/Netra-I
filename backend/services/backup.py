"""Copies of the database while the server runs.

Every BACKUP_EVERY seconds (default 5 minutes) the SQLite database is copied
with SQLite's own online backup, which gives a consistent copy even while
students are writing. Copies go to NETRA_BACKUP_DIR (default
instance/backups; point it at a USB stick or a second disk so a dead disk
does not take the answers with it). The newest BACKUP_KEEP copies are kept.

Restore: stop the server, copy the newest backup over the database file
(instance/exam_platform.db), start the server.

Only for SQLite; with another database (DATABASE_URL) use its own backups.
"""
import glob
import logging
import os
import sqlite3
import time

log = logging.getLogger(__name__)

BACKUP_EVERY = int(os.getenv('NETRA_BACKUP_EVERY', '300'))
BACKUP_KEEP = int(os.getenv('NETRA_BACKUP_KEEP', '48'))      # 4 hours at 5 minutes
PREFIX = 'netra-'

_last = {'at': None, 'path': None, 'error': None, 'ms': None}


def database_file(app):
    """The SQLite file behind the app, or None for other databases."""
    from backend.database import db
    with app.app_context():
        url = db.engine.url
        if url.get_backend_name() != 'sqlite' or not url.database or url.database == ':memory:':
            return None
        return os.path.abspath(url.database)


def backup_dir(app):
    return os.path.abspath(os.getenv('NETRA_BACKUP_DIR') or os.path.join(app.instance_path, 'backups'))


def backup_now(app):
    """One consistent copy. Returns its path, or None when not SQLite."""
    src = database_file(app)
    if not src or not os.path.isfile(src):
        return None
    folder = backup_dir(app)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{PREFIX}{time.strftime('%Y%m%d-%H%M%S')}.db")
    started = time.perf_counter()
    tmp = dest + '.part'
    with sqlite3.connect(f'file:{src}?mode=ro', uri=True, timeout=30) as source, \
            sqlite3.connect(tmp) as target:
        source.backup(target, pages=2048, sleep=0.005)   # small steps: writers are not held up
    os.replace(tmp, dest)
    for old in sorted(glob.glob(os.path.join(folder, PREFIX + '*.db')))[:-BACKUP_KEEP]:
        try:
            os.remove(old)
        except OSError:
            pass
    _last.update(at=time.time(), path=dest, error=None, ms=round((time.perf_counter() - started) * 1000))
    return dest


def status():
    return dict(_last, every_sec=BACKUP_EVERY, keep=BACKUP_KEEP)


def start_backups(app, socketio, interval_sec=None):
    """Back up now and then every interval. The copy runs in a real thread
    (eventlet's pool) so the exam pages are not held up while it runs."""
    interval_sec = interval_sec or BACKUP_EVERY
    if interval_sec <= 0 or getattr(app, '_backups_started', False):
        return
    app._backups_started = True

    def run():
        try:
            from eventlet import tpool
            return tpool.execute(backup_now, app)
        except ImportError:
            return backup_now(app)

    def loop():
        while True:
            try:
                path = run()
                if path:
                    log.info('Database backed up to %s (%s ms)', path, _last['ms'])
            except Exception as exc:
                _last['error'] = str(exc)[:200]
                log.exception('Database backup failed')
            socketio.sleep(interval_sec)

    socketio.start_background_task(loop)
