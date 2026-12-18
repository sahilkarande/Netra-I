#!/usr/bin/env python3
"""Read-only check of protected-exam setup on this server, before the fest.

    venv/bin/python scripts/check_secure_setup.py

Prints PASS / WARN / FAIL per check and exits 1 if anything FAILs. Changes nothing.
See docs/security/STEP6_PLAN.md and REHEARSAL.md.
"""
import glob
import json
import os
import sqlite3
import stat
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

PROTECTED_MARK = '[protected]'
SEALED_TEXT = '[sealed]'
SEALED_CHOICE = '*'
results = []


def report(level, message):
    results.append(level)
    print(f'{level:<4}  {message}')


def db_path():
    url = os.getenv('DATABASE_URL', 'sqlite:///exam_platform.db')
    if not url.startswith('sqlite:///'):
        return None
    path = url[len('sqlite:///'):]
    return path if os.path.isabs(path) else os.path.join(ROOT, 'instance', path)


def private(path):
    """Only the owner can read it."""
    return not (os.stat(path).st_mode & (stat.S_IRWXG | stat.S_IRWXO))


def check_switch():
    if os.getenv('NETRA_SECURE_EXAMS', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        report('PASS', 'Protected exams are switched on (NETRA_SECURE_EXAMS=1).')
    else:
        report('FAIL', 'Protected exams are switched off: add NETRA_SECURE_EXAMS=1 to .env and restart.')


def check_files(path):
    for label, f, required in (('.env', os.path.join(ROOT, '.env'), True),
                               ('the database', path, True),
                               ('the HTTPS private key', os.path.join(ROOT, 'certs', 'key.pem'), False)):
        if not f or not os.path.exists(f):
            report('FAIL' if required else 'WARN', f'{label} not found ({f}).')
        elif private(f):
            report('PASS', f'{label} is readable by its owner only.')
        else:
            report('WARN', f'{label} can be read by other users: chmod 600 {os.path.relpath(f, ROOT)}')
    kits = glob.glob(os.path.join(ROOT, '**', '*.kit'), recursive=True) + glob.glob(os.path.expanduser('~/*.kit'))
    for k in kits:
        report('WARN', f'An ESO key file is on this server: {k}. Keep it on the USB sticks only (D7).')


def check_database(conn):
    kits = conn.execute("SELECT k.kit_id, u.role FROM eso_kit k JOIN users u ON u.id = k.user_id "
                        "WHERE k.revoked = 0").fetchall()
    if len(kits) == 1 and kits[0][1] == 'eso':
        report('PASS', 'One active exam security officer key, held by an ESO account.')
    elif not kits:
        report('FAIL', 'No exam security officer is set up: run scripts/create_eso.py.')
    else:
        report('FAIL', f'{len(kits)} active ESO keys, or one held by a non-ESO account; expected one.')

    exams = conn.execute("SELECT id, title, marked_at FROM exam WHERE is_protected = 1").fetchall()
    report('PASS', f'{len(exams)} protected exam(s).')
    for exam_id, title, marked_at in exams:
        bad = conn.execute(
            "SELECT COUNT(*) FROM question WHERE exam_id = ? AND (paper_env IS NULL OR question_text != ?)",
            (exam_id, PROTECTED_MARK)).fetchone()[0]
        if bad:
            report('FAIL', f'"{title}": {bad} question(s) with plain text.')
        key = conn.execute(
            "SELECT COUNT(*) FROM question WHERE exam_id = ? AND key_env IS NOT NULL AND "
            "(COALESCE(correct_answer, '') != '' OR accepted_answers IS NOT NULL OR sql_spec IS NOT NULL)",
            (exam_id,)).fetchone()[0]
        if key:
            report('FAIL', f'"{title}": {key} question(s) with a plain answer key.')
        if marked_at is None:
            plain = conn.execute(
                "SELECT COUNT(*) FROM student_answer a JOIN student_exam s ON s.id = a.student_exam_id "
                "WHERE s.exam_id = ? AND a.answer_env IS NOT NULL AND "
                "(COALESCE(a.selected_answer, '*') NOT IN (?, '0') OR COALESCE(a.answer_text, ?) != ?)",
                (exam_id, SEALED_CHOICE, SEALED_TEXT, SEALED_TEXT)).fetchone()[0]
            if plain:
                report('FAIL', f'"{title}": {plain} plain answer(s) before the marking run.')
        if not (bad or key):
            report('PASS', f'"{title}": paper and answer key sealed.')
    wal = conn.execute('PRAGMA journal_mode').fetchone()[0]
    report('PASS' if wal == 'wal' else 'WARN', f'Database journal mode: {wal}.')


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, '.env'))
    except ImportError:
        report('WARN', 'python-dotenv missing: .env not read; run with the project virtualenv.')
    path = db_path()
    check_switch()
    check_files(path)
    if path and os.path.exists(path):
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            check_database(conn)
        finally:
            conn.close()
    fails, warns = results.count('FAIL'), results.count('WARN')
    print(f'\n{fails} failed, {warns} warning(s).')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
