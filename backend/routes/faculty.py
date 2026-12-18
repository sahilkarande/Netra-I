import os
import csv
import io
import json
import pandas as pd
from backend.services import notifications
import shutil
import traceback
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file, current_app, session, abort
from functools import wraps
from flask_login import login_required, current_user
from sqlalchemy import func
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash

from backend.database import db
from backend.services.time_service import utc_to_local
from backend.models import User, Exam, Question, StudentExam, StudentAnswer, ExamViolation, QuestionReport
from backend.services.pdf_generator import generate_batch_report_pdf
from backend.services.proctor_service import PROCTOR_INSTANCES, _heartbeat_registry, _last_frame_processed
from backend.services.exam_service import assign_shuffle, finalize_overdue_attempts
from backend.services import face_service
from backend.socket_io import socketio
from backend.services import account_service

faculty_bp = Blueprint('faculty', __name__)

STAFF_ROLES = ('faculty', 'admin')


def _is_staff():
    return current_user.is_authenticated and current_user.role in STAFF_ROLES


def staff_required(view):
    """Faculty/admin only. Every faculty route carries this, so a missing role
    check inside a view can never hand a student staff powers."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_staff():
            wants_json = (request.is_json
                          or request.accept_mimetypes.best == 'application/json'
                          or request.path.startswith('/api/'))
            if wants_json or request.method != 'GET':
                return jsonify({"success": False, "error": "Access denied"}), 403
            flash('Access denied', 'error')
            return redirect(url_for('auth.index'))
        return view(*args, **kwargs)
    return wrapped


def _get_faculty_exams():
    """Retrieve exams accessible to current faculty (own exams + same course/department exams) or all if admin"""
    if not _is_staff():
        return []
    if current_user.role == 'admin':
        return Exam.query.order_by(Exam.created_at.desc()).all()
    user_course = current_user.course or current_user.department
    if user_course:
        return Exam.query.join(User, Exam.creator_id == User.id).filter(
            db.or_(
                Exam.creator_id == current_user.id,
                User.course == user_course,
                User.department == user_course
            )
        ).order_by(Exam.created_at.desc()).all()
    return Exam.query.filter_by(creator_id=current_user.id).order_by(Exam.created_at.desc()).all()

def _faculty_can_access_exam(exam):
    """Check if current user can access/manage the exam"""
    # Students carry course/department too, so the department match below must
    # never be reached for them.
    if not exam or not _is_staff():
        return False
    if current_user.role == 'admin':
        return True
    if exam.creator_id == current_user.id:
        return True
    user_course = current_user.course or current_user.department
    if user_course and exam.creator:
        creator_course = exam.creator.course or exam.creator.department
        if creator_course and creator_course == user_course:
            return True
    return False

def _managed_student_or_404(student_id):
    """The student, if the current staff member may manage them; else 404.

    404 rather than 403 so other departments' student IDs cannot be probed.
    """
    student = User.query.get(student_id)
    if not account_service.can_manage_student(current_user, student):
        abort(404)
    return student


def _faculty_can_access_student(student_id):
    """Check if faculty or course faculty created an exam that this student has taken"""
    accessible_exams = _get_faculty_exams()
    accessible_ids = [e.id for e in accessible_exams]
    if not accessible_ids:
        return False
    return db.session.query(StudentExam).filter(
        StudentExam.exam_id.in_(accessible_ids),
        StudentExam.student_id == student_id
    ).first() is not None

@faculty_bp.route('/faculty/dashboard')
@login_required
@staff_required
def faculty_dashboard():
    if current_user.role != 'faculty' and current_user.role != 'admin':
        return redirect(url_for('auth.index'))
    
    exams = _get_faculty_exams()
    
    exam_ids = [e.id for e in exams]
    finalize_overdue_attempts(exam_ids=exam_ids)
    
    # Calculate statistics for the dashboard
    total_attempts = StudentExam.query.filter(StudentExam.exam_id.in_(exam_ids)).count() if exam_ids else 0
    unique_students = db.session.query(func.count(func.distinct(StudentExam.student_id))).filter(StudentExam.exam_id.in_(exam_ids)).scalar() or 0
    
    submitted_exams = StudentExam.query.filter(
        StudentExam.exam_id.in_(exam_ids), 
        db.or_(StudentExam.status.in_(['submitted', 'completed']), StudentExam.completed == True)
    ).all() if exam_ids else []
    if submitted_exams:
        avg_class_score = round(sum(se.percentage or 0 for se in submitted_exams) / len(submitted_exams), 1)
        passed_count = sum(1 for se in submitted_exams if se.passed)
        pass_rate = round((passed_count / len(submitted_exams)) * 100, 1)
    else:
        avg_class_score = 0
        pass_rate = 0
        
    results_visible_count = sum(1 for e in exams if e.results_published)
    leaderboard_visible_count = sum(1 for e in exams if e.show_leaderboard)
    visibility = _visibility_state(exams)
    
    # Latest submissions (finished attempts only — the list is labelled as such)
    recent_activities = (StudentExam.query
                         .filter(StudentExam.exam_id.in_(exam_ids),
                                 StudentExam.submitted_at.isnot(None))
                         .order_by(StudentExam.submitted_at.desc())
                         .limit(8).all()) if exam_ids else []

    from backend.services import dashboard_service
    exam_rows = dashboard_service.exam_rows(exams)

    return render_template('faculty/dashboard.html',
                         exams=exams,
                         exam_rows=exam_rows,
                         attention=dashboard_service.attention_items(exam_rows),
                         score_bands=dashboard_service.score_distribution(exam_ids),
                         active_count=sum(1 for r in exam_rows if r['status'] in ('live', 'open')),
                         scheduled_count=sum(1 for r in exam_rows if r['status'] == 'scheduled'),
                         submitted_count=len(submitted_exams),
                         total_attempts=total_attempts,
                         unique_students=unique_students,
                         avg_class_score=avg_class_score,
                         pass_rate=pass_rate,
                         results_visible_count=results_visible_count,
                         leaderboard_visible_count=leaderboard_visible_count,
                         visibility=visibility,
                         recent_activities=recent_activities)

def _parse_bool(value, default=False):
    """Accept true/false, 1/0, "on"/"off", "yes"/"no" from JSON or form posts."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _visibility_state(exams):
    """Summary of the current toggles, used to keep the dashboard UI in sync.

    With no exams yet the toggles still mean something: they show the faculty's
    saved defaults, which every exam they create will inherit.
    """
    total = len(exams)
    leaderboard_on = sum(1 for e in exams if e.show_leaderboard)
    results_on = sum(1 for e in exams if e.results_published)

    if total == 0:
        return {
            "total_exams": 0,
            "leaderboard_on": 0,
            "results_on": 0,
            "leaderboard_enabled": bool(getattr(current_user, 'default_show_leaderboard', True)),
            "results_enabled": bool(getattr(current_user, 'default_results_published', False)),
            "is_default_only": True,
        }

    return {
        "total_exams": total,
        "leaderboard_on": leaderboard_on,
        "results_on": results_on,
        "leaderboard_enabled": leaderboard_on == total,
        "results_enabled": results_on == total,
        "is_default_only": False,
    }


@faculty_bp.route('/faculty/visibility-state')
@login_required
@staff_required
def faculty_visibility_state():
    """Current results / leaderboard visibility for this faculty's exams."""
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    state = _visibility_state(_get_faculty_exams())
    state["success"] = True
    return jsonify(state)


@faculty_bp.route('/faculty/set_leaderboard', methods=['POST'])
@login_required
@staff_required
def faculty_set_leaderboard():
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    data = request.get_json(silent=True) or request.form
    exam_id = data.get('exam_id')
    raw = data.get('enabled') if 'enabled' in data else data.get('show_leaderboard')
    enabled = _parse_bool(raw)

    if exam_id:
        exam = Exam.query.get(exam_id)
        if not exam or not _faculty_can_access_exam(exam):
            return jsonify({"success": False, "message": "Exam not found"}), 404
        exam.show_leaderboard = enabled
        updated = 1
    else:
        exams = _get_faculty_exams()
        for e in exams:
            e.show_leaderboard = enabled
        updated = len(exams)
        # Remember it as this faculty's default for exams created later
        current_user.default_show_leaderboard = enabled

    db.session.commit()

    state = _visibility_state(_get_faculty_exams())
    state.update({
        "success": True,
        "enabled": enabled,
        "updated": updated,
        "message": (
            ("Saved — the leaderboard will be open on exams you create" if enabled
             else "Saved — the leaderboard will stay closed on exams you create")
            if updated == 0 and not exam_id else
            (f"Leaderboard opened for {updated} exam(s)" if enabled
             else f"Leaderboard closed for {updated} exam(s)")
        )
    })
    return jsonify(state)


@faculty_bp.route('/faculty/set_results_visibility', methods=['POST'])
@login_required
@staff_required
def faculty_set_results_visibility():
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    data = request.get_json(silent=True) or request.form
    exam_id = data.get('exam_id')
    if 'visible' in data:
        raw = data.get('visible')
    elif 'enabled' in data:
        raw = data.get('enabled')
    else:
        raw = data.get('show_results')
    visible = _parse_bool(raw)

    def _apply(exam):
        if visible and not exam.results_published:
            notifications.results_published(exam)
        exam.results_published = visible
        exam.results_published_at = datetime.utcnow() if visible else None
        exam.results_published_by = current_user.id if visible else None

    def _unmarked(exam):
        """Written answers still to mark; such an exam is not published."""
        if not visible or not any(q.is_written for q in exam.questions):
            return 0
        return _to_mark(StudentExam.query.filter(
            StudentExam.exam_id == exam.id,
            db.or_(StudentExam.completed == True, StudentExam.status.in_(FINISHED)),  # noqa: E712
        ).all())

    held = 0
    if exam_id:
        exam = Exam.query.get(exam_id)
        if not exam or not _faculty_can_access_exam(exam):
            return jsonify({"success": False, "message": "Exam not found"}), 404
        waiting = _unmarked(exam)
        if waiting:
            return jsonify({"success": False,
                            "message": f"{waiting} written answer{'s' if waiting != 1 else ''} still need "
                                       "marking. Mark them first, then publish."}), 409
        _apply(exam)
        updated = 1
    else:
        exams = _get_faculty_exams()
        updated = 0
        for e in exams:
            if _unmarked(e):
                held += 1
                continue
            _apply(e)
            updated += 1
        current_user.default_results_published = visible

    db.session.commit()

    state = _visibility_state(_get_faculty_exams())
    state.update({
        "success": True,
        "enabled": visible,
        "updated": updated,
        "message": (
            ("Saved — results will be published on exams you create" if visible
             else "Saved — results will stay hidden on exams you create")
            if updated == 0 and not exam_id else
            (f"Results published for {updated} exam(s)" if visible
             else f"Results hidden for {updated} exam(s)")
        ) + (f". {held} exam(s) with unmarked written answers were left unpublished." if held else '')
    })
    return jsonify(state)


def _bank_setup_from_form(form):
    """New exams are question-bank exams while protected exams are on: faculty set the paper's
    rules and contributors here and never upload questions. Returns (setup or None, errors)."""
    from backend.services import question_bank, secure_exams
    if not secure_exams.enabled():
        return None, []
    mode = form.get('bank_mode') or 'per_student'
    errors = [] if mode in Exam.BANK_MODES else ['Choose a different paper per student or the same paper for all.']
    rows = [{'section': s_, 'difficulty': d, 'count': c, 'points': p}
            for s_, d, c, p in zip(form.getlist('rule_section'), form.getlist('rule_difficulty'),
                                   form.getlist('rule_count'), form.getlist('rule_points'))]
    rules, rule_errors = question_bank.normalise_rules(rows)
    ids = {int(i) for i in form.getlist('contributor_id') if str(i).isdigit()}
    people = User.query.filter(User.id.in_(ids or [0]), User.role == 'contributor').all()
    return {'mode': mode, 'rules': rules, 'contributors': people}, errors + rule_errors


