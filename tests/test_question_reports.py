"""Report a question (student) and fix it (faculty), with re-marking."""
from backend.database import db
from backend.models import Exam, Question, QuestionReport, StudentAnswer, StudentExam
from backend.services import retention
from backend.services.exam_service import calculate_student_score


def _started(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    assert c.get(f"/exam/{seed['exam']}/take").status_code == 200
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
    return c, se.id


def _report(c, se_id, qid, reason='no_correct', note=None):
    return c.post('/api/report-question', json={'student_exam_id': se_id, 'question_id': qid,
                                                'reason': reason, 'note': note})


# ── Student side ───────────────────────────────────────────────────────────

def test_student_reports_updates_and_withdraws(app, seed, as_user):
    c, se_id = _started(app, seed, as_user)
    assert _report(c, se_id, seed['q1'], 'typo', 'x' * 900).get_json()['reported']
    assert _report(c, se_id, seed['q1'], 'many_correct', 'B and D').status_code == 200
    with app.app_context():
        rows = QuestionReport.query.filter_by(student_exam_id=se_id).all()
        assert len(rows) == 1 and rows[0].reason == 'many_correct' and rows[0].note == 'B and D'

    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert f'"{seed["q1"]}": "many_correct"' in html and 'Reported' in html

    assert _report(c, se_id, seed['q1'], '').get_json()['reported'] is False
    with app.app_context():
        assert QuestionReport.query.count() == 0


def test_report_rejects_bad_input_and_other_students(app, seed, as_user):
    c, se_id = _started(app, seed, as_user)
    assert _report(c, se_id, seed['q1'], 'rude').status_code == 400
    assert _report(c, se_id, 999999).status_code == 400
    assert _report(as_user('stud1'), se_id, seed['q1']).status_code == 403
    # Submitted attempts can no longer report
    assert _report(as_user('stud1'), seed['attempt'], seed['q1']).status_code == 409


# ── Faculty side ───────────────────────────────────────────────────────────

def _answer(app, se_id, answers):
    with app.app_context():
        for qid, key in answers.items():
            db.session.add(StudentAnswer(student_exam_id=se_id, question_id=qid, selected_answer=key))
        db.session.commit()
        calculate_student_score(se_id)


def _pct(app, se_id):
    with app.app_context():
        return db.session.get(StudentExam, se_id).percentage


def test_analytics_lists_reports_and_fix_rescores(app, seed, as_user):
    c, se_id = _started(app, seed, as_user)
    _report(c, se_id, seed['q2'], 'no_correct', 'C is right, not B')
    # stud1 answered q1 right and q2 = C
    _answer(app, seed['attempt'], {seed['q1']: 'A', seed['q2']: 'C'})
    assert _pct(app, seed['attempt']) == 50

    fac = as_user('faca')
    html = fac.get(f"/faculty/exam/{seed['exam']}/analytics").get_data(as_text=True)
    assert 'Reported questions' in html and '1 question report from students' in html
    assert 'C is right, not B' in html and 'No option is correct' in html

    url = f"/faculty/exam/{seed['exam']}/question/{seed['q2']}/fix"
    fac.post(url, data={'action': 'answer', 'key': 'C'})
    assert _pct(app, seed['attempt']) == 100
    with app.app_context():
        assert db.session.get(Question, seed['q2']).correct_answer == 'C'
        assert QuestionReport.query.one().status == 'resolved'
        # Status and time are kept when re-marking
        assert db.session.get(StudentExam, seed['attempt']).status == 'submitted'

    fac.post(url, data={'action': 'drop'})
    assert _pct(app, seed['attempt']) == 100          # 1 of 1 counted
    with app.app_context():
        assert db.session.get(StudentExam, seed['attempt']).total_points == 1

    fac.post(url, data={'action': 'free'})
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        assert (se.score, se.total_points) == (2, 2)

    fac.post(url, data={'action': 'restore'})
    with app.app_context():
        assert db.session.get(Question, seed['q2']).scoring == 'normal'


def test_fix_validates_and_is_scoped(app, seed, as_user):
    url = f"/faculty/exam/{seed['exam']}/question/{seed['q1']}/fix"
    as_user('facb').post(url, data={'action': 'free'})                 # other department
    as_user('faca').post(url, data={'action': 'answer', 'key': 'Z'})   # not an option
    as_user('faca').post(url, data={'action': 'explode'})
    with app.app_context():
        q = db.session.get(Question, seed['q1'])
        assert (q.scoring or 'normal') == 'normal' and q.correct_answer == 'A'


def test_force_ended_attempt_keeps_status_when_rescored(app, seed, as_user):
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        se.status = 'force_ended'
        db.session.commit()
    as_user('faca').post(f"/faculty/exam/{seed['exam']}/question/{seed['q1']}/fix", data={'action': 'free'})
    with app.app_context():
        assert db.session.get(StudentExam, seed['attempt']).status == 'force_ended'


def test_result_page_shows_skipped_and_fixed_questions(app, seed, as_user):
    with app.app_context():
        calculate_student_score(seed['attempt'])        # writes "0" placeholders for skips
        db.session.get(Question, seed['q2']).scoring = 'dropped'
        exam = db.session.get(Exam, seed['exam'])
        exam.results_published = True
        db.session.commit()
    html = as_user('stud1').get(f"/student/exam/{seed['attempt']}/result").get_data(as_text=True)
    assert 'Not answered' in html and 'Not counted' in html
    assert 'nx-badge--danger">Incorrect<' not in html


# ── Deleting and restoring the exam keeps reports and marks ────────────────

def test_archive_restore_keeps_reports_and_marks(app, seed, as_user):
    c, se_id = _started(app, seed, as_user)
    _report(c, se_id, seed['q1'], 'unclear')
    c.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {}, 'marked': [seed['q2']]})
    with app.app_context():
        exam = db.session.get(Exam, seed['exam'])
        name = retention.archive_exam(exam, None)
        db.session.delete(exam)
        db.session.commit()
        assert QuestionReport.query.count() == 0

        from backend.models import User
        new_exam, _ = retention.restore_archive(name, db.session.get(User, seed['admin']))
        new_q = {q.question_text: q.id for q in new_exam.questions}
        report = QuestionReport.query.one()
        assert report.question_id == new_q['Q1']
        se = StudentExam.query.filter_by(exam_id=new_exam.id, student_id=seed['s2']).one()
        assert se.get_marked() == [new_q['Q2']]


def test_dashboard_lists_open_reports(app, seed, as_user):
    c, se_id = _started(app, seed, as_user)
    _report(c, se_id, seed['q1'], 'typo')
    fac = as_user('faca')
    assert '1 question report from students' in fac.get('/faculty/dashboard').get_data(as_text=True)
    fac.post(f"/faculty/exam/{seed['exam']}/question/{seed['q1']}/fix", data={'action': 'dismiss'})
    assert 'question report' not in fac.get('/faculty/dashboard').get_data(as_text=True)
