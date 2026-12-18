"""Protected exams inside Netra-I: the glue between secure_content and the app.

Plans: docs/security/STEP2_PLAN.md (the paper), STEP3_PLAN.md (the answer key and the marking
run) and STEP4_PLAN.md (student answers). Behind NETRA_SECURE_EXAMS=1.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash

from backend.database import db
from backend.models import EsoKit, Exam, ExamKey, Question, SecureAudit, StudentAnswer, StudentExam, User
from backend.services import secure_content as sc

log = logging.getLogger(__name__)

PROTECTED_MARK = '[protected]'
SEALED_TEXT = '[sealed]'          # plain column of a sealed written answer, until the marking run
SEALED_CHOICE = '*'               # plain column of a sealed choice
_ENV_RELEASED = 'r1:'             # sealed with the response key held since the release
_ENV_PUBLIC = 'p1:'               # sealed to the processing key (saved while the paper was locked)
PROTECTABLE_KINDS = ('mcq', 'short', 'long', 'sql', 'python')
MAX_KIT_BYTES = 16 * 1024

# Paper keys unlocked by the ESO, in this process's memory only (one web process).
vault = sc.KeyVault()


def enabled():
    return os.environ.get('NETRA_SECURE_EXAMS', '').strip().lower() in ('1', 'true', 'yes', 'on')


# ── Audit rows ───────────────────────────────────────────────────────────────────────────
# secure_content reports events; they are written after the request's own commit, in their
# own transaction, so an audit row never drags half-finished work into the database.

_pending = []


def _sink(event_name, **fields):
    from flask import g, has_request_context
    from flask_login import current_user
    user_id = None
    if has_request_context():
        try:
            user_id = current_user.id if current_user.is_authenticated else None
        except Exception:
            user_id = None
    exam_id = fields.pop('exam_id', None)
    row = {'event': event_name, 'exam_id': exam_id, 'user_id': user_id,
           'detail': json.dumps(fields, default=str, sort_keys=True) if fields else None}
    if has_request_context():
        g.setdefault('_secure_audit', []).append(row)
    else:
        _pending.append(row)


def flush_audit(rows=None):
    """Write waiting audit rows. Called after each request, and by scripts."""
    from flask import g, has_request_context
    if rows is None:
        rows = list(_pending)
        _pending.clear()
        if has_request_context():
            rows += g.pop('_secure_audit', [])
    if not rows:
        return
    for row in rows:
        db.session.add(SecureAudit(**row))
    db.session.commit()


def init_app(app):
    sc.set_audit_sink(_sink)

    @app.after_request
    def _write_secure_audit(response):
        try:
            flush_audit()
        except Exception:
            db.session.rollback()
            app.logger.exception('Could not write the secure-content audit rows')
        return response


# ── The ESO and the kit ──────────────────────────────────────────────────────────────────

def active_kit():
    """(EsoKit row, registry dict) for the one active kit, or (None, None)."""
    row = EsoKit.query.filter_by(revoked=False).order_by(EsoKit.id.desc()).first()
    if not row:
        return None, None
    registry = json.loads(row.registry)
    registry['revoked'] = bool(row.revoked)
    return row, registry


def _registry_for(kit_id):
    row = EsoKit.query.filter_by(kit_id=kit_id).first()
    if not row:
        return None
    registry = json.loads(row.registry)
    registry['revoked'] = bool(row.revoked)
    return registry


def create_eso(username, email, password, passphrase, full_name=None, revoke_existing=False):
    """Create the ESO account and kit. Returns (user, key-file bytes for the USB stick).

    Meant for scripts/create_eso.py on the server console, typed by the ESO, so the admin
    never sees the passphrase.
    """
    username, email = (username or '').strip(), (email or '').strip().lower()
    if not username or not email:
        raise ValueError('Give a username and an e-mail address.')
    if len(password or '') < 8:
        raise ValueError('The ESO password must be at least 8 characters.')
    if User.query.filter((User.username == username) | (User.email == email)).first():
        raise ValueError('That username or e-mail address is already in use.')
    current, _ = active_kit()
    if current and not revoke_existing:
        raise ValueError('An ESO kit is already active. Use --revoke-existing to replace it '
                         '(exams protected with the old kit then stay locked).')

    kit_bytes, registry = sc.create_eso_kit(passphrase)        # checks the passphrase length
    if current:
        current.revoked, current.revoked_at = True, datetime.utcnow()
        sc._audit('kit_revoked', kit_id=current.kit_id)
    user = User(username=username, email=email, password_hash=generate_password_hash(password),
                role='eso', full_name=full_name or username, is_verified=True, password_changed=True)
    db.session.add(user)
    db.session.flush()
    db.session.add(EsoKit(kit_id=registry['kit_id'], user_id=user.id, registry=json.dumps(registry)))
    db.session.commit()
    flush_audit()
    return user, kit_bytes


# ── Protect ──────────────────────────────────────────────────────────────────────────────

def protect_problem(exam):
    """Why this exam cannot be protected now, or None."""
    if not enabled():
        return 'Protected exams are switched off on this server.'
    if exam.is_protected:
        return 'This exam is already protected.'
    if getattr(exam, 'is_practical', False):
        return 'Practical exams cannot be protected yet.'
    if not exam.start_time or not exam.end_time:
        return 'Set the opening and closing times first (Settings tab): the paper is released only in that window.'
    questions = Question.query.filter_by(exam_id=exam.id).all()
    if exam.is_bank:
        from backend.services import question_bank
        problem = question_bank.bank_problem(exam)
        if problem:
            return problem
    elif not questions:
        return 'Add the questions first.'
    if any(q.kind not in PROTECTABLE_KINDS for q in questions):
        return 'This exam has a kind of question that cannot be protected yet.'
    if StudentExam.query.filter(StudentExam.exam_id == exam.id,
                                StudentExam.status.in_(('started', 'submitted', 'terminated'))).first():
        return 'Students have already started this exam.'
    if active_kit()[0] is None:
        return 'No exam security officer is set up on this server yet.'
    return None


def _code_view(q):
    """What the exam page may know of a SQL or Python question (the sample only)."""
    from backend.services import py_judge, sql_judge
    judge = sql_judge if q.kind == 'sql' else py_judge
    return judge.student_view(q.get_sql_spec())


def _paper_payload(q):
    data = {'text': q.question_text, 'a': q.option_a, 'b': q.option_b, 'c': q.option_c, 'd': q.option_d}
    if q.is_code:
        data['code'] = _code_view(q)
    return json.dumps(data).encode()


def _key_payload(q):
    data = {'correct': q.correct_answer or '', 'accepted': q.get_accepted()}
    if q.is_code:                            # correct query or program, hidden cases, expected results
        data['spec'] = q.get_sql_spec()
    return json.dumps(data).encode()


def protect(exam, user):
    """Seal every question's text and options. All or nothing. Raises ValueError with the reason."""
    problem = protect_problem(exam)
    if problem:
        raise ValueError(problem)
    _, registry = active_kit()
    record, paper_dek, key_dek = sc.new_exam_keys(registry, exam.id)
    if exam.is_bank:
        _protect_bank(exam)
    for q in Question.query.filter_by(exam_id=exam.id).all() if not exam.is_bank else ():
        q.paper_env = sc.seal(paper_dek, sc.PAPER, exam.id, q.id, _paper_payload(q))
        q.key_auto = q.kind == 'short' and bool(q.get_accepted())
        q.key_env = sc.seal(key_dek, sc.KEY, exam.id, q.id, _key_payload(q))
        q.correct_answer = ''                # NOT NULL column: empty, the key is in key_env
        q.accepted_answers = None
        q.sql_spec = None
        q.question_text = PROTECTED_MARK
        q.option_a = PROTECTED_MARK if q.option_a else q.option_a
        q.option_b = PROTECTED_MARK if q.option_b else q.option_b
        q.option_c = PROTECTED_MARK if q.option_c else q.option_c
        q.option_d = PROTECTED_MARK if q.option_d else q.option_d
    db.session.add(ExamKey(exam_id=exam.id, record=json.dumps(record)))
    exam.is_protected = True
    exam.protected_at = datetime.utcnow()
    exam.protected_by = user.id
    db.session.commit()
    del paper_dek, key_dek
    sc._audit('exam_protected', exam_id=exam.id)
    flush_old_copies()