def _apply_bank_setup(exam, setup):
    """Make a just-flushed exam a question-bank exam with these rules and contributors."""
    from backend.models import ExamContributor
    exam.bank_mode = setup['mode']
    exam.bank_rules = json.dumps(setup['rules'])
    for person in setup['contributors']:
        db.session.add(ExamContributor(exam_id=exam.id, user_id=person.id))


def _contributor_choices():
    from backend.services import secure_exams
    if not secure_exams.enabled():
        return None
    return User.query.filter_by(role='contributor').order_by(User.full_name).all()


@faculty_bp.route('/faculty/exam/create', methods=['GET', 'POST'])
@login_required
@staff_required
def create_exam():
    """Create a single exam.

    All field handling lives in :mod:`backend.services.exam_builder` so the
    batch path below applies exactly the same rules.
    """
    if current_user.role not in ('faculty', 'admin'):
        return redirect(url_for('auth.index'))

    from backend.services import exam_builder

    if request.method == 'POST':
        errors, new_exam = exam_builder.build_exam(request.form, current_user)
        bank, bank_errors = _bank_setup_from_form(request.form)
        errors = (errors or []) + bank_errors

        if errors:
            for message in errors:
                flash(message, 'error')
            # Hand the submitted values back so nothing typed is lost.
            return render_template('faculty/create_exam.html', form=request.form,
                                   **_proctor_form_context(request.form)), 400

        try:
            db.session.add(new_exam)
            db.session.flush()
            if bank:
                _apply_bank_setup(new_exam, bank)
            notifications.exam_created(new_exam, current_user)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            current_app.logger.exception('create_exam failed')
            flash('Could not create the exam. Please try again.', 'error')
            return render_template('faculty/create_exam.html', form=request.form,
                                   **_proctor_form_context(request.form)), 500

        summary = exam_builder.summarise(new_exam)
        key_note = (f" Access key: {summary['access_key']}."
                    if summary['access_key'] else '')
        if bank:
            who = len(bank['contributors'])
            flash(f"Exam \"{new_exam.title}\" created.{key_note} "
                  + (f"{who} contributor{'s' if who != 1 else ''} can now add questions to its bank."
                     if who else 'Invite contributors to fill its question bank.'), 'success')
            return redirect(url_for('faculty.view_exam', exam_id=new_exam.id) + '#bank-title')
        flash(f"Exam \"{new_exam.title}\" created.{key_note} Now add questions.", 'success')
        return redirect(url_for('faculty.upload_questions', exam_id=new_exam.id))

    return render_template('faculty/create_exam.html', form={}, **_proctor_form_context({}))


def _standard_proctor_settings():
    from backend.services import proctor_rules
    settings = dict(Exam.PROCTOR_DEFAULTS)
    settings.update(sensitivity='medium', object_detection=True, head_pose=False)
    return proctor_rules.normalise(settings)


def _saved_proctor_defaults(user):
    from backend.services import proctor_rules
    try:
        saved = json.loads(user.proctor_defaults or '') if user.proctor_defaults else None
    except (ValueError, TypeError):
        saved = None
    if not isinstance(saved, dict):
        return None
    merged = _standard_proctor_settings()
    merged.update(saved)
    return proctor_rules.normalise(merged)


def _proctor_form_context(form):
    """Starting values for the proctoring panel: what was just submitted (on a
    validation error), else this faculty's saved defaults, else the standard."""
    from backend.services import proctor_rules
    start = None
    raw = form.get('proctor_settings_json') if form else None
    if raw:
        try:
            start = json.loads(raw)
        except (ValueError, TypeError):
            start = None
    saved = _saved_proctor_defaults(current_user)
    standard = _standard_proctor_settings()
    if not isinstance(start, dict):
        start = saved or standard
    return {'proctor_start': start, 'proctor_standard': standard,
            'proctor_has_saved': saved is not None, 'proctor_cases': proctor_rules.CASES,
            'bank_contributors': _contributor_choices(),
            'proctor_limits': {'warnings': (proctor_rules.WARNINGS_MIN, proctor_rules.WARNINGS_MAX),
                               'tabs': (proctor_rules.TABS_MIN, proctor_rules.TABS_MAX)}}


@faculty_bp.route('/api/faculty/proctor-defaults', methods=['POST', 'DELETE'])
@login_required
@staff_required
def save_proctor_defaults():
    """Save (POST) or clear (DELETE) this faculty's default proctoring settings."""
    from backend.services import proctor_rules
    if request.method == 'DELETE':
        current_user.proctor_defaults = None
        db.session.commit()
        return jsonify({'success': True, 'settings': _standard_proctor_settings()})
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Send the settings as JSON.'}), 400
    errors = proctor_rules.range_errors(data)
    if errors:
        return jsonify({'success': False, 'error': ' '.join(errors)}), 400
    from backend.services.exam_builder import build_proctor_settings
    settings = build_proctor_settings({'proctor_settings_json': json.dumps(data)})
    current_user.proctor_defaults = json.dumps(settings)
    db.session.commit()
    return jsonify({'success': True, 'settings': settings})


@faculty_bp.route('/faculty/import_students', methods=['POST'])
@login_required
@staff_required
def import_students():
    if current_user.role != 'faculty' and current_user.role != 'admin':
        flash('Access denied', 'error')
        return redirect(url_for('student.student_dashboard'))

    file = request.files.get('file')
    if not file or file.filename == '':
        flash('No file selected', 'error')
        return redirect(url_for('faculty.faculty_students'))

    filename = secure_filename(file.filename)
    ext = filename.rsplit('.', 1)[-1].lower()

    if ext not in ('csv', 'xlsx', 'xls', 'json'):
        flash('Invalid file format. Please upload CSV, Excel, or JSON file.', 'error')
        return redirect(url_for('faculty.faculty_students'))

    try:
        if ext == 'csv':
            try:
                df = pd.read_csv(file, encoding='utf-8', dtype=str)
            except UnicodeDecodeError:
                file.stream.seek(0)
                df = pd.read_csv(file, encoding='utf-8-sig', dtype=str)
        elif ext in ('xlsx', 'xls'):
            df = pd.read_excel(file, dtype=str)
        elif ext == 'json':
            data = json.load(file)
            if not isinstance(data, list):
                flash('JSON must be an array of student objects.', 'error')
                return redirect(url_for('faculty.faculty_students'))
            df = pd.DataFrame(data, dtype=str)

        if df.empty:
            flash('The file is empty or has no data rows.', 'error')
            return redirect(url_for('faculty.faculty_students'))

        df.columns = df.columns.str.strip().str.lower().str.replace(' ', '_')
        added, skipped = 0, 0
        credentials = []
        errors = []

        def clean_string(value):
            if pd.isna(value) or value == '': return ''
            return str(value).strip()

        exam_id = request.args.get('exam_id', type=int)
        exam = Exam.query.get(exam_id) if exam_id else None
        if exam and not _faculty_can_access_exam(exam):
            flash('You cannot enrol students into that exam.', 'error')
            return redirect(url_for('faculty.faculty_students'))

        for index, row in df.iterrows():
            try:
                email = clean_string(row.get('email')).lower()
                if not email:
                    errors.append(f"Row {index + 2}: Missing required email")
                    skipped += 1
                    continue

                existing = User.query.filter_by(email=email).first()
                if existing:
                    errors.append(f"Row {index + 2}: {email} is already registered")
                    skipped += 1
                    continue

                prn_raw = clean_string(row.get('prn_number'))
                prn_clean = prn_raw.replace('.', '').replace(' ', '') if prn_raw else ''

                # A password from the file is the faculty's choice; otherwise a
                # random one per student, never a shared default.
                password = clean_string(row.get('password'))
                generated = not password
                if generated:
                    password = account_service.generate_temp_password()
                hashed_pw = generate_password_hash(password)

                student = User(
                    username=clean_string(row.get('username')) or email.split('@')[0],
                    email=email,
                    full_name=clean_string(row.get('full_name')),
                    # Blank PRN/roll must be NULL: PRN is unique, and '' would
                    # collide with the next student who also has none.
                    prn_number=prn_clean or None,
                    roll_id=clean_string(row.get('roll_id')) or None,
                    batch=clean_string(row.get('batch')) or None,
                    department=clean_string(row.get('department')) or None,
                    course=clean_string(row.get('course')) or None,
                    phone=clean_string(row.get('phone')) or None,
                    password_hash=hashed_pw,
                    role='student',
                    is_verified=True,
                    created_by=current_user.id,
                )
                db.session.add(student)
                db.session.commit()

                if generated:
                    credentials.append({
                        'full_name': student.full_name, 'username': student.username,
                        'prn_number': student.prn_number, 'email': student.email,
                        'temporary_password': password,
                    })

                if exam:
                    student_exam = StudentExam(student_id=student.id, exam_id=exam.id)
                    db.session.add(student_exam)
                    db.session.commit()
                    assign_shuffle(student_exam)

                added += 1
            except Exception as e:
                current_app.logger.warning("import row %s failed: %s", index + 2, e)
                errors.append(f"Row {index + 2}: could not be imported")
                skipped += 1
                db.session.rollback()

        db.session.commit()
        flash(f"{added} student{'s' if added != 1 else ''} added"
              + (f", {skipped} skipped" if skipped else '') + '.', 'success' if added else 'warning')
        if errors:
            shown = errors[:6]
            more = f' (+{len(errors) - len(shown)} more)' if len(errors) > len(shown) else ''
            flash('Skipped: ' + '; '.join(shown) + more, 'warning')
        if credentials:
            _stash_credentials(credentials)
            flash(f"{len(credentials)} student(s) were given a random temporary password. "
                  "Download the credentials sheet now — it can only be downloaded once.", 'warning')
        return redirect(url_for('faculty.faculty_students'))

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('import_students failed')
        flash("Could not read the file. Check it is a valid CSV, Excel or JSON file.", 'error')
        return redirect(url_for('faculty.faculty_students'))

@faculty_bp.route('/faculty/exam/<int:exam_id>/delete', methods=['POST'])
@login_required
@staff_required
def delete_exam(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))

    # Archive first (audit P2-10): if the archive can't be written, nothing is deleted
    from backend.services import retention
    try:
        retention.archive_exam(exam, current_user)
    except OSError:
        current_app.logger.exception('Could not archive exam %s; not deleting it', exam.id)
        flash('The exam could not be deleted because its backup copy could not be saved. '
              'Please tell your administrator.', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))

    title = exam.title
    db.session.delete(exam)
    db.session.commit()
    flash(f'"{title}" deleted. An administrator can restore it within '
          f'{retention.archive_days()} days.', 'success')
    return redirect(url_for('faculty.faculty_dashboard'))

