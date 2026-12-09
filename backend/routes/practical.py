"""Practical exams (SQL now, Python later): a workspace of their own, apart
from the MCQ exam pages.

    GET  /faculty/practical                    the teacher's practical exams
    GET  /faculty/practical/new                new practical exam (short form)
    POST /faculty/practical/new
    GET  /faculty/practical/<id>?tab=...       workspace: database, questions, publish
    POST /api/faculty/practical/<id>/database  check (and save) the shared database
    POST /api/faculty/practical/<id>/settings  title, timing, proctoring, who, open/closed

The database (tables and test cases) is set once per exam. Questions made in
the workspace use it ("shared") unless the teacher gives one question its
own tables. Changing the database re-checks every shared question first and
saves nothing if any correct answer stops working on the new data.
"""
import json

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.database import db
from backend.models import Exam, Question, StudentExam, User
from backend.routes.faculty import _faculty_can_access_exam, _get_faculty_exams, staff_required
from backend.services import account_service, notifications, sql_judge, sql_pool
from backend.services.time_service import utc_to_local

practical_bp = Blueprint('practical', __name__)

LANGUAGES = {'sql': 'SQL', 'python': 'Python'}
AVAILABLE = ('sql', 'python')
TABS = ('database', 'questions', 'publish')

# Proctoring choices for practicals: three plain presets instead of the long panel
PRESETS = {
    'standard': {'label': 'Standard', 'desc': 'Camera, face and phone checks, tab switches counted.',
                 'settings': {'camera_enabled': True, 'face_detection': True, 'head_pose': True,
                              'object_detection': True, 'voice_detection': False, 'tab_switch': True,
                              'sensitivity': 'medium', 'id_card_check': False}},
    'strict': {'label': 'Strict', 'desc': 'Everything in Standard, plus voice and an ID-card check at the start, at high sensitivity.',
               'settings': {'camera_enabled': True, 'face_detection': True, 'head_pose': True,
                            'object_detection': True, 'voice_detection': True, 'tab_switch': True,
                            'sensitivity': 'high', 'id_card_check': True}},
    'light': {'label': 'Light', 'desc': 'No camera. Only tab switches and copy/paste are watched.',
              'settings': {'camera_enabled': False, 'face_detection': False, 'head_pose': False,
                           'object_detection': False, 'voice_detection': False, 'tab_switch': True,
                           'sensitivity': 'low', 'identity_check': False, 'id_card_check': False}},
}


def _preset_of(exam):
    s = exam.get_proctor_settings()
    if not s.get('camera_enabled', True):
        return 'light'
    return 'strict' if s.get('voice_detection') or s.get('sensitivity') == 'high' else 'standard'


def _practical_or_404(exam_id):
    exam = db.session.get(Exam, exam_id)
    if not exam or not exam.is_practical or not _faculty_can_access_exam(exam):
        abort(404)
    return exam


def _status(exam, n_questions):
    if not n_questions:
        return 'draft', 'Draft · no questions yet', 'neutral'
    if exam.force_ended:
        return 'ended', 'Ended', 'neutral'
    if not exam.is_active:
        return 'closed', 'Closed to students', 'warning'
    return 'open', 'Open to students', 'success'


def _questions(exam):
    from backend.services.exam_service import paper_order
    return [q for q in paper_order(exam.questions) if q.is_code]


# ── List ────────────────────────────────────────────────────────────────────

@practical_bp.route('/faculty/practical')
@login_required
@staff_required
def practical_list():
    exams = [e for e in _get_faculty_exams() if e.is_practical]
    rows = []
    for e in exams:
        qs = [q for q in e.questions if q.is_code]
        attempts = StudentExam.query.filter_by(exam_id=e.id).filter(StudentExam.status != 'not_started').count()
        code, label, tone = _status(e, len(qs))
        rows.append({'exam': e, 'questions': len(qs), 'points': sum(q.points or 1 for q in qs),
                     'attempts': attempts, 'status': code, 'status_label': label, 'tone': tone,
                     'language': LANGUAGES.get(e.get_practical_spec()['language'], 'SQL')})
    return render_template('practical/list.html', rows=rows)


# ── New ─────────────────────────────────────────────────────────────────────