def flush_old_copies(tries=5):
    """Move the write-ahead log into the database file and empty it, so the plain text that was
    just overwritten is not left in the log (secure_delete zeroes it in the file itself).
    Best effort: a reader holding an old snapshot can delay it. Returns True when done."""
    from sqlalchemy import text
    import time
    if db.engine.dialect.name != 'sqlite':
        return True
    for i in range(tries):
        busy = db.session.execute(text('PRAGMA wal_checkpoint(TRUNCATE)')).fetchone()
        db.session.commit()
        if busy is None or not busy[0]:
            return True
        time.sleep(0.2 * (i + 1))
    log.warning('Could not empty the database log after protecting; it is emptied at the next checkpoint')
    return False


def _protect_bank(exam):
    """A bank exam's questions were sealed by their contributors as they were saved (step 7):
    nothing to seal here. Each question takes its rule's points, and a 'same' paper is drawn."""
    from backend.services import question_bank
    question_bank.apply_points(exam)
    if exam.bank_mode == 'same':
        exam.bank_draw = json.dumps(question_bank.draw(exam))


def edit_refusal(exam):
    """Message if the questions of this exam may not be changed, else None."""
    if exam is not None and exam.is_protected:
        return 'This exam is protected: its questions can no longer be changed.'
    if exam is not None and exam.is_bank:
        return 'This exam uses a sealed question bank: its contributors add the questions.'
    return None


