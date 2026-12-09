"""Identity on the server: the face at the first calibration is the
reference; later frames are compared with it by the vision worker, without
trusting anything the page computes."""
import os

import numpy as np
import pytest

from backend.services.proctor_vision import openvino_vision as ov


def _unit(seed):
    v = np.random.default_rng(seed).normal(size=ov.REID_DIM).astype(np.float32)
    return v / np.linalg.norm(v)


STUDENT = _unit(1)
OTHER = _unit(2)          # random vectors: cosine about 0
BOX = (100, 60, 200, 180)  # 100 px wide


@pytest.fixture
def engine(app, tmp_path, monkeypatch):
    state = ov.ProctorState(session_id='t', evidence_dir=str(tmp_path))
    flags = {'camera_enabled': True, 'face_detection': False, 'object_detection': False,
             'sensitivity': 'medium', 'identity_check': True}
    with app.app_context():
        e = ov.OpenVINOProctor(state, feature_flags=flags)
    e.feature_flags['face_detection'] = True
    e.reid_compiled = object()                       # "loaded"; embeddings are scripted
    e.faces = [BOX]
    e.shown = []
    monkeypatch.setattr(e, '_detect_faces', lambda frame, conf_thresh=None: list(e.faces))
    monkeypatch.setattr(e, 'face_embedding', lambda frame, box: e.shown.pop(0))
    e.state.face_refs = [STUDENT]
    return e


def _run(engine, faces, start=1000.0):
    """One frame per identity interval; returns the violation types."""
    frame = np.zeros((240, 320, 3), np.uint8)
    engine.shown = list(faces)
    out = []
    for i in range(len(faces)):
        ov.time.time = lambda t=start + i * ov.IDENTITY_EVERY: t
        status, details = engine.check_frame(frame)
        out.append(details.get('violation_type') if status == 'WARNING' else None)
    return out


@pytest.fixture(autouse=True)
def _real_clock():
    import time
    real = time.time
    yield
    ov.time.time = real


def test_the_same_student_is_never_flagged(engine):
    assert _run(engine, [STUDENT] * 12) == [None] * 12


def test_a_stand_in_is_flagged_after_three_of_four_checks(engine):
    seen = _run(engine, [STUDENT, OTHER, OTHER, OTHER, OTHER])
    assert seen[:3] == [None, None, None]
    assert seen[3] == 'face_mismatch'


def test_one_or_two_odd_frames_are_forgiven(engine):
    assert _run(engine, [OTHER, STUDENT, OTHER, STUDENT, STUDENT, OTHER, STUDENT]) == [None] * 7


def test_flagged_again_only_after_the_quiet_time(engine):
    n = int(ov.IDENTITY_FLAG_EVERY / ov.IDENTITY_EVERY) + 8
    seen = _run(engine, [OTHER] * n)
    hits = [i for i, v in enumerate(seen) if v == 'face_mismatch']
    assert len(hits) == 2
    assert (hits[1] - hits[0]) * ov.IDENTITY_EVERY >= ov.IDENTITY_FLAG_EVERY


def test_a_neighbour_beside_the_student_is_not_compared(engine):
    engine.faces = [BOX, (210, 60, 300, 170)]            # two faces near the camera
    seen = _run(engine, [OTHER] * 6)
    assert 'face_mismatch' not in seen
    assert len(engine.shown) == 6                        # no embedding was even taken


def test_a_face_too_small_to_judge_is_skipped(engine):
    engine.faces = [(100, 60, 140, 100)]                 # 40 px
    assert _run(engine, [OTHER] * 6) == [None] * 6


def test_clear_matches_are_kept_for_changing_light(engine):
    lit = (STUDENT * 0.8 + _unit(3) * 0.6)
    lit /= np.linalg.norm(lit)
    _run(engine, [lit])
    assert len(engine.state.face_refs) == 2 and engine.state.face_refs[0] is STUDENT
    _run(engine, [lit] * 20, start=5000.0)
    assert len(engine.state.face_refs) == ov.IDENTITY_REFS   # bounded


def test_no_reference_means_no_check(engine):
    engine.state.face_refs = []
    assert _run(engine, [OTHER] * 6) == [None] * 6


