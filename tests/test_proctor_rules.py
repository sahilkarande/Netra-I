"""December 2026 rehearsal fixes: rules per case, limits, saved defaults,
identity on every frame, live push, full timeline, full face at enrolment."""
import json
import struct

import cv2
import numpy as np
import pytest

from backend.database import db
from backend.models import ActivityLog, Exam, ExamViolation, FaceEnrollment, StudentExam, User
from backend.services import exam_builder, identity_watch, live_console, proctor_rules
from backend.services.proctor_service import _last_frame_processed, cleanup_proctor_instance
from backend.socket_io import socketio


# ── Limits and rules ───────────────────────────────────────────────────────

@pytest.mark.parametrize('warnings,tabs,bad', [
    (25, 5, 0), (1, 1, 0), (100, 20, 0),
    (0, 5, 1), (101, 5, 1), (-3, 5, 1), ('2.5', 5, 1), ('', 5, 1),
    (25, 0, 1), (25, 21, 1), (25, -1, 1),
])
def test_limits_have_fixed_ranges(warnings, tabs, bad):
    assert len(proctor_rules.range_errors({'max_warnings': warnings, 'max_tab_switches': tabs})) == bad


def test_a_switched_off_limit_is_not_checked():
    assert proctor_rules.range_errors({'max_warnings': 0, 'warning_limit_on': False,
                                       'max_tab_switches': 99, 'tab_limit_on': False}) == []


def test_normalise_clamps_and_fills():
    s = proctor_rules.normalise({'max_warnings': 500, 'max_tab_switches': -2, 'auto_submit': {'voice': False}})
    assert s['max_warnings'] == 100 and s['max_tab_switches'] == 1
    assert s['auto_submit']['voice'] is False and s['auto_submit']['phone'] is True
    assert s['identity_check'] and not s['allow_multi_screen']


def _form(**proctor):
    return {'title': 'T', 'duration_minutes': '30', 'passing_score': '40',
            'proctor_settings_json': json.dumps(proctor)}


def test_create_exam_refuses_out_of_range_limits(app, seed, as_user):
    c = as_user('faca')
    r = c.post('/faculty/exam/create', data=_form(max_warnings=0, max_tab_switches=5))
    assert r.status_code == 400 and 'from 1 to 100' in r.get_data(as_text=True)
    r = c.post('/faculty/exam/create', data=dict(_form(max_warnings=25), max_tab_switches='21'))
    assert r.status_code == 400 and 'from 1 to 20' in r.get_data(as_text=True)
    r = c.post('/faculty/exam/create', data=_form(max_warnings=40, max_tab_switches=3,
                                                  allow_multi_screen=True, tab_limit_on=False,
                                                  auto_submit={'voice': False}))
    assert r.status_code == 302
    with app.app_context():
        exam = Exam.query.filter_by(title='T').one()
        s = exam.get_proctor_settings()
        assert s['max_warnings'] == 40 and s['allow_multi_screen'] is True
        assert s['tab_limit_on'] is False and s['auto_submit']['voice'] is False


def test_sensitivity_sets_the_timings():
    strict = exam_builder.build_proctor_settings(_form(sensitivity='high'))
    lenient = exam_builder.build_proctor_settings(_form(sensitivity='low'))
    assert strict['warning_cooldown_sec'] < lenient['warning_cooldown_sec']
    assert strict['no_face_timeout_sec'] < lenient['no_face_timeout_sec']


def test_saved_default_is_used_for_new_exams(app, seed, as_user):
    c = as_user('faca')
    page = c.get('/faculty/exam/create').get_data(as_text=True)
    assert 'Save as my default' in page and 'Using the standard settings' in page
    assert c.post('/api/faculty/proctor-defaults', json={'max_warnings': 0}).status_code == 400
    r = c.post('/api/faculty/proctor-defaults', json={'max_warnings': 7, 'max_tab_switches': 2,
                                                      'allow_external_devices': True})
    assert r.get_json()['success']
    page = c.get('/faculty/exam/create').get_data(as_text=True)
    assert 'Started from your saved default' in page
    start = json.loads(page.split("data-start='")[1].split("'")[0])
    assert start['max_warnings'] == 7 and start['allow_external_devices'] is True
    # another faculty is not affected
    other = as_user('facb').get('/faculty/exam/create').get_data(as_text=True)
    assert 'Using the standard settings' in other
    assert c.delete('/api/faculty/proctor-defaults').get_json()['success']
    with app.app_context():
        assert db.session.get(User, seed['fac_a']).proctor_defaults is None