@faculty_bp.route('/faculty/exam/<int:exam_id>/upload', methods=['GET', 'POST'])
@login_required
@staff_required
def upload_questions(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return redirect(url_for('faculty.faculty_dashboard'))
    from backend.services import secure_exams
    refusal = secure_exams.edit_refusal(exam)
    if refusal:
        flash(refusal, 'error')
        return redirect(url_for('faculty.view_exam', exam_id=exam.id))
        
    if request.method == 'POST':
        file = request.files.get('file')
        if not file:
            flash('No file selected', 'error')
            return redirect(request.url)
            
        from backend.services.question_splitter import validate_questions

        filename = secure_filename(file.filename or '').lower()
        questions, errors = validate_questions(filename, file.read())
        if not errors:
            errors = _prepare_sql_questions(questions)
        if errors:
            # All-or-nothing: a paper is never half-uploaded
            shown = errors[:8]
            more = f' (+{len(errors) - len(shown)} more)' if len(errors) > len(shown) else ''
            flash('Nothing was uploaded. Fix these rows and try again: '
                  + ' | '.join(shown) + more, 'error')
            return redirect(request.url)

        try:
            next_order = (db.session.query(func.max(Question.order_number))
                          .filter_by(exam_id=exam_id).scalar() or 0)
            for i, q in enumerate(questions, start=1):
                db.session.add(Question(
                    exam_id=exam_id,
                    question_text=q['question'],
                    option_a=q['option_a'],
                    option_b=q['option_b'],
                    option_c=q['option_c'],
                    option_d=q['option_d'],
                    correct_answer=q['correct_answer'],
                    section=q.get('section'),
                    question_type=q.get('type') or 'mcq',
                    accepted_answers=json.dumps(q['accepted']) if q.get('accepted') else None,
                    sql_spec=json.dumps(q['sql_spec']) if q.get('sql_spec') else None,
                    points=q['points'],
                    order_number=next_order + i,
                ))
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('upload_questions failed')
            flash('Could not save the questions. Please try again.', 'error')
            return redirect(request.url)

        flash(f'Successfully uploaded {len(questions)} questions!', 'success')
        return redirect(url_for('faculty.view_exam', exam_id=exam_id))

    return render_template('faculty/upload_questions.html', exam=exam)

def _prepare_sql_questions(questions):
    """Run each SQL question's correct query on its test cases and keep the
    expected results, as saving one in the editor does. Returns errors."""
    from backend.services import sql_judge, sql_pool
    errors = []
    for n, q in enumerate(questions, start=1):
        if q.get('type') != 'sql':
            continue
        try:
            spec, problems = sql_judge.prepare(q['sql_spec'], sql_pool.run)
        except RuntimeError as exc:
            return [f'The SQL checker is not available right now ({exc}). Try again.']
        if problems:
            errors.extend(f'Question {n}: {p}' for p in problems)
        q['sql_spec'] = spec
    return errors


@faculty_bp.route('/faculty/exam/<int:exam_id>')
@login_required
@staff_required
def view_exam(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return redirect(url_for('faculty.faculty_dashboard'))
    if exam.is_practical:
        # Practical exams have their own workspace, apart from the MCQ pages
        return redirect(url_for('practical.practical_workspace', exam_id=exam.id))
    finalize_overdue_attempts(exam_ids=[exam.id])

    from backend.services.dashboard_service import exam_status, STATUS_LABELS

    # Students this staff member manages, for the "who can sit it" picker
    all_students = account_service.scoped_students_query(current_user).order_by(User.full_name).all()
    all_batches = sorted({s.batch for s in all_students if s.batch})
    student_ids = {s.id for s in all_students}

    student_exam_map = {se.student_id: se for se in exam.student_exams}

    # Which of this staff member's other open exams each student is already
    # picked for (helps split a hall into sets). Other departments' exam titles
    # are not shown.
    accessible_ids = [e.id for e in _get_faculty_exams() if e.id != exam_id]
    other_exam_map = {}
    if accessible_ids:
        rows = db.session.query(StudentExam.student_id, Exam.title).join(Exam).filter(
            StudentExam.exam_id.in_(accessible_ids),
            Exam.status == 'active',
            Exam.force_ended == False  # noqa: E712
        ).all()
        for sid, title in rows:
            if sid in student_ids:
                other_exam_map.setdefault(sid, []).append(title)

    attempts = sorted(exam.student_exams,
                      key=lambda se: (se.status != 'started', -(se.started_at or datetime.min).timestamp()
                                      if se.started_at else 0))
    in_progress = sum(1 for se in attempts if se.status == 'started')
    status = exam_status(exam, in_progress)
    allowed_ids = {sid for sid in (exam.allowed_students or '').split(',') if sid.strip()}

    from backend.services import integrity as integrity_service

    from backend.services import secure_exams
    protect_problem = (None if exam.is_protected or not secure_exams.enabled()
                       else secure_exams.protect_problem(exam))
    sealed_key = secure_exams.has_sealed_key(exam)
    return render_template('faculty/view_exam.html',
                           exam=exam,
                           bank=_bank_view(exam),
                           window_refusal=window_refusal(exam),
                           window_inputs={k: (utc_to_local(v).strftime('%Y-%m-%dT%H:%M') if v else '')
                                          for k, v in (('start', exam.start_time), ('end', exam.end_time))},
                           protect_problem=protect_problem,
                           sealed_key=sealed_key,
                           marks_pending=sealed_key and exam.marked_at is None,
                           attempts=attempts,
                           integrity=integrity_service.assess_many(attempts, exam),
                           in_progress=in_progress,
                           status=status,
                           status_label=STATUS_LABELS[status],
                           allowed_ids=allowed_ids,
                           all_students=all_students,
                           all_batches=all_batches,
                           student_exam_map=student_exam_map,
                           other_exam_map=other_exam_map)

def _bank_view(exam):
    """What the Question bank panel shows: tags and counts only, never a question."""
    from backend.models import ExamContributor
    from backend.services import question_bank, secure_exams
    if not secure_exams.enabled() and not exam.is_bank:
        return None
    counts = question_bank.tag_counts(exam) if exam.is_bank else {}
    invited = (User.query.join(ExamContributor, ExamContributor.user_id == User.id)
               .filter(ExamContributor.exam_id == exam.id).order_by(User.full_name).all())
    added = dict(db.session.query(Question.contributed_by, db.func.count(Question.id))
                 .filter(Question.exam_id == exam.id).group_by(Question.contributed_by))
    rules = exam.get_bank_rules()
    return {
        'can_start': not exam.is_bank and not exam.is_protected and not exam.questions
                     and not exam.is_practical,
        'editable': exam.is_bank and not exam.is_protected,
        'rules': [dict(r, available=counts.get((r['section'].lower(), r['difficulty']), 0)) for r in rules],
        'size': sum(counts.values()),
        'invited': [{'user': u, 'added': added.get(u.id, 0)} for u in invited],
        'choices': [u for u in User.query.filter_by(role='contributor').order_by(User.full_name)
                    if u.id not in {i.id for i in invited}],
        'problem': question_bank.bank_problem(exam) if exam.is_bank else None,
        'thin': exam.is_bank and exam.bank_mode == 'per_student' and bool(question_bank.thin_rules(exam)),
    }


def _bank_exam_or_redirect(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return None, redirect(url_for('faculty.faculty_dashboard'))
    return exam, redirect(url_for('faculty.view_exam', exam_id=exam.id) + '#bank-title')


@faculty_bp.route('/faculty/exam/<int:exam_id>/bank', methods=['POST'])
@login_required
@staff_required
def exam_bank(exam_id):
    """Turn on the sealed question bank, or save its mode and rules (STEP7_PLAN.md)."""
    from backend.services import question_bank, secure_exams
    exam, back = _bank_exam_or_redirect(exam_id)
    if exam is None:
        return back
    view = _bank_view(exam)
    mode = request.form.get('mode')
    if mode not in Exam.BANK_MODES:
        flash('Choose whether each student gets a different paper or everyone the same one.', 'error')
        return back
    if not exam.is_bank:
        if not (view and view['can_start']) or not secure_exams.enabled():
            flash('A question bank can be used only on a new exam with no questions yet.', 'error')
            return back
        exam.bank_mode = mode
        db.session.commit()
        flash('This exam now uses a sealed question bank. Set the rules and invite contributors.', 'success')
        return back
    if exam.is_protected:
        flash(secure_exams.edit_refusal(exam), 'error')
        return back
    rows = [{'section': s_, 'difficulty': d, 'count': c, 'points': p}
            for s_, d, c, p in zip(request.form.getlist('section'), request.form.getlist('difficulty'),
                                   request.form.getlist('count'), request.form.getlist('points'))]
    rules, errors = question_bank.normalise_rules(rows)
    if errors:
        for e in errors[:5]:
            flash(e, 'error')
        return back
    exam.bank_mode = mode
    exam.bank_rules = json.dumps(rules)
    db.session.commit()
    flash('Question bank rules saved.', 'success')
    return back


@faculty_bp.route('/faculty/exam/<int:exam_id>/bank/contributors', methods=['POST'])
@login_required
@staff_required
def exam_bank_contributors(exam_id):
    """Invite a question contributor to this exam's bank, or remove one."""
    from backend.models import ExamContributor
    exam, back = _bank_exam_or_redirect(exam_id)
    if exam is None:
        return back
    if not exam.is_bank or exam.is_protected:
        flash('Contributors can be changed only while the question bank is open.', 'error')
        return back
    user = db.session.get(User, request.form.get('user_id', type=int) or 0)
    if not user or user.role != 'contributor':
        flash('Choose a question contributor.', 'error')
        return back
    row = ExamContributor.query.filter_by(exam_id=exam.id, user_id=user.id).first()
    if request.form.get('action') == 'remove':
        if row:
            db.session.delete(row)
            db.session.commit()
        flash(f'{user.full_name or user.username} can no longer add questions. Questions already added stay in the bank.', 'success')
    elif not row:
        db.session.add(ExamContributor(exam_id=exam.id, user_id=user.id))
        db.session.commit()
        flash(f'{user.full_name or user.username} can now add questions to this exam.', 'success')
    return back


@faculty_bp.route('/faculty/exam/<int:exam_id>/protect', methods=['POST'])
@login_required
@staff_required
def protect_exam(exam_id):
    """Seal the paper so only the ESO can release it in the exam window (STEP2_PLAN.md)."""
    from backend.services import secure_exams
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
    try:
        secure_exams.protect(exam, current_user)
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    else:
        current_app.logger.info('%s protected exam %s', current_user.username, exam.id)
        flash('The paper is protected. Only the exam security officer can release it, '
              'during the exam window.', 'success')
    return redirect(url_for('faculty.view_exam', exam_id=exam.id))


@faculty_bp.route('/faculty/exam/<int:exam_id>/analytics')
@login_required
@staff_required
def exam_analytics(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return redirect(url_for('faculty.faculty_dashboard'))
    finalize_overdue_attempts(exam_ids=[exam.id])

    from backend.services.dashboard_service import band_counts
    from backend.services import integrity as integrity_service

    student_exams = StudentExam.query.filter_by(exam_id=exam_id).all()
    finished = [se for se in student_exams
                if se.completed or se.status in ('submitted', 'completed', 'force_ended')]
    scored = [se for se in finished if not se.is_invalidated]
    passed = sum(1 for se in scored if se.passed)
    failed = len(scored) - passed
    avg_score = (sum(se.percentage or 0 for se in scored) / len(scored)) if scored else 0
    timed = [se.time_taken_minutes for se in scored if se.time_taken_minutes is not None]
    avg_time = (sum(timed) / len(timed)) if timed else None

    # Flagged = integrity Medium or Low (services/integrity.py)
    integrity = integrity_service.assess_many(student_exams, exam)
    flagged_exams = [se for se in student_exams if integrity[se.id].needs_review]
    needs_review = [se for se in flagged_exams if not se.faculty_review_note and not se.is_invalidated]
    review_set = set(needs_review)

    # Most actionable first: flagged and unreviewed, lowest integrity first,
    # then by score
    def _order(se):
        score = integrity[se.id].score
        return (0 if se in review_set else 1,
                score if score is not None else 101,
                -(se.percentage or 0))
    rows = sorted(student_exams, key=_order)
    integrity_bands = {b: sum(1 for i in integrity.values() if i.band == b)
                       for b in ('high', 'medium', 'low')}

    # Per-question accuracy over submitted attempts, in paper order
    answered = {}
    finished_ids = {se.id for se in scored}
    earned_by_q = {}
    for a in StudentAnswer.query.filter(StudentAnswer.student_exam_id.in_(finished_ids)).all() if finished_ids else []:
        stat = answered.setdefault(a.question_id, {'total': 0, 'correct': 0})
        stat['total'] += 1
        stat['correct'] += 1 if a.is_correct else 0
        earned_by_q[a.question_id] = earned_by_q.get(a.question_id, 0) + (a.points_earned or 0)
    question_stats = []
    from backend.services.exam_service import group_by_section, paper_order
    for i, q in enumerate(group_by_section(paper_order(exam.questions)), start=1):
        stat = answered.get(q.id, {'total': 0, 'correct': 0})
        question_stats.append({
            'number': i,
            'question': q,
            'answered': stat['total'],
            'skipped': max(0, len(scored) - stat['total']),
            'correct': stat['correct'],
            'accuracy': (stat['correct'] / len(scored) * 100) if scored else None,
        })
    hardest = sorted([q for q in question_stats if q['accuracy'] is not None
                      and (q['question'].scoring or 'normal') == 'normal'],
                     key=lambda q: q['accuracy'])[:5]

    reported = _question_reports(exam, question_stats)

    # Average share of the marks per section, over scored attempts
    section_stats = []
    if any(q.section for q in exam.questions) and scored:
        by_name = {}
        for stat in question_stats:
            q = stat['question']
            if (q.scoring or 'normal') == 'dropped':
                continue
            name = q.section or 'Other questions'
            s = by_name.setdefault(name, {'name': name, 'questions': 0, 'earned': 0.0, 'possible': 0.0})
            s['questions'] += 1
            s['possible'] += (q.points or 1) * len(scored)
            s['earned'] += earned_by_q.get(q.id, 0)
        for s in by_name.values():
            s['pct'] = s['earned'] / s['possible'] * 100 if s['possible'] else None
            section_stats.append(s)

    return render_template('faculty/analytics.html',
                           exam=exam,
                           rows=rows,
                           total_attempts=len(student_exams),
                           finished_count=len(finished),
                           scored_count=len(scored),
                           passed=passed,
                           failed=failed,
                           avg_score=avg_score,
                           avg_time=avg_time,
                           flagged_ids={se.id for se in flagged_exams},
                           integrity=integrity,
                           integrity_bands=integrity_bands,
                           needs_review_ids={se.id for se in needs_review},
                           score_bands=band_counts(se.percentage for se in scored),
                           question_stats=question_stats,
                           reported=reported,
                           section_stats=section_stats,
                           has_written=any(q.is_written for q in exam.questions),
                           to_mark=_to_mark(finished),
                           open_reports=sum(r['open'] for r in reported),
                           hardest=hardest)


def _to_mark(attempts):
    from backend.services.exam_service import awaiting_marking
    return sum(awaiting_marking([se.id for se in attempts]).values())


def _question_reports(exam, question_stats):
    """Reported questions, open ones first: [{stat, reasons, notes, open, total}]."""
    rows = (QuestionReport.query.join(Question, QuestionReport.question_id == Question.id)
            .filter(Question.exam_id == exam.id)
            .order_by(QuestionReport.created_at).all())
    if not rows:
        return []
    by_q = {}
    for r in rows:
        item = by_q.setdefault(r.question_id, {'reasons': {}, 'notes': [], 'open': 0, 'total': 0})
        item['total'] += 1
        if r.status == 'open':
            item['open'] += 1
        item['reasons'][r.reason_label] = item['reasons'].get(r.reason_label, 0) + 1
        if r.note:
            item['notes'].append(r.note)
    out = []
    for stat in question_stats:
        item = by_q.get(stat['question'].id)
        if item:
            item['stat'] = stat
            item['reasons'] = sorted(item['reasons'].items(), key=lambda kv: -kv[1])
            out.append(item)
    out.sort(key=lambda i: (-i['open'], -i['total']))
    return out


# ── Marking written answers ────────────────────────────────────────────────

FINISHED = ('submitted', 'completed', 'force_ended')


@faculty_bp.route('/faculty/exam/<int:exam_id>/marking', methods=['GET', 'POST'])
@login_required
@staff_required
def mark_answers(exam_id):
    """Mark written answers, one question at a time.

    Each answer gets points (0 to the question's points) and optional
    feedback. Leaving the points empty takes a person's mark away again, so a
    short answer goes back to being marked automatically. Every attempt
    touched is re-marked straight away.
    """
    from backend.services.exam_service import (answer_matches, awaiting_marking,
                                               calculate_student_score, group_by_section,
                                               paper_order)

    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
    finalize_overdue_attempts(exam_ids=[exam.id])
    from backend.services import secure_exams
    if secure_exams.marks_pending(exam):
        flash('The answers are sealed until the exam security officer runs the marking after the exam closes.', 'info')
        return redirect(url_for('faculty.view_exam', exam_id=exam.id))

    questions = [q for q in group_by_section(paper_order(exam.questions)) if q.is_written]
    numbers = {q.id: i for i, q in enumerate(group_by_section(paper_order(exam.questions)), start=1)}
    if not questions:
        flash('This exam has no written questions to mark.', 'info')
        return redirect(url_for('faculty.exam_analytics', exam_id=exam.id))

    finished = StudentExam.query.filter(
        StudentExam.exam_id == exam.id,
        db.or_(StudentExam.completed == True, StudentExam.status.in_(FINISHED)),  # noqa: E712
    ).all()
    finished_ids = [se.id for se in finished]

    try:
        current = int(request.values.get('question') or 0)
    except ValueError:
        current = 0
    question = next((q for q in questions if q.id == current), None)

    if request.method == 'POST':
        if question is None:
            return redirect(url_for('faculty.mark_answers', exam_id=exam.id))
        answers = {a.id: a for a in StudentAnswer.query.filter(
            StudentAnswer.question_id == question.id,
            StudentAnswer.student_exam_id.in_(finished_ids)).all()} if finished_ids else {}
        changed, bad = set(), 0
        now = datetime.utcnow()
        top = float(question.points or 1)
        for answer_id, a in answers.items():
            if f'mark-{answer_id}' not in request.form:
                continue
            raw = (request.form.get(f'mark-{answer_id}') or '').strip()
            feedback = (request.form.get(f'fb-{answer_id}') or '').strip()[:1000] or None
            if raw == '':
                if a.marked_at is not None or a.feedback != feedback:
                    a.marked_at = a.marked_by = None
                    a.feedback = feedback
                    changed.add(a.student_exam_id)
                continue
            try:
                value = float(raw)
            except ValueError:
                bad += 1
                continue
            if not 0 <= value <= top:
                bad += 1
                continue
            if a.marked_at is None or a.points_earned != value or a.feedback != feedback:
                a.points_earned = value
                a.is_correct = value >= top
                a.feedback = feedback
                a.marked_by = current_user.id
                a.marked_at = now
                changed.add(a.student_exam_id)
        db.session.commit()
        for se_id in changed:
            calculate_student_score(se_id, finalize=False)
        if bad:
            flash(f'{bad} mark{"s were" if bad != 1 else " was"} not saved: use a number from 0 to {top:g}.', 'error')
        if changed:
            current_app.logger.info('%s marked %d answer(s) to question %s of exam %s',
                                    current_user.username, len(changed), question.id, exam.id)
            note = ' Published results have changed.' if exam.results_published else ''
            flash(f'Saved. {len(changed)} attempt{"s" if len(changed) != 1 else ""} re-marked.{note}', 'success')
        # Straight on to the next question that still has answers to mark
        pending_by_q = _pending_by_question(questions, finished_ids)
        nxt = request.form.get('next') and next((q for q in questions if pending_by_q.get(q.id)), None)
        target = nxt.id if nxt else question.id
        return redirect(url_for('faculty.mark_answers', exam_id=exam.id, question=target))

    pending_by_q = _pending_by_question(questions, finished_ids)
    if question is None:
        question = next((q for q in questions if pending_by_q.get(q.id)), questions[0])

    students = {se.id: se for se in finished}
    rows = []
    if finished_ids:
        for a in (StudentAnswer.query.filter(StudentAnswer.question_id == question.id,
                                             StudentAnswer.student_exam_id.in_(finished_ids)).all()):
            text = (a.answer_text or '').strip()
            if not text and a.marked_at is None:
                continue                     # not answered: nothing to mark
            se = students[a.student_exam_id]
            auto = None
            detail = None
            if question.kind == 'short' and question.get_accepted():
                auto = answer_matches(text, question.get_accepted())
            elif question.is_code:
                detail = a.get_auto_detail()
                auto = None if 'error' in detail or not detail.get('total') else detail['passed'] == detail['total']
            pending = a.marked_at is None and (question.marked_by_hand or
                                               (question.is_code and 'error' in (detail or {})))
            rows.append({'answer': a, 'attempt': se, 'student': se.student, 'text': text, 'auto': auto,
                         'detail': detail, 'pending': pending})
    # Unmarked first, then by name
    rows.sort(key=lambda r: (not r['pending'], ((r['student'].full_name or r['student'].username) if r['student'] else '').lower()))
    unanswered = len(finished_ids) - len(rows)

    return render_template('faculty/marking.html', exam=exam, questions=questions, question=question,
                           numbers=numbers, rows=rows, unanswered=unanswered,
                           pending_by_q=pending_by_q,
                           total_pending=sum(awaiting_marking(finished_ids).values()))


def _pending_by_question(questions, attempt_ids):
    """{question id: answers a person still has to mark}."""
    if not attempt_ids:
        return {}
    normal = [q for q in questions if (q.scoring or 'normal') == 'normal']
    hand = {q.id for q in normal if q.marked_by_hand}
    sql = {q.id for q in normal if q.is_code}      # waiting only if the checker could not mark them
    if not hand and not sql:
        return {}
    out = {}
    for qid, text, detail in (db.session.query(StudentAnswer.question_id, StudentAnswer.answer_text,
                                               StudentAnswer.auto_detail)
                              .filter(StudentAnswer.question_id.in_(hand | sql),
                                      StudentAnswer.student_exam_id.in_(attempt_ids),
                                      StudentAnswer.marked_at.is_(None))):
        if not (text or '').strip():
            continue
        if qid in sql and '"error"' not in (detail or ''):
            continue
        out[qid] = out.get(qid, 0) + 1
    return out


QUESTION_FIXES = ('answer', 'free', 'drop', 'restore', 'dismiss')


@faculty_bp.route('/faculty/exam/<int:exam_id>/question/<int:question_id>/fix', methods=['POST'])
@login_required
@staff_required
def fix_question(exam_id, question_id):
    """Act on a reported (or any) question, then re-mark every finished attempt.

    answer   change the correct option (form field `key`: A-D)
    free     everyone gets the points, whatever they chose
    drop     leave it out of the score and the total
    restore  count it normally again
    dismiss  close its reports without changing anything
    """
    from backend.services.exam_service import rescore_exam

    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
    question = Question.query.filter_by(id=question_id, exam_id=exam.id).first_or_404()
    action = (request.form.get('action') or '').strip()
    back = redirect(url_for('faculty.exam_analytics', exam_id=exam.id) + '#reports-title')
    from backend.services import secure_exams
    refusal = secure_exams.edit_refusal(exam)
    if refusal:
        flash(refusal + ' Fixing a question comes with result processing (a later step).', 'error')
        return back
    if action not in QUESTION_FIXES:
        flash('Choose what to do with the question.', 'error')
        return back

    if action == 'answer':
        key = (request.form.get('key') or '').strip().upper()
        options = {'A': question.option_a, 'B': question.option_b,
                   'C': question.option_c, 'D': question.option_d}
        if key not in options or not (options[key] or '').strip():
            flash('Pick one of the question\'s options as the correct answer.', 'error')
            return back
        question.correct_answer = key
        question.scoring = 'normal'
        message = f'Correct answer changed to {key}'
    elif action == 'free':
        question.scoring = 'free'
        message = 'Everyone now gets the marks for this question'
    elif action == 'drop':
        question.scoring = 'dropped'
        message = 'Question dropped from the score'
    elif action == 'restore':
        question.scoring = 'normal'
        message = 'Question counts normally again'
    else:
        message = 'Reports dismissed'

    status = 'dismissed' if action in ('dismiss', 'restore') else 'resolved'
    now = datetime.utcnow()
    for r in QuestionReport.query.filter_by(question_id=question.id, status='open'):
        r.status = status
        r.resolved_by = current_user.id
        r.resolved_at = now
    db.session.commit()

    if action in ('dismiss',):
        flash(message + '.', 'success')
        return back
    count = rescore_exam(exam.id)
    current_app.logger.info('Question %s of exam %s: %s by %s; %d attempt(s) re-marked',
                            question.id, exam.id, action, current_user.username, count)
    note = ' Published results have changed.' if exam.results_published and count else ''
    flash(f'{message}. {count} attempt{"s" if count != 1 else ""} re-marked.{note}', 'success')
    return back

@faculty_bp.route('/api/faculty/publish-results/<int:exam_id>', methods=['POST'])
@login_required
@staff_required
def faculty_publish_results(exam_id):
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"error": "Access denied"}), 403

    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return jsonify({"error": "Not your exam"}), 403

    # Evidence is no longer deleted here (audit P2-10): it stays for
    # EVIDENCE_RETENTION_DAYS so a result can still be disputed, then the
    # retention sweep removes it. Only the in-memory proctoring state goes.
    from backend.services.proctor_service import cleanup_proctor_instance
    for (se_id,) in db.session.query(StudentExam.id).filter_by(exam_id=exam_id):
        cleanup_proctor_instance(se_id)

    # Protected exam with a sealed answer key: nothing is marked before the ESO's run
    from backend.services import secure_exams
    if secure_exams.marks_pending(exam):
        return jsonify({"success": False,
                        "error": "This exam is not marked yet. The exam security officer runs the marking "
                                 "after it closes; publish after that."}), 409

    # Written answers still waiting for a person would publish as 0
    finished = StudentExam.query.filter(
        StudentExam.exam_id == exam.id,
        db.or_(StudentExam.completed == True, StudentExam.status.in_(FINISHED)),  # noqa: E712
    ).all()
    waiting = _to_mark(finished)
    if waiting:
        return jsonify({"success": False,
                        "error": f"{waiting} written answer{'s' if waiting != 1 else ''} still need marking. "
                                 "Mark them first, then publish."}), 409

    first_time = not exam.results_published
    exam.results_published = True
    exam.results_published_at = datetime.utcnow()
    exam.results_published_by = current_user.id
    if first_time:
        notifications.results_published(exam)
    db.session.commit()

    from backend.services import retention
    days = retention.evidence_days()
    return jsonify({"success": True,
                    "message": f"Results published. Proctoring images are kept for {days} days, then deleted."})

def _credentials_dir():
    path = os.path.join(current_app.instance_path, 'credentials')
    os.makedirs(path, exist_ok=True)
    return path


def _stash_credentials(rows):
    """Keep the generated passwords just long enough for one download.

    They are written to instance/ (never served statically), bound to this
    session, and deleted on download.
    """
    import secrets as _secrets
    # Hex only: secure_filename() strips a leading or trailing "_" or "-",
    # which made about 1 in 32 sheets impossible to download
    token = _secrets.token_hex(16)
    with open(os.path.join(_credentials_dir(), f'{token}.csv'), 'wb') as f:
        f.write(account_service.credentials_csv(rows))
    try:
        os.chmod(os.path.join(_credentials_dir(), f'{token}.csv'), 0o600)
    except OSError:
        pass
    session['credentials_token'] = token


@faculty_bp.route('/faculty/credentials/<token>')
@login_required
@staff_required
def download_credentials(token):
    """One-time download of the temporary passwords from the last import."""
    if not token or session.get('credentials_token') != token:
        flash('That credentials sheet is no longer available.', 'error')
        return redirect(url_for('faculty.faculty_students'))
    path = os.path.join(_credentials_dir(), f'{secure_filename(token)}.csv')
    session.pop('credentials_token', None)
    try:
        with open(path, 'rb') as f:
            data = f.read()
        os.remove(path)
    except OSError:
        flash('That credentials sheet is no longer available.', 'error')
        return redirect(url_for('faculty.faculty_students'))
    return send_file(io.BytesIO(data), mimetype='text/csv', as_attachment=True,
                     download_name=f"student_credentials_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")


@faculty_bp.route('/faculty/students')
@login_required
@staff_required
def faculty_students():
    if current_user.role not in ('faculty', 'admin'):
        return redirect(url_for('auth.index'))
        
    q = request.args.get('q', '')
    batch = request.args.get('batch', '')
    dept = request.args.get('department', '')
    sort = request.args.get('sort', '')
    verified = request.args.get('verified', '')

    query = account_service.scoped_students_query(current_user)

    if q:
        search = f"%{q}%"
        query = query.filter(db.or_(
            User.full_name.ilike(search),
            User.username.ilike(search),
            User.email.ilike(search),
            User.prn_number.ilike(search),
            User.roll_id.ilike(search)
        ))
    if batch:
        query = query.filter_by(batch=batch)
    if dept:
        query = query.filter_by(department=dept)
    if verified == 'true':
        query = query.filter_by(is_verified=True)
    elif verified == 'false':
        query = query.filter_by(is_verified=False)

    if sort == 'name':
        query = query.order_by(User.full_name.asc())
    elif sort == 'batch':
        query = query.order_by(User.batch.desc())
    else:
        query = query.order_by(User.id.desc())

    students = query.all()
    
    # Get unique batches and departments for filters
    # Filter options from the students this staff member manages only
    scoped = account_service.scoped_students_query(current_user)
    batches = sorted({b for (b,) in scoped.with_entities(User.batch).distinct() if b})
    departments = sorted({d for (d,) in scoped.with_entities(User.department).distinct() if d})
    total_managed = scoped.count()

    return render_template('faculty/manage_students.html', 
                         students=students, 
                         batches=batches, 
                         departments=departments,
                         total_managed=total_managed,
                         filtered=bool(q or batch or dept or verified),
                         credentials_token=session.get('credentials_token'))

def _empty_summary():
    return {'total_students': 0, 'appeared': 0, 'passed': 0, 'failed': 0,
            'absent': 0, 'average_marks': 0.0, 'pass_percentage': 0.0}


def _summarise_rows(report_data):
    """Recompute the summary block from finished report rows."""
    summary = _empty_summary()
    summary['total_students'] = len(report_data)
    total_pct = 0.0
    for row in report_data:
        if row['status'] == 'absent':
            summary['absent'] += 1
            continue
        summary['appeared'] += 1
        summary['passed' if row['status'] == 'pass' else 'failed'] += 1
        total_pct += row['percentage']
    if summary['appeared']:
        summary['average_marks'] = total_pct / summary['appeared']
        summary['pass_percentage'] = summary['passed'] / summary['appeared'] * 100
    return summary


def _build_batch_report(selected_batch, selected_exam_ids, exams):
    """Rows for the batch report: one per student, one mark column per exam.

    Shared by the on-screen report and its PDF so both always agree. Only
    exams in `exams` (what this staff member can access) are included.
    """
    report_data, exam_titles = [], []
    if not (selected_batch and selected_exam_ids):
        return exam_titles, report_data, _empty_summary()

    by_id = {e.id: e for e in exams}
    selected_exams = [by_id[eid] for eid in selected_exam_ids if eid in by_id]
    exam_titles = [e.title for e in selected_exams]
    pass_mark = report_pass_mark(selected_exams)
    # What a full score is on each exam, for students who did not sit it
    paper_max = {e.id: float((e.bank_total_points() if e.is_bank else sum((q.points or 1) for q in e.questions)) or 100.0)
                 for e in selected_exams}

    students = account_service.scoped_students_query(current_user).filter(
        User.batch == selected_batch).all()

    for student in students:
        row = {
            'prn_number': student.prn_number,
            'full_name': student.full_name or student.username,
            'exam_marks': [],
            'total_marks': 0.0,
            'max_possible': 0.0,
            'percentage': 0.0,
            'status': 'absent',
            'pass_mark': pass_mark,
            'exam_max': [],
        }
        for exam in selected_exams:
            se = StudentExam.query.filter_by(student_id=student.id, exam_id=exam.id).first()
            if se and se.status in ('submitted', 'completed'):
                score = se.score or 0.0
                row['exam_marks'].append(round(score, 2))
                row['exam_max'].append(float(se.total_points or paper_max[exam.id]))
                row['total_marks'] += score
            else:
                row['exam_marks'].append('Absent')
                row['exam_max'].append(paper_max[exam.id])
        _finish_row(row)
        report_data.append(row)

    return exam_titles, report_data, _summarise_rows(report_data)


def report_pass_mark(exams):
    """Overall pass line for a multi-exam report: the selected exams' own
    pass marks, averaged (it used to be a fixed 50%, so a student who passed
    every 40%-pass exam could show as failed)."""
    marks = [e.passing_score for e in exams if e.passing_score is not None]
    return round(sum(marks) / len(marks), 2) if marks else 50.0


def _finish_row(row):
    """Percentage and pass/fail from a row's marks."""
    marks = [m for m in row['exam_marks'] if m != 'Absent']
    if row.get('exam_max'):
        # Out of the exams actually sat (also right after a hand edit)
        row['max_possible'] = sum(mx for m, mx in zip(row['exam_marks'], row['exam_max']) if m != 'Absent')
    if not marks:
        row['status'] = 'absent'
        row['percentage'] = 0.0
        return
    if row['max_possible'] > 0:
        row['percentage'] = row['total_marks'] / row['max_possible'] * 100
    row['status'] = 'pass' if row['percentage'] >= row.get('pass_mark', 50.0) else 'fail'


@faculty_bp.route('/faculty/student_report', methods=['GET'])
@login_required
@staff_required
def faculty_student_report():
    if current_user.role not in ('faculty', 'admin'):
        return redirect(url_for('auth.index'))
        
    # Batches of the students this staff member manages
    scoped = account_service.scoped_students_query(current_user)
    batches = sorted({b for (b,) in scoped.with_entities(User.batch).distinct() if b})
    
    # Get exams for the current faculty (or all if admin)
    if current_user.role == 'admin':
        exams = Exam.query.order_by(Exam.created_at.desc()).all()
    else:
        exams = _get_faculty_exams()
        
    selected_batch = request.args.get('batch')
    selected_exam_ids_str = request.args.getlist('exam_ids')
    selected_exam_ids = [int(eid) for eid in selected_exam_ids_str if eid.isdigit()]

    exam_titles, report_data, summary = _build_batch_report(
        selected_batch, selected_exam_ids, exams)

    by_id = {e.id: e for e in exams}
    pass_mark = report_pass_mark([by_id[i] for i in selected_exam_ids if i in by_id])
    return render_template('faculty/student_report.html',
                         pass_mark=pass_mark,
                         batches=batches,
                         exams=exams,
                         selected_batch=selected_batch,
                         selected_exam_ids=selected_exam_ids,
                         exam_titles=exam_titles,
                         report_data=report_data,
                         summary=summary)

@faculty_bp.route('/faculty/student_report/pdf', methods=['POST'])
@login_required
@staff_required
def faculty_student_report_pdf():
    """Batch report as a PDF, matching what the faculty sees on screen.

    Marks come from the database; the page's optional hand edits, column
    names, notes and row order are presentation only. Edited rows are flagged
    in the PDF so a changed mark is never passed off as the recorded one.
    """
    import base64
    from backend.services.pdf_generator import generate_batch_report_pdf

    payload = request.get_json(silent=True) or {}
    batch_name = str(payload.get('batch_name') or '').strip()
    try:
        exam_ids = [int(e) for e in (payload.get('exam_ids') or [])]
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid exam selection."}), 400
    if not batch_name or not exam_ids:
        return jsonify({"success": False, "error": "Choose a batch and at least one exam."}), 400

    exam_titles, report_data, _summary = _build_batch_report(
        batch_name, exam_ids, _get_faculty_exams())
    if not exam_titles:
        return jsonify({"success": False, "error": "None of those exams are available to you."}), 403

    # Hand edits: {"<row>_<exam>": value} in on-screen (database) row order
    edited = set()
    for key, value in (payload.get('mark_edits') or {}).items():
        try:
            si, mi = (int(x) for x in str(key).split('_', 1))
            row = report_data[si]
            if not 0 <= mi < len(row['exam_marks']):
                continue
            new = 'Absent' if str(value).strip().lower() == 'absent' else round(float(value), 2)
        except (ValueError, IndexError, TypeError):
            continue
        row['exam_marks'][mi] = new
        edited.add(si)
    for si in edited:
        row = report_data[si]
        row['total_marks'] = sum(m for m in row['exam_marks'] if m != 'Absent')
        _finish_row(row)
        row['full_name'] = f"{row['full_name']} (edited)"

    # Visible order / filtering from the page: row positions in database
    # order. (Ordering by PRN dropped every student without a PRN.)
    row_order = payload.get('row_order')
    prn_order = [str(p) for p in (payload.get('prn_order') or []) if str(p)]
    if isinstance(row_order, list):
        picked = []
        for i in row_order:
            try:
                i = int(i)
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(report_data):
                picked.append(report_data[i])
        report_data = picked
    elif prn_order:
        by_prn = {}
        for row in report_data:
            by_prn.setdefault(str(row['prn_number'] or ''), []).append(row)
        report_data = [r for p in prn_order for r in by_prn.pop(p, [])]

    col_names = [str(c).strip() for c in (payload.get('col_names') or [])]
    if len(col_names) == len(exam_titles):
        exam_titles = [c or t for c, t in zip(col_names, exam_titles)]
    col_notes = [str(n) for n in (payload.get('col_notes') or [])][:len(exam_titles)]

    pdf = generate_batch_report_pdf(batch_name, exam_titles, report_data,
                                    _summarise_rows(report_data), col_notes=col_notes)
    data = pdf.getvalue() if hasattr(pdf, 'getvalue') else bytes(pdf)
    safe_batch = ''.join(c if c.isalnum() or c in '-_' else '_' for c in batch_name) or 'batch'
    return jsonify({
        "success": True,
        "filename": f"{safe_batch}_report_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf",
        "pdf_b64": base64.b64encode(data).decode('ascii'),
    })

@faculty_bp.route('/faculty/student/<int:student_id>/profile')
@login_required
@staff_required
def faculty_student_profile(student_id):
    if current_user.role not in ('faculty', 'admin'):
        return redirect(url_for('auth.index'))
    student = _managed_student_or_404(student_id)
    # Only attempts on exams this faculty can see — not another department's marks
    accessible = [e.id for e in _get_faculty_exams()]
    student_exams = (StudentExam.query.filter(StudentExam.student_id == student_id,
                                              StudentExam.exam_id.in_(accessible)).all()
                     if accessible else [])
    student_exams.sort(key=lambda se: se.submitted_at or se.started_at or datetime.min, reverse=True)
    return render_template('student/student_profile.html', student=student, student_exams=student_exams,
                           face_registered=face_service.enrollment_locked(student))

@faculty_bp.route('/faculty/student/<int:student_id>/edit', methods=['GET', 'POST'])
@login_required
@staff_required
def faculty_edit_student(student_id):
    if current_user.role not in ('faculty', 'admin'):
        flash('Access denied', 'error')
        return redirect(url_for('auth.index'))

    student = User.query.get_or_404(student_id)
    # Only student accounts — editing a staff email here would be an account takeover
    if student.role != 'student':
        flash('Only student accounts can be edited here.', 'error')
        return redirect(url_for('faculty.faculty_students'))
    if not account_service.can_manage_student(current_user, student):
        abort(404)

    if request.method == 'POST':
        form = request.form

        def text(name, limit):
            return (form.get(name) or '').strip()[:limit] or None

        email = (form.get('email') or '').strip().lower()
        prn = (form.get('prn_number') or '').replace(' ', '').strip() or None
        gender = text('gender', 20)
        errors = {}
        if not email or '@' not in email:
            errors['email'] = 'Enter a valid email.'
        elif User.query.filter(User.email == email, User.id != student.id).first():
            errors['email'] = 'Another account already uses this email.'
        if prn and not (prn.isdigit() and len(prn) == 12):
            errors['prn_number'] = 'A PRN is 12 digits.'
        elif prn and User.query.filter(User.prn_number == prn, User.id != student.id).first():
            errors['prn_number'] = 'Another student already has this PRN.'
        if gender and gender not in ('Male', 'Female', 'Other'):
            errors['gender'] = 'Choose from the list.'

        if errors:
            return render_template('faculty/edit_student.html', student=student,
                                   form=form, errors=errors), 400

        # Every field the form shows is saved (only name and email used to be)
        student.full_name = text('full_name', 100)
        student.email = email
        student.prn_number = prn
        student.roll_id = text('roll_id', 20)
        student.batch = text('batch', 20)
        student.department = text('department', 100)
        student.course = text('course', 100)
        student.phone = text('phone', 20)
        student.gender = gender
        if 'is_verified' in form:
            student.is_verified = form.get('is_verified') == 'true'
        db.session.commit()
        current_app.logger.info('user %s edited student %s', current_user.id, student.id)
        flash('Changes saved.', 'success')
        return redirect(url_for('faculty.faculty_student_profile', student_id=student.id))
    return render_template('faculty/edit_student.html', student=student, form={}, errors={})

@faculty_bp.route('/faculty/download_template')
@login_required
@staff_required
def download_template():
    if current_user.role not in ('faculty', 'admin'):
        return redirect(url_for('auth.index'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['full_name', 'username', 'email', 'prn_number', 'roll_id', 'batch', 'department', 'phone', 'password'])
    writer.writerow(['Asha Patil', 'asha.patil', 'asha.patil@example.com', '250840125001', '01', 'DBDA Aug-25', 'DBDA', '', ''])
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name='student_import_template.csv'
    )

@faculty_bp.route('/faculty/change-student-password/<int:student_id>', methods=['POST'])
@login_required
@staff_required
def faculty_change_student_password(student_id):
    if current_user.role not in ['faculty', 'admin']:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    student = User.query.get(student_id)
    # Never let faculty reset a staff password — that would hand over the account
    if student is not None and student.role != 'student':
        return jsonify({"success": False, "message": "Only student passwords can be reset here."}), 403
    if not account_service.can_manage_student(current_user, student):
        return jsonify({"success": False, "message": "Student not found."}), 404

    # A fresh random password, shown to the faculty once. A fixed default
    # would let anyone who knows it take the account before the student does.
    temp_password = account_service.generate_temp_password()
    student.password_hash = generate_password_hash(temp_password, method='pbkdf2:sha256')
    student.password_changed = False
    student.password_changed_at = None
    student.password_hint = None
    db.session.commit()
    current_app.logger.info('user %s reset password of student %s', current_user.id, student.id)
    return jsonify({
        "success": True,
        "temporary_password": temp_password,
        "message": (f"Password reset. Temporary password: {temp_password}\n"
                    "Give it to the student — it is not shown again. "
                    "They must set their own password on next login."),
    })
@faculty_bp.route('/faculty/split-questions')
@login_required
@staff_required
def split_questions_page():
    """Standalone tool: split one question file into several set files."""
    if current_user.role not in ('faculty', 'admin'):
        flash('Access denied', 'error')
        return redirect(url_for('auth.index'))
    return render_template('faculty/split_questions.html')


@faculty_bp.route('/faculty/split-questions/preview', methods=['POST'])
@login_required
@staff_required
def split_questions_preview():
    """Parse the uploaded bank and show how it would divide. Writes nothing."""
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    from backend.services import question_splitter as QS

    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({"success": False, "message": "Choose a question file first."}), 400

    ok, message, questions = QS.parse_questions(secure_filename(file.filename), file.read())
    if not ok:
        return jsonify({"success": False, "message": message}), 400

    try:
        num_sets = int(request.form.get('num_sets') or 0)
        per_set = int(request.form.get('per_set') or 0) or None
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Set count must be a number."}), 400

    split_ok, split_msg, result = QS.split_questions(
        questions, num_sets, per_set,
        strategy=request.form.get('strategy', 'unique'),
        balance_marks=request.form.get('balance_marks', 'true') == 'true',
    )

    if not split_ok:
        return jsonify({"success": False, "message": split_msg, "parsed": message}), 400

    # Preview shows shape only — the questions themselves come with the download.
    return jsonify({
        "success": True,
        "parsed": message,
        "message": split_msg,
        "plan": {
            "bank_total": result['bank_total'],
            "num_sets": result['num_sets'],
            "per_set": result['per_set'],
            "leftover": result['leftover'],
            "strategy": result['strategy'],
            "sets": [{"label": x['label'], "count": x['count'],
                      "total_marks": x['total_marks']} for x in result['sets']],
            "sample": result['sets'][0]['questions'][:2],
        },
    })


@faculty_bp.route('/faculty/split-questions/download', methods=['POST'])
@login_required
@staff_required
def split_questions_download():
    """Split the uploaded bank and return the sets as a ZIP."""
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    from backend.services import question_splitter as QS

    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({"success": False, "message": "Choose a question file first."}), 400

    original = secure_filename(file.filename)
    ok, message, questions = QS.parse_questions(original, file.read())
    if not ok:
        return jsonify({"success": False, "message": message}), 400

    try:
        num_sets = int(request.form.get('num_sets') or 0)
        per_set = int(request.form.get('per_set') or 0) or None
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Set count must be a number."}), 400

    fmt = 'csv' if request.form.get('format') == 'csv' else 'json'

    split_ok, split_msg, result = QS.split_questions(
        questions, num_sets, per_set,
        strategy=request.form.get('strategy', 'unique'),
        balance_marks=request.form.get('balance_marks', 'true') == 'true',
    )

    if not split_ok:
        return jsonify({"success": False, "message": split_msg}), 400

    base = original.rsplit('.', 1)[0] or 'question_bank'
    payload = QS.build_zip(result, base, fmt)

    return send_file(
        io.BytesIO(payload),
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'{base}_sets.zip',
    )


@faculty_bp.route('/faculty/student/<int:student_id>/reset-face', methods=['POST'])
@login_required
@staff_required
def faculty_reset_student_face(student_id):
    """Clear a student's registered face so they can enrol again.

    Students cannot change their own face once locked, so this is the only
    route by which a face template can be replaced. Every use is audited with
    the acting staff member's id.
    """
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    student = User.query.get_or_404(student_id)
    if student.role != 'student':
        return jsonify({"success": False, "message": "Not a student account."}), 400
    if not account_service.can_manage_student(current_user, student):
        return jsonify({"success": False, "message": "Student not found."}), 404

    payload = request.get_json(silent=True) or request.form or {}
    reason = (payload.get('reason') or '').strip()
    if not reason:
        return jsonify({
            "success": False,
            "message": "A reason is required — face resets are permanently logged.",
        }), 400

    from backend.services import face_service
    ip = request.remote_addr or ''

    ok, message = face_service.reset_enrollment(student, current_user,
                                                reason=reason, ip_address=ip)
    return jsonify({"success": ok, "message": message}), (200 if ok else 400)


@faculty_bp.route('/faculty/student/<int:student_id>/face-history')
@login_required
@staff_required
def faculty_student_face_history(student_id):
    """Who changed this student's face template, and when."""
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "message": "Unauthorized"}), 403

    from backend.models import FaceAuditLog
    from backend.services import face_service

    rows = (FaceAuditLog.query
            .filter_by(subject_user_id=student_id)
            .order_by(FaceAuditLog.created_at.desc())
            .limit(50).all())

    student = _managed_student_or_404(student_id)
    return jsonify({
        "success": True,
        "enrollment": face_service.enrollment_info(student),
        "history": [{
            "action": r.action,
            "actor": (r.actor.full_name or r.actor.username) if r.actor else None,
            "actor_role": r.actor_role,
            "reason": r.reason,
            "liveness_score": r.liveness_score,
            "at": r.created_at.isoformat() if r.created_at else None,
        } for r in rows],
    })


