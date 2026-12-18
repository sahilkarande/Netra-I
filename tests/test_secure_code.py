"""Protected exams, step 5 (docs/security/STEP5_PLAN.md): SQL and Python questions. The sample
view is sealed with the paper, the full spec with the answer key; the marking run runs them.
"""
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend.database import db
from backend.models import Exam, Question, StudentAnswer, StudentExam
from backend.services import py_judge, sql_judge, sql_pool
from tests.test_secure_exams import _db_path, _protect, eso, switched_on  # noqa: F401
from tests.test_secure_marking import _close, _mark

SCHEMA = "CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT, dept TEXT, salary REAL);"
SAMPLE = "INSERT INTO emp VALUES (1,'Ashasynth','IT',50000),(2,'Ravi','HR',40000);"
HIDDEN = "INSERT INTO emp VALUES (1,'Zedsynth','IT',10),(2,'Bo','OPS',20);"
SQL_SOLUTION = "SELECT dept, AVG(salary) AS synthsol FROM emp GROUP BY dept"
PY_SOLUTION = "# SYNTHSOL\nn = int(input())\nfor i in range(1, n + 1):\n    print(i * i)"
HIDDEN_WORDS = ('Zedsynth', 'synthsol', 'SYNTHSOL')
PYTHON = py_judge.available()


def _sql_spec():
    spec, errors = sql_judge.normalise_spec(dict(schema=SCHEMA, solution=SQL_SOLUTION,
                                                 cases=[{'data': SAMPLE}, {'name': 'Secret', 'data': HIDDEN}]))
    assert not errors, errors
    spec, errors = sql_judge.prepare(spec, sql_pool.run)
    assert not errors, errors
    return spec


def _py_spec():
    spec, errors = py_judge.normalise_spec(dict(solution=PY_SOLUTION, starter='n = int(input())\n',
                                                cases=[{'input': '3\n'}, {'name': 'Big', 'input': '7\n'}]))
    assert not errors, errors
    spec, errors = py_judge.prepare(spec)
    assert not errors, errors
    return spec


def _exam(app, seed):
    now = datetime.utcnow()
    with app.app_context():
        exam = Exam(title='Sealed Code Paper', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    randomize_questions=False, enable_proctoring=False,
                    start_time=now - timedelta(minutes=5), end_time=now + timedelta(minutes=55))
        db.session.add(exam)
        db.session.commit()
        qs = [Question(exam_id=exam.id, question_text='Average pay per department', option_a='', option_b='',
                       correct_answer='', question_type='sql', sql_spec=json.dumps(_sql_spec()), points=2)]
        if PYTHON:
            qs.append(Question(exam_id=exam.id, question_text='Print the squares', option_a='', option_b='',
                               correct_answer='', question_type='python', sql_spec=json.dumps(_py_spec()), points=3))
        db.session.add_all(qs)
        db.session.commit()
        return exam.id, [q.id for q in qs]


def test_protect_seals_code_questions(app, seed, eso, as_user):
    exam_id, _ = _exam(app, seed)
    assert _protect(as_user, exam_id).status_code == 302
    with app.app_context():
        qs = Question.query.filter_by(exam_id=exam_id).all()
        assert db.session.get(Exam, exam_id).is_protected
        assert all(q.sql_spec is None and q.key_env and q.paper_env for q in qs)
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    for word in HIDDEN_WORDS + ('Ashasynth',):
        assert word not in dump, word


def test_flush_guard_refuses_a_plain_spec(app, seed, eso, as_user):
    exam_id, _ = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        q = Question.query.filter_by(exam_id=exam_id, question_type='sql').one()
        q.sql_spec = json.dumps(_sql_spec())
        with pytest.raises(PermissionError):
            db.session.commit()
        db.session.rollback()


def test_editors_send_faculty_back(app, seed, eso, as_user):
    exam_id, ids = _exam(app, seed)
    _protect(as_user, exam_id)
    faculty = as_user('faca')
    r = faculty.get(f'/faculty/exam/{exam_id}/sql-question/{ids[0]}')
    assert r.status_code == 302 and r.headers['Location'].endswith(f'/faculty/exam/{exam_id}')
    if PYTHON:
        assert faculty.get(f'/faculty/exam/{exam_id}/python-question/{ids[1]}').status_code == 302


def test_sample_on_the_page_hidden_cases_marked_by_the_run(app, seed, eso, as_user):
    exam_id, ids = _exam(app, seed)
    _protect(as_user, exam_id)
    answers = {str(ids[0]): "SELECT dept, AVG(salary) FROM emp GROUP BY dept"}
    if PYTHON:
        answers[str(ids[1])] = "n = int(input())\nfor i in range(1, n + 1):\n    print(i * i)"

    from tests.test_secure_exams import _unlock
    _unlock(as_user('eso1'), exam_id, eso)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    page = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    assert 'Ashasynth' in page and 'Average pay per department' in page      # the sample, opened
    assert '1 more hidden test case' in page
    for word in HIDDEN_WORDS:
        assert word not in page, word

    with app.app_context():
        se_id = StudentExam.query.filter_by(exam_id=exam_id).one().id
    assert student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': answers}).status_code == 200
    student.post(f'/submit_exam/{se_id}', json={})
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score is None              # waits for the run
    _close(app, exam_id)
    assert _mark(as_user('eso1'), exam_id, eso).status_code == 302
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.score == (5 if PYTHON else 2) and se.total_points == se.score
        sql_answer = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=ids[0]).one()
        detail = sql_answer.get_auto_detail()
        assert detail['passed'] == detail['total'] == 2

    marking = as_user('faca').get(f'/faculty/exam/{exam_id}/marking?question={ids[0]}')
    html = marking.get_data(as_text=True)
    assert marking.status_code == 200 and 'sealed test cases' in html
    for word in HIDDEN_WORDS:
        assert word not in html, word
