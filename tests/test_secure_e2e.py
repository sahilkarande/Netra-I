"""Protected exams, step 6 (docs/security/STEP6_PLAN.md): end-to-end security checks through
the real routes. Synthetic content only; marker words stand for the paper, the key and answers.
"""
import glob
import io
import json
import os
import sqlite3
from datetime import datetime, timedelta

from backend.database import db
from backend.models import Exam, ExamKey, Question, SecureAudit, StudentExam
from backend.services import backup, secure_exams, sql_judge, sql_pool
from tests.test_secure_exams import PASS, _db_path, _protect, _unlock, eso, switched_on  # noqa: F401
from tests.test_secure_marking import _close, _mark, _publish

PAPER = 'SYNTHPAPER'
KEY = 'SYNTHKEY'
ANSWER = 'SYNTHANSWER'
SCHEMA = "CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT, dept TEXT);"
SAMPLE = "INSERT INTO emp VALUES (1,'Asha','IT'),(2,'Ravi','HR');"
HIDDEN = "INSERT INTO emp VALUES (1,'Zed','IT'),(2,'Bo','OPS'),(3,'Cy','OPS');"


def _sql_spec():
    spec, errors = sql_judge.normalise_spec(dict(
        schema=SCHEMA, solution=f"SELECT dept, COUNT(*) AS {KEY.lower()} FROM emp GROUP BY dept",
        cases=[{'data': SAMPLE}, {'name': 'Secret', 'data': HIDDEN}]))
    assert not errors, errors
    spec, errors = sql_judge.prepare(spec, sql_pool.run)
    assert not errors, errors
    return spec


def _exam(app, seed):
    now = datetime.utcnow()
    with app.app_context():
        exam = Exam(title='Fest Paper', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    randomize_questions=False, enable_proctoring=False,
                    start_time=now - timedelta(minutes=5), end_time=now + timedelta(minutes=55))
        db.session.add(exam)
        db.session.commit()
        qs = [
            Question(exam_id=exam.id, question_text=f'{PAPER} pick one', option_a=f'{PAPER} w',
                     option_b=f'{PAPER} x', option_c=f'{PAPER} y', option_d=f'{PAPER} z', correct_answer='B', points=1),
            Question(exam_id=exam.id, question_text=f'{PAPER} closest star?', option_a='', option_b='',
                     correct_answer='', question_type='short', accepted_answers=json.dumps([f'{KEY} Sun']), points=1),
            Question(exam_id=exam.id, question_text=f'{PAPER} essay', option_a='', option_b='',
                     correct_answer='', question_type='long', points=2),
            Question(exam_id=exam.id, question_text=f'{PAPER} count per department', option_a='', option_b='',
                     correct_answer='', question_type='sql', sql_spec=json.dumps(_sql_spec()), points=2),
        ]
        db.session.add_all(qs)
        db.session.commit()
        return exam.id, [q.id for q in qs]


def _storage(app):
    """Every byte at rest: the database file and its WAL, a fresh backup, the log files."""
    with app.app_context():
        db.session.remove()
    out = {}
    path = _db_path(app)
    for f in (path, path + '-wal'):
        if os.path.exists(f):
            with open(f, 'rb') as fh:
                out[os.path.basename(f)] = fh.read().decode('latin-1')
    out['dump'] = '\n'.join(sqlite3.connect(path).iterdump())
    with app.app_context():
        copy = backup.backup_now(app)
    if copy:
        with open(copy, 'rb') as fh:
            out['backup'] = fh.read().decode('latin-1')
        os.remove(copy)
    for f in glob.glob(os.path.join(os.environ['LOG_DIR'], '*')):
        with open(f, 'rb') as fh:
            out['log:' + os.path.basename(f)] = fh.read().decode('latin-1')
    return out