def test_set_face_ref_reads_stored_bytes(engine):
    engine.state.face_refs = []
    engine.set_face_ref(OTHER.tobytes())
    assert np.allclose(engine.state.face_refs[0], OTHER)
    engine.state.face_refs = []
    engine.set_face_ref(b'short')
    assert engine.state.face_refs == []


@pytest.mark.skipif(not os.path.isfile(os.path.join(ov.DEFAULT_MODEL_DIR, ov.REID_MODEL + '.xml')),
                    reason='face re-identification model not installed')
def test_real_model_gives_a_unit_vector(app, tmp_path):
    state = ov.ProctorState(session_id='r', evidence_dir=str(tmp_path))
    with app.app_context():
        e = ov.OpenVINOProctor(state, feature_flags={'camera_enabled': True, 'face_detection': True,
                                                     'identity_check': True})
    frame = np.random.default_rng(0).integers(0, 255, (240, 320, 3), dtype=np.uint8)
    v = e.face_embedding(frame, BOX)
    assert v.shape == (ov.REID_DIM,) and abs(float(np.linalg.norm(v)) - 1) < 1e-3
    assert float(v @ e.face_embedding(frame, BOX)) > 0.999


# ── Through the exam page's socket ──────────────────────────────────────────

def _attempt(app, seed, as_user):
    from backend.models import StudentExam
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    c.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        return c, StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id


def _calibrate(app, c, se_id):
    from backend.socket_io import socketio
    sock = socketio.test_client(app, flask_test_client=c)
    sock.emit('calibrationBinary', {'studentExamId': se_id, 'frame': b'\xff\xd8x'})
    got = sock.get_received()
    sock.disconnect()
    return got


def test_first_calibration_stores_the_reference(app, seed, as_user, monkeypatch):
    from backend.database import db
    from backend.models import StudentExam
    from backend.services import proctor_service, vision_pool
    monkeypatch.setattr(vision_pool.VisionPool, 'calibrate',
                        lambda self, cfg, jpeg: (True, [], {'ref': STUDENT.tobytes()}))
    c, se_id = _attempt(app, seed, as_user)
    _calibrate(app, c, se_id)
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        assert se.face_ref == STUDENT.tobytes()
        # after a server restart the worker is handed the same face
        proctor_service._vision_configs.pop(se_id, None)
        assert proctor_service.vision_config(se, se.exam)['face_ref'] == STUDENT.tobytes()


def test_a_different_person_recalibrating_is_flagged(app, seed, as_user, monkeypatch):
    from backend.models import ExamViolation
    from backend.services import vision_pool
    replies = [(True, [], {'ref': STUDENT.tobytes()}), (True, [], {'sim': 0.05})]
    monkeypatch.setattr(vision_pool.VisionPool, 'calibrate', lambda self, cfg, jpeg: replies.pop(0))
    c, se_id = _attempt(app, seed, as_user)
    _calibrate(app, c, se_id)
    got = _calibrate(app, c, se_id)
    assert any(m['name'] == 'proctor_result' and m['args'][0]['violation'] == 'face_mismatch' for m in got)
    with app.app_context():
        v = ExamViolation.query.filter_by(student_exam_id=se_id, violation_type='face_mismatch').one()
        assert v.severity == 'high'


def test_the_same_student_recalibrating_is_fine(app, seed, as_user, monkeypatch):
    from backend.models import ExamViolation
    from backend.services import vision_pool
    replies = [(True, [], {'ref': STUDENT.tobytes()}), (True, [], {'sim': 0.82})]
    monkeypatch.setattr(vision_pool.VisionPool, 'calibrate', lambda self, cfg, jpeg: replies.pop(0))
    c, se_id = _attempt(app, seed, as_user)
    _calibrate(app, c, se_id)
    _calibrate(app, c, se_id)
    with app.app_context():
        assert ExamViolation.query.filter_by(student_exam_id=se_id).count() == 0


def test_server_and_browser_do_not_both_flag(app):
    from backend.services import identity_watch
    identity_watch.note_flag(99, now=1000.0)
    assert identity_watch.recently_flagged(99, now=1010.0)
    assert not identity_watch.recently_flagged(99, now=1000.0 + identity_watch.FLAG_EVERY + 1)
    identity_watch.forget(99)