@event.listens_for(Session, 'before_flush')
def _no_plain_paper_in_protected_exams(session, flush_context, instances):
    """Safety net under the route checks: a protected exam's questions are never written in
    plain text, and no question is added to a protected exam outside protect()."""
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, Question) or obj.exam_id is None:
            continue
        with session.no_autoflush:
            exam = session.get(Exam, obj.exam_id)
        if exam is None or not (exam.is_protected or exam.is_bank):
            continue
        if obj.paper_env is None or obj.question_text != PROTECTED_MARK:
            raise PermissionError('Refused to write plain question text into a protected exam.')
        if obj.key_env and (obj.correct_answer or obj.accepted_answers or obj.sql_spec):
            raise PermissionError('Refused to write a plain answer key into a protected exam.')


@event.listens_for(Session, 'before_flush')
def _no_plain_answers_before_marking(session, flush_context, instances):
    """A sealed answer keeps only its marker in the plain columns until the marking run."""
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, StudentAnswer) or not obj.answer_env:
            continue
        if obj.selected_answer in (None, SEALED_CHOICE, '0') and obj.answer_text in (None, SEALED_TEXT):
            continue
        with session.no_autoflush:
            attempt = session.get(StudentExam, obj.student_exam_id)
            exam = session.get(Exam, attempt.exam_id) if attempt else None
        if exam is not None and exam.marked_at is None and not session.info.get('netra_marking'):
            raise PermissionError('Refused to write a plain answer of a protected exam before marking.')


# ── Question bank: contributors (step 7) ─────────────────────────────────────────────────

BANK_KINDS = ('mcq', 'short', 'long')


def contribution_problem(exam):
    """Why questions cannot be added to this exam's bank now, or None."""
    if not enabled():
        return 'Protected exams are switched off on this server.'
    if not exam.is_bank:
        return 'This exam does not use a question bank.'
    if exam.is_protected:
        return 'The bank is closed: the exam is protected.'
    if active_kit()[0] is None:
        return 'No exam security officer is set up on this server yet.'
    return None


