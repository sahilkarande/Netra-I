"""Before an exam: is this machine ready? Run it on the exam server.

    venv/bin/python scripts/preflight.py

Each line is PASS, WARN (works, but fix it if you can) or FAIL (fix before
the exam). Exits 1 when anything fails. Changes nothing.
"""
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

PORT = int(os.getenv('PORT', '8800'))
APP_IP = os.getenv('NETRA_APP_IP', '10.212.5.225')      # the address built into the Android app
COMMON_PASSWORDS = ('admin', 'admin123', 'admin@123', 'Admin@123', 'Admin123', 'password', 'password123',
                    'Password@123', '123456', '12345678', 'qwerty', 'netra', 'netra123', 'Netra@123',
                    'cdac', 'cdac123', 'Cdac@123', 'changeme', 'welcome', 'Welcome@123')
MODELS = ('face-detection-adas-0001', 'head-pose-estimation-adas-0001', 'face-reidentification-retail-0095',
          'horizontal-text-detection-0001', 'text-recognition-0014')
VENDOR = ('face-api', 'pyodide', 'sql.js', 'socket.io', 'bootstrap')

results = []


def report(level, name, detail=''):
    results.append(level)
    colour = {'PASS': '\033[32m', 'WARN': '\033[33m', 'FAIL': '\033[31m'}[level]
    print(f"{colour}{level}\033[0m  {name}" + (f" — {detail}" if detail else ''))


def check(name, fn):
    try:
        fn(name)
    except Exception as exc:          # a broken check must not hide the others
        report('FAIL', name, f'check crashed: {exc}')


# ── The checks ─────────────────────────────────────────────────────────────

def admin_password(name):
    from werkzeug.security import check_password_hash
    db = os.path.join(ROOT, 'instance', 'exam_platform.db')
    if not os.path.isfile(db):
        return report('WARN', name, 'no database yet')
    with sqlite3.connect(f'file:{db}?mode=ro', uri=True) as c:
        rows = c.execute("SELECT username, password_hash FROM users WHERE role = 'admin'").fetchall()
    weak = [u for u, h in rows if any(check_password_hash(h, p) for p in COMMON_PASSWORDS + (u, u + '123'))]
    if weak:
        report('FAIL', name, f"common password on: {', '.join(weak)} — change it before the exam")
    else:
        report('PASS', name, f'{len(rows)} admin account(s), none with a common password')


def tls(name):
    cert, key = os.path.join(ROOT, 'certs', 'cert.pem'), os.path.join(ROOT, 'certs', 'key.pem')
    if not (os.path.isfile(cert) and os.path.isfile(key)):
        return report('FAIL', name, 'certs/cert.pem or key.pem missing: run bash scripts/generate_lan_cert.sh (camera needs HTTPS)')
    mode = stat.S_IMODE(os.stat(key).st_mode)
    if mode & 0o077:
        report('FAIL', name, f'key.pem is readable by others ({oct(mode)}): chmod 600 certs/key.pem')
    else:
        report('PASS', name, 'certificate present, key private')


def open_ports(name):
    out = subprocess.run(['ss', '-ltnH'], capture_output=True, text=True, timeout=5).stdout
    others = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        addr = parts[3]
        host, _, port = addr.rpartition(':')
        if host.strip('[]') in ('127.0.0.1', '::1', '127.0.0.53', '127.0.0.54') or host.startswith('127.'):
            continue                                  # only this machine can reach it
        if port.isdigit() and int(port) != PORT:
            others.add(int(port))
    if others:
        report('WARN', name, f"also listening to the network on: {', '.join(map(str, sorted(others)))} — close what the exam does not need")
    else:
        report('PASS', name, f'only port {PORT} is open to the network')


def server_up(name):
    try:
        with socket.create_connection(('127.0.0.1', PORT), timeout=2):
            report('PASS', name, f'something is listening on port {PORT}')
    except OSError:
        report('WARN', name, f'nothing on port {PORT} yet: start the server (or sh scripts/install_service.sh)')


def lan_address(name):
    from app import get_lan_ip
    ip = get_lan_ip()
    if ip == APP_IP:
        report('PASS', name, f'{ip} (matches the Android app)')
    else:
        report('WARN', name, f'this machine is {ip}, the Android app opens {APP_IP}: fix the router (fixed IP) or rebuild the app')


def models(name):
    folder = os.path.join(ROOT, 'ai_models')
    missing = [m for m in MODELS if not all(os.path.isfile(os.path.join(folder, f'{m}.{x}')) for x in ('xml', 'bin'))]
    if not os.path.isfile(os.path.join(folder, 'yolox_nano.onnx')):
        missing.append('yolox_nano')
    if missing:
        report('FAIL', name, 'missing: ' + ', '.join(missing) + ' (scripts/download_models.py)')
    else:
        report('PASS', name, f'all {len(MODELS) + 1} server models present')


