"""Live staff console: watch an exam while it runs and step in (step 3).

What staff see, per student, refreshed every few seconds:
    online or not, time left, answered so far, integrity, flags, the latest
    flag, tab switches, and a small camera snapshot.

What staff can do:
    send a message (one student or everyone), pause and resume (the clock
    stops), give one student extra time, end one attempt.

Snapshots
    The newest camera frame of each student, shrunk to a thumbnail, kept in
    memory only: one per student, replaced every LIVE_THUMB_SECONDS, never
    written to disk, dropped when the attempt ends or the server restarts.
    The vision worker makes it from the frame it is already decoding, so the
    web process does no image work. Evidence images for flags are separate.

Push, not only poll
    Staff pages join a room per exam (live_room). A new snapshot, flag, tab
    switch or message is pushed there the moment it happens: snapshots
    update that tile directly, anything else makes the page refresh its feed
    at once. The page still polls every few seconds for clocks and presence.

Messages
    Stored as activity rows (activity_type 'staff_message') so they reach a
    student whose socket dropped: the exam page also picks up anything newer
    than the last message it showed when it polls its status.
"""
import logging
import os
import threading
import json
import time
from datetime import datetime

from sqlalchemy import func

from backend.database import db
from backend.models import ActivityLog, ExamViolation, Question, StudentAnswer, StudentExam

log = logging.getLogger(__name__)

LIVE_THUMB_SECONDS = float(os.getenv('LIVE_THUMB_SECONDS', '3'))
THUMB_WIDTH = 240
ONLINE_WITHIN = 30            # seconds since the page last spoke to the server
MESSAGE_MAX = 500
PAUSE_REASON_MAX = 200
MESSAGE_TYPE = 'staff_message'

_thumbs = {}                  # attempt id -> (unix time, jpeg bytes)
_thumbs_lock = threading.Lock()


# ── Snapshots ──────────────────────────────────────────────────────────────