def clean_contribution(data):
    """Check one question and return it tidied, or raise ValueError with the reason. data: kind,
    text, options a-d, correct, accepted (list), section, difficulty, and images: a dict of
    'q', 'a'-'d' to image data URIs already made safe by bank_import.normalise_image."""
    kind = (data.get('kind') or '').strip().lower()
    text = (data.get('text') or '').strip()
    section = (data.get('section') or '').strip()
    difficulty = (data.get('difficulty') or '').strip().lower()
    options = {k: (data.get(k) or '').strip() for k in 'abcd'}
    images = {k: v for k, v in (data.get('images') or {}).items() if k in 'qabcd' and v}
    correct = (data.get('correct') or '').strip().upper()
    accepted = [a.strip() for a in data.get('accepted') or [] if a and a.strip()][:20]
    if kind not in BANK_KINDS:
        raise ValueError('Choose multiple choice, short answer or long answer.')
    if not text and 'q' not in images:
        raise ValueError('Write the question or add an image for it.')
    if len(text) > 5000 or any(len(v) > 1000 for v in options.values()):
        raise ValueError('The question or an option is too long.')
    if not section or len(section) > 80:
        raise ValueError('Choose the section.')
    if difficulty not in Exam.DIFFICULTIES:
        raise ValueError('Choose easy, medium or hard.')
    if kind == 'mcq':
        filled = {k for k in 'abcd' if options[k] or k in images}
        if not {'a', 'b'} <= filled:
            raise ValueError('A multiple-choice question needs at least options A and B (text or image).')
        if len(correct) != 1 or correct not in 'ABCD' or correct.lower() not in filled:
            raise ValueError('Choose the correct option.')
    else:
        options = {k: '' for k in 'abcd'}
        images = {k: v for k, v in images.items() if k == 'q'}
    return {'kind': kind, 'text': text, 'section': section, 'difficulty': difficulty,
            'options': options, 'images': images,
            'correct': correct if kind == 'mcq' else '', 'accepted': accepted if kind == 'short' else []}


def _seal_new(exam, user, registry, c):
    q = Question(exam_id=exam.id, question_type=c['kind'], section=c['section'], difficulty=c['difficulty'],
                 contributed_by=user.id, points=1, correct_answer='', question_text=PROTECTED_MARK,
                 paper_env='pending', key_env='pending', key_auto=c['kind'] == 'short' and bool(c['accepted']),
                 **{f'option_{k}': (PROTECTED_MARK if c['options'][k] or k in c['images'] else '')
                    for k in 'abcd'})
    db.session.add(q)
    db.session.flush()                           # the id goes into what the seals are bound to
    paper = {'text': c['text'], **c['options']}
    if c['images']:
        paper['img'] = c['images']               # step 8: images are sealed with the text
    key = {'correct': c['correct'], 'accepted': c['accepted']}
    q.paper_env, q.key_env = sc.seal_question(registry, exam.id, q.id, json.dumps(paper).encode(),
                                              json.dumps(key).encode())
    return q


def contribute(exam, user, data):
    """Add one question to the bank, sealed as it is saved. Raises ValueError with the reason."""
    return contribute_many(exam, user, [data])[0]


def contribute_many(exam, user, rows):
    """Add questions to the bank, all or none, each sealed as it is saved. Rows are checked
    with clean_contribution first; raises ValueError naming the first bad row."""
    problem = contribution_problem(exam)
    if problem:
        raise ValueError(problem)
    cleaned = []
    for n, data in enumerate(rows, 1):
        try:
            cleaned.append(clean_contribution(data))
        except ValueError as exc:
            raise ValueError(f'Question {n}: {exc}' if len(rows) > 1 else str(exc)) from None
    _, registry = active_kit()
    try:
        added = [_seal_new(exam, user, registry, c) for c in cleaned]
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    if len(added) == 1:
        sc._audit('bank_question_added', exam_id=exam.id, question_id=added[0].id)
    else:
        sc._audit('bank_questions_imported', exam_id=exam.id, count=len(added))
    return added