@faculty_bp.route('/api/faculty/batch-create-exams', methods=['POST'])
@login_required
@staff_required
def batch_create_exams():
    """Create several exams at once, each optionally with its own question file.

    Shares validation, proctoring and access-key generation with the single
    path, and reuses the tolerant question parser so a batch file does not have
    to use stricter column names than a normal upload.
    """
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "error": "Access denied"}), 403

    from backend.services import exam_builder
    from backend.services import question_splitter

    try:
        exams_data = json.loads(request.form.get('exams_json', '[]'))
    except (ValueError, TypeError):
        return jsonify({"success": False, "error": "Malformed batch payload."}), 400

    if not isinstance(exams_data, list) or not exams_data:
        return jsonify({"success": False, "error": "No exams to create."}), 400

    # Shared settings posted once alongside the batch (proctoring, mode, …)
    shared = {k: v for k, v in request.form.items() if k != 'exams_json'}

    created, failed = [], []
    bank, bank_errors = _bank_setup_from_form(request.form)
    if bank_errors:
        return jsonify({"success": False, "error": ' '.join(bank_errors[:5])}), 400

    try:
        for index, row in enumerate(exams_data):
            if not isinstance(row, dict):
                continue

            fields = dict(shared)
            fields.update({k: v for k, v in row.items() if v not in (None, '')})

            errors, new_exam = exam_builder.build_exam(fields, current_user)
            if errors:
                failed.append({"row": index + 1,
                               "title": row.get('title') or f'Row {index + 1}',
                               "errors": errors})
                continue

            db.session.add(new_exam)
            db.session.flush()              # need the id for question rows
            notifications.exam_created(new_exam, current_user)
            if bank:                        # question-bank exam: no question files
                _apply_bank_setup(new_exam, bank)

            questions_count = 0
            upload = None if bank else request.files.get(f'file_{index}')
            if upload and upload.filename:
                questions, q_errors = question_splitter.validate_questions(
                    secure_filename(upload.filename), upload.read())
                if not q_errors:
                    q_errors = _prepare_sql_questions(questions)
                if q_errors:
                    # Same rule as a single upload: no half-built paper
                    db.session.delete(new_exam)     # it was flushed for its id
                    db.session.flush()
                    failed.append({"row": index + 1,
                                   "title": row.get('title') or f'Row {index + 1}',
                                   "errors": q_errors[:8]})
                    continue
                if questions:
                    for order, q in enumerate(questions, start=1):
                        db.session.add(Question(
                            exam_id=new_exam.id,
                            question_text=q['question'],
                            option_a=q['option_a'],
                            option_b=q['option_b'],
                            option_c=q['option_c'],
                            option_d=q['option_d'],
                            correct_answer=q['correct_answer'],
                            section=q.get('section'),
                            question_type=q.get('type') or 'mcq',
                            accepted_answers=json.dumps(q['accepted']) if q.get('accepted') else None,
                            sql_spec=json.dumps(q['sql_spec']) if q.get('sql_spec') else None,
                            points=q['points'],
                            order_number=order,
                        ))
                        questions_count += 1

            created.append({**exam_builder.summarise(new_exam),
                            "questions_count": questions_count})

        # One commit for the whole batch: either every exam lands or none does.
        db.session.commit()

    except Exception as e:
        db.session.rollback()
        traceback.print_exc()
        current_app.logger.exception('request failed')
        return jsonify({"success": False, "error": "The operation failed. Nothing was changed."}), 500

    if not created:
        return jsonify({"success": False,
                        "error": "No exams could be created.",
                        "failed": failed}), 400

    message = f"Created {len(created)} exam(s)."
    if failed:
        message += f" {len(failed)} row(s) were skipped."

    return jsonify({"success": True, "message": message,
                    "created_exams": created, "failed": failed})


