"""How the server is doing, and whether it can take one more student.

GET /health
    Anyone: {"status": "ok" | "busy"} (for a monitor or a load balancer).
    Admin, or a request from the server itself: the full picture below.

    vision      workers alive, frames waiting, check interval in use
    load        1-minute load average and CPU count
    memory_mb   memory still available
    disk_mb     free space where the database and evidence live
    files       open files and the limit (each socket is one)
    students    attempts that sent a heartbeat in the last minute
    backup      last database copy (services/backup.py)

Busy: new exam starts are refused (resumes are not) when the vision workers
cannot keep up even at the longest check interval, memory or disk is nearly
gone, or open files are near the limit. A student who could not start is
told to try again in a minute instead of everyone getting slower.
"""
import os
import resource
import shutil
import time

STARTED = time.time()
MIN_MEMORY_MB = int(os.getenv('NETRA_MIN_MEMORY_MB', '400'))
MIN_DISK_MB = int(os.getenv('NETRA_MIN_DISK_MB', '1000'))
FILES_SHARE = 0.85


def raise_file_limit(target=65535):
    """Every student is an open socket: lift the soft limit (often 1024) up
    to the hard one. Returns the new soft limit."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = min(target, hard) if hard != resource.RLIM_INFINITY else target
    if want > soft:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
            return want
        except (ValueError, OSError):
            pass
    return soft


def _memory_mb():
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


def _open_files():
    try:
        return len(os.listdir('/proc/self/fd'))
    except OSError:
        return None


def snapshot(app):
    from backend.services import backup
    from backend.services.proctor_service import _heartbeat_registry
    from backend.services.vision_pool import get_pool
    now = time.time()
    pool = get_pool()
    stats = pool.stats()
    soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    try:
        disk = shutil.disk_usage(app.instance_path).free // (1024 * 1024)
    except OSError:
        disk = None
    return {
        'uptime_sec': int(now - STARTED),
        'vision': {'workers': stats['workers'],
                   'alive': sum(1 for w in stats['per_worker'] if w['alive']),
                   'waiting': sum(w['waiting'] for w in stats['per_worker']),
                   'interval_sec': pool.frame_interval(1.0),
                   'overloaded': pool.overloaded(),
                   'dropped': stats['dropped'], 'skipped': stats['skipped']},
        'load': {'avg1': round(os.getloadavg()[0], 2), 'cpus': os.cpu_count()},
        'memory_mb': _memory_mb(),
        'disk_mb': disk,
        'files': {'open': _open_files(), 'limit': soft},
        'students': sum(1 for t in list(_heartbeat_registry.values()) if now - t < 60),
        'backup': backup.status(),
    }


def busy_reason(app, snap=None):
    """Why one more student should wait, or None."""
    s = snap or snapshot(app)
    if s['vision']['overloaded']:
        return 'The camera checks are at full capacity.'
    if s['memory_mb'] is not None and s['memory_mb'] < MIN_MEMORY_MB:
        return 'The server is low on memory.'
    if s['disk_mb'] is not None and s['disk_mb'] < MIN_DISK_MB:
        return 'The server is low on disk space.'
    f = s['files']
    if f['open'] and f['limit'] and f['open'] > FILES_SHARE * f['limit']:
        return 'The server has too many connections open.'
    return None
