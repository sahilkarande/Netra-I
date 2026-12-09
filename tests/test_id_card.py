"""ID card at the start: reading, matching, the student route, the invigilator's decision."""
import base64
import glob
import json
import os

import cv2
import numpy as np
import pytest

from backend.database import db
from backend.models import Exam, ExamViolation, StudentExam
from backend.services import id_card, live_console

MODELS = id_card.available()
needs_models = pytest.mark.skipif(not MODELS, reason='ID-card models not installed (scripts/download_models.py --id-card)')


# ── Matching (no models needed) ───────────────────────────────────────────

def W(text, x=0, y=0):
    return (text, (x, y, x + 50, y + 15), 0.9)


def test_prn_allows_two_misread_digits_and_split_words():
    prn = '250840125001'
    assert id_card.match_prn([W('250840125001')], prn) == (True, 0)
    assert id_card.match_prn([W('250840128007')], prn) == (True, 2)
    assert id_card.match_prn([W('2508401', 0, 0), W('25001', 60, 0)], prn)[0]       # split in two
    assert id_card.match_prn([W('25o84o125oo1')], prn)[0]                              # o read for 0
    assert not id_card.match_prn([W('260840325099')], prn)[0]
    assert not id_card.match_prn([W('asha'), W('patil')], prn)[0]
    assert id_card.match_prn([W('250840125001')], '') == (False, None)


def test_name_share_allows_one_wrong_letter():
    assert id_card.match_name([W('asha'), W('patil')], 'Asha Patil') == 1.0
    assert id_card.match_name([W('asha'), W('kumar')], 'Asha Patil') == 0.5
    assert id_card.match_name([W('ashaa'), W('patel')], 'Asha Patil') == 1.0       # one letter off each
    assert id_card.match_name([W('ravi')], 'Asha Patil') == 0.0
    assert id_card.match_name([W('x')], '') is None


# ── The models on a realistic frame ───────────────────────────────────────

