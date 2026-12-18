import logging
import random
import json
from datetime import datetime
from backend.database import db
from backend.models import StudentExam, Question, StudentAnswer

log = logging.getLogger(__name__)

def calculate_student_score(student_exam_id, finalize=True, key=None):
    """Mark an attempt and store its score.

    finalize=True (submitting) also closes the attempt. finalize=False only
    re-marks it, keeping its status, e.g. after a question is fixed.

    Protected exams with a sealed answer key (docs/security/STEP3_PLAN.md):
    `key` ({question id: {'correct', 'accepted'}}) is given only by the ESO's
    marking run. Without it, before the run the score stays empty (pending);
    after the run the marks it stored are kept and only totals are recomputed.

    Question.scoring: 'free' gives everyone the points, 'dropped' leaves the
    question out of both the score and the total.
    """
    try:
        student_exam = StudentExam.query.get(student_exam_id)
        if not student_exam:
            return None
        
        exam = student_exam.exam
        questions = Question.query.filter_by(exam_id=exam.id).all()
        if exam.is_bank:                 # question bank (step 7): only this attempt's drawn paper
            from backend.services import question_bank
            questions = question_bank.attempt_questions(student_exam, questions)
        
        if not questions:
            student_exam.score = 0
            student_exam.total_points = 0
            student_exam.percentage = 0
            student_exam.passed = False
            db.session.commit()
            return {'score': 0, 'total_points': 0}
        
        student_answers = StudentAnswer.query.filter_by(student_exam_id=student_exam_id).all()
        answer_dict = {ans.question_id: ans for ans in student_answers}
        sealed = any(q.key_env for q in questions)
        if sealed and key is None and exam.marked_at is None:
            return _leave_pending(student_exam, questions, finalize)
        
        earned_points = 0
        total_points = 0
        
        for question in questions:
            points = question.points or 1.0
            scoring = question.scoring or 'normal'
            student_answer = answer_dict.get(question.id)

            if scoring == 'dropped':
                if student_answer:
                    student_answer.is_correct = False
                    student_answer.points_earned = 0
                continue
            total_points += points

            if scoring == 'free':
                if not student_answer:
                    student_answer = StudentAnswer(student_exam_id=student_exam_id,
                                                   question_id=question.id, selected_answer="0")
                    db.session.add(student_answer)
                student_answer.is_correct = True
                student_answer.points_earned = points
                earned_points += points
                continue

            qkey = (key or {}).get(question.id) if question.key_env else None
            if question.key_env and qkey is None:
                earned_points += _stored_mark(question, student_answer, points)
                continue

            if question.is_written:
                earned_points += _mark_written(question, student_answer, points,
                                               accepted=qkey['accepted'] if qkey else None,
                                               spec=qkey.get('spec') if qkey else None)
                continue

            correct = (qkey['correct'] if qkey else question.correct_answer) or ''
            if student_answer and student_answer.selected_answer:
                is_correct = bool(correct) and student_answer.selected_answer.upper() == correct.upper()
                
                if is_correct:
                    earned_points += points
                    student_answer.is_correct = True
                    student_answer.points_earned = points
                else:
                    student_answer.is_correct = False
                    student_answer.points_earned = 0
            else:
                if not student_answer:
                    student_answer = StudentAnswer(
                        student_exam_id=student_exam_id,
                        question_id=question.id,
                        selected_answer="0",
                        is_correct=False,
                        points_earned=0
                    )
                    db.session.add(student_answer)
        
        percentage = (earned_points / total_points * 100) if total_points > 0 else 0
        passing_score = exam.passing_score or 50.0
        passed = percentage >= passing_score
        
        student_exam.score = round(earned_points, 2)
        student_exam.total_points = round(total_points, 2)
        student_exam.percentage = round(percentage, 2)
        student_exam.passed = passed
        if finalize:
            student_exam.status = 'submitted'
            student_exam.completed = True

        if finalize and student_exam.started_at and student_exam.submitted_at:
            time_taken = (student_exam.submitted_at - student_exam.started_at).total_seconds() / 60
            student_exam.time_taken_minutes = int(time_taken)
        
        db.session.commit()
        
        return {
            'score': earned_points,
            'total_points': total_points,
            'percentage': percentage,
            'passed': passed
        }
        
    except Exception as e:
        log.exception('Score calculation failed')
        db.session.rollback()
        return None

