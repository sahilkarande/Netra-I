"""Protected exams, step 3 (docs/security/STEP3_PLAN.md): the answer key is sealed and marks
wait for the ESO's marking run. Through the real routes; synthetic content only.
"""
import io
import json
import sqlite3
from datetime import datetime, timedelta

from backend.database import db
from backend.models import Exam, Question, SecureAudit, StudentAnswer, StudentExam
from backend.services import secure_content as sc, secure_exams
from tests.test_secure_exams import PASS, _db_path, _protect, _unlock, eso, switched_on  # noqa: F401

KEY_WORDS = ('SYNTHKEY',)


def _exam(app, seed):
    """MCQ (key B), short with an accepted answer, short marked by hand, long."""
    now = datetime.utcnow()
    with app.app_context():
        exam = Exam(title='Sealed Key Paper', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    randomize_questions=False, enable_proctoring=False,
                    start_time=now - timedelta(minutes=5), end_time=now + timedelta(minutes=55))
        db.session.add(exam)
        db.session.commit()
        db.session.add_all([
            Question(exam_id=exam.id, question_text='Pick one', option_a='w', option_b='x', option_c='y',
                     option_d='z', correct_answer='B', points=1),
            Question(exam_id=exam.id, question_text='Star?', option_a='', option_b='', correct_answer='',
                     question_type='short', accepted_answers=json.dumps(['SYNTHKEY-Sun']), points=1),
            Question(exam_id=exam.id, question_text='Opinion?', option_a='', option_b='', correct_answer='',
                     question_type='short', points=2),
            Question(exam_id=exam.id, question_text='Essay', option_a='', option_b='', correct_answer='',
                     question_type='long', points=4),
        ])
        db.session.commit()
        return exam.id


def _ids(app, exam_id):
    with app.app_context():
        qs = Question.query.filter_by(exam_id=exam_id).order_by(Question.id).all()
        return [q.id for q in qs]


def _write_and_submit(app, as_user, exam_id, eso_kit, answers):
    _unlock(as_user('eso1'), exam_id, eso_kit)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    assert student.get(f'/exam/{exam_id}/take').status_code == 200
    with app.app_context():
        se_id = StudentExam.query.filter_by(exam_id=exam_id).one().id
    assert student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': answers}).status_code == 200
    student.post(f'/submit_exam/{se_id}', json={})
    return se_id


def _close(app, exam_id):
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        exam.end_time = datetime.utcnow() - timedelta(minutes=1)
        db.session.commit()


def _mark(client, exam_id, kit_bytes, passphrase=PASS):
    return client.post('/eso/mark', data={'exam_id': str(exam_id), 'passphrase': passphrase,
                                          'kit': (io.BytesIO(kit_bytes), 'netra-eso.kit')},
                       content_type='multipart/form-data')


def _publish(as_user, exam_id):
    return as_user('faca').post(f'/api/faculty/publish-results/{exam_id}')


