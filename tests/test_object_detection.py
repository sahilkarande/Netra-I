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


def test_decode_ignores_keyboards_mice_laptops_and_weak_scores():
    for cls in (66, 64, 63, 0):                                     # keyboard, mouse, laptop, person
        assert od.decode_yolox(_raw_with(cls, (3, 3), 16), 1.0, 0.3) == []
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
    def __init__(self, script):
        self.script = list(script)          # per frame: list of kinds seen

    def detect(self, frame, sensitivity='medium'):
        kinds = self.script.pop(0) if self.script else []
        return [{'label': 'Mobile phone' if k == 'mobile_phone' else 'Book', 'kind': k, 'score': 0.8,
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
    assert [d['kind'] for d in seen[3]] == ['mobile_phone']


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
    assert 'no detection model is installed on this server' in html
    monkeypatch.setattr(od, 'find_model', lambda model_dir=None: ('yolox', '/x/yolox_nano.onnx'))
    html = as_user('faca').get('/faculty/exam/create').get_data(as_text=True)
    assert 'seen in 2 of 3 checks' in html
