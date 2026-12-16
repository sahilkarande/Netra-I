"""Examination Security Officer: release and lock protected papers, run the marking
(docs/security/STEP2_PLAN.md, STEP3_PLAN.md).

The ESO sees exam details only, never questions. Releasing and marking need the passphrase and
the key file from the USB stick; both are used in memory for this request and never stored.
"""
from datetime import datetime
from functools import wraps

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.database import db
from backend.models import Exam, ExamKey, Question, SecureAudit, User
from backend.services import secure_content as sc
from backend.services import secure_exams, throttle

eso_bp = Blueprint('eso', __name__)

UNLOCK_FAILURES = 5          # wrong passphrase / key file per ESO account, per 10 minutes
UNLOCK_WINDOW_MIN = 10


def eso_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not secure_exams.enabled():
            abort(404)
        if getattr(current_user, 'role', None) != 'eso':
            if request.method != 'GET':
                return 'Access denied', 403
            flash('Access denied', 'error')
            return redirect(url_for('auth.index'))
        return view(*args, **kwargs)
    return wrapped


def _protected_exams():
    exams = Exam.query.filter_by(is_protected=True).order_by(Exam.start_time.desc()).all()
    owners = {u.id: u for u in User.query.filter(User.id.in_([e.creator_id for e in exams] or [0]))}
    counts = dict(db.session.query(Question.exam_id, db.func.count(Question.id))
                  .filter(Question.exam_id.in_([e.id for e in exams] or [0])).group_by(Question.exam_id))
    now = datetime.utcnow()
    rows = []
    for e in exams:
        until = secure_exams.unlocked_until(e, now=now)
        ended = bool(e.end_time and now > e.end_time) and not until
        sealed_key = secure_exams.has_sealed_key(e)
        rows.append({'exam': e, 'owner': owners.get(e.creator_id), 'questions': counts.get(e.id, 0),
                     'until': until, 'ended': ended, 'sealed_key': sealed_key,
                     'markable': sealed_key and secure_exams.marking_problem(e, now=now) is None,
                     'package': (e.force_ended or bool(e.end_time and now > e.end_time))
                                and secure_exams.seals_answers(e)})
    return rows


@eso_bp.route('/eso')
@login_required
@eso_required
def eso_dashboard():
    kit, _ = secure_exams.active_kit()
    rows = _protected_exams()
    audit = SecureAudit.query.order_by(SecureAudit.id.desc()).limit(30).all()
    names = {u.id: (u.full_name or u.username)
             for u in User.query.filter(User.id.in_({a.user_id for a in audit if a.user_id} or {0}))}
    titles = {e.id: e.title for e in Exam.query.filter(Exam.id.in_({a.exam_id for a in audit if a.exam_id} or {0}))}
    return render_template('eso/dashboard.html', kit=kit, rows=rows, audit=audit, names=names, titles=titles,
                           unlockable=[r for r in rows if not r['until'] and not r['ended']],
                           markable=[r for r in rows if r['markable']])


def _factors(key):
    """(kit bytes, passphrase) from the form, or None if this ESO is locked out."""
    locked, minutes = throttle.is_locked_out(key, UNLOCK_FAILURES, UNLOCK_WINDOW_MIN)
    if locked:
        flash(f'Too many failed attempts. Try again in {minutes} minute(s).', 'error')
        return None
    upload = request.files.get('kit')
    return (upload.read(secure_exams.MAX_KIT_BYTES + 1) if upload else b''), request.form.get('passphrase', '')


@eso_bp.route('/eso/unlock', methods=['POST'])
@login_required
@eso_required
def eso_unlock():
    exam = db.session.get(Exam, request.form.get('exam_id', type=int) or 0)
    if not exam or not exam.is_protected:
        flash('Choose a protected exam.', 'error')
        return redirect(url_for('eso.eso_dashboard'))
    key = f'eso-unlock:{current_user.id}'
    factors = _factors(key)
    if factors is None:
        return redirect(url_for('eso.eso_dashboard'))
    try:
        secure_exams.unlock(exam, *factors)
    except sc.OutsideWindow:
        flash('This paper can be released only from 15 minutes before the exam opens until it closes.', 'error')
    except sc.Revoked:
        flash('This exam or the security key has been revoked; the paper cannot be released.', 'error')
    except sc.IntegrityError:
        # The exam's key record failed its check (changed in the database), not a wrong factor
        flash('This exam\'s key record failed its check, so the paper was not released. It may have been '
              'changed in the database; see Recent activity.', 'error')
    except sc.AuthorizationError:
        throttle.record(key, UNLOCK_WINDOW_MIN)
        db.session.commit()
        flash('Wrong passphrase or security key file.', 'error')
    else:
        throttle.clear(key)
        db.session.commit()
        current_app.logger.info('ESO %s released exam %s', current_user.username, exam.id)
        flash(f'"{exam.title}" is released until it closes.', 'success')
    return redirect(url_for('eso.eso_dashboard'))


@eso_bp.route('/eso/exam/<int:exam_id>/lock', methods=['POST'])
@login_required
@eso_required
def eso_lock(exam_id):
    exam = db.get_or_404(Exam, exam_id)
    secure_exams.lock(exam)
    flash(f'"{exam.title}" is locked again. Students who reload will wait until it is released.', 'success')
    return redirect(url_for('eso.eso_dashboard'))


@eso_bp.route('/eso/mark', methods=['POST'])
@login_required
@eso_required
def eso_mark():
    """Marking run: opens the sealed answer key in memory and marks every finished attempt."""
    exam = db.session.get(Exam, request.form.get('exam_id', type=int) or 0)
    if not exam or not exam.is_protected:
        flash('Choose a protected exam.', 'error')
        return redirect(url_for('eso.eso_dashboard'))
    key = f'eso-unlock:{current_user.id}'          # one failure count for every use of the factors
    factors = _factors(key)
    if factors is None:
        return redirect(url_for('eso.eso_dashboard'))
    try:
        count = secure_exams.mark(exam, *factors, user=current_user)
    except ValueError as exc:
        flash(str(exc), 'error')
    except sc.Revoked:
        flash('This exam or the security key has been revoked; the answer key cannot be opened.', 'error')
    except sc.IntegrityError:
        # The factors were right but a sealed record failed its check: changed in the database
        db.session.rollback()
        flash('A sealed answer or key record failed its check, so nothing was marked. It may have been '
              'changed in the database; see Recent activity.', 'error')
    except sc.AuthorizationError:
        db.session.rollback()
        throttle.record(key, UNLOCK_WINDOW_MIN)
        db.session.commit()
        flash('Wrong passphrase or security key file.', 'error')
    else:
        throttle.clear(key)
        db.session.commit()
        current_app.logger.info('ESO %s marked exam %s', current_user.username, exam.id)
        flash(f'"{exam.title}" is marked: {count} attempt{"s" if count != 1 else ""}. '
              'Faculty can finish any hand marking and publish the results.', 'success')
    return redirect(url_for('eso.eso_dashboard'))


@eso_bp.route('/eso/exam/<int:exam_id>/answers.netra')
@login_required
@eso_required
def eso_package(exam_id):
    """Encrypted backup of an exam's sealed answers (D9). Unreadable without the ESO's kit."""
    exam = db.get_or_404(Exam, exam_id)
    if not secure_exams.seals_answers(exam):
        abort(404)
    body = secure_exams.response_package(exam)
    db.session.commit()                              # the package_built audit row
    return Response(body, mimetype='application/octet-stream',
                    headers={'Content-Disposition': f'attachment; filename="exam-{exam.id}-answers.netra"',
                             'Cache-Control': 'no-store'})