def _pages(as_user, exam_id, se_id=None):
    """What each person other than the writing student can open."""
    urls = {
        'admin1': ['/admin/dashboard', '/admin/all-exams'],
        'facb': [f'/faculty/exam/{exam_id}', f'/faculty/exam/{exam_id}/analytics'],
        'faca': [f'/faculty/exam/{exam_id}', f'/faculty/exam/{exam_id}/analytics', f'/faculty/exam/{exam_id}/live',
                 '/faculty/student_report', f'/faculty/exam/{exam_id}/marking'],
        'stud1': ['/student/dashboard', f'/exam/{exam_id}/take'],
        'eso1': ['/eso'],
    }
    out = {}
    for user, paths in urls.items():
        client = as_user(user)
        for p in paths:
            out[f'{user} {p}'] = client.get(p, follow_redirects=True).get_data(as_text=True)
        if user == 'faca':
            for qid in _qids(as_user.app, exam_id):
                out[f'faca marking {qid}'] = client.get(f'/faculty/exam/{exam_id}/marking?question={qid}').get_data(as_text=True)
    admin = as_user('admin1')
    for table in ('question', 'student_answer', 'exam_key'):
        out[f'console {table}'] = admin.post('/admin/sql_console/run', json={'sql': f'SELECT * FROM {table}'}).get_data(as_text=True)
    if se_id:
        out['stud1 result'] = as_user('stud1').get(f'/student/exam/{se_id}/result').get_data(as_text=True)
    return out


def _qids(app, exam_id):
    with app.app_context():
        return [q.id for q in Question.query.filter_by(exam_id=exam_id)]


def _none(where, words, stage):
    for name, text in where.items():
        for w in words:
            assert w not in text, f'{w} found in {name} at stage "{stage}"'


def test_nothing_leaks_at_any_stage(app, seed, eso, as_user):
    as_user.app = app
    exam_id, (mcq, short, essay, sql) = _exam(app, seed)
    assert _protect(as_user, exam_id).status_code == 302

    # 1. protected, not released
    _none(_storage(app), (PAPER, KEY), 'protected')
    _none(_pages(as_user, exam_id), (PAPER, KEY), 'protected')

    # 2. released, student writing
    assert _unlock(as_user('eso1'), exam_id, eso).status_code == 302
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    page = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    assert PAPER in page and KEY not in page                      # the paper, never the key
    with app.app_context():
        se_id = StudentExam.query.filter_by(exam_id=exam_id, student_id=seed['s2']).one().id
    answers = {str(mcq): 'B', str(short): 'Sun', str(essay): f'{ANSWER} essay',
               str(sql): f'SELECT dept, COUNT(*) AS {ANSWER.lower()} FROM emp GROUP BY dept'}
    assert student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': answers}).status_code == 200
    assert ANSWER in student.get(f'/exam/{exam_id}/take').get_data(as_text=True)   # restored for the writer
    _none(_storage(app), (PAPER, KEY, ANSWER), 'writing')
    _none(_pages(as_user, exam_id), (PAPER, KEY, ANSWER), 'writing')

    # 3. submitted and closed, not marked
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    _none(_storage(app), (PAPER, KEY, ANSWER), 'closed')
    _none(_pages(as_user, exam_id), (PAPER, KEY, ANSWER), 'closed')

    # 4. marked: the readable copy of answers exists (D8); paper and key stay sealed
    assert _mark(as_user('eso1'), exam_id, eso).status_code == 302
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.score == 3 and se.total_points == 6                # MCQ and SQL; "Sun" lacks the key word; essay waits
    stored = _storage(app)
    _none(stored, (PAPER, KEY), 'marked')
    _none({k: v for k, v in stored.items() if k.startswith('log:')}, (ANSWER,), 'marked')
    pages = _pages(as_user, exam_id)
    _none(pages, (PAPER, KEY), 'marked')
    assert ANSWER in pages[f'faca marking {essay}']                 # faculty can hand-mark now
    _none({k: v for k, v in pages.items() if not k.startswith(('faca', 'console'))}, (ANSWER,), 'marked')

    # 5. published: the student sees marks and their own answers, never paper or key
    as_user('faca').post(f'/faculty/exam/{exam_id}/marking', data={'question': str(essay), f'mark-{_answer_id(app, se_id, essay)}': '2'})
    assert _publish(as_user, exam_id).status_code == 200
    result = as_user('stud2').get(f'/student/exam/{se_id}/result').get_data(as_text=True)
    assert ANSWER in result
    _none({'result': result}, (PAPER, KEY), 'published')
    _none(_storage(app), (PAPER, KEY), 'published')
    other = as_user('stud1').get(f'/student/exam/{se_id}/result', follow_redirects=True).get_data(as_text=True)
    _none({'stud1 opens stud2 result': other}, (PAPER, KEY, ANSWER), 'published')


