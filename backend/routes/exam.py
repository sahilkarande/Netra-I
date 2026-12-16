import time
import json
import cv2
import numpy as np
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, current_app, session
from flask_login import login_required, current_user
from flask_socketio import emit, join_room
from sqlalchemy.exc import IntegrityError

from backend.database import db
from backend.models import Exam, Question, StudentExam, StudentAnswer, ActivityLog, ExamViolation, ExamCalibration
from backend.socket_io import socketio
from backend.services import face_service
from backend.services import attempt_device, live_console, vision_pool
from backend.services.proctor_service import (
    log_proctor_event, _heartbeat_registry, _last_frame_processed,
    FRAME_INTERVAL_SEC, cleanup_proctor_instance, vision_config, save_evidence,
)
from backend.services.exam_service import (
    calculate_student_score, assign_shuffle, ANSWER_GRACE_SEC,
    finalize_overdue_attempts, remaining_seconds,
)
import logging

log = logging.getLogger(__name__)

exam_bp = Blueprint('exam', __name__)



def exam_room(exam_id):
    return f'exam_{exam_id}'


def attempt_room(student_exam_id):
    return f'attempt_{student_exam_id}'


def _key_session_name(exam_id):
    return f'exam_key_verified_{exam_id}'


def _needs_access_key(exam):
    """A student must enter the exam's access key before seeing the paper."""
    return (current_user.role == 'student'
            and bool(exam.access_key)
            and not session.get(_key_session_name(exam.id)))


def _exam_closed_reason(exam):
    """Why a student cannot start this exam right now, or None if they can."""
    if not exam.is_active:
        return 'This exam is not currently open.'
    if exam.force_ended:
        return 'This exam has been ended by the instructor.'
    now = datetime.utcnow()
    if exam.start_time and now < exam.start_time:
        return 'This exam has not started yet.'
    if exam.end_time and now > exam.end_time:
        return 'This exam has closed.'
    return None


def _staff_can_access(exam):
    from backend.routes.faculty import _faculty_can_access_exam
    return current_user.role in ('faculty', 'admin') and _faculty_can_access_exam(exam)


# A frame after something phone-like was seen but not confirmed comes this
# soon (seconds), so a phone is confirmed in about a second, not three
QUICK_FRAME_SEC = 1.0
_quick_next = {}          # student_exam_id -> True while a quick re-check is due


MOVED_MESSAGE = 'This exam is now open on another device.'


def _moved_response():
    return jsonify({"error": MOVED_MESSAGE, "moved": True}), 409


def _time_up(student_exam, exam, grace_sec=0):
    from backend.services.exam_service import attempt_deadline
    deadline = attempt_deadline(student_exam)
    if deadline is None:
        return False
    return datetime.utcnow() > deadline + timedelta(seconds=grace_sec)


@exam_bp.route("/start-exam/<int:exam_id>", methods=["POST", "GET"])
@login_required
def start_exam(exam_id):
    # Starting an attempt starts the clock, so it must be a deliberate POST from
    # the dashboard — a GET link from another site must not be able to do it.
    if request.method != 'POST':
        return redirect(url_for('student.student_dashboard'))

    exam = Exam.query.get_or_404(exam_id)
    if current_user.role != 'student':
        flash('Only students can take exams.', 'error')
        return redirect(url_for('auth.index'))
    if not exam.is_assigned:
        flash('You are not authorized or assigned to take this exam.', 'error')
        return redirect(url_for('student.student_dashboard'))

    # Check if student already has a session
    student_exam = StudentExam.query.filter_by(
        student_id=current_user.id,
        exam_id=exam_id
    ).first()

    if student_exam and not student_exam.completed:
        finalize_overdue_attempts(attempt_id=student_exam.id)
    if student_exam and student_exam.completed:
        flash('You have already completed this exam.', 'info')
        return redirect(url_for('student.student_dashboard'))

    # Resuming an attempt already under way is always allowed; opening a new
    # one only while the exam is open.
    resuming = student_exam is not None and student_exam.status == 'started'
    if not resuming:
        reason = _exam_closed_reason(exam)
        if reason:
            flash(reason, 'error')
            return redirect(url_for('student.student_dashboard'))
        # A full server asks new students to wait a moment; those already
        # writing are never turned away (services/health.py)
        from flask import current_app
        from backend.services.health import busy_reason
        busy = busy_reason(current_app)
        if busy:
            log.warning('Exam start refused for user %s: %s', current_user.id, busy)
            flash(busy + ' Please try again in a minute.', 'warning')
            return redirect(url_for('student.student_dashboard'))

    if not student_exam:
        student_exam = StudentExam(
            student_id=current_user.id,
            exam_id=exam_id,
            status='started',
            started_at=datetime.utcnow()
        )
        db.session.add(student_exam)
        try:
            db.session.commit()
        except IntegrityError:
            # A double-clicked Start already created the attempt; use that one
            db.session.rollback()
    elif student_exam.status != 'started':
        # Pre-created at import time: the clock starts now, not at import.
        student_exam.status = 'started'
        student_exam.started_at = datetime.utcnow()
        db.session.commit()

    return redirect(url_for('exam.take_exam', exam_id=exam_id))

