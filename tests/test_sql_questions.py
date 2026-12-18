"""SQL questions: the checker, the teacher's editor, the exam page, marking."""
import json

import pytest

from backend.database import db
from backend.models import Question, StudentAnswer, StudentExam
from backend.services import sql_judge, sql_pool

SCHEMA = "CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT, dept TEXT, salary REAL);"
SAMPLE = "INSERT INTO emp VALUES (1,'Asha','IT',50000),(2,'Ravi','HR',40000),(3,'Meera','IT',70000);"
HIDDEN = "INSERT INTO emp VALUES (1,'Zed','IT',10),(2,'Bo','IT',20),(3,'Cy','HR',30),(4,'Di','HR',5),(5,'Ek','OPS',NULL);"
SOLUTION = "SELECT dept, AVG(salary) FROM emp GROUP BY dept"


def _spec(**kw):
    raw = dict(schema=SCHEMA, cases=[{'data': SAMPLE}, {'name': 'Secret', 'data': HIDDEN}], solution=SOLUTION)
    raw.update(kw)
    spec, errors = sql_judge.normalise_spec(raw)
    assert not errors, errors
    spec, errors = sql_judge.prepare(spec, sql_pool.run)
    assert not errors, errors
    return spec


def _grade(spec, sql):
    return sql_judge.grade(spec, sql, sql_pool.run)


# ── The checker ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize('sql', [
    SOLUTION,
    "select e.dept as d, sum(e.salary) / count(e.salary) from emp e group by 1",
    "SELECT dept, avg(salary) FROM emp GROUP BY dept ORDER BY dept DESC;",
    "WITH t AS (SELECT * FROM emp) SELECT dept, AVG(salary) FROM t GROUP BY dept",
    "SELECT d.dept, (SELECT AVG(salary) FROM emp x WHERE x.dept = d.dept) FROM (SELECT DISTINCT dept FROM emp) d",
])
def test_any_correct_query_passes(sql):
    g = _grade(_spec(), sql)
    assert (g['passed'], g['total'], g['fraction']) == (2, 2, 1.0), g


def test_right_only_on_the_sample_fails_the_hidden_case():
    g = _grade(_spec(), "SELECT 'HR', 40000.0 UNION ALL SELECT 'IT', 60000")
    assert [c['ok'] for c in g['cases']] == [True, False] and g['fraction'] == 0.5


def test_all_or_nothing():
    g = _grade(_spec(partial=False), "SELECT 'HR', 40000.0 UNION ALL SELECT 'IT', 60000")
    assert g['fraction'] == 0.0


def test_wrong_answers_say_why():
    spec = _spec()
    assert 'column' in _grade(spec, "SELECT dept FROM emp GROUP BY dept")['cases'][0]['message']
    assert 'row' in _grade(spec, "SELECT dept, AVG(salary) FROM emp WHERE dept='IT' GROUP BY dept")['cases'][0]['message']
    assert 'syntax' in _grade(spec, "SELEC dept FROM emp")['cases'][0]['message']


def test_order_and_names_and_case():
    spec = _spec(solution="SELECT name AS who FROM emp ORDER BY salary DESC", order_matters=True)
    assert _grade(spec, "SELECT name FROM emp ORDER BY salary DESC")['fraction'] == 1
    assert 'order' in _grade(spec, "SELECT name FROM emp ORDER BY salary")['cases'][0]['message']
    named = _spec(solution="SELECT name AS who FROM emp", names_matter=True)
    assert _grade(named, "SELECT name AS who FROM emp")['fraction'] == 1
    assert _grade(named, "SELECT name FROM emp")['fraction'] == 0
    nocase = _spec(solution="SELECT name FROM emp", ignore_case=True)
    assert _grade(nocase, "SELECT upper(name) FROM emp")['fraction'] == 1


def test_numbers_compare_as_numbers_and_null_as_null():
    spec = _spec(solution="SELECT 2, NULL")
    assert _grade(spec, "SELECT 2.0, NULL")['fraction'] == 1
    assert _grade(spec, "SELECT 2.0000001, NULL")['fraction'] == 1
    assert _grade(spec, "SELECT 2, 0")['fraction'] == 0