def _leave_pending(student_exam, questions, finalize):
    """Close the attempt without a score: the answer key is sealed until the marking run."""
    total = sum((q.points or 1.0) for q in questions if (q.scoring or 'normal') != 'dropped')
    student_exam.score = None
    student_exam.percentage = None
    student_exam.passed = None
    student_exam.total_points = round(total, 2)
    if finalize:
        student_exam.status = 'submitted'
        student_exam.completed = True
        if student_exam.started_at and student_exam.submitted_at:
            minutes = (student_exam.submitted_at - student_exam.started_at).total_seconds() / 60
            student_exam.time_taken_minutes = int(minutes)
    db.session.commit()
    return {'score': None, 'total_points': total, 'percentage': None, 'passed': None, 'pending': True}


def _stored_mark(question, answer, points):
    """A sealed question after the marking run: keep the mark the run (or a person) stored."""
    if answer is None:
        return 0
    if question.is_written and question.marked_by_hand and answer.marked_at is None:
        answer.is_correct = False
        answer.points_earned = 0
        return 0
    earned = max(0.0, min(float(answer.points_earned or 0), points))
    answer.points_earned = earned
    answer.is_correct = earned >= points
    return earned


def normalise_text_answer(value):
    """Compare short answers fairly: case, spacing and a trailing full stop
    do not matter; numbers compare as numbers ("2.50" == "2.5")."""
    text = ' '.join(str(value or '').split()).lower().rstrip('.')
    try:
        number = float(text.replace(',', ''))
    except ValueError:
        return text
    return repr(round(number, 9))


def answer_matches(value, accepted):
    got = normalise_text_answer(value)
    return bool(got) and any(got == normalise_text_answer(a) for a in accepted)


def _mark_written(question, answer, points, accepted=None, spec=None):
    """Mark one written answer; returns the points it earns.

    A mark a person gave (marked_at set) always stands. Otherwise short
    answers with accepted answers are marked automatically; anything else
    waits for a person and earns nothing yet.
    """
    if answer is None or not (answer.answer_text or '').strip():
        if answer is not None and answer.marked_at is None:
            answer.is_correct = False
            answer.points_earned = 0
        return 0
    if answer.marked_at is not None:
        earned = max(0.0, min(float(answer.points_earned or 0), points))
        answer.points_earned = earned
        answer.is_correct = earned >= points
        return earned
    if question.kind == 'sql':
        return _mark_sql(question, answer, points, spec)
    if question.kind == 'python':
        return _mark_python(question, answer, points, spec)
    if question.marked_by_hand:
        answer.is_correct = False
        answer.points_earned = 0
        return 0
    ok = answer_matches(answer.answer_text, question.get_accepted() if accepted is None else accepted)
    answer.is_correct = ok
    answer.points_earned = points if ok else 0
    return answer.points_earned


def _mark_sql(question, answer, points, spec=None):
    """Run the answer on every test case (services/sql_judge.py). Marks per
    test case passed, or all or nothing, as the teacher chose. If the checker
    could not run, the answer waits (shown to the teacher as not marked yet)
    and is tried again the next time the exam is marked."""
    from backend.services import sql_judge, sql_pool
    spec = question.get_sql_spec() if spec is None else spec     # protected: opened by the marking run
    previous = answer.get_auto_detail()
    if previous.get('key') == sql_judge.answer_key(spec, answer.answer_text) and 'error' not in previous:
        detail = previous
    else:
        detail = sql_judge.grade(spec, answer.answer_text, sql_pool.run)
        answer.auto_detail = json.dumps(detail)
        if 'error' in detail:
            log.warning('SQL answer %s not marked: %s', answer.id, detail['error'])
    if 'error' in detail:
        answer.is_correct = False
        answer.points_earned = 0
        return 0
    earned = round(points * float(detail.get('fraction') or 0), 2)
    answer.is_correct = bool(detail.get('total')) and detail.get('passed') == detail.get('total')
    answer.points_earned = earned
    return earned