@exam_bp.route('/exam/<int:exam_id>/take')
@login_required
def take_exam(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not exam.is_assigned:
        flash('You are not authorized or assigned to take this exam.', 'error')
        return redirect(url_for('student.student_dashboard'))

    student_exam = StudentExam.query.filter_by(
        student_id=current_user.id,
        exam_id=exam_id
    ).first_or_404()

    if student_exam.completed:
        return redirect(url_for('student.student_dashboard'))

    # Only a started attempt may be shown. Anything else (pre-created at
    # import) must go through start_exam, which checks the exam is open and
    # starts the clock now.
    if student_exam.status != 'started':
        flash('Press Start on your dashboard to begin this exam.', 'info')
        return redirect(url_for('student.student_dashboard'))

    # The paper is only rendered once the access key has been accepted, so the
    # key actually protects the questions rather than just hiding them.
    if _needs_access_key(exam):
        return render_template('student/exam_key.html', exam=exam)

    # One attempt, one device: a second computer is refused while the first is
    # still in use, and may take over once it has gone quiet (crash recovery).
    if attempt_device.claim(student_exam) == attempt_device.BLOCKED:
        return render_template('student/exam_elsewhere.html', exam=exam,
                               wait_seconds=attempt_device.DEVICE_STALE_SECONDS), 409

    from backend.services.exam_service import group_by_section, paper_order
    questions = paper_order(Question.query.filter_by(exam_id=exam_id).all())
    if exam.is_bank:                     # question bank (step 7): this student's drawn paper only
        from backend.services import question_bank
        questions = question_bank.attempt_questions(student_exam, questions)
        db.session.commit()              # keep the draw, so a reload gives the same paper
    reference = list(questions)

    # ── Per-student shuffle ──────────────────────────────────────────────
    # Decided and stored server-side so every student gets a different paper and
    # a refresh gives the SAME paper back. Honours exam.randomize_questions.
    option_mapping = {}
    if exam.randomize_questions and questions:
        if not student_exam.question_order:
            assign_shuffle(student_exam)

        order = student_exam.get_question_order() or []
        if order:
            by_id = {q.id: q for q in questions}
            ordered = [by_id[qid] for qid in order if qid in by_id]
            # Any question added after this student started goes on the end
            ordered += [q for q in questions if q.id not in set(order)]
            questions = ordered

        option_mapping = student_exam.get_option_mapping() or {}

    # Sections stay together and in order (shuffling is within a section)
    questions = group_by_section(questions, reference)

    # Protected paper: decrypted in memory for this page only, never written back.
    # Until the ESO releases it the student waits and the clock does not start.
    if exam.is_protected:
        from backend.services import secure_content, secure_exams
        try:
            questions = secure_exams.paper_for(exam, questions)
        except secure_content.Locked:
            return render_template('student/paper_locked.html', exam=exam), 423
        except secure_content.IntegrityError:
            # A sealed question was moved or changed in the database: nothing is shown
            secure_content._audit('paper_failed_check', exam_id=exam.id)
            return render_template('student/paper_locked.html', exam=exam, failed=True), 409
    sections = _section_layout(questions)

    existing_answers = {ans.question_id: (ans.answer_text if ans.answer_text is not None else ans.selected_answer)
                        for ans in student_exam.answers if not ans.answer_env}
    if exam.is_protected:
        existing_answers.update(secure_exams.open_answers(student_exam))
    # SQL questions: the sample tables and rows only, for the Run button in the
    # browser. Hidden test cases and the correct query stay on the server.
    from backend.services import sql_judge
    from backend.services import py_judge

    def code_view(q, judge):          # protected: the sample view was sealed with the paper
        return (getattr(q, 'code_view', None) or {}) if exam.is_protected else judge.student_view(q.get_sql_spec())
    sql_views = {q.id: code_view(q, sql_judge) for q in questions if q.kind == 'sql'}
    python_views = {q.id: code_view(q, py_judge) for q in questions if q.kind == 'python'}

    # Calculate remaining time in minutes
    left = remaining_seconds(student_exam)
    time_remaining = (left / 60.0) if left is not None else float(exam.duration_minutes or 0)

    return render_template('student/take_exam.html',
                           exam=exam,
                           student_exam=student_exam,
                           questions=questions,
                           existing_answers=existing_answers,
                           sql_views=sql_views,
                           python_views=python_views,
                           marked_ids=student_exam.get_marked(),
                           last_message_id=(db.session.query(db.func.max(ActivityLog.id))
                                            .filter_by(student_exam_id=student_exam.id,
                                                       activity_type=live_console.MESSAGE_TYPE).scalar() or 0),
                           sections=sections,
                           reported={r.question_id: r.reason for r in student_exam.question_reports},
                           report_reasons=_report_reasons(),
                           option_mapping=option_mapping,
                           needs_key=False,
                           proctor_settings=_page_settings(exam),
                           frame_interval_ms=int(FRAME_INTERVAL_SEC * 1000),
                           time_remaining=time_remaining)

def _page_settings(exam):
    from backend.services import proctor_rules
    return proctor_rules.settings_for(exam)


def _apply_answers(student_exam, answers_dict):
    """Write an {question_id: answer} map onto an attempt (not committed).

    Only questions on this exam's paper are accepted. A null value clears a
    previously saved answer — without that, an answer the student removed would
    still be marked.
    """
    kinds = {qid: (kind or 'mcq') for qid, kind in
             db.session.query(Question.id, Question.question_type).filter_by(exam_id=student_exam.exam_id)}
    from backend.services import question_bank
    drawn = question_bank.drawn_ids(student_exam)
    if drawn is not None:                # question bank: only questions on this student's paper
        kinds = {qid: k for qid, k in kinds.items() if qid in set(drawn)}
    existing = {a.question_id: a for a in StudentAnswer.query.filter_by(student_exam_id=student_exam.id)}
    touched = []

    for q_id_str, selected_answer in answers_dict.items():
        try:
            q_id = int(q_id_str)
        except (ValueError, TypeError):
            continue
        if q_id not in kinds:
            continue
        kind = kinds[q_id]
        if kind in Question.TEXT_LIMIT:
            # Written answer: kept as typed (ends trimmed), within the limit
            text = str(selected_answer).strip()[:Question.TEXT_LIMIT[kind]] if selected_answer is not None else ''
            value = text or None
        else:
            value = str(selected_answer).strip().upper()[:10] if selected_answer not in (None, '') else None

        answer = existing.get(q_id)
        if answer is None:
            if value is None:
                continue
            answer = StudentAnswer(student_exam_id=student_exam.id, question_id=q_id)
            db.session.add(answer)
            existing[q_id] = answer
        if kind in Question.TEXT_LIMIT:
            answer.answer_text = value
            answer.selected_answer = None
        else:
            answer.selected_answer = value
        answer.answered_at = datetime.utcnow()
        touched.append((answer, kind))

    # Protected exams: seal what was just written (docs/security/STEP4_PLAN.md)
    from backend.services import secure_exams
    secure_exams.seal_answers(student_exam, touched)


def _section_layout(questions):
    """[{name, start, count}] over the paper as shown; [] without sections."""
    if not any(q.section for q in questions):
        return []
    layout = []
    for i, q in enumerate(questions):
        name = q.section or 'Other questions'
        if not layout or layout[-1]['name'] != name:
            layout.append({'name': name, 'start': i, 'count': 0})
        layout[-1]['count'] += 1
    return layout


def _report_reasons():
    from backend.models import QuestionReport
    return QuestionReport.REASONS


def _apply_marked(student_exam, marked):
    """Store the questions marked for review: this paper's ids only, no repeats."""
    valid_ids = {qid for (qid,) in db.session.query(Question.id).filter_by(exam_id=student_exam.exam_id)}
    keep = []
    for raw in marked[:1000]:
        try:
            qid = int(raw)
        except (TypeError, ValueError):
            continue
        if qid in valid_ids and qid not in keep:
            keep.append(qid)
    student_exam.marked_questions = json.dumps(keep)


@exam_bp.route('/api/report-question', methods=['POST'])
@login_required
def report_question():
    """A student flags a question as wrong or unclear. One report per question
    per attempt; sending again updates it, and an empty reason withdraws it."""
    from backend.models import QuestionReport

    data = request.get_json(silent=True) or {}
    student_exam = StudentExam.query.get(data.get('student_exam_id') or 0)
    if not student_exam or student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized or invalid exam session"}), 403
    if student_exam.completed:
        return jsonify({"error": "This exam has already been submitted."}), 409
    if not attempt_device.is_current(student_exam):
        return _moved_response()

    try:
        qid = int(data.get('question_id'))
    except (TypeError, ValueError):
        return jsonify({"error": "Unknown question"}), 400
    if not Question.query.filter_by(id=qid, exam_id=student_exam.exam_id).first():
        return jsonify({"error": "Unknown question"}), 400

    reason = str(data.get('reason') or '').strip()
    note = str(data.get('note') or '').strip()[:500] or None
    report = QuestionReport.query.filter_by(student_exam_id=student_exam.id, question_id=qid).first()

    if not reason:
        if report and report.status == 'open':
            db.session.delete(report)
            db.session.commit()
        return jsonify({"success": True, "reported": False})
    if reason not in QuestionReport.REASONS:
        return jsonify({"error": "Choose a reason"}), 400

    if report is None:
        report = QuestionReport(student_exam_id=student_exam.id, question_id=qid)
        db.session.add(report)
    report.reason = reason
    report.note = note
    report.status = 'open'
    report.resolved_by = report.resolved_at = None
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()             # a double click raced; the other one stored it
    log.info('Question %s reported by attempt %s: %s', qid, student_exam.id, reason)
    return jsonify({"success": True, "reported": True})


@exam_bp.route('/api/save-answer', methods=['POST'])
@login_required
def save_answer():
    data = request.get_json(silent=True) or {}
    student_exam_id = data.get('student_exam_id')

    if not student_exam_id:
        return jsonify({"error": "Missing student_exam_id"}), 400

    student_exam = StudentExam.query.get(student_exam_id)
    # Only the student sitting the attempt may write its answers
    if not student_exam or student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized or invalid exam session"}), 403

    if student_exam.completed:
        return jsonify({"error": "This exam has already been submitted."}), 409
    if not attempt_device.is_current(student_exam):
        return _moved_response()
    attempt_device.touch(student_exam)

    exam = student_exam.exam
    if student_exam.paused_at is not None:
        return jsonify({"error": "Your exam is paused by the invigilator.", "paused": True,
                        "reason": student_exam.pause_reason}), 409
    if _time_up(student_exam, exam, grace_sec=ANSWER_GRACE_SEC):
        return jsonify({"error": "Time is up for this exam."}), 409

    answers_dict = data.get('answers')

    # Support single question_id submission as well
    if not answers_dict and data.get('question_id'):
        answers_dict = {str(data.get('question_id')): data.get('selected_answer')}

    marked = data.get('marked')
    if answers_dict is None and isinstance(marked, list):
        answers_dict = {}                      # a marks-only save is fine
    if not isinstance(answers_dict, dict):
        return jsonify({"error": "No valid answers payload provided"}), 400

    _apply_answers(student_exam, answers_dict)
    if isinstance(marked, list):
        _apply_marked(student_exam, marked)

    try:
        db.session.commit()
    except IntegrityError:
        # Two overlapping autosaves raced to insert the same answer row. The
        # other request won; the client sends the full map again next tick.
        db.session.rollback()
        return jsonify({"success": False, "retry": True}), 409
    return jsonify({"success": True})

@exam_bp.route('/submit_exam/<int:student_exam_id>', methods=['POST'])
@login_required
def submit_exam(student_exam_id):
    student_exam = StudentExam.query.get_or_404(student_exam_id)
    is_owner = student_exam.student_id == current_user.id
    if not is_owner and not _staff_can_access(student_exam.exam):
        return "Unauthorized", 403

    already_done = student_exam.completed

    # A device that lost the attempt to another one must not submit it
    if is_owner and not already_done and not attempt_device.is_current(student_exam):
        flash(MOVED_MESSAGE + ' Submit it from there.', 'error')
        return redirect(url_for('student.student_dashboard'))

    # The page sends its final answer map with the submit, so answers whose
    # last autosave failed (Wi-Fi drop near the end) are still recorded.
    if is_owner and not already_done:
        raw = request.form.get('answers')
        if raw and not _time_up(student_exam, student_exam.exam, grace_sec=ANSWER_GRACE_SEC):
            try:
                final_answers = json.loads(raw)
            except (TypeError, ValueError):
                final_answers = None
            if isinstance(final_answers, dict):
                _apply_answers(student_exam, final_answers)

    student_exam.completed = True
    student_exam.status = 'submitted'
    if not student_exam.submitted_at:
        student_exam.submitted_at = datetime.utcnow()

    if not already_done:
        calculate_student_score(student_exam_id)
        from backend.services import notifications
        auto = student_exam.proctoring_status == 'terminated' or request.form.get('auto') == '1'
        notifications.attempt_submitted(student_exam, 'auto' if auto and is_owner else ('self' if is_owner else 'staff'))
    db.session.commit()

    # Free the per-attempt vision instance — otherwise it lives for the process lifetime
    cleanup_proctor_instance(student_exam_id)
    attempt_device.forget(student_exam_id)

    exam = student_exam.exam
    if not is_owner:
        return redirect(url_for('faculty.view_exam', exam_id=exam.id))
    if not exam.results_published or exam.post_exam_redirect == 'dashboard':
        flash('Exam submitted successfully!', 'success')
        return redirect(url_for('student.student_dashboard'))

    return redirect(url_for('student.student_exam_result', student_exam_id=student_exam_id))

@exam_bp.route('/api/exam-begin/<int:student_exam_id>', methods=['POST'])
@login_required
def api_begin_questions(student_exam_id):
    """The questions screen opened: the clock starts now (setup not counted)."""
    from backend.services.exam_service import begin_questions, remaining_seconds
    student_exam = StudentExam.query.get_or_404(student_exam_id)
    if student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if not attempt_device.is_current(student_exam):
        return _moved_response()
    if begin_questions(student_exam):
        db.session.commit()
    return jsonify({"remaining_seconds": remaining_seconds(student_exam)})


@exam_bp.route('/api/update-tabcount/<int:student_exam_id>', methods=['POST'])
@login_required
def api_update_tabcount(student_exam_id):
    """Update the number of tab switches."""
    data = request.get_json(silent=True) or {}
    try:
        new_count = max(0, int(data.get('tab_switch_count', 0)))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid count"}), 400

    student_exam = StudentExam.query.get_or_404(student_exam_id)
    if student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if not attempt_device.is_current(student_exam):
        return _moved_response()

    # The count only ever goes up — a student must not be able to reset it
    student_exam.tab_switch_count = max(student_exam.tab_switch_count or 0, new_count)
    db.session.commit()
    live_console.changed(student_exam.exam_id, student_exam.id, 'tab_switch')

    from backend.services import proctor_rules
    limit = proctor_rules.tab_limit(proctor_rules.settings_for(student_exam.exam))
    return jsonify({"status": "updated", "tab_switch_count": student_exam.tab_switch_count,
                    "limit": limit,
                    "limit_reached": bool(limit and student_exam.tab_switch_count >= limit)})

@exam_bp.route('/api/log-activity/<int:student_exam_id>', methods=['POST'])
@login_required
def api_log_activity(student_exam_id):
    """Log tab switches, screenshot attempts, or other suspicious activities."""
    data = request.get_json(silent=True) or {}
    activity_type = str(data.get('activity_type', 'unknown'))[:50]
    description = str(data.get('description', ''))[:2000]
    severity = str(data.get('severity', 'low'))
    if severity not in ('low', 'medium', 'high'):
        severity = 'low'

    student_exam = StudentExam.query.get_or_404(student_exam_id)
    if student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if not attempt_device.is_current(student_exam):
        return _moved_response()

    from backend.services import proctor_rules
    case = proctor_rules.ACTIVITY_CASE.get(activity_type)
    exam = student_exam.exam
    if case and not proctor_rules.watched(proctor_rules.settings_for(exam), case):
        return jsonify({"status": "ignored"})     # this exam allows it

    log = ActivityLog(
        student_exam_id=student_exam.id,
        activity_type=activity_type,
        description=description,
        severity=severity
    )
    db.session.add(log)
    db.session.commit()

    reply = {"status": "logged"}
    if case:
        counted, limit, reached = proctor_rules.after_flag(student_exam, exam, case)
        db.session.commit()
        reply.update(counted=counted, limit=limit, terminated=bool(reached))
    if case or activity_type == 'tab_switch':
        live_console.changed(exam.id, student_exam.id, activity_type)
    return jsonify(reply)

# ── ID card at the start (services/id_card.py) ─────────────────────────────

ID_CARD_MAX_TRIES = 3
ID_CARD_MAX_BYTES = 2_000_000


def _save_id_photo(attempt, exam, jpeg):
    """The card photo, kept with the attempt's evidence (and deleted with it)."""
    import os
    from backend.services.proctor_service import evidence_dir_for
    from backend.services.retention import PROJECT_ROOT
    try:
        folder = evidence_dir_for(attempt, exam)
        os.makedirs(os.path.join(PROJECT_ROOT, folder), exist_ok=True)
        name = f'exam-{attempt.id}_id_card_{time.strftime("%Y%m%d_%H%M%S")}_{os.urandom(3).hex()}.jpg'
        with open(os.path.join(PROJECT_ROOT, folder, name), 'wb') as fh:
            fh.write(jpeg)
        return os.path.join(folder, name)
    except OSError:
        log.warning('Could not save the ID-card photo of attempt %s', attempt.id, exc_info=True)
        return None


@exam_bp.route("/api/exam/<int:student_exam_id>/id-card", methods=["POST"])
@login_required
def api_id_card(student_exam_id):
    """The student holds their ID card up to the camera; one picture is read.
    Never blocks the exam: anything not clearly matched goes to the
    invigilator (live console) as 'review'."""
    import base64
    attempt = _owned_active_attempt(student_exam_id)
    if not attempt:
        return jsonify({"success": False, "error": "Not found"}), 404
    exam = attempt.exam
    if not exam.get_proctor_settings().get('id_card_check'):
        return jsonify({"success": False, "error": "This exam does not ask for an ID card."}), 400
    tries = attempt.id_card_tries or 0
    if attempt.id_card_status in ('verified', 'approved'):
        return jsonify({"success": True, "status": attempt.id_card_status, "tries_left": 0, "reasons": []})
    if tries >= ID_CARD_MAX_TRIES:
        return jsonify({"success": True, "status": attempt.id_card_status or 'review', "tries_left": 0,
                        "reasons": ['Your invigilator will check your card.']})

    raw = str((request.get_json(silent=True) or {}).get('image') or '')
    if ',' in raw[:64]:
        raw = raw.split(',', 1)[1]              # a data URL
    try:
        jpeg = base64.b64decode(raw, validate=True)
    except ValueError:
        jpeg = b''
    if not jpeg or len(jpeg) > ID_CARD_MAX_BYTES or not jpeg.startswith(b'\xff\xd8'):
        return jsonify({"success": False, "error": "The picture could not be read. Try again."}), 400

    attempt.id_card_tries = tries + 1
    db.session.commit()                         # hold no database connection while the worker reads
    student = attempt.student
    reply = vision_pool.get_pool().id_card(attempt.id, jpeg, student.prn_number, student.full_name)
    if reply.get('ok'):
        result = {k: reply.get(k) for k in ('status', 'reasons', 'prn_found', 'prn_wrong_digits',
                                            'name_share', 'face_similarity', 'faces', 'words')}
    else:
        # Models missing or the worker failed: the invigilator looks at the photo
        result = {'status': 'review', 'reasons': [reply.get('error') or 'The card could not be read automatically.']}

    attempt = db.session.get(StudentExam, student_exam_id)
    path = _save_id_photo(attempt, exam, jpeg)
    if path:
        if attempt.id_card_path and attempt.id_card_path != path:
            from backend.services.retention import _remove_file
            _remove_file(attempt.id_card_path)  # keep only the latest picture
        attempt.id_card_path = path
    attempt.id_card_status = result['status']
    attempt.id_card_detail = json.dumps(result)
    attempt.id_card_at = datetime.utcnow()
    db.session.add(ActivityLog(student_exam_id=attempt.id, activity_type='id_card',
                               description=('ID card read and matched' if result['status'] == 'verified'
                                            else 'ID card sent to the invigilator: ' + '; '.join(result.get('reasons') or [])[:400]),
                               severity='low'))
    db.session.commit()
    live_console.changed(exam.id, attempt.id, 'id_card')
    left = 0 if result['status'] == 'verified' else ID_CARD_MAX_TRIES - attempt.id_card_tries
    return jsonify({"success": True, "status": result['status'], "reasons": result.get('reasons') or [],
                    "tries_left": max(0, left)})


@exam_bp.route("/api/check-exam-status/<int:student_exam_id>")
@login_required
def api_check_exam_status(student_exam_id):
    """Check if exam was force-ended by faculty"""
    student_exam = StudentExam.query.get(student_exam_id)

    if not student_exam:
        return jsonify({"error": "Not found"}), 404

    if student_exam.student_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    if not student_exam.completed and not attempt_device.is_current(student_exam):
        return _moved_response()
    attempt_device.touch(student_exam)

    exam = student_exam.exam
    finalize_overdue_attempts(attempt_id=student_exam.id)
    # Ended for everyone, or this one attempt was closed by the instructor
    # (or by the overdue sweep)
    force_ended = bool(exam.force_ended) or bool(student_exam.completed)

    from backend.services.exam_service import attempt_deadline
    end_time = attempt_deadline(student_exam)
    if end_time is not None:
        updated_end_time = end_time.isoformat()
    else:
        updated_end_time = exam.end_time.isoformat() if exam.end_time else None

    return jsonify({
        "force_ended": force_ended,
        "updated_end_time": updated_end_time,
        # The client resyncs its countdown to this, so time extensions and
        # clock drift are corrected without a page reload
        "remaining_seconds": remaining_seconds(student_exam),
        "exam_status": exam.status or 'active',
        # Live console: pause state and staff messages the socket may have missed
        "paused": student_exam.paused_at is not None,
        "pause_reason": student_exam.pause_reason,
        "messages": live_console.messages_since(student_exam.id, request.args.get('after', type=int)),
    })


@exam_bp.route('/exam/<int:exam_id>/verify-key', methods=['POST'])
@login_required
def verify_exam_key(exam_id):
    """Student submits the access key for an exam. Stores approval in session."""
    if current_user.role != 'student':
        return jsonify({'success': False, 'error': 'Students only'}), 403

    exam = Exam.query.get_or_404(exam_id)

    # If no key is set on this exam, access is open
    if not exam.access_key:
        session[_key_session_name(exam_id)] = True
        return jsonify({'success': True})

    lock_key = f'examkey:{current_user.id}:{exam_id}'
    locked, minutes = face_service.is_locked_out(lock_key)
    if locked:
        return jsonify({'success': False,
                        'error': f'Too many wrong keys. Try again in {minutes} minute(s).'}), 429

    if request.is_json:
        submitted_key = (request.get_json(silent=True) or {}).get('access_key', '')
    else:
        submitted_key = request.form.get('access_key', '')
    submitted_key = (submitted_key or '').strip().upper()

    if submitted_key == exam.access_key.strip().upper():
        face_service.clear_failures(lock_key)
        session[_key_session_name(exam_id)] = True
        return jsonify({'success': True})

    face_service.record_failure(lock_key)
    return jsonify({'success': False, 'error': 'Invalid access key'}), 403


# ═══════════════════════════════════════════════════════════════════════
# Socket.IO
# Every handler acts on a StudentExam id supplied by the client, so each one
# must first confirm the connected user owns that attempt — otherwise anyone
# could pile violations onto another student or recalibrate their session.
# ═══════════════════════════════════════════════════════════════════════

def _owned_active_attempt(student_exam_id):
    if not current_user.is_authenticated:
        return None
    try:
        student_exam_id = int(student_exam_id)
    except (TypeError, ValueError):
        return None
    attempt = StudentExam.query.get(student_exam_id)
    if not attempt or attempt.student_id != current_user.id or attempt.completed:
        return None
    if not attempt_device.is_current(attempt):
        return None     # the attempt moved to another device
    return attempt


@socketio.on('join_exam')
def handle_join_exam(data):
    data = data or {}
    attempt = _owned_active_attempt(data.get('student_exam_id') or data.get('studentExamId'))
    if not attempt:
        return
    join_room(exam_room(attempt.exam_id))
    join_room(attempt_room(attempt.id))


@socketio.on('join_live')
def handle_join_live(data):
    """A staff live-console page subscribes to pushes for one exam."""
    if not current_user.is_authenticated or current_user.role not in ('faculty', 'admin'):
        return
    try:
        exam = Exam.query.get(int((data or {}).get('exam_id')))
    except (TypeError, ValueError):
        return
    if exam and _staff_can_access(exam):
        join_room(live_console.live_room(exam.id))
        emit('live_joined', {'exam_id': exam.id})


@socketio.on('calibrationBinary')
def handle_calibration_binary(data):
    try:
        data = data or {}
        frame_buffer = data.get('frame')
        student_exam = _owned_active_attempt(data.get('studentExamId'))
        if not frame_buffer or not student_exam:
            return
        cfg = vision_config(student_exam, student_exam.exam)
        db.session.commit()                 # hold no database connection while the worker runs
        ok, start_objects, face = vision_pool.get_pool().calibrate(cfg, bytes(frame_buffer))
        if ok:
            student_exam = StudentExam.query.get(student_exam.id)
            student_exam.calibration_completed = True
            if face.get('state'):
                import json
                student_exam.calibration_state = json.dumps(face['state'])
                cfg['calibration'] = face['state']      # the cached config, for a worker restart
            _calibration_identity(student_exam, cfg, face, bytes(frame_buffer))
            if start_objects:
                # Logged for the teacher; not a violation and not in the integrity score
                db.session.add(ActivityLog(
                    student_exam_id=student_exam.id, activity_type='object_at_start', severity='low',
                    description=('Already in view at calibration and treated as background: '
                                 + ', '.join(sorted(set(k.replace('_', ' ') for k in start_objects))))))
            db.session.commit()
            emit('calibration_result', {'success': True, 'message': 'Calibrated!',
                                        'start_objects': start_objects})
        else:
            emit('calibration_result', {'success': False, 'message': 'Face error'})
    except Exception:
        log.exception('Calibration failed')


def _calibration_identity(student_exam, cfg, face, frame_bytes):
    """The first calibration's face is kept as the attempt's reference. A
    later calibration (the page was reloaded, or a new device) by someone
    else is flagged at once: that is when a stand-in would take over."""
    from backend.services import identity_watch
    from backend.services.proctor_vision.openvino_vision import IDENTITY_MISMATCH
    if face.get('ref') and student_exam.face_ref is None:
        student_exam.face_ref = face['ref']
        cfg['face_ref'] = face['ref']          # the cached config, for a worker restart
        return
    sim = face.get('sim')
    if sim is None or sim >= IDENTITY_MISMATCH or not cfg['rules'].get('identity_check', True):
        return
    exam = student_exam.exam
    evidence = save_evidence(student_exam, exam, frame_bytes, 'face_mismatch')
    payload = _record_flag(student_exam, exam, 'face_mismatch',
                           f'A different person calibrated the camera after the start (similarity {sim:.2f})',
                           evidence=evidence, severity='high')
    identity_watch.note_flag(student_exam.id)
    payload['message'] = IDENTITY_MESSAGE + ' This has been reported to your invigilator.'
    emit('proctor_result', payload)


def _record_flag(student_exam, exam, violation_type, message, evidence=None, severity='medium'):
    """Store one proctoring flag, apply the exam's auto-submit rule and tell
    the staff pages. Returns the proctor_result payload for the student."""
    from backend.services import proctor_rules
    student_exam.total_violations = (student_exam.total_violations or 0) + 1
    log_proctor_event(student_exam.id, violation_type, severity, message, evidence_path=evidence)
    case = proctor_rules.VIOLATION_CASE.get(violation_type, violation_type)
    counted, limit, reached = proctor_rules.after_flag(student_exam, exam, case)
    db.session.commit()
    live_console.changed(exam.id, student_exam.id, violation_type)
    return {
        'success': False,
        'message': message,
        'violation': violation_type,
        'count': student_exam.total_violations,
        'total_violations': student_exam.total_violations,
        'counted': counted,
        'limit': limit,
        'terminated': bool(reached),
    }


IDENTITY_MESSAGE = 'The face at the camera does not match the registered student.'


def _check_identity(student_exam, cfg, descriptor_raw, frame_bytes):
    """In-exam identity, on every frame that carries a face fingerprint
    (services/identity_watch.py). Emits its own result when it flags."""
    from backend.services import identity_watch
    if descriptor_raw is None or not cfg['rules'].get('identity_check', True) \
            or not cfg['rules'].get('camera_enabled', True):
        return None
    verdict = identity_watch.observe(student_exam.id, cfg['student_id'],
                                     identity_watch.parse_descriptor(descriptor_raw))
    if not verdict or not verdict['flag']:
        return verdict
    exam = student_exam.exam
    evidence = save_evidence(student_exam, exam, frame_bytes, 'face_mismatch')
    payload = _record_flag(student_exam, exam, 'face_mismatch',
                           f"{IDENTITY_MESSAGE} (distance {verdict['distance']:.2f} in 2 of 3 checks)",
                           evidence=evidence, severity='high')
    payload['message'] = IDENTITY_MESSAGE + ' This has been reported to your invigilator.'
    emit('proctor_result', payload)
    return verdict


@socketio.on('frameBinary')
def handle_frame_binary(data):
    try:
        data = data or {}
        frame_buffer = data.get('frame')
        student_exam = _owned_active_attempt(data.get('studentExamId'))
        if not frame_buffer or not student_exam: return
        student_exam_id = student_exam.id

        # Every frame gets one reply. next_ms tells the page when to send the
        # next one: the check interval stretches when the server is busy
        # (vision_pool.frame_interval), so the page sends no more than is used.
        current_time = time.time()
        interval = vision_pool.get_pool().frame_interval(FRAME_INTERVAL_SEC)
        normal_next_ms = int(interval * 1000) + 200
        if _quick_next.get(student_exam_id):
            # The last check saw something phone-like but not for sure: this
            # one is wanted sooner, to confirm or clear it
            interval = min(interval, QUICK_FRAME_SEC)
        next_ms = int(interval * 1000) + 200     # a little slack for clocks and the network
        waited = current_time - _last_frame_processed.get(student_exam_id, 0)
        # 15% tolerance: the interval is re-measured all the time, so a page
        # that followed the last next_ms can be a little early; that frame is
        # as good as one on time.
        if waited < interval * 0.85:
            # Too early: never decoded. Say when the next one is welcome.
            # (+300 ms so the next one is not again a hair too early)
            emit('proctor_result', {'success': True, 'skipped': True,
                                    'next_ms': max(500, int((interval - waited) * 1000) + 300)})
            return
        _last_frame_processed[student_exam_id] = current_time

        frame_bytes = bytes(frame_buffer)
        exam_id = student_exam.exam_id
        if student_exam.paused_at is not None:
            # paused by staff: no flags while the clock is stopped
            live_console.maybe_store_thumb(student_exam_id, frame_bytes)
            emit('proctor_result', {'success': True, 'skipped': True, 'next_ms': next_ms})
            return

        cfg = vision_config(student_exam, student_exam.exam)
        identity = _check_identity(student_exam, cfg, data.get('face'), frame_bytes)

        want_thumb = live_console.thumb_due(student_exam_id)
        db.session.commit()              # hold no database connection while the worker runs
        result = vision_pool.get_pool().check_frame(cfg, frame_bytes, thumb=want_thumb)
        if result is None:
            # still analysing this student's last frame, or this one waited too
            # long behind everyone else's: skipped, not judged late
            emit('proctor_result', {'success': True, 'skipped': True, 'next_ms': next_ms})
            return
        status, details = result
        if details.pop('suspect', False):
            _quick_next[student_exam_id] = True
            next_ms = int(QUICK_FRAME_SEC * 1000) + 200
        else:
            _quick_next.pop(student_exam_id, None)
            next_ms = normal_next_ms
        thumb = details.pop('thumb', None)
        if thumb:
            live_console.store_thumb(student_exam_id, thumb, exam_id)

        if status in ("WARNING", "TERMINATE"):
            student_exam = StudentExam.query.get(student_exam_id)
            if not student_exam or student_exam.completed:
                return
            vtype = details.get('violation_type', 'unknown')
            reason = details.get('reason') or details.get('message') or vtype.replace('_', ' ')
            severity = 'medium'
            if vtype == 'face_mismatch':
                from backend.services import identity_watch
                if identity_watch.recently_flagged(student_exam_id):
                    # the browser's check already reported it: not twice
                    emit('proctor_result', {'success': True, 'next_ms': next_ms})
                    return
                identity_watch.note_flag(student_exam_id)
                severity = 'high'
            payload = _record_flag(student_exam, student_exam.exam, vtype, reason,
                                   evidence=details.get('evidence_path'), severity=severity)
            if vtype == 'face_mismatch':
                payload['message'] = IDENTITY_MESSAGE + ' This has been reported to your invigilator.'
            payload['next_ms'] = next_ms
            emit('proctor_result', payload)
        else:
            emit('proctor_result', {'success': True, 'next_ms': next_ms,
                                    'faces': details.get('faces_detected'),
                                    'identity': (identity or {}).get('match')})

    except Exception:
        log.exception('Frame processing failed')

@socketio.on('heartbeat')
def handle_heartbeat(data):
    attempt = _owned_active_attempt((data or {}).get('studentExamId'))
    if attempt:
        _heartbeat_registry[attempt.id] = time.time()
        emit('heartbeat_ack', {'timestamp': time.time()})


@socketio.on('audioLevel')
def handle_audio_level(data):
    """Speech features from the exam page (services/voice_judge.py).

    Only four numbers per 2 seconds arrive, never audio. Talking is flagged
    when it lasts, with the current camera snapshot as evidence.
    """
    from backend.services import voice_judge
    try:
        data = data or {}
        student_exam = _owned_active_attempt(data.get('studentExamId'))
        if not student_exam or student_exam.paused_at is not None:
            return
        exam = student_exam.exam
        settings = exam.get_proctor_settings()
        if not settings.get('voice_detection'):
            return
        features = voice_judge.parse(data)
        if features is None:
            return
        if not voice_judge.observe(student_exam.id, features, settings.get('sensitivity', 'low')):
            return

        evidence = None
        thumb = live_console.get_thumb(student_exam.id)
        if thumb:
            evidence = save_evidence(student_exam, exam, thumb[1], 'voice_detected')

        payload = _record_flag(student_exam, exam, 'voice_detected',
                               'Sustained talking detected (no audio recorded)', evidence=evidence)
        payload['message'] = 'Talking was picked up by your microphone. Please stay quiet.'
        emit('proctor_result', payload)
    except Exception:
        log.exception('Voice check failed')
