"""Protected exams inside the app (docs/security/STEP2_PLAN.md), through the real routes.

Allowed and forbidden paths; the database, a full SQL dump and the admin SQL console are
checked for plain question text. Synthetic content only.
"""
import io
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend.database import db
from backend.models import EsoKit, Exam, ExamKey, Question, SecureAudit, StudentExam, User
from backend.services import retention, secure_content as sc, secure_exams
from tests.conftest import _user

PASS = 'eso passphrase for the fest 2026'
Q_TEXT = 'SYNTHQ-Which gas do plants take in?'
OPTS = ('SYNTHOPT-Oxygen', 'SYNTHOPT-Carbon dioxide', 'SYNTHOPT-Nitrogen', 'SYNTHOPT-Helium')
SHORT = 'SYNTHQ-Name the closest star.'
SECRET_WORDS = ('SYNTHQ', 'SYNTHOPT')


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.setenv('NETRA_SECURE_EXAMS', '1')
    secure_exams.vault._keys.clear()
    yield
    secure_exams.vault._keys.clear()


@pytest.fixture
def eso(app, seed):
    """The ESO account and kit; returns the key-file bytes."""
    with app.app_context():
        user, kit_bytes = secure_exams.create_eso('eso1', 'eso1@example.com', 'Passw0rd!', PASS)
    return kit_bytes


def _exam(app, seed, start=None, end=None, **extra):
    now = datetime.utcnow()
    with app.app_context():
        exam = Exam(title='Protected Paper', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    randomize_questions=False, enable_proctoring=False,
                    start_time=start or now - timedelta(minutes=5), end_time=end or now + timedelta(minutes=55),
                    **extra)
        db.session.add(exam)
        db.session.commit()
        db.session.add_all([
            Question(exam_id=exam.id, question_text=Q_TEXT, option_a=OPTS[0], option_b=OPTS[1],
                     option_c=OPTS[2], option_d=OPTS[3], correct_answer='B', points=1),
            Question(exam_id=exam.id, question_text=SHORT, option_a='', option_b='', correct_answer='',
                     question_type='short', accepted_answers=json.dumps(['Sun']), points=1),
        ])
        db.session.commit()
        return exam.id


def _protect(as_user, exam_id, user='faca'):
    return as_user(user).post(f'/faculty/exam/{exam_id}/protect')


def _unlock(client, exam_id, kit_bytes, passphrase=PASS):
    return client.post('/eso/unlock', data={'exam_id': str(exam_id), 'passphrase': passphrase,
                                            'kit': (io.BytesIO(kit_bytes), 'netra-eso.kit')},
                       content_type='multipart/form-data')


def _db_path(app):
    return app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', '')


def _assert_no_plain(text):
    for word in SECRET_WORDS:
        assert word not in text, f'{word} leaked'


# ── Setup and protect ────────────────────────────────────────────────────────────────────

def test_create_eso_makes_one_active_kit_and_no_secret_in_the_database(app, seed, eso):
    with app.app_context():
        assert User.query.filter_by(role='eso').count() == 1
        assert EsoKit.query.filter_by(revoked=False).count() == 1
        with pytest.raises(ValueError):
            secure_exams.create_eso('eso2', 'eso2@example.com', 'Passw0rd!', PASS)
        user, _ = secure_exams.create_eso('eso2', 'eso2@example.com', 'Passw0rd!', PASS, revoke_existing=True)
        assert EsoKit.query.filter_by(revoked=False).count() == 1
        assert EsoKit.query.filter_by(revoked=True).count() == 1
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    assert PASS not in dump and json.loads(eso)['secret'] not in dump


