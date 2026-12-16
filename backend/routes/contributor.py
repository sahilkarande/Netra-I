"""Question contributors (docs/security/STEP7_PLAN.md): add sealed questions to the banks of the
exams they are invited to. A question is sealed as it is saved and can never be opened here
again, by its contributor or anyone else; contributors see only tags and counts.
"""
from functools import wraps

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.database import db
from backend.models import Exam, ExamContributor, Question, User
from backend.services import secure_exams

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