@faculty_bp.route('/faculty/delete_student/<int:student_id>', methods=['POST'])
@login_required
@staff_required
def delete_student(student_id):
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "error": "Access denied"}), 403
    
    student = User.query.get_or_404(student_id)
    if student.role != 'student':
        return jsonify({"success": False, "error": "Can only delete students"}), 400

    try:
        deleted, refused = account_service.delete_students([student_id], current_user)
        if not deleted:
            return jsonify({"success": False, "error": "Student not found."}), 404
        return jsonify({"success": True})
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('request failed')
        return jsonify({"success": False, "error": "The operation failed. Nothing was changed."}), 500

@faculty_bp.route('/faculty/delete_students', methods=['POST'])
@login_required
@staff_required
def delete_students():
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"success": False, "error": "Access denied"}), 403
        
    data = request.get_json(silent=True) or {}
    try:
        student_ids = [int(i) for i in (data.get('ids') or [])]
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid selection"}), 400

    if not student_ids:
        return jsonify({"success": False, "error": "No students selected"}), 400

    try:
        deleted, refused = account_service.delete_students(student_ids, current_user)
        return jsonify({"success": True, "deleted": deleted, "skipped": len(refused)})
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('request failed')
        return jsonify({"success": False, "error": "The operation failed. Nothing was changed."}), 500