def _mark_python(question, answer, points, spec=None):
    """Run the program on every test case in the sandbox (services/py_judge.py).
    Same rules as SQL: part marks or all or nothing; waits if the sandbox could
    not run; unchanged answers are not run again."""
    from backend.services import py_judge
    spec = question.get_sql_spec() if spec is None else spec
    previous = answer.get_auto_detail()
    if previous.get('key') == py_judge.answer_key(spec, answer.answer_text) and 'error' not in previous:
        detail = previous
    else:
        detail = py_judge.grade(spec, answer.answer_text)
        answer.auto_detail = json.dumps(detail)
        if 'error' in detail:
            log.warning('Python answer %s not marked: %s', answer.id, detail['error'])
    if 'error' in detail:
        answer.is_correct = False
        answer.points_earned = 0
        return 0
    earned = round(points * float(detail.get('fraction') or 0), 2)
    answer.is_correct = bool(detail.get('total')) and detail.get('passed') == detail.get('total')
    answer.points_earned = earned
    return earned


def sql_unmarked(answer):
    """An SQL answer the checker could not mark (yet)."""
    return 'error' in answer.get_auto_detail()


def awaiting_marking(attempt_ids):
    """{attempt id: answers waiting for a person to mark} for these attempts."""
    if not attempt_ids:
        return {}
    rows = (db.session.query(StudentAnswer, Question)
            .join(Question, StudentAnswer.question_id == Question.id)
            .filter(StudentAnswer.student_exam_id.in_(list(attempt_ids)),
                    StudentAnswer.marked_at.is_(None),
                    Question.question_type.in_(('short', 'long', 'sql', 'python')),
                    db.or_(Question.scoring.is_(None), Question.scoring == 'normal'))
            .all())
    out = {}
    for a, q in rows:
        if not (a.answer_text or '').strip():
            continue
        if q.marked_by_hand or (q.is_code and sql_unmarked(a)):
            out[a.student_exam_id] = out.get(a.student_exam_id, 0) + 1
    return out


FINISHED_STATES = ('submitted', 'completed', 'force_ended')


def rescore_exam(exam_id):
    """Re-mark every finished attempt of an exam (after a question fix).
    Statuses and times are kept. Returns how many attempts were re-marked."""
    attempts = StudentExam.query.filter(
        StudentExam.exam_id == exam_id,
        db.or_(StudentExam.completed == True, StudentExam.status.in_(FINISHED_STATES)),  # noqa: E712
    ).all()
    for se in attempts:
        calculate_student_score(se.id, finalize=False)
    if attempts:
        log.info('Re-marked %d attempt(s) of exam %s', len(attempts), exam_id)
    return len(attempts)


# ── Sections ────────────────────────────────────────────────────────────────
# A question's `section` groups the paper into parts. Sections appear in the
# order of their first question (by order_number, then id); questions without
# a section are a part of their own. Shuffling happens within each section,
# so a student always meets the sections in the same order.

def paper_order(questions):
    """Questions in paper order: by (order_number, id)."""
    return sorted(questions, key=lambda q: (q.order_number if q.order_number is not None else 10 ** 9, q.id))


def section_names(questions):
    """Distinct sections in paper order; [] when the exam has no sections."""
    names = []
    for q in paper_order(questions):
        name = q.section or None
        if name not in names:
            names.append(name)
    return names if any(names) else []


def group_by_section(questions, reference=None):
    """Stable-sort `questions` so each section's questions sit together, in
    section order taken from `reference` (default: the questions themselves)."""
    names = section_names(reference if reference is not None else questions)
    if not names:
        return list(questions)
    rank = {name: i for i, name in enumerate(names)}
    return sorted(questions, key=lambda q: rank.get(q.section or None, len(rank)))


def assign_shuffle(student_exam):
    """Create a persistent shuffled question & option order for a new StudentExam.
    Questions are shuffled within their section; sections keep their order."""
    exam = student_exam.exam
    questions = Question.query.filter_by(exam_id=exam.id).all()
    reference = list(questions)
    random.shuffle(questions)
    questions = group_by_section(questions, reference)
    q_order = [q.id for q in questions]
    option_mapping = {}

    for q in questions:
        options = ['A', 'B', 'C', 'D']
        random.shuffle(options)
        option_mapping[str(q.id)] = options

    student_exam.question_order = json.dumps(q_order)
    student_exam.option_mapping = json.dumps(option_mapping)
    db.session.commit()


# ── Deadlines ───────────────────────────────────────────────────────────────

# Answers arriving this long after the clock ran out are still accepted, so a
# final autosave racing the auto-submit is not lost. Overdue attempts are
# closed once this grace has passed too.
ANSWER_GRACE_SEC = 120