def test_protect_seals_the_answer_key(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    assert _protect(as_user, exam_id).status_code == 302
    with app.app_context():
        qs = Question.query.filter_by(exam_id=exam_id).order_by(Question.id).all()
        assert all(q.key_env and q.correct_answer == '' and not q.accepted_answers for q in qs)
        assert [q.key_auto for q in qs] == [False, True, False, False]
        assert [q.marked_by_hand for q in qs] == [False, False, True, True]
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    assert 'SYNTHKEY' not in dump
    console = as_user('admin1').post('/admin/sql_console/run', json={'sql': 'SELECT * FROM question'})
    assert console.status_code == 200 and console.get_json()['success']
    assert 'SYNTHKEY' not in console.get_data(as_text=True)


def test_flush_guard_refuses_a_plain_key(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        q = Question.query.filter_by(exam_id=exam_id, question_type='mcq').first()
        q.correct_answer = 'B'
        try:
            db.session.commit()
            raise AssertionError('plain key was written')
        except PermissionError:
            db.session.rollback()


def test_marks_wait_for_the_run_then_publish(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, by_hand, essay = _ids(app, exam_id)
    se_id = _write_and_submit(app, as_user, exam_id, eso, {
        str(mcq): 'B', str(short): 'synthkey-sun', str(by_hand): 'Because', str(essay): 'Long text'})
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.status == 'submitted' and se.completed
        assert se.score is None and se.percentage is None and se.passed is None and se.total_points == 8

    faculty = as_user('faca')
    assert faculty.get(f'/faculty/exam/{exam_id}/marking').status_code == 302   # answers sealed until the run
    for url in (f'/faculty/exam/{exam_id}', f'/faculty/exam/{exam_id}/analytics', '/faculty/dashboard', '/faculty/student_report',
                '/admin/dashboard', '/admin/all-exams'):
        client = as_user('admin1') if url.startswith('/admin') else faculty
        assert client.get(url).status_code == 200, url
    assert 'Awaiting marking' in faculty.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)

    r = _publish(as_user, exam_id)
    assert r.status_code == 409 and 'not marked yet' in r.get_json()['error']

    officer = as_user('eso1')
    _mark(officer, exam_id, eso)                       # still open: refused
    with app.app_context():
        assert db.session.get(Exam, exam_id).marked_at is None
    _close(app, exam_id)
    _mark(officer, exam_id, eso, passphrase='not the passphrase at all')
    with app.app_context():
        assert db.session.get(Exam, exam_id).marked_at is None
    assert _mark(officer, exam_id, eso).status_code == 302
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        se = db.session.get(StudentExam, se_id)
        assert exam.marked_at is not None
        assert se.score == 2 and se.total_points == 8         # MCQ + short; the rest wait for a person
        events = [a.event for a in SecureAudit.query.all()]
        assert 'processing_refused' in events and 'exam_marked' in events and 'answer_key_opened' in events
        rows = repr([(a.event, a.detail) for a in SecureAudit.query.all()])
    for secret in (PASS, json.loads(eso)['secret'], 'SYNTHKEY'):
        assert secret not in rows

    # hand marks after the run keep the automatic ones
    r = _publish(as_user, exam_id)
    assert r.status_code == 409 and 'need marking' in r.get_json()['error']
    with app.app_context():
        a_hand = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=by_hand).one().id
        a_essay = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=essay).one().id
    faculty.post(f'/faculty/exam/{exam_id}/marking', data={'question': str(by_hand), f'mark-{a_hand}': '1'})
    faculty.post(f'/faculty/exam/{exam_id}/marking', data={'question': str(essay), f'mark-{a_essay}': '3'})
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score == 6
    assert _publish(as_user, exam_id).status_code == 200

    # student sees marks and right/wrong, never the key or the text
    page = as_user('stud2').get(f'/student/exam/{se_id}/result')
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and 'Sealed' in html and 'Your answer: B' in html
    assert 'SYNTHKEY' not in html and secure_exams.PROTECTED_MARK not in html
    pdf = as_user('stud2').get(f'/student/exam/{se_id}/download-pdf')
    assert pdf.status_code == 200

    # running it again changes nothing
    assert _mark(officer, exam_id, eso).status_code == 302
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score == 6


def test_wrong_answers_score_zero_after_the_run(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, _, _ = _ids(app, exam_id)
    se_id = _write_and_submit(app, as_user, exam_id, eso, {str(mcq): 'A', str(short): 'Moon'})
    _close(app, exam_id)
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score == 0


def test_only_the_eso_runs_the_marking(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    _close(app, exam_id)
    for user in ('faca', 'admin1', 'stud2'):
        assert _mark(as_user(user), exam_id, eso).status_code == 403
    with app.app_context():
        assert db.session.get(Exam, exam_id).marked_at is None


def test_marking_refused_while_a_student_is_writing(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    student.get(f'/exam/{exam_id}/take')
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        exam.force_ended = True                          # even if staff ended it, the attempt still runs
        db.session.commit()
        assert secure_exams.marking_problem(exam) == 'Students are still writing this exam.'
        try:
            secure_exams.mark(exam, eso, PASS, user=None)
            raise AssertionError('marked while writing')
        except ValueError:
            pass


def test_marking_needs_the_processing_key_not_the_release(app, seed, eso, as_user):
    """A released paper gives no access to the answer key: separate keys, separate wraps."""
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    with app.app_context():
        q = Question.query.filter_by(exam_id=exam_id, question_type='short').first()
        paper_dek = secure_exams.vault.paper_dek(exam_id)
        try:
            sc.open_(paper_dek, sc.KEY, exam_id, q.id, q.key_env)
            raise AssertionError('paper key opened the answer key')
        except sc.SecureContentError:
            pass