# ── The server decides auto-submit ─────────────────────────────────────────

@pytest.fixture
def writing(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    assert c.get(f"/exam/{seed['exam']}/take").status_code == 200
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
        se_id = se.id
    yield dict(seed, c=c, se=se_id)
    cleanup_proctor_instance(se_id)


def _set(app, exam_id, **settings):
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        s = exam.get_proctor_settings()
        s.update(settings)
        exam.set_proctor_settings(s)
        db.session.commit()


def _log(w, kind):
    return w['c'].post(f"/api/log-activity/{w['se']}", json={'activity_type': kind, 'description': kind}).get_json()


def test_only_ticked_cases_count_toward_the_limit(app, writing):
    _set(app, writing['exam'], max_warnings=2,
         auto_submit={'devtools': True, 'copy_paste': False})
    assert _log(writing, 'clipboard_attempt')['terminated'] is False      # not ticked
    assert _log(writing, 'clipboard_attempt')['terminated'] is False
    first = _log(writing, 'devtools_detected')
    assert first['counted'] == 1 and first['limit'] == 2 and not first['terminated']
    assert _log(writing, 'devtools_detected')['terminated'] is True
    with app.app_context():
        assert db.session.get(StudentExam, writing['se']).proctoring_status == 'terminated'


def test_limit_switched_off_never_submits(app, writing):
    _set(app, writing['exam'], max_warnings=1, warning_limit_on=False)
    r = _log(writing, 'devtools_detected')
    assert r['terminated'] is False and r['limit'] is None


def test_allowed_screens_and_devices_are_not_logged(app, writing):
    _set(app, writing['exam'], allow_multi_screen=True)
    assert _log(writing, 'second_screen')['status'] == 'ignored'
    assert _log(writing, 'external_device')['status'] == 'logged'
    with app.app_context():
        kinds = {a.activity_type for a in ActivityLog.query.filter_by(student_exam_id=writing['se'])}
    assert 'external_device' in kinds and 'second_screen' not in kinds


def test_tab_limit_reported_by_server(app, writing):
    _set(app, writing['exam'], max_tab_switches=2)
    url = f"/api/update-tabcount/{writing['se']}"
    assert writing['c'].post(url, json={'tab_switch_count': 1}).get_json()['limit_reached'] is False
    assert writing['c'].post(url, json={'tab_switch_count': 2}).get_json()['limit_reached'] is True
    _set(app, writing['exam'], tab_limit_on=False)
    r = writing['c'].post(url, json={'tab_switch_count': 9}).get_json()
    assert r['limit'] is None and r['limit_reached'] is False


def test_exam_page_shows_the_limits(app, writing):
    _set(app, writing['exam'], max_tab_switches=4, max_warnings=9)
    page = writing['c'].get(f"/exam/{writing['exam']}/take").get_data(as_text=True)
    assert 'maxTabs: 4,' in page and 'maxViol: 9,' in page and 'After\n            4 times' in page
    _set(app, writing['exam'], tab_limit_on=False, warning_limit_on=False)
    page = writing['c'].get(f"/exam/{writing['exam']}/take").get_data(as_text=True)
    assert 'maxTabs: null,' in page and 'maxViol: null,' in page


# ── Identity on every frame ────────────────────────────────────────────────

def _vec(seed_value):
    v = np.random.default_rng(seed_value).normal(size=128).astype(np.float32)
    return v / np.linalg.norm(v) * 0.9          # face-api descriptors have length about 1


def _enrol(app, user_id, vec):
    with app.app_context():
        from backend.services.face_service import pack_descriptors
        db.session.add(FaceEnrollment(user_id=user_id, descriptors=pack_descriptors([vec.tolist()]),
                                      sample_count=1, is_active=True))
        db.session.commit()
    identity_watch.forget_user(user_id)


def test_identity_flags_on_two_of_three(app, seed):
    me = _vec(1)
    _enrol(app, seed['s2'], me)
    other = _vec(2)
    T = 1_000_000.0
    with app.app_context():
        assert identity_watch.observe(99, seed['s2'], me, now=T + 0)['match'] is True
        assert identity_watch.observe(99, seed['s2'], other, now=T + 3)['flag'] is False   # one odd reading
        assert identity_watch.observe(99, seed['s2'], me, now=T + 6)['flag'] is False
        assert identity_watch.observe(99, seed['s2'], other, now=T + 9)['flag'] is True     # 2 of the last 3
        # flagged again only after a fresh 2 of 3 and FLAG_EVERY
        assert identity_watch.observe(99, seed['s2'], other, now=T + 12)['flag'] is False
        assert identity_watch.observe(99, seed['s2'], other, now=T + 15)['flag'] is False
        assert identity_watch.observe(99, seed['s2'], other, now=T + 45)['flag'] is True
    identity_watch.forget(99)


def test_descriptor_parsing():
    v = _vec(3)
    raw = struct.pack('<128f', *v.tolist())
    assert np.allclose(identity_watch.parse_descriptor(raw), v)
    assert identity_watch.parse_descriptor(raw[:-4]) is None
    assert identity_watch.parse_descriptor([float('nan')] * 128) is None
    assert identity_watch.parse_descriptor('junk') is None


def _frame():
    ok, jpg = cv2.imencode('.jpg', np.full((480, 640, 3), 90, np.uint8))
    return jpg.tobytes()


def test_stand_in_caught_from_the_camera_frames(app, writing):
    _enrol(app, writing['s2'], _vec(1))
    stranger = struct.pack('<128f', *_vec(2).tolist())
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    for _ in range(2):
        _last_frame_processed.pop(writing['se'], None)
        sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': _frame(), 'face': stranger})
    got = [m['args'][0] for m in sock.get_received() if m['name'] == 'proctor_result']
    sock.disconnect()
    flagged = [g for g in got if g.get('violation') == 'face_mismatch']
    assert len(flagged) == 1 and 'does not match' in flagged[0]['message']
    with app.app_context():
        v = ExamViolation.query.filter_by(student_exam_id=writing['se'], violation_type='face_mismatch').one()
        assert v.severity == 'high' and v.evidence_path


def test_frames_without_a_fingerprint_never_flag_identity(app, writing):
    _enrol(app, writing['s2'], _vec(1))
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    for _ in range(3):
        _last_frame_processed.pop(writing['se'], None)
        sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': _frame()})
    sock.disconnect()
    with app.app_context():
        assert not ExamViolation.query.filter_by(violation_type='face_mismatch').count()


# ── Live console push ──────────────────────────────────────────────────────

def test_staff_get_pushed_snapshots_and_changes(app, writing, as_user):
    live_console._thumbs.clear()
    staff = socketio.test_client(app, flask_test_client=as_user('faca'))
    staff.emit('join_live', {'exam_id': writing['exam']})
    assert any(m['name'] == 'live_joined' for m in staff.get_received())

    sock = socketio.test_client(app, flask_test_client=writing['c'])
    _last_frame_processed.pop(writing['se'], None)
    sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': _frame()})
    _log(writing, 'devtools_detected')
    got = staff.get_received()
    names = [m['name'] for m in got]
    assert 'live_thumb' in names and 'live_changed' in names
    thumb = live_console.get_thumb(writing['se'])
    img = cv2.imdecode(np.frombuffer(thumb[1], np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] == live_console.THUMB_WIDTH
    sock.disconnect()
    staff.disconnect()


def test_students_cannot_join_the_staff_room(app, writing):
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    sock.emit('join_live', {'exam_id': writing['exam']})
    assert not any(m['name'] == 'live_joined' for m in sock.get_received())
    sock.disconnect()


# ── Everything flagged, for staff ──────────────────────────────────────────

def test_timeline_has_every_kind_once(app, writing, as_user):
    from backend.services.proctor_service import log_proctor_event
    with app.app_context():
        log_proctor_event(writing['se'], 'mobile_phone', 'medium', 'Phone in view')
        log_proctor_event(writing['se'], 'face_mismatch', 'high', 'Not the student')
    _log(writing, 'tab_switch')
    _log(writing, 'second_screen')
    _log(writing, 'clipboard_attempt')
    d = as_user('faca').get(f"/api/proctor/status/{writing['se']}").get_json()
    types = [e['type'] for e in d['events']]
    assert sorted(t for t in types if not t.startswith('consent')) == sorted(
        ['mobile_phone', 'face_mismatch', 'tab_switch', 'second_screen', 'clipboard_attempt'])
    assert not any(t.startswith('proctor_') for t in types)          # no duplicate copies
    labels = {c['label']: c['count'] for c in d['counts']}
    assert labels['Phone in view'] == 1 and labels['Different person at the camera'] == 1
    assert d['flag_total'] == 5 and d['student']['prn'] == '250840125002'


def test_live_page_has_the_flags_dialog(app, writing, as_user):
    page = as_user('faca').get(f"/faculty/exam/{writing['exam']}/live").get_data(as_text=True)
    assert 'id="eventsDialog"' in page and 'attempt_events.js' in page and 'socket.io' in page


# ── Full face at enrolment ─────────────────────────────────────────────────

@pytest.mark.parametrize('box,problem', [
    ((220, 120, 420, 370), None),          # whole face, middle of the frame
    ((0, 120, 200, 370), 'cut_off'),       # off the left edge
    ((220, 300, 420, 479), 'cut_off'),     # chin below the frame
    ((300, 200, 360, 270), 'too_far'),
    ((250, 60, 350, 400), 'half_face'),   # tall and narrow: half hidden
])
def test_full_face_problem(box, problem):
    from backend.services.face_service import full_face_problem
    assert full_face_problem(np.zeros((480, 640, 3), np.uint8), box) == problem


def test_partial_face_message_is_plain(app):
    from backend.routes.auth import _liveness_message
    from backend.services.face_service import FULL_FACE_MESSAGE
    assert _liveness_message('partial_face:cut_off') == FULL_FACE_MESSAGE
    assert 'full face' in FULL_FACE_MESSAGE


# ── Quick second look at something phone-like (Dec 2026 rehearsal) ────────

def test_an_unsure_object_brings_the_next_frame_sooner(app, writing, monkeypatch):
    from backend.routes import exam as exam_routes
    from backend.services import vision_pool
    pool = vision_pool.get_pool()
    answers = iter([('NORMAL', {'suspect': True}), ('NORMAL', {})])
    monkeypatch.setattr(pool, 'check_frame', lambda cfg, jpeg, thumb=False: next(answers))
    sock = socketio.test_client(app, flask_test_client=writing['c'])
    _last_frame_processed.pop(writing['se'], None)
    sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': _frame()})
    first = [m['args'][0] for m in sock.get_received() if m['name'] == 'proctor_result'][-1]
    assert first['next_ms'] <= 1300 and exam_routes._quick_next.get(writing['se'])
    # 1.2 s later is not "too early" now
    _last_frame_processed[writing['se']] = __import__('time').time() - 1.2
    sock.emit('frameBinary', {'studentExamId': writing['se'], 'frame': _frame()})
    second = [m['args'][0] for m in sock.get_received() if m['name'] == 'proctor_result'][-1]
    sock.disconnect()
    assert not second.get('skipped') and second['next_ms'] > 2000
    assert writing['se'] not in exam_routes._quick_next