def remove_contribution(exam, user, question_id):
    """A contributor removes one of their own questions while the bank is open."""
    problem = contribution_problem(exam)
    if problem:
        raise ValueError(problem)
    q = Question.query.filter_by(id=question_id, exam_id=exam.id, contributed_by=user.id).first()
    if q is None:
        raise ValueError('That question is not one of yours.')
    db.session.delete(q)
    db.session.commit()
    sc._audit('bank_question_removed', exam_id=exam.id, question_id=question_id)


# ── Unlock, lock, read ───────────────────────────────────────────────────────────────────

def _record(exam):
    row = ExamKey.query.filter_by(exam_id=exam.id).first()
    if not row:
        raise sc.IntegrityError('this exam has no key record')
    return json.loads(row.record)


def release_horizon(exam):
    """When the paper key may be dropped: the closing time, or later if a running attempt has
    extra time beyond it."""
    from backend.services.exam_service import attempt_deadline
    horizon = exam.end_time
    for attempt in StudentExam.query.filter_by(exam_id=exam.id, status='started').all():
        deadline = attempt_deadline(attempt)
        if deadline and deadline > horizon:
            horizon = deadline
    return horizon


def unlock(exam, kit_bytes, passphrase, now=None):
    if not exam.is_protected:
        raise ValueError('This exam is not protected.')
    if len(kit_bytes or b'') > MAX_KIT_BYTES:
        raise sc.AuthorizationError('not an ESO key file')
    record = _record(exam)
    registry = _registry_for(record.get('kit_id'))
    if registry is None:
        raise sc.AuthorizationError('exam was protected for an unknown ESO kit')
    bank = [(q.id, q.paper_env) for q in Question.query.filter_by(exam_id=exam.id)
            if sc.sealed_to_kit(q.paper_env)]
    opened = vault.unlock_paper(record, registry, kit_bytes, passphrase,
                                exam.start_time, release_horizon(exam), now=now, bank=bank)
    if opened:
        # Step 7: bank questions were sealed to the release key; from now on they use the exam's
        # paper key like any protected question, so the exam page needs only the held key.
        dek = vault.paper_dek(exam.id, now=now)
        for q in Question.query.filter(Question.id.in_(list(opened))):
            q.paper_env = sc.seal(dek, sc.PAPER, exam.id, q.id, opened.pop(q.id))
        del dek
        db.session.commit()


def lock(exam):
    vault.lock(exam.id)


def unlocked_until(exam, now=None):
    return vault.unlocked_until(exam.id, now=now)


class PaperView:
    """A question as the student sees it: decrypted text over the stored row.

    Nothing is ever set on the database row, so the plain text cannot be flushed back.
    """
    __slots__ = ('_q', 'question_text', 'option_a', 'option_b', 'option_c', 'option_d', 'code_view', 'images')

    def __init__(self, question, data):
        object.__setattr__(self, '_q', question)
        object.__setattr__(self, 'question_text', data.get('text'))
        object.__setattr__(self, 'code_view', data.get('code'))
        object.__setattr__(self, 'images', data.get('img') or {})   # step 8: sealed images
        for key in 'abcd':
            object.__setattr__(self, f'option_{key}', data.get(key))

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, '_q'), name)

    def __setattr__(self, name, value):
        raise AttributeError('PaperView is read-only')


def paper_for(exam, questions, now=None):
    """Decrypted views of these questions. Raises secure_content.Locked if not released."""
    vault.extend(exam.id, release_horizon(exam))
    dek = vault.paper_dek(exam.id, now=now)
    views = [PaperView(q, json.loads(sc.open_(dek, sc.PAPER, exam.id, q.id, q.paper_env))) for q in questions]
    del dek
    return views


# ── Marking run (step 3) ─────────────────────────────────────────────────────────────────

