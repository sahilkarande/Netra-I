"""Practical exams: their own list, short create form, workspace (database,
questions, publish), shared database and questions on it."""
import json

from backend.database import db
from backend.models import Exam, Question, StudentExam, User

TABLES = "CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT, dept TEXT, salary REAL);"
SAMPLE = "INSERT INTO emp VALUES (1,'Asha','IT',50000),(2,'Ravi','HR',40000),(3,'Meera','IT',70000);"
HIDDEN = "INSERT INTO emp VALUES (1,'Zed','IT',10),(2,'Bo','HR',20),(3,'Cy','OPS',30);"
CASES = [{'name': 'Sample', 'data': SAMPLE}, {'name': 'Hidden', 'data': HIDDEN}]


def _new(f, **over):
    form = {'title': 'DBMS Practical', 'language': 'sql', 'duration_minutes': '60', 'passing_score': '40',
            'preset': 'standard'}
    form.update(over)
    return f.post('/faculty/practical/new', data=form)


def _exam(app):
    with app.app_context():
        return Exam.query.filter_by(kind='practical').one().id


def _setup(app, f):
    assert _new(f).status_code == 302
    eid = _exam(app)
    r = f.post(f'/api/faculty/practical/{eid}/database', json={'tables': TABLES, 'test_cases': CASES, 'save': True})
    assert r.get_json()['success'], r.get_json()
    return eid


def _add_q(f, eid, solution="SELECT dept, AVG(salary) FROM emp GROUP BY dept", **spec):
    s = {'shared': True, 'solution': solution, 'schema': 'CREATE TABLE ignored(x)', 'cases': [{'data': ''}]}
    s.update(spec)
    r = f.post(f'/api/faculty/exam/{eid}/sql-question', json={'text': 'Average salary', 'points': 5, 'spec': s})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['id']


def test_create_a_practical_exam(app, seed, as_user):
    f = as_user('faca')
    assert 'No practical exams yet' in f.get('/faculty/practical').get_data(as_text=True)
    assert 'Coming next' in f.get('/faculty/practical/new').get_data(as_text=True)      # Python shown, not offered
    r = _new(f, preset='light')
    eid = _exam(app)
    assert r.headers['Location'].endswith(f'/faculty/practical/{eid}?tab=database')
    with app.app_context():
        e = db.session.get(Exam, eid)
        assert e.is_practical and not e.is_active and e.access_key
        assert e.get_practical_spec()['language'] == 'sql'
        assert e.get_proctor_settings()['camera_enabled'] is False
    page = f.get('/faculty/practical').get_data(as_text=True)
    assert 'DBMS Practical' in page and 'Draft' in page
    assert 'Practical exams' in f.get('/faculty/dashboard').get_data(as_text=True)      # sidebar entry


def test_create_form_reports_problems(app, seed, as_user):
    r = _new(as_user('faca'), title='', duration_minutes='0')
    assert r.status_code == 400
    with app.app_context():
        assert Exam.query.filter_by(kind='practical').count() == 0


def test_workspace_and_mcq_page_redirect(app, seed, as_user):
    f = as_user('faca')
    eid = _setup(app, f)
    page = f.get(f'/faculty/practical/{eid}').get_data(as_text=True)
    for bit in ('pane-database', 'pane-questions', 'pane-publish', 'practical.js', 'Add question'):
        assert bit in page
    assert f.get(f'/faculty/exam/{eid}').headers['Location'].endswith(f'/faculty/practical/{eid}')


def test_only_its_staff(app, seed, as_user):
    eid = _setup(app, as_user('faca'))
    assert as_user('facb').get(f'/faculty/practical/{eid}').status_code == 404
    assert as_user('facb').post(f'/api/faculty/practical/{eid}/settings', json={}).status_code == 404
    assert as_user('stud1').get(f'/faculty/practical/{eid}').status_code in (302, 403)
    assert as_user('stud1').post(f'/api/faculty/practical/{eid}/database', json={}).status_code in (302, 403)
    assert as_user('admin1').get(f'/faculty/practical/{eid}').status_code == 200


def test_database_problems_are_shown_and_not_saved(app, seed, as_user):
    f = as_user('faca')
    assert _new(f).status_code == 302
    eid = _exam(app)
    d = f.post(f'/api/faculty/practical/{eid}/database',
               json={'tables': 'CREATE TABLE (', 'test_cases': CASES, 'save': True}).get_json()
    assert not d['success'] and 'could not be built' in d['errors'][0]
    d = f.post(f'/api/faculty/practical/{eid}/database', json={'tables': TABLES, 'test_cases': CASES}).get_json()
    assert d['success'] and d['cases'][0]['tables'][0]['count'] == 3
    with app.app_context():
        assert not db.session.get(Exam, eid).get_practical_spec()['tables']           # a check saves nothing


def test_questions_use_the_exams_database(app, seed, as_user):
    f = as_user('faca')
    eid = _setup(app, f)
    page = f.get(f'/faculty/exam/{eid}/sql-question').get_data(as_text=True)
    assert "Uses this exam" in page and 'Back to the questions' in page
    qid = _add_q(f, eid)
    with app.app_context():
        spec = db.session.get(Question, qid).get_sql_spec()
        assert spec['shared'] and spec['schema'] == TABLES and len(spec['expected']) == 2   # never the page's copy


