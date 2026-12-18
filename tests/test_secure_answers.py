"""Protected exams, step 4 (docs/security/STEP4_PLAN.md): student answers are sealed as they are
saved and opened by the ESO's marking run. Through the real routes; synthetic content only.
"""
import json
import sqlite3

import pytest

from backend.database import db
from backend.models import Exam, SecureAudit, StudentAnswer, StudentExam
from backend.services import secure_content as sc, secure_exams
from tests.test_secure_exams import PASS, _db_path, _protect, _unlock, eso, switched_on  # noqa: F401
from tests.test_secure_marking import _close, _exam, _ids, _mark, _publish

ANSWER = 'SYNTHANS-my essay about photosynthesis'


def _start(app, as_user, exam_id, kit):
    _unlock(as_user('eso1'), exam_id, kit)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    assert student.get(f'/exam/{exam_id}/take').status_code == 200
    with app.app_context():
        se_id = StudentExam.query.filter_by(exam_id=exam_id).one().id
    return student, se_id


def _save(student, se_id, answers):
    r = student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': answers})
    assert r.status_code == 200, r.get_data(as_text=True)


def _dump(app):
    return '\n'.join(sqlite3.connect(_db_path(app)).iterdump())


def test_saved_answers_are_sealed_and_restored_on_reload(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, _, essay = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'C', str(essay): ANSWER})

    with app.app_context():
        rows = {a.question_id: a for a in StudentAnswer.query.filter_by(student_exam_id=se_id)}
        assert rows[mcq].selected_answer == secure_exams.SEALED_CHOICE and rows[mcq].answer_env
        assert rows[essay].answer_text == secure_exams.SEALED_TEXT and rows[essay].answer_env
    assert 'SYNTHANS' not in _dump(app)
    console = as_user('admin1').post('/admin/sql_console/run', json={'sql': 'SELECT * FROM student_answer'})
    assert console.status_code == 200 and 'SYNTHANS' not in console.get_data(as_text=True)

    # a reload during the window shows the student's own answers again
    html = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    assert 'SYNTHANS-my essay' in html

    # clearing an answer drops the sealed copy too
    _save(student, se_id, {str(mcq): None})
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=mcq).one()
        assert a.selected_answer is None and a.answer_env is None


def test_marking_run_opens_answers_and_marks(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, by_hand, essay = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'B', str(short): 'synthkey-sun', str(essay): ANSWER})
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    assert as_user('faca').get(f'/faculty/exam/{exam_id}/marking').status_code == 302

    assert _mark(as_user('eso1'), exam_id, eso).status_code == 302
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        rows = {a.question_id: a for a in StudentAnswer.query.filter_by(student_exam_id=se_id)}
        assert se.score == 2
        assert rows[essay].answer_text == ANSWER and rows[essay].answer_env      # readable copy + original (D8)
        assert rows[mcq].selected_answer == 'B'
        rows_audit = repr([(a.event, a.detail) for a in SecureAudit.query.all()])
    for secret in (PASS, json.loads(eso)['secret'], 'SYNTHANS', 'SYNTHKEY'):
        assert secret not in rows_audit

    page = as_user('faca').get(f'/faculty/exam/{exam_id}/marking?question={essay}')
    assert page.status_code == 200 and 'SYNTHANS-my essay' in page.get_data(as_text=True)


def test_a_changed_plain_copy_is_overwritten_by_a_rerun(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, *_ = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'A'})                 # wrong answer
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        assert db.session.get(StudentExam, se_id).score == 0
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=mcq).one()
        a.selected_answer = 'B'                             # someone edits the database after the run
        db.session.commit()
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=mcq).one()
        assert a.selected_answer == 'A' and db.session.get(StudentExam, se_id).score == 0


def test_plain_answer_refused_before_marking(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, *_ = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'A'})
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=mcq).one()
        a.selected_answer = 'B'
        with pytest.raises(PermissionError):
            db.session.flush()
        db.session.rollback()


def test_save_while_locked_still_works_and_is_marked(app, seed, eso, as_user):
    """Server restart or early lock mid-exam: the save is sealed to the processing key."""
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, _, essay = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    secure_exams.vault._keys.clear()                       # as after a restart
    _save(student, se_id, {str(mcq): 'B', str(essay): ANSWER})
    with app.app_context():
        envs = [a.answer_env for a in StudentAnswer.query.filter_by(student_exam_id=se_id)]
        assert envs and all(e.startswith('p1:') for e in envs)
    assert 'SYNTHANS' not in _dump(app)
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.score == 1
        assert StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=essay).one().answer_text == ANSWER


def test_tampered_sealed_answer_stops_the_run(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, *_ = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'A', str(short): 'synthkey-sun'})
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    with app.app_context():
        rows = {a.question_id: a for a in StudentAnswer.query.filter_by(student_exam_id=se_id)}
        rows[mcq].answer_env = rows[short].answer_env      # move one sealed answer onto another question
        db.session.commit()
    r = _mark(as_user('eso1'), exam_id, eso)
    assert 'failed its check' in as_user('eso1').get(r.headers['Location']).get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Exam, exam_id).marked_at is None
        assert db.session.get(StudentExam, se_id).score is None
        assert SecureAudit.query.filter_by(event='answer_failed_check').count() == 1


def test_encrypted_answers_download(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, _, _, essay = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'B', str(essay): ANSWER})
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)

    url = f'/eso/exam/{exam_id}/answers.netra'
    for user in ('faca', 'admin1', 'stud2'):
        assert as_user(user).get(url).status_code in (302, 403)
    r = as_user('eso1').get(url)
    assert r.status_code == 200 and 'attachment' in r.headers['Content-Disposition']
    body = r.get_data()
    assert b'SYNTHANS' not in body
    package = json.loads(body)
    assert package['format'] == 'netra-response-package' and len(package['records']) == 2
    assert package['digest'] == sc._digest(exam_id, package['records'])
    assert f'/eso/exam/{exam_id}/answers.netra' in as_user('eso1').get('/eso').get_data(as_text=True)


def test_publish_after_run_shows_the_student_their_answer(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    mcq, short, by_hand, essay = _ids(app, exam_id)
    student, se_id = _start(app, as_user, exam_id, eso)
    _save(student, se_id, {str(mcq): 'B', str(short): 'synthkey-sun', str(essay): ANSWER})
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    _mark(as_user('eso1'), exam_id, eso)
    with app.app_context():
        a_essay = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=essay).one().id
    as_user('faca').post(f'/faculty/exam/{exam_id}/marking', data={'question': str(essay), f'mark-{a_essay}': '4'})
    assert _publish(as_user, exam_id).status_code == 200
    html = student.get(f'/student/exam/{se_id}/result').get_data(as_text=True)
    assert 'SYNTHANS-my essay' in html and 'Your answer: B' in html
