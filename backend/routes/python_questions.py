"""Python questions: teachers write test inputs and the correct program.

    GET  /faculty/exam/<id>/python-question[/<qid>]          editor
    POST /api/faculty/exam/<id>/python-question[/<qid>]      save (JSON)
    POST /api/faculty/exam/<id>/python-question/<qid>/delete
    POST /api/faculty/python/check                           run the correct program
                                                             (and a trial answer) on
                                                             every test case

Saving runs the correct program on every input in the sandbox and keeps the
outputs, so marking never depends on the teacher's program again. Editing a
question students answered re-marks the exam. The spec is stored in
question.sql_spec (the column holds the spec of every code question).
"""
import json

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from backend.database import db
from backend.models import Exam, Question, StudentAnswer
from backend.routes.faculty import _faculty_can_access_exam, staff_required
from backend.services import py_judge

py_bp = Blueprint('python_questions', __name__)

QUESTION_TEXT_MAX = 5000


def _exam_or_404(exam_id):
    exam = db.session.get(Exam, exam_id)
    if not exam or not _faculty_can_access_exam(exam):
        abort(404)
    return exam


def _question_or_404(exam, question_id):
    q = db.session.get(Question, question_id)
    if not q or q.exam_id != exam.id or q.kind != 'python':
        abort(404)
    return q


def _back_url(exam):
    if exam.is_practical:
        return url_for('practical.practical_workspace', exam_id=exam.id, tab='questions')
    return url_for('faculty.view_exam', exam_id=exam.id)


def _errors(errors, status=400):
    return jsonify({'success': False, 'errors': errors}), status


@py_bp.route('/faculty/exam/<int:exam_id>/python-question')
@py_bp.route('/faculty/exam/<int:exam_id>/python-question/<int:question_id>')
@login_required
@staff_required
def python_question_page(exam_id, question_id=None):
    exam = _exam_or_404(exam_id)
    from backend.services import secure_exams
    if secure_exams.edit_refusal(exam):          # protected: the spec is sealed, nothing to edit
        flash(secure_exams.edit_refusal(exam), 'info')
        return redirect(url_for('faculty.view_exam', exam_id=exam.id))
    question = _question_or_404(exam, question_id) if question_id else None
    answered = bool(question and StudentAnswer.query.filter_by(question_id=question.id).first())
    spec = question.get_sql_spec() if question else {}
    for k in ('expected', 'version'):
        spec.pop(k, None)
    data = {'text': question.question_text if question else '', 'points': (question.points or 1) if question else 1,
            'section': (question.section or '') if question else '', 'spec': spec}
    return render_template('faculty/python_question.html', exam=exam, question=question, answered=answered,
                           data=data, back=_back_url(exam), sandbox=py_judge.available(),
                           limits={'cases': py_judge.MAX_CASES, 'time': py_judge.TIME_LIMIT,
                                   'memory': py_judge.MEMORY_MB})


@py_bp.route('/api/faculty/exam/<int:exam_id>/python-question', methods=['POST'])
@py_bp.route('/api/faculty/exam/<int:exam_id>/python-question/<int:question_id>', methods=['POST'])
@login_required
@staff_required
def save_python_question(exam_id, question_id=None):
    exam = _exam_or_404(exam_id)
    from backend.services import secure_exams
    if secure_exams.edit_refusal(exam):
        return _errors([secure_exams.edit_refusal(exam)], 409)
    question = _question_or_404(exam, question_id) if question_id else None
    payload = request.get_json(silent=True) or {}
    errors = []
    text = str(payload.get('text') or '').strip()
    if not text:
        errors.append('Write the question.')
    elif len(text) > QUESTION_TEXT_MAX:
        errors.append(f'The question is too long (over {QUESTION_TEXT_MAX} characters).')
    try:
        points = float(payload.get('points') or 1)
        if not 0 < points <= 100:
            raise ValueError
    except (TypeError, ValueError):
        errors.append('Points must be a number from 0.5 to 100.')
        points = 1
    section = str(payload.get('section') or '').strip()[:80] or None
    spec, spec_errors = py_judge.normalise_spec(payload.get('spec'))
    errors += spec_errors
    if errors:
        return _errors(errors)
    spec, run_errors = py_judge.prepare(spec)
    if run_errors:
        return _errors(run_errors)

    changed = question is not None and (question.get_sql_spec().get('version') != spec['version']
                                        or (question.points or 1) != points)
    if question is None:
        next_order = (db.session.query(func.max(Question.order_number)).filter_by(exam_id=exam.id).scalar() or 0)
        question = Question(exam_id=exam.id, question_type='python', option_a='', option_b='', correct_answer='',
                            order_number=next_order + 1)
        db.session.add(question)
    question.question_text = text
    question.points = points
    question.section = section
    question.sql_spec = json.dumps(spec)
    db.session.commit()
    remarked = 0
    if changed:
        from backend.services.exam_service import rescore_exam
        remarked = rescore_exam(exam.id)
    current_app.logger.info('Python question %s saved by %s (exam %s)', question.id, current_user.username, exam.id)
    return jsonify({'success': True, 'id': question.id, 'remarked': remarked, 'redirect': _back_url(exam)})


@py_bp.route('/api/faculty/exam/<int:exam_id>/python-question/<int:question_id>/delete', methods=['POST'])
@login_required
@staff_required
def delete_python_question(exam_id, question_id):
    exam = _exam_or_404(exam_id)
    from backend.services import secure_exams
    if secure_exams.edit_refusal(exam):
        return _errors([secure_exams.edit_refusal(exam)], 409)
    question = _question_or_404(exam, question_id)
    if StudentAnswer.query.filter_by(question_id=question.id).first():
        return _errors(['Students have already answered this question. Use "Fix a question" on the analytics '
                        'page to drop it from marking instead.'], 409)
    db.session.delete(question)
    db.session.commit()
    return jsonify({'success': True, 'redirect': _back_url(exam)})


@py_bp.route('/api/faculty/python/check', methods=['POST'])
@login_required
@staff_required
def check_python():
    """Run the correct program on every input and show each output. With
    'trial', also mark that program the way a student's answer would be."""
    payload = request.get_json(silent=True) or {}
    spec, errors = py_judge.normalise_spec(payload.get('spec'))
    if errors:
        return _errors(errors)
    cases = []
    for case in spec['cases']:
        res = py_judge.run(spec['solution'], case['input'])
        if res.get('unavailable'):
            return _errors([res['error']], 503)
        cases.append({'name': case['name'], 'visible': case['visible'], 'input': case['input'],
                      'result': {k: res.get(k) for k in ('ok', 'stdout', 'error', 'ms')}})
    out = {'success': True, 'cases': cases}
    trial = str(payload.get('trial') or '')
    if trial.strip():
        if any(not c['result']['ok'] for c in cases):
            out['trial_error'] = 'Fix the correct program first.'
        else:
            prepared = dict(spec, expected=[c['result']['stdout'] for c in cases], version='trial')
            out['trial'] = py_judge.grade(prepared, trial)
    return jsonify(out)