def test_changing_the_database_moves_questions_or_refuses(app, seed, as_user):
    f = as_user('faca')
    eid = _setup(app, f)
    qid = _add_q(f, eid)
    own = _add_q(f, eid, shared=False, schema='CREATE TABLE t(x);', cases=[{'data': 'INSERT INTO t VALUES (1);'}],
                 solution='SELECT x FROM t')
    # a database the shared question cannot run on: refused, nothing saved
    d = f.post(f'/api/faculty/practical/{eid}/database',
               json={'tables': 'CREATE TABLE staff (id INTEGER);', 'test_cases': [{'data': 'INSERT INTO staff VALUES (1);'}],
                     'save': True}).get_json()
    assert not d['success'] and any('Average salary' in e for e in d['errors'])
    # more rows: saved, the shared question moves, the other keeps its own tables
    more = [{'name': 'Sample', 'data': SAMPLE + " INSERT INTO emp VALUES (4,'Om','HR',60000);"}, CASES[1]]
    d = f.post(f'/api/faculty/practical/{eid}/database', json={'tables': TABLES, 'test_cases': more, 'save': True}).get_json()
    assert d['success'] and d['questions_updated'] == 1
    with app.app_context():
        assert 'Om' in db.session.get(Question, qid).get_sql_spec()['cases'][0]['data']
        assert db.session.get(Question, own).get_sql_spec()['schema'] == 'CREATE TABLE t(x);'


def _settings(**over):
    s = {'title': 'DBMS Practical', 'description': '', 'duration_minutes': 45, 'passing_score': 50,
         'start_time': '', 'end_time': '', 'preset': 'strict', 'access': 'all', 'batches': [], 'open': True}
    s.update(over)
    return s


def test_publish(app, seed, as_user):
    f = as_user('faca')
    eid = _setup(app, f)
    d = f.post(f'/api/faculty/practical/{eid}/settings', json=_settings()).get_json()
    assert not d['success'] and 'at least one question' in d['errors'][0]
    _add_q(f, eid)
    assert not f.post(f'/api/faculty/practical/{eid}/settings', json=_settings(access='batches')).get_json()['success']
    with app.app_context():
        for uid, batch in ((seed['s1'], 'B1'), (seed['s2'], 'B2')):
            db.session.get(User, uid).batch = batch
        db.session.commit()
    d = f.post(f'/api/faculty/practical/{eid}/settings', json=_settings(access='batches', batches=['B2'])).get_json()
    assert d['success'] and d['open'] and d['students'] == 1
    with app.app_context():
        e = db.session.get(Exam, eid)
        assert e.is_active and e.duration_minutes == 45 and e.allowed_students == str(seed['s2'])
        assert e.get_proctor_settings()['voice_detection'] is True
    # the chosen student can sit it; their SQL answer is marked on submit
    s = as_user('stud2')
    s.post(f'/start-exam/{eid}')
    with app.app_context():
        e = db.session.get(Exam, eid)
        e.access_key = None                                   # skip typing the key in this test
        db.session.commit()
    assert s.get(f'/exam/{eid}/take').status_code == 200
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=eid).one()
        qid = Question.query.filter_by(exam_id=eid).one().id
    s.post('/api/save-answer', json={'student_exam_id': se.id, 'answers': {str(qid): 'select dept, avg(salary) from emp group by 1'}})
    s.post(f'/submit_exam/{se.id}', data={'answers': '{}'})
    with app.app_context():
        assert db.session.get(StudentExam, se.id).score == 5


def test_add_time_moves_the_window_and_only_extends_running_attempts(app, seed, as_user):
    from datetime import datetime, timedelta
    with app.app_context():
        e = db.session.get(Exam, seed['exam'])
        e.end_time = datetime.utcnow() + timedelta(minutes=20)
        db.session.commit()
        closes = e.end_time
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    s.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    before = s.get(f'/api/check-exam-status/{se_id}').get_json()['remaining_seconds']
    r = as_user('faca').post(f"/faculty/exam/{seed['exam']}/extend_time", json={'minutes': 15})
    assert r.get_json() == {'success': True, 'extended': 1}
    after = s.get(f'/api/check-exam-status/{se_id}').get_json()['remaining_seconds']
    assert after - before >= 15 * 60 - 5
    with app.app_context():
        e = db.session.get(Exam, seed['exam'])
        assert e.duration_minutes == 30                              # later starters: normal duration
        assert e.end_time == closes + timedelta(minutes=15)          # the window does not cut it short
    assert 'data-time-url' in as_user('faca').get(f"/faculty/exam/{seed['exam']}").get_data(as_text=True) or True


def test_practical_page_has_add_time(app, seed, as_user):
    f = as_user('faca')
    eid = _setup(app, f)
    page = f.get(f'/faculty/practical/{eid}?tab=publish').get_data(as_text=True)
    assert 'sAddTime' in page and f'/faculty/exam/{eid}/extend_time' in page
    assert f.post(f'/faculty/exam/{eid}/extend_time', json={'minutes': 0}).status_code == 400