def attempt_deadline(student_exam, now=None):
    """When this attempt's time runs out (None if it has no clock).

    The exam's duration, plus extra time given to this student, plus time
    spent paused. While paused the deadline moves with the clock, so the time
    left stays frozen and the attempt is never closed as overdue.
    """
    from datetime import timedelta
    exam = student_exam.exam
    if not student_exam.started_at or not exam or not exam.duration_minutes:
        return None
    seconds = (student_exam.extra_seconds or 0) + (student_exam.paused_seconds or 0)
    if student_exam.paused_at is not None:
        now = now or datetime.utcnow()
        seconds += max(0, (now - student_exam.paused_at).total_seconds())
    return student_exam.started_at + timedelta(minutes=exam.duration_minutes, seconds=seconds)


# Time allowed for the checks before the questions (camera, devices,
# calibration, ID card). Beyond this the clock runs anyway, so a student
# cannot sit on the setup screens with the paper in the page.
SETUP_ALLOWANCE_SEC = 15 * 60


def begin_questions(student_exam, now=None):
    """The questions are on screen: start the clock now. The setup time
    (up to SETUP_ALLOWANCE_SEC) is not counted. Only the first call counts,
    so a reload never resets the clock."""
    from datetime import timedelta
    if student_exam.questions_at is not None or student_exam.completed or not student_exam.started_at:
        return False
    now = now or datetime.utcnow()
    setup = max(0.0, (now - student_exam.started_at).total_seconds())
    student_exam.started_at += timedelta(seconds=min(setup, SETUP_ALLOWANCE_SEC))
    student_exam.questions_at = now
    return True


def remaining_seconds(student_exam, now=None):
    now = now or datetime.utcnow()
    deadline = attempt_deadline(student_exam, now)
    if deadline is None:
        return None
    return max(0, int((deadline - now).total_seconds()))


def finalize_overdue_attempts(exam_ids=None, student_id=None, attempt_id=None, now=None):
    """Score and close attempts whose time (plus grace) has run out.

    A student who closes the browser, loses power or never presses Submit must
    still get a result from the answers they saved. The attempt is marked
    submitted at its deadline, not at the moment the sweep happened to run.
    Returns how many attempts were closed.
    """
    from datetime import timedelta
    from backend.models import Exam

    now = now or datetime.utcnow()
    query = StudentExam.query.join(Exam, StudentExam.exam_id == Exam.id).filter(
        StudentExam.status == 'started',
        db.or_(StudentExam.completed == False, StudentExam.completed.is_(None)),  # noqa: E712
    )
    if exam_ids is not None:
        if not exam_ids:
            return 0
        query = query.filter(StudentExam.exam_id.in_(list(exam_ids)))
    if student_id is not None:
        query = query.filter(StudentExam.student_id == student_id)
    if attempt_id is not None:
        query = query.filter(StudentExam.id == attempt_id)

    closed = 0
    for se in query.all():
        if se.paused_at is not None:
            continue                    # the clock is stopped
        deadline = attempt_deadline(se, now)
        if deadline is None or now <= deadline + timedelta(seconds=ANSWER_GRACE_SEC):
            continue
        se.completed = True
        se.status = 'submitted'
        se.submitted_at = se.submitted_at or deadline
        from backend.services import notifications
        notifications.attempt_submitted(se, 'time')
        db.session.commit()
        calculate_student_score(se.id)
        try:
            from backend.services.proctor_service import cleanup_proctor_instance
            cleanup_proctor_instance(se.id)
        except Exception:
            pass
        closed += 1
    return closed


def start_attempt_sweeper(app, socketio, interval_sec=60):
    """Background task: close overdue attempts every `interval_sec` seconds.

    Lazy finalisation on page views covers most cases; this catches attempts
    nobody looks at (a student who never comes back, a faculty who never opens
    the exam page) so results and reports are complete.
    """
    if getattr(app, '_attempt_sweeper_started', False):
        return
    app._attempt_sweeper_started = True

    def loop():
        import logging
        log = logging.getLogger('netra.sweeper')
        while True:
            socketio.sleep(interval_sec)
            try:
                with app.app_context():
                    closed = finalize_overdue_attempts()
                    if closed:
                        log.info('closed %d overdue attempt(s)', closed)
            except Exception:
                log.exception('attempt sweeper failed')

    socketio.start_background_task(loop)
