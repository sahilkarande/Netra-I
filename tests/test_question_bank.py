"""Protected exams, step 7 (docs/security/STEP7_PLAN.md): sealed question bank and random papers.
Synthetic content only.
"""
import json
import re
import sqlite3
from datetime import datetime, timedelta

from backend.database import db
from backend.models import Exam, Question, StudentExam
from tests.conftest import _user
from tests.test_secure_exams import _db_path, _protect, _unlock, eso, switched_on  # noqa: F401
from tests.test_secure_marking import _close, _mark, _publish

WORD = 'SYNTHBANKQ'
KEYWORD = 'SYNTHBANKKEY'


def _bank_exam(app, seed, as_user, mode='per_student', easy=4, hard=2):
    now = datetime.utcnow()
    with app.app_context():
        _user('cont1', 'contributor')
        _user('cont2', 'contributor')
        exam = Exam(title='Bank Paper', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    randomize_questions=False, enable_proctoring=False,
                    start_time=now - timedelta(minutes=5), end_time=now + timedelta(minutes=55))
        db.session.add(exam)
        db.session.commit()
        exam_id = exam.id
        cont1 = db.session.execute(db.text("SELECT id FROM users WHERE username='cont1'")).scalar()
    fac = as_user('faca')
    assert fac.post(f'/faculty/exam/{exam_id}/bank', data={'mode': mode}).status_code == 302
    fac.post(f'/faculty/exam/{exam_id}/bank', data={
        'mode': mode, 'section': ['DBMS', 'DBMS'], 'difficulty': ['easy', 'hard'],
        'count': ['2', '1'], 'points': ['1', '2']})
    fac.post(f'/faculty/exam/{exam_id}/bank/contributors', data={'user_id': str(cont1)})
    c = as_user('cont1')
    for i in range(easy):
        r = c.post(f'/contributor/exam/{exam_id}/question', data={
            'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'text': f'{WORD}-e{i} pick B',
            'option_a': f'{WORD} no', 'option_b': f'{WORD} yes', 'correct': 'B'})
        assert r.status_code == 302
    for i in range(hard):
        c.post(f'/contributor/exam/{exam_id}/question', data={
            'kind': 'short', 'section': 'DBMS', 'difficulty': 'hard', 'text': f'{WORD}-h{i} say it',
            'accepted': KEYWORD})
    return exam_id


def _drawn(page):
    return sorted(set(re.findall(WORD + r'-([eh]\d+)', page)))


def test_contributions_are_sealed_and_nobody_reads_them(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user)
    with app.app_context():
        qs = Question.query.filter_by(exam_id=exam_id).all()
        assert len(qs) == 6 and all(q.question_text == '[protected]' and q.paper_env and q.key_env for q in qs)
        assert not db.session.get(Exam, exam_id).is_protected
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    assert WORD not in dump and KEYWORD not in dump
    for user, url in (('faca', f'/faculty/exam/{exam_id}'), ('cont1', f'/contributor/exam/{exam_id}'),
                      ('cont1', '/contributor'), ('admin1', '/admin/all-exams')):
        html = as_user(user).get(url).get_data(as_text=True)
        assert WORD not in html and KEYWORD not in html, (user, url)
    assert 'Question bank' in as_user('faca').get(f'/faculty/exam/{exam_id}').get_data(as_text=True)
    # an uninvited contributor sees nothing and cannot add
    assert as_user('cont2').get(f'/contributor/exam/{exam_id}').status_code == 404
    # faculty cannot add questions to a bank exam, and a plain write is refused
    assert as_user('faca').get(f'/faculty/exam/{exam_id}/sql-question').status_code == 302
    with app.app_context():
        db.session.add(Question(exam_id=exam_id, question_text='plain', option_a='', option_b='', correct_answer=''))
        try:
            db.session.commit()
            raise AssertionError('plain question written')
        except PermissionError:
            db.session.rollback()