def _answer_id(app, se_id, qid):
    from backend.models import StudentAnswer
    with app.app_context():
        return StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one().id


def test_moved_paper_record_stops_the_page_and_is_audited(app, seed, eso, as_user):
    exam_id, (mcq, short, *_rest) = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        a, b = db.session.get(Question, mcq), db.session.get(Question, short)
        a.paper_env, b.paper_env = b.paper_env, a.paper_env      # someone swaps two rows in the database
        db.session.commit()
    _unlock(as_user('eso1'), exam_id, eso)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    r = student.get(f'/exam/{exam_id}/take')
    assert r.status_code == 409 and 'failed its security check' in r.get_data(as_text=True)
    with app.app_context():
        assert SecureAudit.query.filter_by(event='paper_failed_check', exam_id=exam_id).count() >= 1


def test_changed_key_record_is_not_a_wrong_passphrase(app, seed, eso, as_user):
    exam_id, _ = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        row = ExamKey.query.filter_by(exam_id=exam_id).one()
        record = json.loads(row.record)
        other = json.loads(row.record)['key_dek']
        record['paper_dek'] = other                              # a wrapped key from elsewhere
        row.record = json.dumps(record)
        db.session.commit()
    officer = as_user('eso1')
    for _ in range(6):                                           # more than the lockout allows
        html = _unlock(officer, exam_id, eso).get_data(as_text=True)
        html = officer.get('/eso').get_data(as_text=True)
        assert 'failed its check' in html and 'Too many failed attempts' not in html
    assert 'Key record failed its check' in html                  # in Recent activity, not "Release refused"


def test_guessing_the_passphrase_locks_the_eso_out(app, seed, eso, as_user):
    exam_id, _ = _exam(app, seed)
    _protect(as_user, exam_id)
    officer = as_user('eso1')
    for _ in range(5):
        _unlock(officer, exam_id, eso, passphrase='a wrong guess at the passphrase')
    _unlock(officer, exam_id, eso)                               # right factors, but locked out
    assert 'Too many failed attempts' in officer.get('/eso').get_data(as_text=True)
    with app.app_context():
        assert secure_exams.unlocked_until(db.session.get(Exam, exam_id)) is None


def test_server_restart_mid_exam(app, seed, eso, as_user):
    exam_id, (mcq, short, essay, sql) = _exam(app, seed)
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    assert student.get(f'/exam/{exam_id}/take').status_code == 200
    with app.app_context():
        se_id = StudentExam.query.filter_by(exam_id=exam_id, student_id=seed['s2']).one().id
    student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(mcq): 'B'}})

    secure_exams.vault._keys.clear()                             # the server restarts: keys are gone
    assert student.get(f'/exam/{exam_id}/take').status_code == 423
    r = student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(short): 'Sun'}})
    assert r.status_code == 200                                   # saving still works, sealed for the ESO

    assert _unlock(as_user('eso1'), exam_id, eso).status_code == 302
    page = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    assert PAPER in page
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score == 1 + 0  # MCQ; the short "Sun" lacks the key word


def test_setup_check_finds_plain_text_in_a_protected_exam(app, seed, eso, as_user, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location('check_secure_setup', 'scripts/check_secure_setup.py')
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    exam_id, (mcq, *_rest) = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        db.session.remove()
    conn = sqlite3.connect(_db_path(app))
    check.check_database(conn)
    assert 'FAIL' not in check.results and 'paper and answer key sealed' in capsys.readouterr().out
    conn.execute("UPDATE question SET question_text = 'plain again' WHERE id = ?", (mcq,))  # bypasses the guard
    check.results.clear()
    check.check_database(conn)
    conn.close()
    assert 'FAIL' in check.results and 'plain text' in capsys.readouterr().out