def _frame(card_face_src, prn='250840125001', name='ASHA PATIL'):
    faces = [f for f in sorted(glob.glob('frontend/static/violations/*/*/*looking_away*.jpg'))
             if cv2.imread(f).shape[:2] == (480, 640)]
    if not faces:
        pytest.skip('no 640x480 face photos on this machine')
    me = cv2.imread(faces[0])
    other = cv2.imread(faces[-1]) if card_face_src == 'other' else me
    fb = sorted(id_card._faces(other), key=lambda b: -(b[2] - b[0]))[0]
    x1, y1, x2, y2 = fb
    photo = other[max(0, y1 - 20):y2 + 20, max(0, x1 - 20):x2 + 20]
    card = np.full((190, 300, 3), 238, np.uint8)
    card[45:165, 12:102] = cv2.resize(photo, (90, 120))
    cv2.putText(card, 'C-DAC ACTS', (95, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (40, 40, 140), 2)
    cv2.putText(card, name, (112, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 2)
    cv2.putText(card, prn, (110, 135), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 2)
    frame = me.copy()
    frame[280:470, 330:630] = card
    return frame


@needs_models
def test_a_genuine_card_is_verified():
    r = id_card.assess(_frame('me'), '250840125001', 'Asha Patil')
    assert r['status'] == 'verified' and r['prn_found'] and r['name_share'] == 1.0 and r['face_similarity'] > 0.6


@needs_models
def test_a_card_for_another_account_goes_to_review():
    r = id_card.assess(_frame('me'), '260840325099', 'Ravi Kumar')
    assert r['status'] == 'review' and not r['prn_found'] and r['reasons']


# ── The student route and the invigilator ─────────────────────────────────

@pytest.fixture
def writing(app, seed, as_user):
    with app.app_context():
        e = db.session.get(Exam, seed['exam'])
        s = e.get_proctor_settings()
        s['id_card_check'] = True
        e.proctor_settings = json.dumps(s)
        db.session.commit()
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    page = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    return dict(seed, c=c, se=se, page=page)


def _jpeg():
    ok, buf = cv2.imencode('.jpg', np.full((480, 640, 3), 120, np.uint8))
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode()


def test_exam_page_asks_for_the_card(writing):
    assert 'sci-idcard' in writing['page'] and 'exam_id_card.js' in writing['page']


def test_an_unreadable_card_goes_to_the_invigilator_and_three_tries(app, writing, as_user):
    url = f"/api/exam/{writing['se']}/id-card"
    d = writing['c'].post(url, json={'image': _jpeg()}).get_json()
    assert d['success'] and d['status'] == 'review' and d['tries_left'] == 2
    writing['c'].post(url, json={'image': _jpeg()})
    writing['c'].post(url, json={'image': _jpeg()})
    d = writing['c'].post(url, json={'image': _jpeg()}).get_json()
    assert d['tries_left'] == 0
    with app.app_context():
        se = db.session.get(StudentExam, writing['se'])
        assert se.id_card_tries == 3 and se.id_card_path and os.path.isfile(se.id_card_path)
    # the invigilator sees it, looks at the photo, and rejects it
    f = as_user('faca')
    row = [s for s in f.get(f"/api/faculty/exam/{writing['exam']}/live").get_json()['students'] if s['id'] == writing['se']][0]
    assert row['id_card'] == 'review' and row['id_card_reasons']
    r = f.get(f"/faculty/attempt/{writing['se']}/id-card.jpg")
    assert r.status_code == 200 and r.mimetype == 'image/jpeg' and 'no-store' in r.headers['Cache-Control']
    assert as_user('facb').get(f"/faculty/attempt/{writing['se']}/id-card.jpg").status_code == 404
    assert as_user('stud1').get(f"/faculty/attempt/{writing['se']}/id-card.jpg").status_code in (302, 403)
    assert f.post(f"/api/faculty/attempt/{writing['se']}/action", json={'action': 'id_reject'}).get_json()['success']
    with app.app_context():
        se = db.session.get(StudentExam, writing['se'])
        v = ExamViolation.query.filter_by(student_exam_id=se.id, violation_type='id_card_rejected').one()
        assert se.id_card_status == 'rejected' and v.severity == 'high' and v.evidence_path == se.id_card_path
        os.remove(se.id_card_path)


def test_bad_pictures_and_other_students_are_refused(app, writing, as_user):
    url = f"/api/exam/{writing['se']}/id-card"
    assert writing['c'].post(url, json={'image': 'nope'}).status_code == 400
    assert writing['c'].post(url, json={'image': base64.b64encode(b'GIF89a').decode()}).status_code == 400
    assert as_user('stud1').post(url, json={'image': _jpeg()}).status_code == 404


def test_not_asked_when_the_exam_does_not_ask(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    assert 'sci-idcard' not in c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    assert c.post(f'/api/exam/{se}/id-card', json={'image': _jpeg()}).status_code == 400


def test_camera_off_turns_the_card_check_off():
    from backend.services import proctor_rules
    assert proctor_rules.normalise({'camera_enabled': False, 'id_card_check': True})['id_card_check'] is False


def test_verified_needs_the_photo():
    """PRN and name alone (photo covered or missing) go to the invigilator."""
    from unittest import mock
    words = [W('asha', 100, 300), W('patil', 160, 300), W('250840125001', 100, 340)]
    with mock.patch.object(id_card, 'read_words', return_value=words):
        for sim, status in ((None, 'review'), (0.2, 'review'), (0.45, 'verified'), (0.7, 'verified')):
            with mock.patch.object(id_card, 'compare_faces', return_value=(sim, 2)):
                assert id_card.assess(None, '250840125001', 'Asha Patil')['status'] == status, sim
        with mock.patch.object(id_card, 'compare_faces', return_value=(0.45, 2)):
            assert id_card.assess(None, '250840125001', 'Ravi Kumar')['status'] == 'review'   # unsure photo, wrong name