def test_change_the_data_questions():
    spec = _spec(mode='modify', solution="UPDATE emp SET salary = salary * 1.1 WHERE dept = 'IT'")
    assert spec['check_tables'] == ['emp']
    assert _grade(spec, "update emp set salary = salary + salary / 10 where dept in ('IT')")['fraction'] == 1
    assert _grade(spec, "UPDATE emp SET salary = salary * 1.1")['fraction'] == 0
    g = _grade(spec, "DROP TABLE emp")
    assert g['fraction'] == 0 and 'INSERT, UPDATE and DELETE' in g['cases'][0]['message']


@pytest.mark.parametrize('sql', [
    "DELETE FROM emp", "INSERT INTO emp VALUES (9,'x','y',1)", "DROP TABLE emp", "CREATE TABLE t(x)",
    "PRAGMA table_info(emp)", "ATTACH DATABASE '/tmp/netra_x.db' AS x", "SELECT load_extension('/tmp/x')",
    "SELECT 1; SELECT 2", "VACUUM INTO '/tmp/netra_x.db'",
])
def test_select_questions_only_read(sql):
    g = _grade(_spec(), sql)
    assert g['fraction'] == 0
    assert not __import__('os').path.exists('/tmp/netra_x.db')


def test_runaway_queries_are_stopped_quickly():
    import time
    started = time.monotonic()
    g = _grade(_spec(), "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*), 1 FROM r")
    assert g['fraction'] == 0 and 'longer than' in g['cases'][0]['message']
    assert time.monotonic() - started < sql_judge.TIME_LIMIT * 2 + 1      # not once per test case


def test_huge_values_are_refused():
    g = _grade(_spec(), "SELECT zeroblob(1000000000), 1")
    assert g['fraction'] == 0


def test_spec_problems_are_reported():
    _, errors = sql_judge.normalise_spec({})
    assert len(errors) == 3
    spec, _ = sql_judge.normalise_spec(dict(schema=SCHEMA, cases=[{'data': SAMPLE}], solution="SELECT nope FROM emp"))
    _, errors = sql_judge.prepare(spec, sql_pool.run)
    assert errors and 'no such column' in errors[0]
    spec, _ = sql_judge.normalise_spec(dict(schema="CREATE TABLE (", cases=[{'data': ''}], solution="SELECT 1"))
    _, errors = sql_judge.prepare(spec, sql_pool.run)
    assert errors and 'could not be built' in errors[0]


def test_student_view_holds_the_sample_only():
    view = json.dumps(sql_judge.student_view(_spec()))
    assert 'Asha' in view and 'Zed' not in view and 'Secret' not in view and 'AVG(salary)' not in view
    assert sql_judge.student_view(_spec())['expected']['columns'] == ['column 1', 'column 2']
    named = sql_judge.student_view(_spec(solution="SELECT dept AS d FROM emp", names_matter=True))
    assert named['expected']['columns'] == ['d']
    assert sql_judge.student_view(_spec())['hidden'] == 1


def test_real_worker_processes(monkeypatch):
    monkeypatch.setenv('NETRA_SQL_WORKERS', '2')
    sql_pool.reset_pool()
    try:
        spec = _spec()
        assert _grade(spec, SOLUTION)['fraction'] == 1
        g = _grade(spec, "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT count(*), 1 FROM r")
        assert 'longer than' in g['cases'][0]['message']
        assert _grade(spec, SOLUTION)['fraction'] == 1           # the worker is still there
    finally:
        sql_pool.reset_pool()
        monkeypatch.delenv('NETRA_SQL_WORKERS')


# ── Teacher's editor ────────────────────────────────────────────────────────

def _payload(**spec):
    s = dict(schema=SCHEMA, cases=[{'name': 'Sample', 'data': SAMPLE}, {'name': 'Secret', 'data': HIDDEN}],
             solution=SOLUTION)
    s.update(spec)
    return {'text': 'Average salary per department', 'points': 4, 'section': 'SQL', 'spec': s}


def _create(client, exam_id, **spec):
    r = client.post(f'/api/faculty/exam/{exam_id}/sql-question', json=_payload(**spec))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['id']