def test_protect_seals_the_paper_everywhere(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    r = _protect(as_user, exam_id)
    assert r.status_code == 302
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        assert exam.is_protected and ExamKey.query.filter_by(exam_id=exam_id).count() == 1
        for q in Question.query.filter_by(exam_id=exam_id):
            assert q.question_text == secure_exams.PROTECTED_MARK and q.paper_env
    # the database file, a full dump and every table
    _assert_no_plain('\n'.join(sqlite3.connect(_db_path(app)).iterdump()))
    with open(_db_path(app), 'rb') as fh:
        raw = fh.read().decode('latin-1')
    _assert_no_plain(raw)
    # the admin SQL console
    admin = as_user('admin1')
    out = admin.post('/admin/sql_console/run', json={'sql': 'SELECT * FROM question'})
    assert out.status_code == 200 and out.get_json()['success']
    assert secure_exams.PROTECTED_MARK in out.get_data(as_text=True)
    _assert_no_plain(out.get_data(as_text=True))
    # faculty pages
    fac = as_user('faca')
    for url in (f'/faculty/exam/{exam_id}', f'/faculty/exam/{exam_id}/analytics',
                f'/faculty/exam/{exam_id}/marking', f'/faculty/exam/{exam_id}/live'):
        page = fac.get(url)
        assert page.status_code in (200, 302)
        _assert_no_plain(page.get_data(as_text=True))
    assert 'Sealed' in fac.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)


@pytest.mark.parametrize('why', ['other_department', 'no_window', 'started', 'sql', 'switched_off', 'no_eso'])
def test_protect_refused(app, seed, as_user, monkeypatch, why):
    if why != 'no_eso':
        with app.app_context():
            secure_exams.create_eso('eso1', 'eso1@example.com', 'Passw0rd!', PASS)
    exam_id = _exam(app, seed)
    user = 'faca'
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        if why == 'other_department':
            user = 'facb'
        elif why == 'no_window':
            exam.start_time = exam.end_time = None
        elif why == 'started':
            db.session.add(StudentExam(student_id=seed['s2'], exam_id=exam_id, status='started',
                                       started_at=datetime.utcnow()))
        elif why == 'sql':
            db.session.add(Question(exam_id=exam_id, question_text='q', option_a='', option_b='',
                                    correct_answer='', question_type='sql', sql_spec='{}'))
        db.session.commit()
    if why == 'switched_off':
        monkeypatch.setenv('NETRA_SECURE_EXAMS', '0')
    _protect(as_user, exam_id, user)
    with app.app_context():
        assert not db.session.get(Exam, exam_id).is_protected
        assert Question.query.filter_by(exam_id=exam_id, question_text=Q_TEXT).count() == 1


