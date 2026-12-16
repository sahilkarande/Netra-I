"""SQL questions: teachers write the tables, test cases and correct query.

    GET  /faculty/exam/<id>/sql-question               new question
    GET  /faculty/exam/<id>/sql-question/<qid>         edit
    POST /api/faculty/exam/<id>/sql-question[/<qid>]   save (JSON)
    POST /api/faculty/exam/<id>/sql-question/<qid>/delete
    POST /api/faculty/sql/check                        run the correct query (and
                                                       optionally a trial answer)
                                                       on every test case

Saving runs the correct query on every test case and stores the expected
results, so marking never depends on the teacher's query again. Editing a
question that students already answered re-marks the exam.
"""
import json

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from backend.database import db
from backend.models import Exam, Question, StudentAnswer
from backend.routes.faculty import _faculty_can_access_exam, staff_required
from backend.services import sql_judge, sql_pool

sql_bp = Blueprint('sql_questions', __name__)

QUESTION_TEXT_MAX = 5000


def _exam_or_404(exam_id):
    exam = db.session.get(Exam, exam_id)
    if not exam or not _faculty_can_access_exam(exam):
        abort(404)
    return exam


def _question_or_404(exam, question_id):
    q = db.session.get(Question, question_id)
    if not q or q.exam_id != exam.id or q.kind != 'sql':
        abort(404)
    return q


def _run(jobs):
    return sql_pool.run(jobs)


@sql_bp.route('/faculty/exam/<int:exam_id>/sql-question')
@sql_bp.route('/faculty/exam/<int:exam_id>/sql-question/<int:question_id>')
@login_required
@staff_required
def sql_question_page(exam_id, question_id=None):
    exam = _exam_or_404(exam_id)
    from backend.services import secure_exams
    if secure_exams.edit_refusal(exam):          # protected: the spec is sealed, nothing to edit
        flash(secure_exams.edit_refusal(exam), 'info')
        return redirect(url_for('faculty.view_exam', exam_id=exam.id))
    question = _question_or_404(exam, question_id) if question_id else None
    answered = bool(question and StudentAnswer.query.filter_by(question_id=question.id).first())
    data = {'text': question.question_text if question else '', 'points': (question.points or 1) if question else 1,
            'section': (question.section or '') if question else '', 'spec': question.get_sql_spec() if question else {}}
    for k in ('expected', 'preview', 'version'):
        data['spec'].pop(k, None)
    shared_db = None
    if exam.is_practical:
        db_spec = exam.get_practical_spec()
        shared_db = {'tables': db_spec.get('tables', ''), 'test_cases': db_spec.get('test_cases') or []}
        if question is None:
            # A new question starts on the exam's database
            data['spec'] = {'shared': True, 'schema': shared_db['tables'], 'cases': shared_db['test_cases']}
    data['shared_db'] = shared_db
    return render_template('faculty/sql_question.html', exam=exam, question=question, answered=answered,
                           data=data, back=_back_url(exam),
                           limits={'cases': sql_judge.MAX_CASES, 'query': sql_judge.MAX_QUERY,
                                   'time': sql_judge.TIME_LIMIT})


def _back_url(exam, tab='questions'):
    if exam.is_practical:
        return url_for('practical.practical_workspace', exam_id=exam.id, tab=tab)
    return url_for('faculty.view_exam', exam_id=exam.id)


def _errors(errors, status=400):
    return jsonify({'success': False, 'errors': errors}), status


@sql_bp.route('/api/faculty/exam/<int:exam_id>/sql-question', methods=['POST'])
@sql_bp.route('/api/faculty/exam/<int:exam_id>/sql-question/<int:question_id>', methods=['POST'])
@login_required
@staff_required
def save_sql_question(exam_id, question_id=None):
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

    raw_spec = payload.get('spec') if isinstance(payload.get('spec'), dict) else {}
    if exam.is_practical and raw_spec.get('shared'):
        # Shared questions always use the exam's database as saved, never a copy from the page
        db_spec = exam.get_practical_spec()
        raw_spec = dict(raw_spec, schema=db_spec.get('tables', ''), cases=db_spec.get('test_cases') or [])
        if not (db_spec.get('tables') or '').strip():
            return _errors(['Set up the exam\'s database first (Database tab).'])
    elif not exam.is_practical:
        raw_spec = dict(raw_spec, shared=False)
    spec, spec_errors = sql_judge.normalise_spec(raw_spec)
    errors += spec_errors
    if errors:
        return _errors(errors)
    try:
        spec, run_errors = sql_judge.prepare(spec, _run)
    except RuntimeError as exc:
        return _errors([f'The SQL checker is not available right now ({exc}). Try again.'], 503)
    if run_errors:
        return _errors(run_errors)

    changed_marking = question is not None and question.get_sql_spec().get('version') != spec['version']
    if question is None:
        next_order = (db.session.query(func.max(Question.order_number)).filter_by(exam_id=exam.id).scalar() or 0)
        question = Question(exam_id=exam.id, question_type='sql', option_a='', option_b='', correct_answer='',
                            order_number=next_order + 1)
        db.session.add(question)
    changed_marking = changed_marking or (question.points or 1) != points
    question.question_text = text
    question.points = points
    question.section = section
    question.sql_spec = json.dumps(spec)
    db.session.commit()

    remarked = 0
    if changed_marking:
        from backend.services.exam_service import rescore_exam
        remarked = rescore_exam(exam.id)
    current_app.logger.info('SQL question %s saved by %s (exam %s)', question.id, current_user.username, exam.id)
    return jsonify({'success': True, 'id': question.id, 'remarked': remarked, 'redirect': _back_url(exam)})


@sql_bp.route('/api/faculty/exam/<int:exam_id>/sql-question/<int:question_id>/delete', methods=['POST'])
@login_required
@staff_required
def delete_sql_question(exam_id, question_id):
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


@sql_bp.route('/api/faculty/sql/check', methods=['POST'])
@login_required
@staff_required
def check_sql():
    """Run the correct query on every test case and show each result. With
    'trial', also mark that query the way a student's answer would be."""
    payload = request.get_json(silent=True) or {}
    spec, errors = sql_judge.normalise_spec(payload.get('spec'))
    if errors:
        return _errors(errors)
    try:
        results = _run(sql_judge.jobs_for(spec, spec['solution'], describe_tables=True,
                                          limit=sql_judge.SHOW_ROWS + 1))
    except RuntimeError as exc:
        return _errors([f'The SQL checker is not available right now ({exc}).'], 503)
    cases = []
    for case, res in zip(spec['cases'], results):
        cases.append({'name': case['name'], 'visible': case['visible'], 'tables': res.get('schema') or [],
                      'result': {k: res.get(k) for k in ('ok', 'error', 'columns', 'rows', 'truncated', 'tables', 'ms')}})
    out = {'success': True, 'cases': cases}

    trial = str(payload.get('trial') or '').strip()
    if trial:
        prepared, run_errors = sql_judge.prepare(dict(spec), _run)
        if run_errors:
            out['trial_error'] = 'Fix the correct query first: ' + run_errors[0]
        else:
            out['trial'] = sql_judge.grade(prepared, trial, _run)
    return jsonify(out)