@faculty_bp.route('/faculty/export_students')
@login_required
@staff_required
def export_students():
    if current_user.role not in ('faculty', 'admin'):
        flash('Access denied', 'error')
        return redirect(url_for('auth.index'))
        
    # Get filters from request args
    q = request.args.get('q', '')
    batch = request.args.get('batch', '')
    dept = request.args.get('department', '')
    ids = request.args.getlist('ids')
    
    query = account_service.scoped_students_query(current_user)

    if ids:
        query = query.filter(User.id.in_(ids))
    else:
        if q:
            search = f"%{q}%"
            query = query.filter(db.or_(
                User.full_name.ilike(search),
                User.username.ilike(search),
                User.email.ilike(search),
                User.prn_number.ilike(search),
                User.roll_id.ilike(search)
            ))
        if batch:
            query = query.filter_by(batch=batch)
        if dept:
            query = query.filter_by(department=dept)
            
    students = query.all()
    
    # Create CSV
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Full Name', 'Username', 'Email', 'PRN Number', 'Roll ID', 'Batch', 'Department', 'Verified'])
    
    for s in students:
        writer.writerow([account_service.csv_cell(v) for v in (
            s.full_name, s.username, s.email, s.prn_number, s.roll_id, s.batch, s.department,
        )] + ['Yes' if s.is_verified else 'No'])
        
    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f"students_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