@practical_bp.route('/faculty/practical/new', methods=['GET', 'POST'])
@login_required
@staff_required
def practical_new():
    form = request.form if request.method == 'POST' else {}
    if request.method == 'POST':
        from backend.services import exam_builder
        language = form.get('language') if form.get('language') in AVAILABLE else 'sql'
        preset = form.get('preset') if form.get('preset') in PRESETS else 'standard'
        data = {
            'title': form.get('title'), 'description': form.get('description'),
            'duration_minutes': form.get('duration_minutes'), 'passing_score': form.get('passing_score'),
            'start_time': form.get('start_time'), 'end_time': form.get('end_time'),
            'exam_mode': 'classroom', 'randomize_questions': 'false', 'allow_calculator': 'false',
            # A draft until the teacher opens it on the Publish tab
            'is_active': 'false', 'allow_all_students': 'true', 'require_access_key': 'true',
            'proctor_settings_json': json.dumps(PRESETS[preset]['settings']),
        }
        errors, exam = exam_builder.build_exam(data, current_user)
        if errors:
            for message in errors:
                flash(message, 'error')
            return render_template('practical/new.html', form=form, presets=PRESETS,
                                   languages=LANGUAGES, available=AVAILABLE), 400
        exam.kind = 'practical'
        exam.practical_spec = json.dumps({'language': language, 'tables': '',
                                          'test_cases': [{'name': 'Sample', 'data': ''}]})
        db.session.add(exam)
        db.session.flush()
        notifications.exam_created(exam, current_user)
        db.session.commit()
        if language == 'python':
            flash(f'"{exam.title}" created. Add its first question.', 'success')
            return redirect(url_for('python_questions.python_question_page', exam_id=exam.id))
        flash(f'"{exam.title}" created. Set up its database next.', 'success')
        return redirect(url_for('practical.practical_workspace', exam_id=exam.id, tab='database'))
    return render_template('practical/new.html', form=form, presets=PRESETS,
                           languages=LANGUAGES, available=AVAILABLE)


# ── Workspace ───────────────────────────────────────────────────────────────

@practical_bp.route('/faculty/practical/<int:exam_id>')
@login_required
@staff_required
def practical_workspace(exam_id):
    exam = _practical_or_404(exam_id)
    tab = request.args.get('tab')
    questions = _questions(exam)
    spec = exam.get_practical_spec()
    python = spec.get('language') == 'python'
    if tab not in TABS or (python and tab == 'database'):
        tab = 'questions' if python or (spec.get('tables') or '').strip() else 'database'
    code, label, tone = _status(exam, len(questions))

    students = account_service.scoped_students_query(current_user).order_by(User.full_name).all()
    batches = {}
    for s in students:
        batches.setdefault(s.batch or 'No batch', []).append(s.id)
    allowed = {int(x) for x in (exam.allowed_students or '').split(',') if x.strip().isdigit()}
    chosen = [b for b, ids in batches.items() if allowed and set(ids) <= allowed]
    attempts = StudentExam.query.filter_by(exam_id=exam.id).filter(StudentExam.status != 'not_started').count()

    cards = []
    for q in questions:
        s = q.get_sql_spec()
        cards.append({'q': q, 'kind': q.kind, 'mode': s.get('mode', 'select'), 'cases': len(s.get('cases') or []),
                      'shared': s.get('shared', False), 'solution': s.get('solution', ''),
                      'ready': bool(s.get('expected'))})
    def local_input(value):
        local = utc_to_local(value)
        return local.strftime('%Y-%m-%dT%H:%M') if local else ''

    return render_template(
        'practical/workspace.html', window={'start': local_input(exam.start_time), 'end': local_input(exam.end_time)}, exam=exam, tab=tab, spec=spec, cards=cards,
        status=code, status_label=label, status_tone=tone, language=LANGUAGES.get(spec['language'], 'SQL'),
        presets=PRESETS, preset=_preset_of(exam), python=python, batches=sorted(batches.items()), chosen=chosen,
        student_total=len(students), attempts=attempts,
        total_points=sum(q.points or 1 for q in questions),
        limits={'cases': sql_judge.MAX_CASES})


# ── Database ────────────────────────────────────────────────────────────────

def _clean_cases(raw):
    cases = []
    for i, c in enumerate((raw or [])[:sql_judge.MAX_CASES + 1]):
        if not isinstance(c, dict):
            continue
        name = str(c.get('name') or '').strip()[:60] or ('Sample' if not cases else f'Hidden {len(cases)}')
        cases.append({'name': name, 'data': str(c.get('data') or '').replace('\r\n', '\n').strip()})
    return cases


