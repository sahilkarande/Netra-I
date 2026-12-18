"""Live staff console: feed, snapshots, pause/resume, extra time, messages, end."""
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest

from backend.database import db
from backend.models import ActivityLog, ExamViolation, StudentExam
from backend.services import live_console
from backend.services.exam_service import finalize_overdue_attempts, remaining_seconds
from backend.socket_io import socketio


@pytest.fixture
def writing(app, seed, as_user):
    """stud2 is writing the seed exam with the exam page open."""
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    assert c.get(f"/exam/{seed['exam']}/take").status_code == 200
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
    live_console._thumbs.clear()
    return dict(seed, c=c, se=se.id, fac=as_user('faca'))


def _feed(w):
    r = w['fac'].get(f"/api/faculty/exam/{w['exam']}/live")
    assert r.status_code == 200 and 'no-store' in r.headers['Cache-Control']
    return r.get_json()


def _act(w, action, **extra):
    return w['fac'].post(f"/api/faculty/attempt/{w['se']}/action", json=dict(action=action, **extra))


def _attempt(app, se_id):
    with app.app_context():
        return db.session.get(StudentExam, se_id)


def _left(app, se_id):
    with app.app_context():
        return remaining_seconds(db.session.get(StudentExam, se_id))


# ── Page and feed ──────────────────────────────────────────────────────────

def test_console_page_and_feed(app, writing):
    page = writing['fac'].get(f"/faculty/exam/{writing['exam']}/live").get_data(as_text=True)
    assert 'id="liveGrid"' in page and 'live_console.js' in page and 'never saved' in page

    with app.app_context():
        db.session.add(ExamViolation(student_exam_id=writing['se'], violation_type='multiple_faces',
                                     severity='medium', message='Two people'))
        db.session.get(StudentExam, writing['se']).total_violations = 1
        db.session.commit()
    writing['c'].post('/api/save-answer', json={'student_exam_id': writing['se'], 'answers': {str(writing['q1']): 'A'}})

    d = _feed(writing)
    assert d['writing'] == 1 and d['submitted'] == 1          # stud1's seeded attempt
    st = d['students'][0]
    assert st['name'] and st['answered'] == 1 and st['total'] == 2
    assert st['online'] is True and st['paused'] is False
    assert st['last_flag']['type'] == 'multiple_faces' and st['flags'] == 1
    assert 0 < st['remaining_seconds'] <= 30 * 60
    assert st['thumb_at'] is None


def test_console_is_scoped_to_the_exam_staff(app, writing, as_user):
    other = as_user('facb')
    assert other.get(f"/api/faculty/exam/{writing['exam']}/live").status_code == 404
    assert other.post(f"/api/faculty/attempt/{writing['se']}/action", json={'action': 'pause'}).status_code == 404
    assert other.get(f"/faculty/attempt/{writing['se']}/snapshot.jpg").status_code == 404
    assert as_user('stud2').get(f"/api/faculty/exam/{writing['exam']}/live").status_code in (302, 403)


# ── Snapshots ──────────────────────────────────────────────────────────────

def test_snapshot_kept_in_memory_small_and_replaced(app, writing, monkeypatch):
    frame = np.full((480, 640, 3), 128, np.uint8)
    live_console.maybe_store_thumb(writing['se'], frame)
    first = live_console.get_thumb(writing['se'])
    assert first and cv2.imdecode(np.frombuffer(first[1], np.uint8), 1).shape[1] == live_console.THUMB_WIDTH

    live_console.maybe_store_thumb(writing['se'], frame)       # too soon: kept
    assert live_console.get_thumb(writing['se']) is first

    r = writing['fac'].get(f"/faculty/attempt/{writing['se']}/snapshot.jpg")
    assert r.status_code == 200 and r.mimetype == 'image/jpeg' and 'no-store' in r.headers['Cache-Control']
    assert _feed(writing)['students'][0]['thumb_at'] == int(first[0])

    # Ending the attempt drops it
    _act(writing, 'end')
    assert live_console.get_thumb(writing['se']) is None


def test_frame_socket_stores_a_snapshot(app, writing):
    ok, jpg = cv2.imencode('.jpg', np.zeros((240, 320, 3), np.uint8))
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': jpg.tobytes()})
    sock.disconnect()
    assert live_console.get_thumb(writing['se']) is not None


# ── Pause and resume ───────────────────────────────────────────────────────

def test_pause_stops_the_clock_and_blocks_saving(app, writing):
    before = _left(app, writing['se'])
    assert _act(writing, 'pause', reason='Fire alarm').get_json()['success']
    assert _act(writing, 'pause').status_code == 409              # already paused

    se = _attempt(app, writing['se'])
    assert se.paused_at and se.pause_reason == 'Fire alarm'
    # Ten minutes later the time left has not moved
    with app.app_context():
        se = db.session.get(StudentExam, writing['se'])
        later = datetime.utcnow() + timedelta(minutes=10)
        assert abs(remaining_seconds(se, now=later) - before) <= 2
        # and the overdue sweep leaves it alone even far past the deadline
        assert finalize_overdue_attempts(attempt_id=se.id, now=datetime.utcnow() + timedelta(hours=5)) == 0

    r = writing['c'].post('/api/save-answer', json={'student_exam_id': writing['se'], 'answers': {str(writing['q1']): 'B'}})
    assert r.status_code == 409 and r.get_json()['paused']
    status = writing['c'].get(f"/api/check-exam-status/{writing['se']}").get_json()
    assert status['paused'] is True and status['pause_reason'] == 'Fire alarm'
    assert _feed(writing)['paused'] == 1

    assert _act(writing, 'resume').get_json()['success']
    with app.app_context():
        se = db.session.get(StudentExam, writing['se'])
        assert se.paused_at is None and se.paused_seconds >= 0
        assert ActivityLog.query.filter_by(student_exam_id=se.id, activity_type='staff_pause').count() == 1
    assert writing['c'].post('/api/save-answer', json={'student_exam_id': writing['se'],
                                                       'answers': {str(writing['q1']): 'B'}}).status_code == 200