@faculty_bp.route('/faculty/exam/<int:exam_id>/preview_questions', methods=['POST'])
@login_required
@staff_required
def preview_questions(exam_id):
    if current_user.role not in ('faculty', 'admin'):
        return jsonify({"error": "Access denied"}), 403
    if not _faculty_can_access_exam(Exam.query.get(exam_id)):
        return jsonify({"error": "Exam not found"}), 404
    
    file = request.files.get('file') or request.files.get('csv_file')
    if not file:
        return jsonify({"error": "No file uploaded"}), 400

    # The same strict rules the upload applies, so a file that previews
    # cleanly will upload, and one that will not is explained row by row.
    from backend.services.question_splitter import validate_questions
    filename = secure_filename(file.filename or '').lower()
    questions, errors = validate_questions(filename, file.read())
    if not errors:
        errors = _prepare_sql_questions(questions)
    for q in questions:
        q.pop('sql_spec', None)          # the preview lists questions; the specs stay here
    return jsonify({
        "success": not errors,
        "total": len(questions),
        "total_points": sum(q['points'] for q in questions),
        "questions": questions[:50],
        "errors": errors[:50],
        "error_count": len(errors),
    })

@faculty_bp.route('/faculty/exam/<int:exam_id>/force_end', methods=['POST'])
@login_required
@staff_required
def faculty_force_end_exam(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
        
    # Force end all active student exams
    active_exams = StudentExam.query.filter_by(exam_id=exam_id, status='started').all()
    from backend.services.exam_service import calculate_student_score
    from backend.services.proctor_service import cleanup_proctor_instance

    for se in active_exams:
        se.paused_at = None
        se.status = 'submitted'
        se.submitted_at = datetime.utcnow()
        calculate_student_score(se.id)
        cleanup_proctor_instance(se.id)

    # Closed for everyone: students polling the status endpoint see this, and
    # nobody can open a fresh attempt until the exam is reactivated.
    exam.force_ended = True
    exam.status = 'ended'
    notifications.exam_force_ended(exam, active_exams)
    db.session.commit()

    from backend.routes.exam import exam_room
    socketio.emit('exam_force_ended', {'exam_id': exam.id}, to=exam_room(exam.id))

    flash(f'Force ended {len(active_exams)} active attempts.', 'success')
    return redirect(url_for('faculty.view_exam', exam_id=exam_id))

@faculty_bp.route('/faculty/exam/<int:exam_id>/force_end_student/<int:student_exam_id>', methods=['POST'])
@login_required
@staff_required
def faculty_force_end_student(exam_id, student_exam_id):
    se = StudentExam.query.get_or_404(student_exam_id)
    exam = Exam.query.get_or_404(exam_id)
    # The attempt must belong to this exam, or access to one exam would let a
    # faculty end attempts on any other.
    if se.exam_id != exam.id or not _faculty_can_access_exam(exam):
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    _end_attempt(se)
    return redirect(url_for('faculty.view_exam', exam_id=exam_id))
@faculty_bp.route('/faculty/exam/<int:exam_id>/generate_key', methods=['POST'])
@login_required
@staff_required
def generate_exam_key(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
        
    import secrets
    import string
    alphabet = string.ascii_uppercase + string.digits
    key = ''.join(secrets.choice(alphabet) for i in range(6))
    
    exam.access_key = key
    db.session.commit()
    return jsonify({"success": True, "key": key})

@faculty_bp.route('/faculty/exam/<int:exam_id>/clear_key', methods=['POST'])
@login_required
@staff_required
def clear_exam_key(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
        
    exam.access_key = None
    db.session.commit()
    return jsonify({"success": True})

def window_refusal(exam):
    """Why the opening and closing times can no longer be changed, or None."""
    if StudentExam.query.filter_by(exam_id=exam.id).first():
        return 'Students have already started this exam, so its times can no longer be changed.'
    return None


@faculty_bp.route('/faculty/exam/<int:exam_id>/window', methods=['POST'])
@login_required
@staff_required
def update_exam_window(exam_id):
    """Change the opening and closing times until the first student starts."""
    from backend.services import exam_builder
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized access', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
    back = redirect(url_for('faculty.view_exam', exam_id=exam.id) + '#window-title')
    refusal = window_refusal(exam)
    if refusal:
        flash(refusal, 'error')
        return back
    starts_at, ends_at, errors = exam_builder.read_window(request.form)
    if (exam.is_protected or exam.is_bank) and not (starts_at and ends_at):
        errors.append('This exam needs both times: the paper is released only in that window.')
    if errors:
        for e in errors:
            flash(e, 'error')
        return back
    exam.start_time, exam.end_time, exam.times_utc = starts_at, ends_at, True
    db.session.commit()
    current_app.logger.info('faculty %s changed the window of exam %s', current_user.id, exam.id)
    flash('Exam times saved.', 'success')
    return back


@faculty_bp.route('/faculty/exam/<int:exam_id>/update_access', methods=['POST'])
@login_required
@staff_required
def update_exam_access(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
        
    if 'access_mode' in request.form:
        access_mode = request.form.get('access_mode')
        exam.allow_all_students = (access_mode == 'all')
        
        if 'allowed_students' in request.form:
            allowed_str = request.form.get('allowed_students', '').strip()
            allowed_ids = [sid.strip() for sid in allowed_str.split(',') if sid.strip().isdigit()]
            exam.allowed_students = ','.join(allowed_ids) if allowed_ids else None
        
        db.session.commit()
        flash('Student eligibility settings saved.', 'success')
    elif 'is_active' in request.form:
        exam.is_active = request.form.get('is_active') == 'true'
        reactivated = exam.is_active and exam.force_ended
        if exam.is_active:
            exam.force_ended = False
            exam.status = 'active'
        db.session.commit()
        if reactivated:
            from backend.routes.exam import exam_room
            socketio.emit('exam_reactivated', {'exam_id': exam.id}, to=exam_room(exam.id))
        flash('Exam access updated.', 'success')
    else:
        flash('No changes made.', 'info')
    return redirect(url_for('faculty.view_exam', exam_id=exam_id))

@faculty_bp.route('/faculty/exam/<int:exam_id>/extend_time', methods=['POST'])
@login_required
@staff_required
def faculty_extend_exam_time(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        flash('Unauthorized', 'error')
        return redirect(url_for('faculty.faculty_dashboard'))
        
    payload = request.get_json(silent=True) or request.form
    try:
        minutes = int(payload.get('minutes') or payload.get('extra_minutes') or 0)
    except (TypeError, ValueError):
        minutes = 0
    from backend.services import live_console
    extended = live_console.add_time_to_exam(exam, current_user, minutes)
    if request.is_json:
        if extended is None:
            return jsonify({"success": False, "error": "Give between 1 and 600 minutes."}), 400
        return jsonify({"success": True, "extended": extended})
    if extended is not None:
        flash(f'{minutes} minute(s) added for the {extended} student(s) writing now'
              + (', and the closing time moved.' if exam.end_time else '.'), 'success')
    return redirect(url_for('faculty.view_exam', exam_id=exam_id))


# ═══════════════════════════════════════════════════════════════════════
# Live console (services/live_console.py)
# ═══════════════════════════════════════════════════════════════════════

@faculty_bp.route('/faculty/exam/<int:exam_id>/live')
@login_required
@staff_required
def live_console_page(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return redirect(url_for('faculty.faculty_dashboard'))
    from backend.services import live_console
    return render_template('faculty/live.html', exam=exam,
                           thumb_seconds=int(live_console.LIVE_THUMB_SECONDS))


@faculty_bp.route('/api/faculty/exam/<int:exam_id>/live')
@login_required
@staff_required
def live_console_data(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return jsonify({"success": False, "error": "Not found"}), 404
    from backend.services import live_console
    finalize_overdue_attempts(exam_ids=[exam.id])
    data = live_console.live_rows(exam)
    data.update(success=True, exam_closed=bool(exam.force_ended or not exam.is_active))
    resp = jsonify(data)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@faculty_bp.route('/faculty/attempt/<int:student_exam_id>/snapshot.jpg')
@login_required
@staff_required
def live_snapshot(student_exam_id):
    """The newest in-memory thumbnail of a student's camera. Never stored."""
    se = _staff_attempt_or_none(student_exam_id)
    if not se:
        abort(404)
    from backend.services import live_console
    thumb = live_console.get_thumb(se.id)
    if not thumb:
        abort(404)
    resp = current_app.response_class(thumb[1], mimetype='image/jpeg')
    resp.headers['Cache-Control'] = 'no-store, private'
    return resp


@faculty_bp.route('/api/faculty/attempt/<int:student_exam_id>/action', methods=['POST'])
@login_required
@staff_required
def live_attempt_action(student_exam_id):
    """One student: message, pause, resume, time (+minutes), end, release (move device)."""
    se = _staff_attempt_or_none(student_exam_id)
    if not se:
        return jsonify({"success": False, "error": "Not found"}), 404
    from backend.services import live_console
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()

    if action == 'message':
        ok = live_console.send_message(se, current_user, data.get('text')) is not None
        err = 'Write a message first.' if not (data.get('text') or '').strip() else 'This attempt is not running.'
    elif action == 'pause':
        ok, err = live_console.pause(se, current_user, data.get('reason')), 'Already paused or not running.'
    elif action == 'resume':
        ok, err = live_console.resume(se, current_user), 'Not paused.'
    elif action == 'time':
        try:
            minutes = float(data.get('minutes') or 0)
        except (TypeError, ValueError):
            minutes = 0
        ok, err = live_console.add_time(se, current_user, minutes), 'Give between 1 and 600 minutes.'
    elif action == 'end':
        ok, err = _end_attempt(se), 'Already finished.'
    elif action == 'release':
        ok, err = live_console.release_device(se, current_user), 'This attempt is not running.'
    elif action in ('id_approve', 'id_reject'):
        ok, err = live_console.decide_id_card(se, current_user, action == 'id_approve'), 'No ID card was shown.'
    else:
        return jsonify({"success": False, "error": "Unknown action."}), 400

    if not ok:
        return jsonify({"success": False, "error": err}), 409
    current_app.logger.info('Live console: %s on attempt %s by %s', action, se.id, current_user.username)
    return jsonify({"success": True})


@faculty_bp.route('/api/faculty/exam/<int:exam_id>/broadcast', methods=['POST'])
@login_required
@staff_required
def live_broadcast(exam_id):
    """Everyone writing this exam: message, pause, resume."""
    exam = Exam.query.get_or_404(exam_id)
    if not _faculty_can_access_exam(exam):
        return jsonify({"success": False, "error": "Not found"}), 404
    from backend.services import live_console
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    running = [se for se in StudentExam.query.filter_by(exam_id=exam.id, status='started')
               if live_console.is_running(se)]
    if action == 'message':
        if not (data.get('text') or '').strip():
            return jsonify({"success": False, "error": "Write a message first."}), 400
        done = sum(1 for se in running if live_console.send_message(se, current_user, data.get('text')))
    elif action == 'pause':
        done = sum(1 for se in running if live_console.pause(se, current_user, data.get('reason')))
    elif action == 'resume':
        done = sum(1 for se in running if live_console.resume(se, current_user))
    else:
        return jsonify({"success": False, "error": "Unknown action."}), 400
    current_app.logger.info('Live console: %s to %d student(s) of exam %s by %s',
                            action, done, exam.id, current_user.username)
    return jsonify({"success": True, "count": done})


def _end_attempt(se):
    """Submit one running attempt now and tell its page. False if already finished."""
    if se.completed:
        return False
    from backend.services.exam_service import calculate_student_score
    from backend.services.proctor_service import cleanup_proctor_instance
    if se.paused_at is not None:
        se.paused_seconds = (se.paused_seconds or 0) + int((datetime.utcnow() - se.paused_at).total_seconds())
        se.paused_at = None
    se.status = 'submitted'
    se.submitted_at = datetime.utcnow()
    calculate_student_score(se.id)
    cleanup_proctor_instance(se.id)
    notifications.attempt_submitted(se, 'staff')
    db.session.commit()
    from backend.routes.exam import attempt_room
    socketio.emit('student_force_ended', {'student_exam_id': se.id}, to=attempt_room(se.id))
    return True


# ═══════════════════════════════════════════════════════════════════════
# Proctoring review
# ═══════════════════════════════════════════════════════════════════════



def _staff_attempt_or_none(student_exam_id):
    """The attempt, if the current user is staff who can access its exam."""
    if current_user.role not in ('faculty', 'admin'):
        return None
    se = StudentExam.query.get(student_exam_id)
    if not se or not _faculty_can_access_exam(se.exam):
        return None
    return se


def _evidence_file(violation):
    """Absolute path of a violation's evidence image, only if it is inside the
    evidence directory — the stored path is never trusted to point elsewhere."""
    from backend.services.retention import evidence_file
    return evidence_file(violation.evidence_path) if violation else None


@faculty_bp.route('/api/proctor/status/<int:student_exam_id>')
@login_required
@staff_required
def proctor_status(student_exam_id):
    """Violation summary and timeline for one attempt (analytics review modal)."""
    se = _staff_attempt_or_none(student_exam_id)
    if not se:
        return jsonify({"success": False, "error": "Not found"}), 404

    violations = (ExamViolation.query
                  .filter_by(student_exam_id=se.id)
                  .order_by(ExamViolation.timestamp.desc())
                  .limit(100).all())

    from backend.services import integrity as integrity_service
    from backend.services import attempt_events
    everything = attempt_events.timeline(
        se.id, evidence_url=lambda v: (url_for('faculty.violation_evidence', violation_id=v.id)
                                       if _evidence_file(v) else None))
    student = se.student
    return jsonify({
        "success": True,
        "student": {"name": (student.full_name or student.username) if student else 'Removed student',
                    "prn": (student.prn_number if student else None) or ''},
        "tab_switches": se.tab_switch_count or 0,
        "events": everything['events'],
        "counts": everything['counts'],
        "flag_total": everything['flags'],
        "integrity": integrity_service.assess(se).as_dict(),
        "total_violations": se.total_violations or 0,
        "proctoring_status": se.proctoring_status or 'active',
        "calibration_completed": bool(se.calibration_completed),
        "is_invalidated": bool(se.is_invalidated),
        "faculty_review_note": se.faculty_review_note,
        "recent_violations": [{
            "id": v.id,
            "type": v.violation_type,
            "severity": v.severity,
            "message": v.message,
            "timestamp": (v.timestamp.isoformat() + 'Z') if v.timestamp else None,
            "evidence_url": (url_for('faculty.violation_evidence', violation_id=v.id)
                             if _evidence_file(v) else None),
        } for v in violations],
    })


@faculty_bp.route('/api/faculty/review-exam/<int:student_exam_id>', methods=['POST'])
@login_required
@staff_required
def review_exam(student_exam_id):
    """Accept or invalidate an attempt after reviewing its proctoring flags."""
    se = _staff_attempt_or_none(student_exam_id)
    if not se:
        return jsonify({"success": False, "error": "Not found"}), 404

    data = request.get_json(silent=True) or request.form
    action = (data.get('action') or '').strip().lower()
    note = (data.get('note') or '').strip()[:2000]

    if action == 'invalidate':
        if not note:
            return jsonify({"success": False,
                            "error": "Please give a reason for invalidating this attempt."}), 400
        if not se.is_invalidated:
            notifications.attempt_reviewed(se, invalidated=True)
        se.is_invalidated = True
    elif action == 'accept':
        se.is_invalidated = False
        note = note or 'Reviewed — no issue found'
    else:
        return jsonify({"success": False, "error": "Unknown action."}), 400

    se.faculty_review_note = note
    se.reviewed_by = current_user.id
    se.reviewed_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"success": True, "is_invalidated": se.is_invalidated})


@faculty_bp.route('/faculty/attempt/<int:student_exam_id>/id-card.jpg')
@login_required
@staff_required
def id_card_photo(student_exam_id):
    """The ID-card photo a student showed, for staff of that exam."""
    se = _staff_attempt_or_none(student_exam_id)
    if not se or not se.id_card_path:
        return "Not found", 404
    from backend.services.retention import evidence_file
    path = evidence_file(se.id_card_path)
    if not path:
        return "Not found", 404
    resp = send_file(path, mimetype='image/jpeg', max_age=0)
    resp.headers['Cache-Control'] = 'no-store, private'
    return resp


@faculty_bp.route('/faculty/violation/<int:violation_id>/evidence')
@login_required
@staff_required
def violation_evidence(violation_id):
    """Serve an evidence image to staff who can access the exam."""
    v = ExamViolation.query.get_or_404(violation_id)
    if not _staff_attempt_or_none(v.student_exam_id):
        return "Not found", 404
    path = _evidence_file(v)
    if not path:
        return "Not found", 404
    return send_file(path, mimetype='image/jpeg', max_age=0)


@faculty_bp.route('/api/faculty/violation/<int:violation_id>/evidence', methods=['DELETE', 'POST'])
@login_required
@staff_required
def delete_violation_evidence(violation_id):
    """Delete one evidence image. The violation row itself is kept."""
    v = ExamViolation.query.get_or_404(violation_id)
    if not _staff_attempt_or_none(v.student_exam_id):
        return jsonify({"success": False, "error": "Not found"}), 404
    path = _evidence_file(v)
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
    v.evidence_path = None
    db.session.commit()
    return jsonify({"success": True})