def test_teacher_creates_and_edits_a_question(app, seed, as_user):
    f = as_user('faca')
    assert 'sqlqData' in f.get(f"/faculty/exam/{seed['exam']}/sql-question").get_data(as_text=True)
    qid = _create(f, seed['exam'])
    with app.app_context():
        q = db.session.get(Question, qid)
        spec = q.get_sql_spec()
        assert q.kind == 'sql' and q.points == 4 and len(spec['expected']) == 2 and spec['preview'][0]['name'] == 'emp'
    page = f.get(f"/faculty/exam/{seed['exam']}").get_data(as_text=True)
    assert 'Add SQL question' in page and f'sql-question/{qid}' in page
    assert f.get(f"/faculty/exam/{seed['exam']}/sql-question/{qid}").status_code == 200
    r = f.post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid}", json=_payload(solution="SELECT dept FROM emp"))
    assert r.get_json()['success']


def test_bad_questions_are_not_saved(app, seed, as_user):
    r = as_user('faca').post(f"/api/faculty/exam/{seed['exam']}/sql-question", json=_payload(solution='SELECT x FROM emp'))
    assert r.status_code == 400 and 'no such column' in r.get_json()['errors'][0]


def test_check_shows_results_and_marks_a_trial(app, seed, as_user):
    r = as_user('faca').post('/api/faculty/sql/check', json={'spec': _payload()['spec'],
                                                            'trial': "SELECT 'HR', 40000.0 UNION ALL SELECT 'IT', 60000"})
    d = r.get_json()
    assert d['success'] and len(d['cases']) == 2 and d['cases'][0]['result']['columns'] == ['dept', 'AVG(salary)']
    assert d['trial']['passed'] == 1 and d['trial']['total'] == 2


def test_only_the_exam_staff_may_edit(app, seed, as_user):
    qid = _create(as_user('faca'), seed['exam'])
    for user, codes in (('facb', (404,)), ('stud1', (302, 403))):
        c = as_user(user)
        assert c.get(f"/faculty/exam/{seed['exam']}/sql-question/{qid}").status_code in codes
        assert c.post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid}", json=_payload()).status_code in codes
        assert c.post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid}/delete").status_code in codes
    assert as_user('stud1').post('/api/faculty/sql/check', json={'spec': _payload()['spec']}).status_code in (302, 403)


def test_delete_only_before_anyone_answers(app, seed, as_user):
    f = as_user('faca')
    qid = _create(f, seed['exam'])
    with app.app_context():
        db.session.add(StudentAnswer(student_exam_id=seed['attempt'], question_id=qid, answer_text='SELECT 1'))
        db.session.commit()
    assert f.post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid}/delete").status_code == 409
    qid2 = _create(f, seed['exam'])
    assert f.post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid2}/delete").get_json()['success']


# ── Exam page and marking ──────────────────────────────────────────────────

def _sit(app, seed, as_user, answer, auto=False):
    qid = _create(as_user('faca'), seed['exam'])
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    page = s.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    s.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(qid): answer, str(seed['q1']): 'A'}})
    s.post(f'/submit_exam/{se_id}', data={'answers': '{}'})
    return s, page, se_id, qid


def test_exam_page_shows_the_sample_but_never_the_hidden_case(app, seed, as_user):
    _, page, _, _ = _sit(app, seed, as_user, SOLUTION)
    assert 'sqlView' in page and 'Asha' in page and 'exam_sql.js' in page and 'vendor/sql.js/' in page
    assert 'Zed' not in page and 'Secret' not in page and 'AVG(salary)' not in page
    assert '1 more hidden test case' in page


def test_a_correct_query_gets_full_marks(app, seed, as_user):
    s, _, se_id, qid = _sit(app, seed, as_user, "select dept, sum(salary)/count(salary) from emp group by dept")
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one()
        assert a.points_earned == 4 and a.is_correct and se.score == 5 and se.total_points == 6
    as_user('faca').post(f"/api/faculty/publish-results/{seed['exam']}")
    body = s.get(f'/student/exam/{se_id}/result').get_data(as_text=True)
    assert 'Passed 2 of 2 test cases' in body