def test_questions_of_a_protected_exam_cannot_be_changed(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    with app.app_context():
        qid = Question.query.filter_by(exam_id=exam_id).first().id
    fac = as_user('faca')
    csv = b'question,option_a,option_b,option_c,option_d,correct_answer,points\nNEW,a,b,c,d,A,1\n'
    fac.post(f'/faculty/exam/{exam_id}/upload', data={'file': (io.BytesIO(csv), 'q.csv')},
             content_type='multipart/form-data')
    fac.post(f'/faculty/exam/{exam_id}/question/{qid}/fix', data={'action': 'answer', 'key': 'A'})
    assert fac.post(f'/api/faculty/exam/{exam_id}/sql-question', json={'text': 'x'}).status_code == 409
    assert fac.post(f'/api/faculty/exam/{exam_id}/python-question', json={'text': 'x'}).status_code == 409
    assert fac.post(f'/api/faculty/exam/{exam_id}/sql-question/{qid}/delete').status_code == 409
    with app.app_context():
        assert Question.query.filter_by(exam_id=exam_id).count() == 2
        assert Question.query.filter_by(exam_id=exam_id, correct_answer='').count() == 2   # key sealed (step 3)
        assert Question.query.filter_by(exam_id=exam_id, correct_answer='A').count() == 0   # the fix was refused
        # and the safety net under the routes
        exam = db.session.get(Exam, exam_id)
        db.session.add(Question(exam_id=exam.id, question_text='plain', option_a='a', option_b='b',
                                correct_answer='A'))
        with pytest.raises(PermissionError):
            db.session.flush()
        db.session.rollback()


# ── Student and ESO ──────────────────────────────────────────────────────────────────────

def test_student_waits_until_released_then_sees_the_paper(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    page = student.get(f'/exam/{exam_id}/take')
    assert page.status_code == 423 and 'Paper not released yet' in page.get_data(as_text=True)
    _assert_no_plain(page.get_data(as_text=True))
    with app.app_context():
        assert StudentExam.query.filter_by(exam_id=exam_id).one().questions_at is None   # clock not started

    r = _unlock(as_user('eso1'), exam_id, eso)
    assert r.status_code == 302
    page = student.get(f'/exam/{exam_id}/take')
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and 'SYNTHQ-Which gas' in html and 'SYNTHOPT-Carbon dioxide' in html
    # reading it wrote nothing back
    _assert_no_plain('\n'.join(sqlite3.connect(_db_path(app)).iterdump()))

    as_user('eso1').post(f'/eso/exam/{exam_id}/lock')
    assert student.get(f'/exam/{exam_id}/take').status_code == 423


def test_answers_and_scoring_still_work_on_a_protected_exam(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    assert student.get(f'/exam/{exam_id}/take').status_code == 200
    with app.app_context():
        se = StudentExam.query.filter_by(exam_id=exam_id).one()
        mcq = Question.query.filter_by(exam_id=exam_id, question_type='mcq').first()
        short = Question.query.filter_by(exam_id=exam_id, question_type='short').first()
        se_id, mcq_id, short_id = se.id, mcq.id, short.id
    saved = student.post('/api/save-answer', json={'student_exam_id': se_id,
                                                   'answers': {str(mcq_id): 'B', str(short_id): 'Sun'}})
    assert saved.status_code == 200
    student.post(f'/submit_exam/{se_id}', json={})
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        # step 3: the answer key is sealed, so the score waits for the ESO's marking run
        assert se.status == 'submitted' and se.score is None and se.total_points == 2


def test_wrong_factor_or_window_refused_and_audited(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    officer = as_user('eso1')
    _unlock(officer, exam_id, eso, passphrase='not the passphrase at all')
    other_kit, _ = sc.create_eso_kit(PASS)
    _unlock(officer, exam_id, other_kit)
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    assert student.get(f'/exam/{exam_id}/take').status_code == 423

    later = _exam(app, seed, start=datetime.utcnow() + timedelta(hours=3), end=datetime.utcnow() + timedelta(hours=4))
    _protect(as_user, later)
    _unlock(officer, later, eso)
    with app.app_context():
        assert secure_exams.unlocked_until(db.session.get(Exam, later)) is None
        refused = SecureAudit.query.filter_by(event='unlock_refused').all()
        assert len(refused) == 3
        assert {json.loads(r.detail)['reason'] for r in refused} == {'AuthorizationError', 'OutsideWindow'}
        rows = repr([(a.event, a.detail) for a in SecureAudit.query.all()])
    for secret in (PASS, json.loads(eso)['secret']) + SECRET_WORDS:
        assert secret not in rows


def test_release_ends_with_the_window(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    _unlock(as_user('eso1'), exam_id, eso)
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        until = secure_exams.unlocked_until(exam)
        assert until == exam.end_time
        with pytest.raises(sc.Locked):
            secure_exams.vault.paper_dek(exam_id, now=exam.end_time + timedelta(seconds=1))


def test_roles_stay_apart(app, seed, eso, as_user):
    officer = as_user('eso1')
    assert officer.get('/eso').status_code == 200
    for url in ('/faculty/dashboard', '/admin/dashboard', '/admin/sql_console'):
        r = officer.get(url)
        assert r.status_code in (302, 403) and 'Protected exams' not in r.get_data(as_text=True)
    assert officer.post('/admin/sql_console/run', json={'sql': 'SELECT 1'}).status_code in (302, 403)
    for user in ('admin1', 'faca', 'stud1'):
        c = as_user(user)
        assert c.get('/eso').status_code == 302
        assert c.post('/eso/unlock', data={}).status_code == 403


def test_eso_pages_hidden_when_switched_off(app, seed, eso, as_user, monkeypatch):
    officer = as_user('eso1')
    monkeypatch.setenv('NETRA_SECURE_EXAMS', '0')
    assert officer.get('/eso').status_code == 404


def test_deleted_protected_exam_cannot_be_restored(app, seed, eso, as_user):
    exam_id = _exam(app, seed)
    _protect(as_user, exam_id)
    as_user('faca').post(f'/faculty/exam/{exam_id}/delete')
    with app.app_context():
        assert db.session.get(Exam, exam_id) is None
        assert ExamKey.query.filter_by(exam_id=exam_id).count() == 0
        archives = retention.list_archives()
        assert len(archives) == 1
        with pytest.raises(retention.ProtectedArchive):
            retention.restore_archive(archives[0]['name'], db.session.get(User, seed['admin']))
        with open(retention._archive_path(archives[0]['name'])) as fh:
            _assert_no_plain(fh.read())
