"""Phone/book detection: decoding, which classes count, 2-of-3 confirmation."""
import numpy as np
import pytest

from backend.services import integrity
from backend.services.proctor_vision import object_detector as od

SIZE = od.INPUT_SIZE
N = sum((SIZE // s) ** 2 for s in (8, 16, 32))     # 3549 rows for 416


def _raw_with(cls, cell, stride, cxcy=(0.5, 0.5), wh=(2.0, 3.0), obj=0.9, score=0.9):
    """A raw YOLOX output with one confident box of class `cls` in grid `cell` at `stride`."""
    raw = np.full((N, 85), -20.0, np.float32)
    raw[:, 4] = 0.0
    raw[:, 5:] = 0.0
    offset = 0
    for s in (8, 16, 32):
        if s == stride:
            break
        offset += (SIZE // s) ** 2
    n = SIZE // stride
    gx, gy = cell
    row = offset + gy * n + gx
    raw[row, 0:2] = cxcy
    raw[row, 2:4] = np.log(wh)
    raw[row, 4] = obj
    raw[row, 5 + cls] = score
    return raw


def test_letterbox_keeps_aspect_and_pads_grey():
    frame = np.zeros((240, 320, 3), np.uint8)
    blob, scale = od.letterbox(frame)
    assert blob.shape == (1, 3, SIZE, SIZE) and scale == pytest.approx(SIZE / 320)
    assert blob[0, :, -1, -1].tolist() == [114, 114, 114]          # padding
    assert blob[0, :, 0, 0].tolist() == [0, 0, 0]                  # image


def test_decode_finds_a_phone_in_original_pixels():
    raw = _raw_with(67, cell=(10, 20), stride=8)
    found = od.decode_yolox(raw, scale=SIZE / 320, threshold=0.5)
    assert len(found) == 1
    d = found[0]
    assert d['kind'] == 'mobile_phone' and d['label'] == 'Mobile phone' and d['score'] == pytest.approx(0.81)
    # centre (10.5, 20.5) * 8 = (84, 164) in network pixels, 16 x 24 box, scaled back to the 320 px frame
    x1, y1, x2, y2 = d['box']
    k = 320 / SIZE
    assert (x1, y1, x2, y2) == (int((84 - 8) * k), int((164 - 12) * k), int((84 + 8) * k), int((164 + 12) * k))


def test_decode_ignores_keyboards_mice_people_and_weak_scores():
    for cls in (66, 64, 62, 0):                                     # keyboard, mouse, monitor, person
        assert od.decode_yolox(_raw_with(cls, (3, 3), 16), 1.0, 0.3) == []
    assert od.decode_yolox(_raw_with(63, (3, 3), 16), 1.0, 0.3)[0]['kind'] == 'laptop'   # a second device
    assert od.decode_yolox(_raw_with(67, (3, 3), 16, obj=0.5, score=0.5), 1.0, 0.45) == []   # 0.25
    assert od.decode_yolox(_raw_with(73, (3, 3), 32), 1.0, 0.45)[0]['kind'] == 'book'


def test_decode_rejects_wrong_shape():
    with pytest.raises(ValueError):
        od.decode_yolox(np.zeros((100, 85)), 1.0, 0.5)


def test_find_model_prefers_nano_then_tiny_then_darknet(tmp_path, monkeypatch):
    monkeypatch.delenv('NETRA_OBJECT_MODEL', raising=False)
    assert od.find_model(str(tmp_path)) is None
    (tmp_path / 'yolov4-tiny.cfg').write_text('x'); (tmp_path / 'yolov4-tiny.weights').write_text('x')
    assert od.find_model(str(tmp_path))[0] == 'darknet'
    (tmp_path / 'yolox_tiny.onnx').write_text('x')
    assert od.find_model(str(tmp_path))[1].endswith('yolox_tiny.onnx')
    (tmp_path / 'yolox_nano.onnx').write_text('x')
    assert od.find_model(str(tmp_path))[1].endswith('yolox_nano.onnx')
    monkeypatch.setenv('NETRA_OBJECT_MODEL', str(tmp_path / 'missing.onnx'))
    assert od.find_model(str(tmp_path)) is None


# ── In the vision engine ───────────────────────────────────────────────────

class FakeDetector:
    def __init__(self, script, score=0.4):
        self.script = list(script)          # per frame: list of kinds seen
        self.score = score                  # below CLEAR_SCORE: the 2-of-3 rule applies

    def detect(self, frame, sensitivity='medium', **kw):
        kinds = self.script.pop(0) if self.script else []
        return [{'label': 'Mobile phone' if k == 'mobile_phone' else 'Book', 'kind': k, 'score': self.score,
                 'box': (10, 10, 60, 90)} for k in kinds]


@pytest.fixture
def engine(app, tmp_path):
    from backend.services.proctor_vision.openvino_vision import OpenVINOProctor, ProctorState
    state = ProctorState(session_id='t', evidence_dir=str(tmp_path))
    flags = {'camera_enabled': True, 'face_detection': False, 'object_detection': False, 'sensitivity': 'medium'}
    with app.app_context():
        return OpenVINOProctor(state, feature_flags=flags)


def test_one_misread_frame_is_not_enough(engine):
    engine.obj_detector = FakeDetector([['mobile_phone'], [], ['mobile_phone'], ['mobile_phone']])
    frame = np.zeros((240, 320, 3), np.uint8)
    seen = [engine._confirmed_objects(frame) for _ in range(4)]
    assert seen[0] == [] and seen[1] == []
    assert [d['kind'] for d in seen[2]] == ['mobile_phone']        # 2 of the last 3
    assert seen[3] == []                                            # same place: flagged once


def test_a_clear_phone_is_flagged_on_the_first_sighting(engine):
    engine.obj_detector = FakeDetector([['mobile_phone']], score=0.6)
    frame = np.zeros((240, 320, 3), np.uint8)
    assert [d['kind'] for d in engine._confirmed_objects(frame)] == ['mobile_phone']
    assert engine.state.object_suspect is False


def test_an_unsure_sighting_asks_for_a_quick_second_look(engine):
    engine.obj_detector = FakeDetector([['mobile_phone'], []])
    frame = np.zeros((240, 320, 3), np.uint8)
    assert engine._confirmed_objects(frame) == [] and engine.state.object_suspect is True
    engine._confirmed_objects(frame)
    assert engine.state.object_suspect is False


def test_zoomed_look_maps_boxes_back_to_the_frame():
    calls = []

    def runner(frame, threshold):
        calls.append(frame.shape)
        if len(calls) == 1:
            return []                                       # whole frame: nothing
        return [{'label': 'Mobile phone', 'kind': 'mobile_phone', 'score': 0.5, 'box': (10, 20, 30, 40)}]
    det = od.Detector('yolox', 'fake', runner)
    found = det.detect(np.zeros((480, 640, 3), np.uint8), threshold=0.3)
    assert calls[1] == (420, 427, 3)                       # the middle of the frame
    assert found[0]['box'] == (10 + 106, 20 + 60, 30 + 106, 40 + 60) and found[0]['zoomed']


def test_flickering_detections_never_confirm(engine):
    engine.obj_detector = FakeDetector([['mobile_phone'], [], [], ['book'], [], []])
    frame = np.zeros((240, 320, 3), np.uint8)
    assert all(engine._confirmed_objects(frame) == [] for _ in range(6))


def test_no_model_means_no_detections(engine):
    engine.obj_detector = None
    assert engine._detect_objects(np.zeros((10, 10, 3), np.uint8)) == []


def test_phone_counts_in_integrity():
    r = integrity.score_counts({'device': 1})
    assert r.reasons[0]['label'] == 'phone or book in view'
    assert integrity._VIOLATION_SIGNAL['mobile_phone'] == 'device' and integrity._VIOLATION_SIGNAL['book'] == 'device'


def test_exam_form_says_when_no_model_is_installed(app, seed, as_user, monkeypatch):
    monkeypatch.setattr(od, 'find_model', lambda model_dir=None: None)
    html = as_user('faca').get('/faculty/exam/create').get_data(as_text=True)
    assert 'no phone detection model is installed on this server' in html
    monkeypatch.setattr(od, 'find_model', lambda model_dir=None: ('yolox', '/x/yolox_nano.onnx'))
    html = as_user('faca').get('/faculty/exam/create').get_data(as_text=True)
    assert 'in 2 of 3 checks' in html


# ── Phone held over the face (December 2026 rehearsal) ─────────────────────

@pytest.fixture
def full_engine(app, tmp_path):
    """Face checks on, phone checks on, strict timings, with a scripted detector."""
    from backend.services.proctor_vision.openvino_vision import OpenVINOProctor, ProctorState
    state = ProctorState(session_id='t', evidence_dir=str(tmp_path))
    flags = {'camera_enabled': True, 'face_detection': True, 'object_detection': True, 'head_pose': False,
             'sensitivity': 'high', 'no_face_timeout_sec': 0, 'warning_cooldown_sec': 0}
    with app.app_context():
        eng = OpenVINOProctor(state, feature_flags=flags)
    eng.warning_cooldown = 0
    return eng


def test_phone_is_checked_even_when_it_hides_the_face(full_engine):
    """A blank frame has no face; the phone must still be found and must win
    over 'no face', which the phone itself caused."""
    full_engine.obj_detector = FakeDetector([['mobile_phone']] * 4)
    full_engine.no_face_timeout = 1000                       # brief no-face: used to return early
    frame = np.zeros((240, 320, 3), np.uint8)
    assert full_engine.check_frame(frame)[0] == 'NO_FACE'     # first sighting: not confirmed yet
    status, details = full_engine.check_frame(frame)
    assert status == 'WARNING' and details['violation_type'] == 'mobile_phone'


def test_phone_outranks_no_face(full_engine):
    full_engine.obj_detector = FakeDetector([['mobile_phone']] * 4)
    full_engine.no_face_timeout = 0                          # 'no face' is also due
    frame = np.zeros((240, 320, 3), np.uint8)
    full_engine.check_frame(frame)
    full_engine.state._type_cooldowns = {}
    status, details = full_engine.check_frame(frame)
    assert details['violation_type'] == 'mobile_phone'


class BoxDetector:
    """Phone at a scripted box each call."""
    def __init__(self, boxes):
        self.boxes = list(boxes)

    def detect(self, frame, sensitivity='medium'):
        box = self.boxes.pop(0) if self.boxes else None
        return [] if box is None else [{'label': 'Mobile phone', 'kind': 'mobile_phone', 'score': 0.45, 'box': box}]


def test_background_seen_at_calibration_is_ignored_but_a_new_phone_is_not(engine):
    engine.feature_flags['object_detection'] = True
    tower = (20, 40, 70, 140)                                # e.g. a PC tower with lit fans
    engine.obj_detector = BoxDetector([tower] + [tower] * 4 + [(150, 120, 230, 200)] * 3)
    frame = np.zeros((240, 320, 3), np.uint8)
    assert engine.learn_start_objects(frame) == ['mobile_phone']
    assert all(engine._confirmed_objects(frame) == [] for _ in range(4))   # same place: background
    seen = [engine._confirmed_objects(frame) for _ in range(3)]            # a phone appears elsewhere
    assert seen[1] and seen[1][0]['kind'] == 'mobile_phone'


def test_calibration_notes_background_for_the_teacher(app, seed, as_user, monkeypatch):
    from backend.database import db
    from backend.models import ActivityLog, Exam, StudentExam
    from backend.services import integrity, vision_pool
    from backend.socket_io import socketio
    monkeypatch.setattr(vision_pool.VisionPool, 'calibrate', lambda self, cfg, jpeg: (True, ['mobile_phone'], {}))
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    c.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    sock = socketio.test_client(app, flask_test_client=c)
    sock.emit('calibrationBinary', {'studentExamId': se_id, 'frame': b'\xff\xd8x'})
    got = [m for m in sock.get_received() if m['name'] == 'calibration_result']
    sock.disconnect()
    assert got and got[0]['args'][0]['start_objects'] == ['mobile_phone']
    with app.app_context():
        note = ActivityLog.query.filter_by(student_exam_id=se_id, activity_type='object_at_start').one()
        assert 'mobile phone' in note.description
        assert integrity.assess(db.session.get(StudentExam, se_id)).score == 100   # not held against them


def test_thresholds_reach_a_phone_held_to_a_webcam():
    # YOLOX-Nano scored the phone in the rehearsal screenshot 0.47
    assert all(t <= 0.47 for t in od.THRESHOLDS.values())


def test_one_flag_per_place_but_a_moving_phone_flags_again(engine):
    engine.feature_flags['object_detection'] = True
    still = (20, 40, 70, 140)
    engine.obj_detector = BoxDetector([still] * 6 + [(150, 120, 230, 200)] * 3)
    frame = np.zeros((240, 320, 3), np.uint8)
    flagged = [bool(engine._confirmed_objects(frame)) for _ in range(9)]
    assert flagged[:6] == [False, True, False, False, False, False]      # once at that spot
    assert any(flagged[6:])                                             # moved: flagged again


def test_calibration_learns_with_a_lower_bar(engine):
    engine.feature_flags['object_detection'] = True

    class Faint:
        def detect(self, frame, sensitivity='medium', threshold=None):
            score = 0.2
            if threshold is None:
                threshold = od.THRESHOLDS[sensitivity]
            return [{'label': 'Mobile phone', 'kind': 'mobile_phone', 'score': score, 'box': (1, 1, 30, 30)}] \
                if score >= threshold else []
    engine.obj_detector = Faint()
    assert engine.learn_start_objects(np.zeros((10, 10, 3), np.uint8)) == ['mobile_phone']


def test_identity_flag_needs_two_mismatches_in_a_row(app, seed, as_user):
    """A phone or a hand over the face gives one bad reading; a stand-in keeps giving them."""
    import struct
    from backend.database import db
    from backend.models import ExamViolation, FaceEnrollment, StudentExam
    from backend.routes import auth as auth_routes
    me = [1.0] + [0.0] * 127
    other = [0.0, 1.0] + [0.0] * 126                      # distance sqrt(2) from `me`
    with app.app_context():
        db.session.add(FaceEnrollment(user_id=seed['s2'], descriptors=struct.pack('<128f', *me),
                                      sample_count=1, is_locked=True))
        db.session.commit()
    auth_routes._exam_face_misses.clear()
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id

    def check(vec):
        return c.post('/face/exam-check', json={'descriptor': vec, 'student_exam_id': se_id}).get_json()

    def flags():
        with app.app_context():
            return ExamViolation.query.filter_by(student_exam_id=se_id, violation_type='face_mismatch').count()

    assert check(other)['flagged'] is False and flags() == 0     # one bad reading
    assert check(me)['match'] is True                            # face visible again: reset
    assert check(other)['flagged'] is False and flags() == 0
    assert check(other)['flagged'] is True and flags() == 1      # two in a row


# ── December 2026, second rehearsal: phone "slow or never" ─────────────────

def test_a_phone_put_away_and_shown_again_in_the_same_spot_is_flagged_again(engine):
    engine.feature_flags['object_detection'] = True
    spot = (100, 60, 160, 170)
    # shown, put away for two checks, shown again in the very same place
    engine.obj_detector = BoxDetector([spot, spot, None, None, spot, spot])
    frame = np.zeros((240, 320, 3), np.uint8)
    flagged = []
    for _ in range(6):
        engine.state._type_cooldowns = {}                  # cooldowns are tested separately
        flagged.append(bool(engine._confirmed_objects(frame)))
    assert flagged == [False, True, False, False, False, True]


def test_a_phone_kept_in_view_is_flagged_again_after_a_while(engine, monkeypatch):
    engine.feature_flags['object_detection'] = True
    spot = (100, 60, 160, 170)
    engine.obj_detector = BoxDetector([spot] * 4)
    frame = np.zeros((240, 320, 3), np.uint8)
    clock = [1000.0]
    monkeypatch.setattr('backend.services.proctor_vision.openvino_vision.time.time', lambda: clock[0])
    assert [bool(engine._confirmed_objects(frame)) for _ in range(3)] == [False, True, False]
    clock[0] += engine.PLACE_REFLAG_SEC + 1
    assert engine._confirmed_objects(frame)


def test_a_no_face_warning_does_not_hold_back_a_phone(full_engine):
    """There used to be one cooldown for every kind: a 'no face' warning hid
    a phone shown right after it for up to 30 s."""
    full_engine.warning_cooldown = 30
    frame = np.zeros((240, 320, 3), np.uint8)
    full_engine.no_face_timeout = 0
    full_engine.obj_detector = FakeDetector([[], [], ['mobile_phone'], ['mobile_phone']])
    assert full_engine.check_frame(frame)[1].get('violation_type') == 'no_face'
    full_engine.check_frame(frame)                          # no_face on cooldown now
    status, details = full_engine.check_frame(frame)
    status, details = (status, details) if details.get('violation_type') else full_engine.check_frame(frame)
    assert details.get('violation_type') == 'mobile_phone'


def test_serious_cases_have_a_short_cooldown(full_engine):
    full_engine.warning_cooldown = 30
    assert full_engine._cooldown_for('mobile_phone') <= 8
    assert full_engine._cooldown_for('multiple_faces') <= 8
    assert full_engine._cooldown_for('looking_away') == 30


def test_worker_never_ends_the_exam_itself(app, seed):
    """The server applies the teacher's rules (proctor_rules.after_flag)."""
    from backend.models import Exam, StudentExam
    from backend.services.proctor_service import vision_config, _vision_configs
    with app.app_context():
        se = StudentExam(student_id=seed['s2'], exam_id=seed['exam'], status='started')
        from backend.database import db
        db.session.add(se)
        db.session.commit()
        cfg = vision_config(se, db.session.get(Exam, seed['exam']))
        assert cfg['flags']['max_warnings'] >= 10 ** 6 and cfg['rules']['max_warnings'] <= 100
        _vision_configs.pop(se.id, None)


# ── Lecture hall: classmates behind are not "another person" (Dec 2026) ────

@pytest.mark.parametrize('second_w, flagged', [(30, False), (90, False), (170, True)])
def test_only_a_face_close_to_the_camera_counts(app, tmp_path, second_w, flagged):
    from backend.services.proctor_vision.openvino_vision import OpenVINOProctor, ProctorState
    state = ProctorState(session_id='t', evidence_dir=str(tmp_path))
    state.max_warnings = 10 ** 6
    with app.app_context():
        eng = OpenVINOProctor(state, feature_flags={'camera_enabled': True, 'face_detection': True,
                                                    'object_detection': False, 'sensitivity': 'medium'})
    student = (200, 120, 400, 380)                                   # 200 px wide, near the camera
    other = (20, 40, 20 + second_w, 40 + int(second_w * 1.2))       # a classmate behind, or someone beside
    eng._detect_faces = lambda frame, conf_thresh=None: [student, other]
    status, details = eng.check_frame(np.zeros((480, 640, 3), np.uint8))
    assert (details.get('violation_type') == 'multiple_faces') is flagged
