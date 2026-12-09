"""Python questions: the sandbox, marking by output, the editor, the exam page, practicals."""
import pytest

from backend.database import db
from backend.models import Exam, Question, StudentAnswer, StudentExam
from backend.services import py_judge as J

pytestmark = pytest.mark.skipif(not J.available(), reason='bubblewrap sandbox not available')

SOLUTION = "n = int(input())\nfor i in range(1, n + 1):\n    print(i * i)"
CASES = [{'name': 'Sample', 'input': '3\n'}, {'name': 'Big', 'input': '10\n'}, {'name': 'Zero', 'input': '0\n'}]


def _spec(**kw):
    raw = dict(cases=CASES, solution=SOLUTION)
    raw.update(kw)
    spec, errors = J.normalise_spec(raw)
    assert not errors
    spec, errors = J.prepare(spec)
    assert not errors, errors
    return spec


# ── The sandbox ────────────────────────────────────────────────────────────

@pytest.mark.parametrize('code, needle', [
    ("import os\nos.fork()", 'starting programs'),
    ("import subprocess\nsubprocess.run(['id'])", 'starting programs'),
    ("import os\nos.system('id')", 'starting programs'),
    ("import ctypes", 'ctypes'),
    ("import socket\nsocket.create_connection(('10.0.0.1', 80), timeout=1)", 'network'),
    ("print(open('/home/user1/Project2/Netra-I/app.py').read())", 'No such file'),
    ("print(open('/etc/passwd').read())", 'No such file'),
    ("open('/usr/x', 'w')", 'Read-only'),
    ("x = 'a' * (10 ** 10)", 'memory'),
    ("open('/work/f', 'w').write('x' * 10 ** 8)", 'too large'),
])
def test_the_sandbox_refuses(code, needle):
    r = J.run(code)
    assert not r['ok'] and needle.lower() in r['error'].lower(), r


def test_endless_loops_are_stopped():
    r = J.run('while True:\n    pass')
    assert not r['ok'] and r['timed_out'] and r['ms'] < (J.TIME_LIMIT * 2 + 3) * 1000


def test_output_is_capped_and_input_is_given():
    assert len(J.run("print('x' * 10 ** 7)")['stdout']) == J.MAX_OUTPUT
    assert J.run("import sys\nprint(sum(map(int, sys.stdin.read().split())))", '1 2\n3')['stdout'] == '6\n'


def test_errors_show_the_students_traceback_only():
    r = J.run('x = 1 / 0')
    assert 'ZeroDivisionError' in r['error'] and 'guard' not in r['error']


# ── Marking ────────────────────────────────────────────────────────────────

def test_any_correct_program_passes_and_wrong_ones_say_why():
    spec = _spec()
    assert J.grade(spec, "n=int(input())\nprint('\\n'.join(str(i*i) for i in range(1,n+1)))")['fraction'] == 1
    g = J.grade(spec, "print(1)\nprint(4)\nprint(9)")                       # only the sample
    assert g['passed'] == 1 and 'too short' in g['cases'][1]['message']
    g = J.grade(spec, "n=int(input())\nfor i in range(n): print(i*i)")      # off by one
    assert g['passed'] == 1 and 'Line 1 differs' in g['cases'][0]['message']
    g = J.grade(spec, 'while True: pass')
    assert g['passed'] == 0 and 'longer than' in g['cases'][2]['message']


def test_spaces_case_and_trailing_lines():
    spec = _spec(solution="print('Yes  please')", cases=[{'input': ''}])
    assert J.grade(spec, "print('Yes  please   ')\nprint()")['fraction'] == 1   # trailing spaces / lines never matter
    assert J.grade(spec, "print('yes  please')")['fraction'] == 0
    assert J.grade(_spec(solution="print('Yes  please')", cases=[{'input': ''}], ignore_case=True),
                   "print('yes  please')")['fraction'] == 1
    assert J.grade(_spec(solution="print('Yes  please')", cases=[{'input': ''}], ignore_spaces=True),
                   "print('Yes please')")['fraction'] == 1


def test_student_view_holds_the_sample_only():
    view = J.student_view(_spec())
    assert view['sample_input'] == '3\n' and view['expected'] == '1\n4\n9\n' and view['hidden'] == 2
    assert 'solution' not in str(view) and '100' not in str(view)


# ── Editor, exam page, marking on submit ──────────────────────────────────

def _payload(**spec):
    s = dict(cases=CASES, solution=SOLUTION)
    s.update(spec)
    return {'text': 'Print the squares of 1 to n', 'points': 4, 'spec': s}


def _create(f, exam_id, **spec):
    r = f.post(f'/api/faculty/exam/{exam_id}/python-question', json=_payload(**spec))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['id']


def test_teacher_creates_checks_and_cannot_save_a_broken_program(app, seed, as_user):
    f = as_user('faca')
    assert 'pyqData' in f.get(f"/faculty/exam/{seed['exam']}/python-question").get_data(as_text=True)
    qid = _create(f, seed['exam'])
    with app.app_context():
        q = db.session.get(Question, qid)
        assert q.kind == 'python' and q.is_code and len(q.get_sql_spec()['expected']) == 3
    r = f.post(f"/api/faculty/exam/{seed['exam']}/python-question", json=_payload(solution='print(undefined)'))
    assert r.status_code == 400 and 'NameError' in r.get_json()['errors'][0]
    d = f.post('/api/faculty/python/check', json={'spec': _payload()['spec'], 'trial': 'print(1)\nprint(4)\nprint(9)'}).get_json()
    assert d['success'] and d['cases'][0]['result']['stdout'] == '1\n4\n9\n' and d['trial']['passed'] == 1
    assert as_user('facb').get(f"/faculty/exam/{seed['exam']}/python-question/{qid}").status_code == 404
    assert as_user('stud1').post('/api/faculty/python/check', json={'spec': _payload()['spec']}).status_code in (302, 403)


def test_students_see_the_sample_only_and_are_marked_on_submit(app, seed, as_user):
    qid = _create(as_user('faca'), seed['exam'])
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    page = s.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert 'pyView' in page and 'exam_python.js' in page and 'vendor/pyodide/' in page
    assert 'range(1, n + 1)' not in page and '100' not in page.split('pyView')[1][:400]
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    s.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(qid): 'print(1)\nprint(4)\nprint(9)'}})
    s.post(f'/submit_exam/{se_id}', data={'answers': '{}'})
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=qid).one()
        assert round(a.points_earned, 2) == round(4 / 3, 2) and not a.is_correct
    m = as_user('faca').get(f"/faculty/exam/{seed['exam']}/marking?question={qid}").get_data(as_text=True)
    assert 'Auto: 1 of 3 test cases' in m


def test_python_practical_has_no_database_tab(app, seed, as_user):
    f = as_user('faca')
    r = f.post('/faculty/practical/new', data={'title': 'Python Lab', 'language': 'python', 'duration_minutes': '60',
                                               'passing_score': '40', 'preset': 'standard'})
    with app.app_context():
        eid = Exam.query.filter_by(kind='practical').one().id
    assert r.headers['Location'].endswith(f'/faculty/exam/{eid}/python-question')
    _create(f, eid)
    page = f.get(f'/faculty/practical/{eid}').get_data(as_text=True)
    assert 'pane-database' not in page and 'Python program' in page and 'python-question' in page