def has_sealed_key(exam):
    """Protected with the answer key sealed (exams protected in the step 2 preview are not)."""
    return bool(exam.is_protected and db.session.query(Question.id)
                .filter(Question.exam_id == exam.id, Question.key_env.isnot(None)).first())


def marks_pending(exam):
    """Marks of this exam wait for the marking run."""
    return has_sealed_key(exam) and exam.marked_at is None


def marking_problem(exam, now=None):
    """Why the marking run cannot happen now, or None."""
    now = now or datetime.utcnow()
    if not has_sealed_key(exam):
        return 'This exam has no sealed answer key.'
    if StudentExam.query.filter_by(exam_id=exam.id, status='started').first():
        return 'Students are still writing this exam.'
    if not exam.force_ended and exam.end_time and now < exam.end_time:
        return 'The exam has not closed yet.'
    return None


def mark(exam, kit_bytes, passphrase, user, now=None):
    """Open the answer key with the ESO's processing key and mark every finished attempt.
    Can be run again. Returns how many attempts were marked."""
    from backend.services.exam_service import FINISHED_STATES, calculate_student_score
    problem = marking_problem(exam, now=now)
    if problem:
        raise ValueError(problem)
    if len(kit_bytes or b'') > MAX_KIT_BYTES:
        raise sc.AuthorizationError('not an ESO key file')
    record = _record(exam)
    registry = _registry_for(record.get('kit_id'))
    if registry is None:
        raise sc.AuthorizationError('exam was protected for an unknown ESO kit')
    session = sc.ProcessingSession(registry, kit_bytes, passphrase)
    dek = session.key_dek(record)
    key = {}
    for q in Question.query.filter(Question.exam_id == exam.id, Question.key_env.isnot(None)):
        if sc.sealed_to_kit(q.key_env):          # bank question (step 7): sealed to the processing key
            key[q.id] = json.loads(session.open_bank_key(exam.id, q.id, q.key_env))
        else:
            key[q.id] = json.loads(sc.open_(dek, sc.KEY, exam.id, q.id, q.key_env))
    del dek
    attempts = StudentExam.query.filter(
        StudentExam.exam_id == exam.id,
        db.or_(StudentExam.completed == True, StudentExam.status.in_(FINISHED_STATES)),  # noqa: E712
    ).all()
    opened = _open_answers_for_marking(exam, record, session, [se.id for se in attempts])
    del session
    db.session.info['netra_marking'] = True       # the run may write the readable copy (D8)
    try:
        for se in attempts:
            calculate_student_score(se.id, finalize=False, key=key)
    finally:
        db.session.info['netra_marking'] = False
    key.clear()
    exam.marked_at = datetime.utcnow()
    exam.marked_by = user.id
    db.session.commit()
    sc._audit('exam_marked', exam_id=exam.id, attempts=len(attempts), answers=opened)
    return len(attempts)


# ── Student answers (step 4) ─────────────────────────────────────────────────────────────

def seals_answers(exam):
    """This exam seals student answers (protected after step 4: its key record has a response key)."""
    if not exam or not exam.is_protected:
        return False
    row = ExamKey.query.filter_by(exam_id=exam.id).first()
    return bool(row and json.loads(row.record).get('resp_dek'))


def _answer_payload(kind, value):
    return json.dumps({'kind': kind, 'value': value}).encode()


