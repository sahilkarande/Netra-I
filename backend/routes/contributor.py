"""Question contributors (docs/security/STEP7_PLAN.md): add sealed questions to the banks of the
exams they are invited to. A question is sealed as it is saved and can never be opened here
again, by its contributor or anyone else; contributors see only tags and counts.
"""
from functools import wraps

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.database import db
from backend.models import Exam, ExamContributor, Question, User
from backend.services import bank_import, secure_exams

contributor_bp = Blueprint('contributor', __name__)


def contributor_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not secure_exams.enabled():
            abort(404)
        if getattr(current_user, 'role', None) != 'contributor':
            if request.method != 'GET':
                return 'Access denied', 403
            flash('Access denied', 'error')
            return redirect(url_for('auth.index'))
        return view(*args, **kwargs)
    return wrapped


def _invited_exam_or_404(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    if not ExamContributor.query.filter_by(exam_id=exam.id, user_id=current_user.id).first():
        abort(404)
    return exam


@contributor_bp.route('/contributor')
@login_required
@contributor_required
def contributor_dashboard():
    exams = (Exam.query.join(ExamContributor, ExamContributor.exam_id == Exam.id)
             .filter(ExamContributor.user_id == current_user.id).order_by(Exam.start_time.desc()).all())
    mine = dict(db.session.query(Question.exam_id, db.func.count(Question.id))
                .filter(Question.contributed_by == current_user.id).group_by(Question.exam_id))
    owners = {u.id: u for u in User.query.filter(User.id.in_([e.creator_id for e in exams] or [0]))}
    rows = [{'exam': e, 'mine': mine.get(e.id, 0), 'owner': owners.get(e.creator_id),
             'open': secure_exams.contribution_problem(e) is None} for e in exams]
    return render_template('contributor/dashboard.html', rows=rows)


@contributor_bp.route('/contributor/exam/<int:exam_id>')
@login_required
@contributor_required
def contributor_exam(exam_id):
    exam = _invited_exam_or_404(exam_id)
    mine = (Question.query.filter_by(exam_id=exam.id, contributed_by=current_user.id)
            .order_by(Question.id.desc()).all())
    sections = sorted({r['section'] for r in exam.get_bank_rules()}, key=str.lower)
    return render_template('contributor/exam.html', exam=exam, mine=mine, sections=sections,
                           problem=secure_exams.contribution_problem(exam))


def _form_images():
    """The optional images of the "Add a question" form, made safe (STEP8_PLAN D16)."""
    images = {}
    for slot in 'qabcd':
        upload = request.files.get(f'image_{slot}')
        if upload and upload.filename:
            images[slot] = bank_import.normalise_image(upload.read(bank_import.MAX_IMAGE_BYTES + 1))
    return images


@contributor_bp.route('/contributor/exam/<int:exam_id>/question', methods=['POST'])
@login_required
@contributor_required
def contributor_add(exam_id):
    exam = _invited_exam_or_404(exam_id)
    f = request.form
    data = {'kind': f.get('kind'), 'text': f.get('text'), 'section': f.get('section'),
            'difficulty': f.get('difficulty'), 'correct': f.get('correct'),
            'accepted': (f.get('accepted') or '').splitlines(), **{k: f.get(f'option_{k}') for k in 'abcd'}}
    try:
        data['images'] = _form_images()
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
    try:
        secure_exams.contribute(exam, current_user, data)
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
    current_app.logger.info('contributor %s added a question to exam %s', current_user.id, exam.id)
    flash('Saved and sealed. Nobody can read it now, you included.', 'success')
    return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))


@contributor_bp.route('/contributor/exam/<int:exam_id>/question/<int:question_id>/remove', methods=['POST'])
@login_required
@contributor_required
def contributor_remove(exam_id, question_id):
    exam = _invited_exam_or_404(exam_id)
    try:
        secure_exams.remove_contribution(exam, current_user, question_id)
    except ValueError as exc:
        flash(str(exc), 'error')
    else:
        flash('Question removed from the bank.', 'success')
    return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))


# ── Bulk import (STEP8_PLAN.md) ──────────────────────────────────────────────────────────

@contributor_bp.route('/contributor/import-sample.<fmt>')
@login_required
@contributor_required
def contributor_import_sample(fmt):
    if fmt not in bank_import.FORMATS:
        abort(404)
    body, mime, name = bank_import.sample_file(fmt)
    return Response(body, mimetype=mime, headers={'Content-Disposition': f'attachment; filename={name}'})


@contributor_bp.route('/contributor/exam/<int:exam_id>/import', methods=['POST'])
@login_required
@contributor_required
def contributor_import_check(exam_id):
    """Read and check a question file; nothing is saved until the contributor seals it."""
    exam = _invited_exam_or_404(exam_id)
    back = redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
    problem = secure_exams.contribution_problem(exam)
    if problem:
        flash(problem, 'error')
        return back
    upload = request.files.get('file')
    if not upload or not upload.filename:
        flash('Choose the question file.', 'error')
        return back
    zipped = request.files.get('images')
    try:
        rows = bank_import.read_rows(upload.filename, upload.read(bank_import.MAX_FILE_BYTES + 1))
        images = bank_import.ImageZip(zipped.read(bank_import.MAX_ZIP_BYTES + 1)
                                      if zipped and zipped.filename else None)
    except ValueError as exc:
        flash(str(exc), 'error')
        return back
    items, errors = bank_import.to_contributions(rows, images)
    token = bank_import.hold(current_user.id, exam.id, items, upload.filename) if not errors else None
    if errors:
        bank_import.drop(current_user.id, exam.id)
    return render_template('contributor/import_check.html', exam=exam, filename=upload.filename,
                           rows=bank_import.preview(items), total=len(rows), errors=errors, token=token)


@contributor_bp.route('/contributor/exam/<int:exam_id>/import/seal', methods=['POST'])
@login_required
@contributor_required
def contributor_import_seal(exam_id):
    exam = _invited_exam_or_404(exam_id)
    entry = bank_import.held(current_user.id, exam.id, request.form.get('token', ''))
    if entry is None:
        flash('That import has expired. Choose the file again.', 'error')
        return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
    try:
        added = secure_exams.contribute_many(exam, current_user, entry['items'])
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
    finally:
        bank_import.drop(current_user.id, exam.id)
    current_app.logger.info('contributor %s imported %s questions to exam %s', current_user.id, len(added), exam.id)
    flash(f'{len(added)} question{"s" if len(added) != 1 else ""} saved and sealed. Nobody can read them now, you included.',
          'success')
    return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))


@contributor_bp.route('/contributor/exam/<int:exam_id>/import/cancel', methods=['POST'])
@login_required
@contributor_required
def contributor_import_cancel(exam_id):
    exam = _invited_exam_or_404(exam_id)
    bank_import.drop(current_user.id, exam.id)
    flash('Import cancelled. Nothing was saved.', 'success')
    return redirect(url_for('contributor.contributor_exam', exam_id=exam.id))