@practical_bp.route('/api/faculty/practical/<int:exam_id>/database', methods=['POST'])
@login_required
@staff_required
def practical_database(exam_id):
    """Build every test case and show its tables. With save=true, also store
    it and move every shared question onto it (all or nothing)."""
    exam = _practical_or_404(exam_id)
    payload = request.get_json(silent=True) or {}
    tables = str(payload.get('tables') or '').replace('\r\n', '\n').strip()
    cases = _clean_cases(payload.get('test_cases'))
    errors = []
    if not tables:
        errors.append('Write the CREATE TABLE statements.')
    elif len(tables) > sql_judge.MAX_SCHEMA:
        errors.append(f'The table statements are too long (over {sql_judge.MAX_SCHEMA} characters).')
    if not cases or not cases[0]['data']:
        errors.append('Add the sample rows (INSERT statements) for the first test case.')
    if len(cases) > sql_judge.MAX_CASES:
        errors.append(f'At most {sql_judge.MAX_CASES} test cases.')
    if any(len(c['data']) > sql_judge.MAX_CASE_DATA for c in cases):
        errors.append('A test case has too much data.')
    if errors:
        return jsonify({'success': False, 'errors': errors}), 400

    jobs = [{'setup': [tables, c['data']], 'mode': 'select', 'sql': '', 'describe': True} for c in cases]
    try:
        results = sql_pool.run(jobs)
    except RuntimeError as exc:
        return jsonify({'success': False, 'errors': [f'The SQL checker is not available right now ({exc}).']}), 503
    shown = []
    for c, res in zip(cases, results):
        if not res.get('ok'):
            errors.append(f'{c["name"]}: {res.get("error")}')
        shown.append({'name': c['name'], 'tables': res.get('schema') or [], 'error': None if res.get('ok') else res.get('error')})
    if errors or not payload.get('save'):
        return jsonify({'success': not errors, 'errors': errors, 'cases': shown}), (400 if errors else 200)

    # Move every shared question onto the new database; refuse if one breaks
    updates = []
    for q in _questions(exam):
        spec = q.get_sql_spec()
        if not spec.get('shared'):
            continue
        new, problems = sql_judge.normalise_spec(dict(spec, schema=tables, cases=cases))
        if not problems:
            new, problems = sql_judge.prepare(new, sql_pool.run)
        if problems:
            errors.extend(f'Question "{_short(q.question_text)}": {p}' for p in problems[:2])
            continue
        new['shared'] = True
        updates.append((q, new, new['version'] != spec.get('version')))
    if errors:
        return jsonify({'success': False, 'cases': shown,
                        'errors': ['Nothing was saved, because these correct answers do not work on the new '
                                   'database:'] + errors}), 400

    spec = exam.get_practical_spec()
    spec.update(tables=tables, test_cases=cases)
    exam.practical_spec = json.dumps(spec)
    changed = 0
    for q, new, did_change in updates:
        q.sql_spec = json.dumps(new)
        changed += did_change
    db.session.commit()
    remarked = 0
    if changed:
        from backend.services.exam_service import rescore_exam
        remarked = rescore_exam(exam.id)
    current_app.logger.info('Practical %s database saved by %s (%d questions moved)', exam.id,
                            current_user.username, len(updates))
    return jsonify({'success': True, 'cases': shown, 'questions_updated': len(updates), 'remarked': remarked})


def _short(text, n=50):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n - 1] + '…'


# ── Settings and publishing ─────────────────────────────────────────────────

@practical_bp.route('/api/faculty/practical/<int:exam_id>/settings', methods=['POST'])
@login_required
@staff_required
def practical_settings(exam_id):
    from backend.services import exam_builder
    exam = _practical_or_404(exam_id)
    p = request.get_json(silent=True) or {}

    form = {'title': p.get('title'), 'description': p.get('description'),
            'duration_minutes': p.get('duration_minutes'), 'passing_score': p.get('passing_score'),
            'start_time': p.get('start_time'), 'end_time': p.get('end_time')}
    errors, clean = exam_builder.validate(form)
    open_it = bool(p.get('open'))
    if open_it and not _questions(exam):
        errors.append('Add at least one question before opening the exam to students.')

    access = p.get('access') if p.get('access') in ('all', 'batches') else 'all'
    allowed_ids = []
    if access == 'batches':
        wanted = set(str(b) for b in (p.get('batches') or []))
        if not wanted:
            errors.append('Choose at least one batch, or let all your students sit it.')
        for s in account_service.scoped_students_query(current_user).all():
            if (s.batch or 'No batch') in wanted:
                allowed_ids.append(s.id)
        if wanted and not allowed_ids:
            errors.append('No students in the chosen batches.')
    if errors:
        return jsonify({'success': False, 'errors': errors}), 400

    duration_changed = clean['duration_minutes'] != exam.duration_minutes
    for key in ('title', 'description', 'duration_minutes', 'passing_score', 'start_time', 'end_time'):
        setattr(exam, key, clean[key])
    preset = p.get('preset') if p.get('preset') in PRESETS else _preset_of(exam)
    settings = exam_builder.build_proctor_settings({'proctor_settings_json': json.dumps(
        dict(exam.get_proctor_settings(), **PRESETS[preset]['settings']))})
    exam.proctor_settings = json.dumps(settings)
    exam.enable_proctoring = bool(settings.get('camera_enabled', True))
    exam.allow_all_students = access == 'all'
    exam.allowed_students = None if access == 'all' else ','.join(str(i) for i in sorted(allowed_ids))
    was_open = bool(exam.is_active)
    exam.is_active = open_it
    if open_it:
        exam.force_ended = False
        exam.status = 'active'
    db.session.commit()
    from backend.routes.exam import exam_room
    from backend.socket_io import socketio
    if open_it and not was_open:
        socketio.emit('exam_reactivated', {'exam_id': exam.id}, to=exam_room(exam.id))
    if duration_changed:
        # Open exam pages re-read their time now, not at their next check
        socketio.emit('time_extended', {'exam_id': exam.id}, to=exam_room(exam.id))
    return jsonify({'success': True, 'open': open_it,
                    'students': None if access == 'all' else len(allowed_ids)})