def seal_answers(student_exam, touched):
    """Seal these just-written answers [(answer, kind)] of an attempt; no-op unless the exam
    seals answers. The plain columns keep only a marker."""
    exam = student_exam.exam
    if not touched or not seals_answers(exam):
        return
    try:
        resp = vault.response_dek(exam.id)
    except sc.Locked:
        resp = None
    registry = None if resp else _registry_for(_record(exam).get('kit_id'))
    for answer, kind in touched:
        value = answer.answer_text if answer.answer_text is not None else answer.selected_answer
        if value in (None, SEALED_TEXT, SEALED_CHOICE):
            if value is None:
                answer.answer_env = None
            continue
        payload = _answer_payload(kind, value)
        if resp:
            answer.answer_env = _ENV_RELEASED + sc.seal(resp, sc.RESPONSE, exam.id,
                                                        f'{student_exam.id}:{answer.question_id}', payload)
        else:
            answer.answer_env = _ENV_PUBLIC + sc.seal_response(registry, exam.id, student_exam.id,
                                                               answer.question_id, payload)
        if answer.answer_text is not None:
            answer.answer_text = SEALED_TEXT
        else:
            answer.selected_answer = SEALED_CHOICE
    del resp


def open_answers(student_exam, now=None):
    """{question id: value} of an attempt's sealed answers that can be opened now (during the
    window, with the held response key). Answers sealed while the paper was locked are left out."""
    exam = student_exam.exam
    try:
        resp = vault.response_dek(exam.id, now=now)
    except sc.Locked:
        return {}
    if not resp:
        return {}
    out = {}
    for a in StudentAnswer.query.filter(StudentAnswer.student_exam_id == student_exam.id,
                                        StudentAnswer.answer_env.like(_ENV_RELEASED + '%')):
        data = json.loads(sc.open_(resp, sc.RESPONSE, exam.id, f'{student_exam.id}:{a.question_id}',
                                   a.answer_env[len(_ENV_RELEASED):]))
        out[a.question_id] = data['value']
    del resp
    return out


def _open_answer(exam, a, resp, session):
    """Open one sealed answer; raises secure_content.IntegrityError (audited) if it fails its check."""
    env = a.answer_env
    try:
        if env.startswith(_ENV_RELEASED):
            if resp is None:
                raise sc.IntegrityError('answer sealed with a response key this exam does not have')
            raw = sc.open_(resp, sc.RESPONSE, exam.id, f'{a.student_exam_id}:{a.question_id}',
                           env[len(_ENV_RELEASED):])
        elif env.startswith(_ENV_PUBLIC):
            raw = session.open_response(exam.id, a.student_exam_id, a.question_id, env[len(_ENV_PUBLIC):])
        else:
            raise sc.IntegrityError('unknown answer envelope')
        return json.loads(raw)
    except sc.IntegrityError:
        sc._audit('answer_failed_check', exam_id=exam.id, attempt_id=a.student_exam_id,
                  question_id=a.question_id)
        raise


def _open_answers_for_marking(exam, record, session, attempt_ids):
    """Write the readable copy of every sealed answer of these attempts, from the sealed copy
    (D8). All or nothing. Returns how many were opened."""
    if not attempt_ids:
        return 0
    resp = session.response_dek(record)
    rows = StudentAnswer.query.filter(StudentAnswer.student_exam_id.in_(attempt_ids),
                                      StudentAnswer.answer_env.isnot(None)).all()
    opened = [(a, _open_answer(exam, a, resp, session)) for a in rows]   # check all before writing
    del resp
    db.session.info['netra_marking'] = True
    try:
        for a, data in opened:
            if data['kind'] in Question.TEXT_LIMIT:
                a.answer_text, a.selected_answer = data['value'], None
            else:
                a.selected_answer = data['value']
        db.session.flush()
    finally:
        db.session.info['netra_marking'] = False
    return len(opened)


def response_package(exam):
    """The exam's sealed answers as a verifiable package (D9 backup). Unreadable without the kit."""
    rows = (db.session.query(StudentAnswer.student_exam_id, StudentAnswer.question_id, StudentAnswer.answer_env)
            .join(StudentExam, StudentAnswer.student_exam_id == StudentExam.id)
            .filter(StudentExam.exam_id == exam.id, StudentAnswer.answer_env.isnot(None))
            .order_by(StudentAnswer.student_exam_id, StudentAnswer.question_id).all())
    return sc.build_package(exam.id, [(se_id, qid, env) for se_id, qid, env in rows])