def test_part_marks_and_no_leak_of_hidden_rows(app, seed, as_user):
    s, _, se_id, qid = _sit(app, seed, as_user, "SELECT 'HR', 40000.0 UNION ALL SELECT 'IT', 60000")
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one()
        assert a.points_earned == 2 and not a.is_correct
    m = as_user('faca').get(f"/faculty/exam/{seed['exam']}/marking?question={qid}").get_data(as_text=True)
    assert 'Auto: 1 of 2 test cases' in m and 'Secret' in m          # the teacher sees which case failed
    from backend.routes.student import _sql_summary
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one()
        summary = _sql_summary(a)
    assert summary['passed'] == 1 and all(c['message'] is None for c in summary['cases'] if not c['ok'])


def test_teacher_mark_overrules_and_question_edit_remarks(app, seed, as_user):
    s, _, se_id, qid = _sit(app, seed, as_user, "SELECT dept FROM emp GROUP BY dept")
    with app.app_context():
        assert StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one().points_earned == 0
    # the teacher decides the answer is what was asked: change the correct query
    r = as_user('faca').post(f"/api/faculty/exam/{seed['exam']}/sql-question/{qid}", json=_payload(solution="SELECT DISTINCT dept FROM emp"))
    assert r.get_json()['remarked'] >= 1
    with app.app_context():
        assert StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one().points_earned == 4


def test_checker_down_means_waiting_not_zero_forever(app, seed, as_user, monkeypatch):
    qid = _create(as_user('faca'), seed['exam'])
    def broken(jobs):
        raise RuntimeError('down')
    monkeypatch.setattr(sql_pool, 'run', broken)
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    s.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    s.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(qid): SOLUTION}})
    s.post(f'/submit_exam/{se_id}', data={'answers': '{}'})
    from backend.services.exam_service import awaiting_marking, rescore_exam
    with app.app_context():
        assert awaiting_marking([se_id]) == {se_id: 1}
    monkeypatch.undo()
    with app.app_context():
        rescore_exam(seed['exam'])
        assert StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one().points_earned == 4
        assert awaiting_marking([se_id]) == {}


# ── From a question file ───────────────────────────────────────────────────

def _paper(**question):
    q = {'type': 'sql', 'question': 'Average salary per department', 'points': 3, 'answer': SOLUTION}
    q.update(question)
    return json.dumps({'tables': SCHEMA,
                       'test_cases': [{'name': 'Sample', 'data': SAMPLE}, {'name': 'Secret', 'data': HIDDEN}],
                       'questions': [q, {'question': 'MCQ', 'option_a': 'a', 'option_b': 'b', 'correct_answer': 'A'}]})


def test_sql_questions_upload_from_json_with_shared_tables(app, seed, as_user):
    import io
    f = as_user('faca')
    r = f.post(f"/faculty/exam/{seed['exam']}/upload",
               data={'file': (io.BytesIO(_paper().encode()), 'paper.json')}, content_type='multipart/form-data')
    assert r.status_code == 302 and r.headers['Location'].endswith(f"/faculty/exam/{seed['exam']}")
    with app.app_context():
        q = Question.query.filter_by(exam_id=seed['exam'], question_type='sql').one()
        spec = q.get_sql_spec()
        assert q.points == 3 and len(spec['cases']) == 2 and len(spec['expected']) == 2
        assert Question.query.filter_by(exam_id=seed['exam']).count() == 4      # 2 seeded + sql + mcq


def test_bad_sql_in_a_file_uploads_nothing(app, seed, as_user):
    import io
    f = as_user('faca')
    r = f.post(f"/faculty/exam/{seed['exam']}/preview_questions",
               data={'file': (io.BytesIO(_paper(answer='SELECT nope FROM emp').encode()), 'p.json')},
               content_type='multipart/form-data')
    d = r.get_json()
    assert not d['success'] and 'no such column' in d['errors'][0] and 'sql_spec' not in d['questions'][0]
    f.post(f"/faculty/exam/{seed['exam']}/upload",
           data={'file': (io.BytesIO(_paper(answer='SELECT nope FROM emp').encode()), 'p.json')},
           content_type='multipart/form-data')
    with app.app_context():
        assert Question.query.filter_by(exam_id=seed['exam']).count() == 2


def test_sql_rows_need_test_cases():
    from backend.services.question_splitter import validate_questions
    _, errors = validate_questions('p.csv', b'type,question,answer\nsql,Q,SELECT 1\n')
    assert errors and 'test_cases' in errors[0]