def test_paused_time_is_given_back(app, writing):
    with app.app_context():
        se = db.session.get(StudentExam, writing['se'])
        base = remaining_seconds(se)
        se.paused_seconds = 300
        db.session.commit()
        assert abs(remaining_seconds(se) - (base + 300)) <= 2


# ── Extra time ─────────────────────────────────────────────────────────────

def test_extra_time_for_one_student(app, writing):
    before = _left(app, writing['se'])
    assert _act(writing, 'time', minutes=5).get_json()['success']
    with app.app_context():
        assert abs(remaining_seconds(db.session.get(StudentExam, writing['se'])) - (before + 300)) <= 2
    assert _act(writing, 'time', minutes=0).status_code == 409
    assert _act(writing, 'time', minutes='lots').status_code == 409
    assert _feed(writing)['students'][0]['extra_minutes'] == 5


# ── Messages ───────────────────────────────────────────────────────────────

def test_message_pushed_and_picked_up_by_the_poll(app, writing):
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    sock.emit('join_exam', {'exam_id': writing['exam'], 'student_exam_id': writing['se']})
    sock.get_received()
    assert _act(writing, 'message', text='  Please   face the camera. ').get_json()['success']
    got = [m for m in sock.get_received() if m['name'] == 'staff_message']
    sock.disconnect()
    assert got and got[0]['args'][0]['text'] == 'Please face the camera.'

    status = writing['c'].get(f"/api/check-exam-status/{writing['se']}?after=0").get_json()
    assert [m['text'] for m in status['messages']] == ['Please face the camera.']
    newest = status['messages'][-1]['id']
    assert writing['c'].get(f"/api/check-exam-status/{writing['se']}?after={newest}").get_json()['messages'] == []

    assert _act(writing, 'message', text='   ').status_code == 409
    long_text = _act(writing, 'message', text='x' * 900)
    assert long_text.status_code == 200
    with app.app_context():
        assert len(ActivityLog.query.filter_by(activity_type='staff_message').order_by(ActivityLog.id.desc()).first().description) == 500


def test_broadcast_reaches_everyone_writing(app, writing, as_user):
    other = as_user('stud1')
    with app.app_context():                 # stud1's seed attempt is finished: not included
        assert db.session.get(StudentExam, writing['attempt']).completed
    r = writing['fac'].post(f"/api/faculty/exam/{writing['exam']}/broadcast", json={'action': 'message', 'text': 'Ten minutes left'})
    assert r.get_json()['count'] == 1
    r = writing['fac'].post(f"/api/faculty/exam/{writing['exam']}/broadcast", json={'action': 'pause'})
    assert r.get_json()['count'] == 1
    r = writing['fac'].post(f"/api/faculty/exam/{writing['exam']}/broadcast", json={'action': 'resume'})
    assert r.get_json()['count'] == 1
    assert writing['fac'].post(f"/api/faculty/exam/{writing['exam']}/broadcast", json={'action': 'message'}).status_code == 400
    assert other is not None


# ── End ────────────────────────────────────────────────────────────────────

def test_end_from_console_submits_even_when_paused(app, writing):
    _act(writing, 'pause')
    assert _act(writing, 'end').get_json()['success']
    se = _attempt(app, writing['se'])
    assert se.completed and se.status == 'submitted' and se.paused_at is None
    assert _act(writing, 'end').status_code == 409
    assert _feed(writing)['writing'] == 0


def test_exam_page_has_pause_and_message_ui(app, writing):
    html = writing['c'].get(f"/exam/{writing['exam']}/take").get_data(as_text=True)
    assert 'id="paused-overlay"' in html and 'id="modal-message"' in html
    assert "S.socket.on('attempt_paused'" in html and "S.socket.on('staff_message'" in html


# ── Move to another computer ───────────────────────────────────────────────

def test_release_lets_a_second_computer_take_over_at_once(app, writing, as_user):
    other = as_user('stud2')                                     # a second browser for the same student
    assert other.get(f"/exam/{writing['exam']}/take").status_code == 409     # first one still in use

    assert _act(writing, 'release').get_json()['success']
    assert _attempt(app, writing['se']).device_token is None

    assert other.get(f"/exam/{writing['exam']}/take").status_code == 200     # no 60 s wait
    # the old computer is now the one refused
    r = writing['c'].post('/api/save-answer', json={'student_exam_id': writing['se'],
                                                    'answers': {str(writing['q1']): 'A'}})
    assert r.status_code == 409 and r.get_json()['moved']
    with app.app_context():
        notes = [a.activity_type for a in ActivityLog.query.filter_by(student_exam_id=writing['se'])]
    assert 'staff_release_device' in notes


def test_release_needs_a_running_attempt(app, writing):
    assert _act(writing, 'end').get_json()['success']
    r = _act(writing, 'release')
    assert r.status_code == 409 and not r.get_json()['success']


def test_exam_page_has_camera_retry_and_connection_banner(app, writing):
    page = writing['c'].get(f"/exam/{writing['exam']}/take").get_data(as_text=True)
    assert 'id="camRetryBtn"' in page and 'id="net-bar"' in page and "'attempt_released'" in page