def maybe_store_thumb(attempt_id, frame):
    """Keep a small copy of this frame if the last one is old enough.
    `frame` is JPEG bytes (decoded only when a snapshot is due) or a BGR image."""
    now = time.time()
    last = _thumbs.get(attempt_id)
    if last and now - last[0] < LIVE_THUMB_SECONDS:
        return
    try:
        import cv2
        if isinstance(frame, (bytes, bytearray, memoryview)):
            import numpy as np
            frame = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return
        h, w = frame.shape[:2]
        if w > THUMB_WIDTH:
            frame = cv2.resize(frame, (THUMB_WIDTH, max(1, int(h * THUMB_WIDTH / w))),
                               interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
    except Exception:
        log.debug('Thumbnail failed for attempt %s', attempt_id, exc_info=True)
        return
    if ok:
        with _thumbs_lock:
            _thumbs[attempt_id] = (now, buf.tobytes())


def thumb_due(attempt_id):
    last = _thumbs.get(attempt_id)
    return not last or time.time() - last[0] >= LIVE_THUMB_SECONDS


def store_thumb(attempt_id, jpeg, exam_id=None):
    """Keep a ready-made thumbnail and tell the staff pages watching."""
    now = time.time()
    with _thumbs_lock:
        _thumbs[attempt_id] = (now, bytes(jpeg))
    if exam_id is not None:
        push(exam_id, 'live_thumb', {'id': attempt_id, 'at': int(now)})


def get_thumb(attempt_id):
    return _thumbs.get(attempt_id)


def drop_thumb(attempt_id):
    with _thumbs_lock:
        _thumbs.pop(attempt_id, None)


# ── Push to staff ──────────────────────────────────────────────────────────

def live_room(exam_id):
    return f'live_{exam_id}'


def push(exam_id, event, payload):
    """Tell the staff pages watching this exam; harmless if nobody is."""
    try:
        from backend.socket_io import socketio
        socketio.emit(event, payload, to=live_room(exam_id))
    except Exception:
        log.debug('Live push failed', exc_info=True)


def changed(exam_id, attempt_id, what):
    """Something worth a fresh look happened (a flag, a tab switch, ...)."""
    push(exam_id, 'live_changed', {'id': attempt_id, 'what': what})


# ── Presence ───────────────────────────────────────────────────────────────

def last_seen(attempt_id):
    """Unix time the exam page last reached the server (socket or HTTP)."""
    from backend.services.attempt_device import _last_seen
    from backend.services.proctor_service import _heartbeat_registry
    return max(_heartbeat_registry.get(attempt_id, 0), _last_seen.get(attempt_id, 0)) or None


# ── Actions ────────────────────────────────────────────────────────────────

def _emit(event, payload, attempt_id):
    from backend.routes.exam import attempt_room
    from backend.socket_io import socketio
    socketio.emit(event, payload, to=attempt_room(attempt_id))


def _note(attempt, activity_type, text, severity='low'):
    row = ActivityLog(student_exam_id=attempt.id, activity_type=activity_type,
                      description=text, severity=severity)
    db.session.add(row)
    return row


def is_running(attempt):
    return attempt.status == 'started' and not attempt.completed


def pause(attempt, actor, reason=None):
    """Stop the clock for this attempt. Returns False if it was not running or already paused."""
    if not is_running(attempt) or attempt.paused_at is not None:
        return False
    reason = (reason or '').strip()[:PAUSE_REASON_MAX] or None
    attempt.paused_at = datetime.utcnow()
    attempt.pause_reason = reason
    _note(attempt, 'staff_pause', f'Paused by {actor.username}' + (f': {reason}' if reason else ''), 'medium')
    db.session.commit()
    _emit('attempt_paused', {'student_exam_id': attempt.id, 'reason': reason}, attempt.id)
    return True


def release_device(attempt, actor):
    """Let the student open this attempt on another computer straight away
    (camera broke, laptop froze) instead of waiting for the first one to go
    quiet. The old device is told to save and stop; the next device to open
    the paper claims it. Answers and time left are kept."""
    if not is_running(attempt):
        return False
    from backend.services import attempt_device
    attempt.device_token = None
    attempt_device.forget(attempt.id)
    _note(attempt, 'staff_release_device', f'Allowed to move to another device by {actor.username}', 'low')
    db.session.commit()
    _emit('attempt_released', {'student_exam_id': attempt.id}, attempt.id)
    return True


def resume(attempt, actor):
    """Restart the clock; the paused time is added to the deadline."""
    if attempt.paused_at is None:
        return False
    now = datetime.utcnow()
    attempt.paused_seconds = (attempt.paused_seconds or 0) + int((now - attempt.paused_at).total_seconds())
    attempt.paused_at = None
    attempt.pause_reason = None
    _note(attempt, 'staff_resume', f'Resumed by {actor.username}')
    db.session.commit()
    from backend.services.exam_service import remaining_seconds
    _emit('attempt_resumed', {'student_exam_id': attempt.id,
                              'remaining_seconds': remaining_seconds(attempt)}, attempt.id)
    return True


def add_time(attempt, actor, minutes):
    if not is_running(attempt) or not 0 < minutes <= 600:
        return False
    attempt.extra_seconds = (attempt.extra_seconds or 0) + int(minutes * 60)
    _note(attempt, 'staff_extra_time', f'{minutes:g} min added by {actor.username}')
    db.session.commit()
    _emit('time_extended', {'student_exam_id': attempt.id, 'minutes': minutes}, attempt.id)
    return True


def _id_reasons(attempt):
    try:
        return list(json.loads(attempt.id_card_detail or '{}').get('reasons') or [])[:4]
    except (TypeError, ValueError):
        return []


def decide_id_card(attempt, actor, approve):
    """An invigilator looked at the ID-card photo. Rejecting it is an identity
    flag (with the photo as evidence); approving it just clears the doubt."""
    if not attempt.id_card_path and not attempt.id_card_status:
        return False
    attempt.id_card_status = 'approved' if approve else 'rejected'
    _note(attempt, 'staff_id_card', f'ID card {"approved" if approve else "rejected"} by {actor.username}',
          'low' if approve else 'high')
    if not approve:
        db.session.add(ExamViolation(student_exam_id=attempt.id, violation_type='id_card_rejected', severity='high',
                                     message=f'The invigilator ({actor.username}) rejected the ID card',
                                     evidence_path=attempt.id_card_path))
        attempt.total_violations = (attempt.total_violations or 0) + 1
    db.session.commit()
    changed(attempt.exam_id, attempt.id, 'id_card')
    return True


def add_time_to_exam(exam, actor, minutes):
    """Extra time for everyone writing the exam now. Each running attempt
    gets the minutes (and a note), and the exam's closing time, if it has
    one, moves by the same amount so the window never cuts the extension
    short. Students who start later get the normal duration. Returns the
    number of attempts extended, or None if the minutes are out of range."""
    from datetime import timedelta
    if not 0 < minutes <= 600:
        return None
    running = [a for a in StudentExam.query.filter_by(exam_id=exam.id, status='started') if is_running(a)]
    for a in running:
        a.extra_seconds = (a.extra_seconds or 0) + int(minutes * 60)
        _note(a, 'staff_extra_time', f'{minutes:g} min added for everyone by {actor.username}')
    if exam.end_time:
        exam.end_time = exam.end_time + timedelta(minutes=minutes)
    db.session.commit()
    from backend.routes.exam import exam_room
    from backend.socket_io import socketio
    socketio.emit('time_extended', {'exam_id': exam.id, 'minutes': minutes}, to=exam_room(exam.id))
    return len(running)


def send_message(attempt, actor, text):
    """Store and push a message. Returns the stored row, or None if empty."""
    text = ' '.join((text or '').split())[:MESSAGE_MAX]
    if not text or not is_running(attempt):
        return None
    sender = actor.full_name or actor.username
    row = _note(attempt, MESSAGE_TYPE, text)
    db.session.commit()
    _emit('staff_message', message_payload(row, sender), attempt.id)
    return row


def message_payload(row, sender=None):
    return {'id': row.id, 'text': row.description, 'from': sender or 'Invigilator',
            'at': (row.created_at.isoformat() + 'Z') if row.created_at else None}


def messages_since(attempt_id, after_id):
    """Messages for this attempt newer than `after_id` (for the status poll)."""
    rows = (ActivityLog.query
            .filter(ActivityLog.student_exam_id == attempt_id,
                    ActivityLog.activity_type == MESSAGE_TYPE,
                    ActivityLog.id > (after_id or 0))
            .order_by(ActivityLog.id).limit(20).all())
    return [message_payload(r) for r in rows]


# ── The live feed ──────────────────────────────────────────────────────────

FINISHED = ('submitted', 'completed', 'force_ended')


def live_rows(exam):
    """Everything the console shows for one exam, in a handful of queries."""
    from backend.services import integrity
    from backend.services.exam_service import remaining_seconds

    attempts = StudentExam.query.filter_by(exam_id=exam.id).all()
    running = [a for a in attempts if is_running(a)]
    finished = [a for a in attempts if a.completed or a.status in FINISHED]
    ids = [a.id for a in running]
    total_questions = db.session.query(func.count(Question.id)).filter_by(exam_id=exam.id).scalar() or 0

    answered, last_flag = {}, {}
    if ids:
        for se_id, n in (db.session.query(StudentAnswer.student_exam_id, func.count(StudentAnswer.id))
                         .filter(StudentAnswer.student_exam_id.in_(ids),
                                 db.or_(db.and_(StudentAnswer.selected_answer.isnot(None),
                                                StudentAnswer.selected_answer != '0'),
                                        db.and_(StudentAnswer.answer_text.isnot(None),
                                                StudentAnswer.answer_text != '')))
                         .group_by(StudentAnswer.student_exam_id)):
            answered[se_id] = n
        newest = (db.session.query(func.max(ExamViolation.id))
                  .filter(ExamViolation.student_exam_id.in_(ids))
                  .group_by(ExamViolation.student_exam_id))
        for v in ExamViolation.query.filter(ExamViolation.id.in_(newest)):
            last_flag[v.student_exam_id] = v

    scores = integrity.assess_many(running, exam)
    now = time.time()
    rows = []
    for a in running:
        st = a.student
        seen = last_seen(a.id)
        thumb = get_thumb(a.id)
        flag = last_flag.get(a.id)
        ig = scores[a.id]
        rows.append({
            'id': a.id,
            'name': (st.full_name or st.username) if st else 'Removed student',
            'prn': (st.prn_number if st else None) or '',
            'paused': a.paused_at is not None,
            'pause_reason': a.pause_reason,
            'online': bool(seen and now - seen <= ONLINE_WITHIN),
            'seen_ago': int(now - seen) if seen else None,
            'remaining_seconds': remaining_seconds(a),
            'extra_minutes': round((a.extra_seconds or 0) / 60),
            'answered': answered.get(a.id, 0),
            'total': total_questions,
            'flags': a.total_violations or 0,
            'tab_switches': a.tab_switch_count or 0,
            'integrity': {'score': ig.score, 'band': ig.band, 'label': ig.label, 'tone': ig.tone,
                          'summary': ig.summary},
            'last_flag': ({'type': flag.violation_type, 'message': flag.message,
                           'at': (flag.timestamp.isoformat() + 'Z') if flag.timestamp else None}
                          if flag else None),
            'thumb_at': int(thumb[0]) if thumb else None,
            'id_card': a.id_card_status,
            'id_card_reasons': (_id_reasons(a) if a.id_card_status == 'review' else []),
        })

    def attention(r):
        # Most in need of a look first: offline, low integrity, then recent flags
        band_rank = {'low': 0, 'medium': 1}.get(r['integrity']['band'], 2)
        return (0 if not r['online'] else 1, band_rank, -r['flags'], r['name'].lower())
    rows.sort(key=attention)

    return {
        'exam_id': exam.id,
        'server_time': datetime.utcnow().isoformat() + 'Z',
        'writing': len(running),
        'paused': sum(1 for r in rows if r['paused']),
        'offline': sum(1 for r in rows if not r['online']),
        'attention': sum(1 for r in rows if r['integrity']['band'] in ('low', 'medium')),
        'submitted': len(finished),
        'students': rows,
    }