def test_protect_needs_enough_questions(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user, easy=1, hard=1)
    as_user('faca').post(f'/faculty/exam/{exam_id}/protect')
    with app.app_context():
        assert not db.session.get(Exam, exam_id).is_protected
    assert 'not have enough questions' in as_user('faca').get(f'/faculty/exam/{exam_id}').get_data(as_text=True)


def test_each_student_gets_a_random_paper_marked_by_the_run(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user)
    assert _protect(as_user, exam_id).status_code == 302
    with app.app_context():
        assert db.session.get(Exam, exam_id).is_protected
        # each question counts its rule's points
        assert sorted(q.points for q in Question.query.filter_by(exam_id=exam_id)) == [1, 1, 1, 1, 2, 2]
    # the bank is closed now
    r = as_user('cont1').post(f'/contributor/exam/{exam_id}/question', data={
        'kind': 'long', 'section': 'DBMS', 'difficulty': 'easy', 'text': 'late'})
    with app.app_context():
        assert Question.query.filter_by(exam_id=exam_id).count() == 6

    assert _unlock(as_user('eso1'), exam_id, eso).status_code == 302
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    page = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    drawn = _drawn(page)
    assert len([d for d in drawn if d.startswith('e')]) == 2 and len([d for d in drawn if d.startswith('h')]) == 1
    assert _drawn(student.get(f'/exam/{exam_id}/take').get_data(as_text=True)) == drawn   # same on reload

    with app.app_context():
        se = StudentExam.query.filter_by(exam_id=exam_id, student_id=seed['s2']).one()
        ids = json.loads(se.drawn_questions)
        qs = {q.id: q for q in Question.query.filter_by(exam_id=exam_id)}
        undrawn = [qid for qid in qs if qid not in ids]
        answers = {str(qid): ('B' if qs[qid].question_type == 'mcq' else KEYWORD) for qid in ids}
        answers[str(undrawn[0])] = 'B'                      # not on this paper: ignored
        se_id = se.id
    assert student.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': answers}).status_code == 200
    student.post(f'/submit_exam/{se_id}', json={})
    _close(app, exam_id)
    assert _mark(as_user('eso1'), exam_id, eso).status_code == 302
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.total_points == 4 and se.score == 4
        assert {a.question_id for a in se.answers} == set(ids)
    assert _publish(as_user, exam_id).status_code == 200
    result = student.get(f'/student/exam/{se_id}/result').get_data(as_text=True)
    assert result.count('Sealed ·') == 3


def test_same_paper_for_everyone(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user, mode='same')
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    pages = []
    for user in ('stud1', 'stud2'):
        s = as_user(user)
        s.post(f'/start-exam/{exam_id}')
        pages.append(_drawn(s.get(f'/exam/{exam_id}/take').get_data(as_text=True)))
    assert pages[0] == pages[1] and len(pages[0]) == 3


def test_contributor_removes_only_their_own(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user)
    with app.app_context():
        qid = Question.query.filter_by(exam_id=exam_id).first().id
        cont2 = db.session.execute(db.text("SELECT id FROM users WHERE username='cont2'")).scalar()
    as_user('faca').post(f'/faculty/exam/{exam_id}/bank/contributors', data={'user_id': str(cont2)})
    as_user('cont2').post(f'/contributor/exam/{exam_id}/question/{qid}/remove')
    with app.app_context():
        assert db.session.get(Question, qid) is not None
    as_user('cont1').post(f'/contributor/exam/{exam_id}/question/{qid}/remove')
    with app.app_context():
        assert db.session.get(Question, qid) is None


def test_admin_adds_a_contributor(app, seed, as_user):
    r = as_user('admin1').post('/admin/create-faculty', json={
        'username': 'outside1', 'email': 'outside1@example.com', 'password': 'Passw0rd!x', 'role': 'contributor'})
    assert r.status_code == 200 and r.get_json()['success']
    with app.app_context():
        assert db.session.execute(db.text("SELECT role FROM users WHERE username='outside1'")).scalar() == 'contributor'
    assert 'Question contributor' in as_user('admin1').get('/admin/manage-faculty').get_data(as_text=True)