def vendor(name):
    folder = os.path.join(ROOT, 'frontend', 'static', 'vendor')
    missing = [v for v in VENDOR if not os.path.isdir(os.path.join(folder, v)) or not os.listdir(os.path.join(folder, v))]
    if missing:
        report('FAIL', name, 'missing offline libraries: ' + ', '.join(missing))
    else:
        report('PASS', name, 'face-api, Pyodide, sql.js and the rest are served locally')


def sandbox(name):
    from backend.services import py_judge
    r = py_judge.run('print(6 * 7)')
    if r.get('ok') and r.get('stdout', '').strip() == '42':
        report('PASS', name, f"Python sandbox works ({r.get('ms')} ms)")
    else:
        report('WARN', name, 'Python sandbox not working (bubblewrap): Python questions cannot be marked — ' + str(r.get('error'))[:80])


def disk(name):
    free = shutil.disk_usage(ROOT).free // (1024 ** 3)
    (report('PASS', name, f'{free} GB free') if free >= 5 else
     report('WARN', name, f'only {free} GB free (evidence photos and backups need room)') if free >= 1 else
     report('FAIL', name, f'{free} GB free'))


def memory(name):
    from backend.services.health import _memory_mb
    mb = _memory_mb()
    if mb is None:
        return report('WARN', name, 'could not read')
    (report('PASS', name, f'{mb // 1024} GB available') if mb >= 4096 else
     report('WARN', name, f'{mb} MB available: close other programs'))


def clock(name):
    try:
        synced = subprocess.run(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value'],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        synced = ''
    if synced == 'yes':
        report('PASS', name, 'clock synchronised')
    else:
        report('WARN', name, 'clock not synchronised: check the time is right (exam start and end use it)')


def files(name):
    import resource
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard == resource.RLIM_INFINITY or hard >= 8192:
        report('PASS', name, f'open-file limit can go to {hard if hard != resource.RLIM_INFINITY else "unlimited"} (the server raises it)')
    else:
        report('WARN', name, f'hard open-file limit {hard}: about {hard - 200} students at most')


def database(name):
    db = os.path.join(ROOT, 'instance', 'exam_platform.db')
    if not os.path.isfile(db):
        return report('WARN', name, 'no database yet')
    with sqlite3.connect(f'file:{db}?mode=ro', uri=True) as c:
        ok = c.execute('PRAGMA quick_check').fetchone()[0]
        mode = c.execute('PRAGMA journal_mode').fetchone()[0]
    if ok != 'ok':
        report('FAIL', name, f'database damaged: {ok} — restore the newest backup')
    else:
        report('PASS', name, f'database healthy ({mode} mode)')


def backups(name):
    folder = os.path.abspath(os.getenv('NETRA_BACKUP_DIR') or os.path.join(ROOT, 'instance', 'backups'))
    os.makedirs(folder, exist_ok=True)
    if not os.access(folder, os.W_OK):
        return report('FAIL', name, f'cannot write to {folder}')
    same_disk = os.stat(folder).st_dev == os.stat(ROOT).st_dev
    if same_disk:
        report('WARN', name, f'backups go to {folder}, on the same disk: set NETRA_BACKUP_DIR to a USB stick or second disk')
    else:
        report('PASS', name, f'backups go to {folder} (another disk)')


def secret(name):
    if os.getenv('SECRET_KEY') or os.path.isfile(os.path.join(ROOT, 'instance', '.secret_key')):
        report('PASS', name, 'kept across restarts (nobody is logged out)')
    else:
        report('WARN', name, 'a new key will be made at start; fine, but logins from before are lost')


CHECKS = [('Admin password', admin_password), ('HTTPS certificate', tls), ('Open ports', open_ports),
          ('Server running', server_up), ('Network address', lan_address), ('AI models', models),
          ('Offline libraries', vendor), ('Python sandbox', sandbox), ('Disk space', disk), ('Memory', memory),
          ('Clock', clock), ('Open-file limit', files), ('Database', database), ('Backups', backups),
          ('Session key', secret)]


if __name__ == '__main__':
    print('Netra-I pre-exam check\n')
    for n, f in CHECKS:
        check(n, f)
    fails, warns = results.count('FAIL'), results.count('WARN')
    print(f"\n{results.count('PASS')} passed, {warns} warnings, {fails} failed")
    sys.exit(1 if fails else 0)
