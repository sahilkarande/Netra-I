"""Talking detection: browser speech meter (exam_voice.js) + server judge."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.database import db
from backend.models import Exam, ExamViolation, StudentExam
from backend.services import integrity, voice_judge
from backend.socket_io import socketio

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


@pytest.fixture(scope='module')
def windows():
    if not NODE:
        pytest.skip('node is not installed')
    out = subprocess.run([NODE, str(ROOT / 'tests' / 'js' / 'voice_sim.js'),
                          str(ROOT / 'frontend' / 'static' / 'js' / 'pages' / 'exam_voice.js')],
                         capture_output=True, text=True, check=True, timeout=120)
    return json.loads(out.stdout)


@pytest.fixture(autouse=True)
def _clean():
    voice_judge._state.clear()
    yield
    voice_judge._state.clear()


def _flags(windows, sensitivity):
    """How many times the judge would flag this sequence of windows."""
    voice_judge._state.clear()
    t, n = 1000.0, 0
    for w in windows:
        t += 2
        n += voice_judge.observe(1, voice_judge.parse(w), sensitivity, now=t)
    return n


@pytest.mark.parametrize('sensitivity', ['low', 'medium', 'high'])
def test_speech_is_flagged_at_every_sensitivity(windows, sensitivity):
    assert all(voice_judge.is_speech(voice_judge.parse(w), sensitivity) for w in windows['speech'])
    assert _flags(windows['speech'], sensitivity) == 1          # 10 s of talking: one flag


@pytest.mark.parametrize('noise', ['fan', 'hum', 'clap', 'quiet'])
@pytest.mark.parametrize('sensitivity', ['low', 'medium', 'high'])
def test_noise_is_never_speech(windows, noise, sensitivity):
    assert not any(voice_judge.is_speech(voice_judge.parse(w), sensitivity) for w in windows[noise])
    assert _flags(windows[noise] * 4, sensitivity) == 0


def test_judge_needs_most_recent_windows_and_cools_down():
    talk = {'voiced': 0.6, 'mod': 18, 'snr': 22}
    quiet = {'voiced': 0, 'mod': 0.3, 'snr': 0.3}
    t = 1_000_000.0
    seq = [talk, quiet, quiet, talk, quiet, quiet, talk, quiet]  # scattered: never 3 of the last 5
    assert not any(voice_judge.observe(7, w, now=(t := t + 2)) for w in seq)
    # last five now: quiet, talk, quiet, talk(new), talk(new) -> flags on the second new one
    assert [voice_judge.observe(7, talk, now=(t := t + 2)) for _ in range(3)] == [False, True, False]
    # Within the minute: no second flag however long it goes on
    assert not any(voice_judge.observe(7, talk, now=(t := t + 2)) for _ in range(20))
    assert voice_judge.observe(7, talk, now=t + 61) or voice_judge.observe(7, talk, now=t + 63) \
        or voice_judge.observe(7, talk, now=t + 65)


def test_parse_rejects_junk():
    assert voice_judge.parse(None) is None
    assert voice_judge.parse({'voiced': 'x', 'mod': 1, 'snr': 1}) is None
    assert voice_judge.parse({'voiced': float('nan'), 'mod': 1, 'snr': 1}) is None
    assert voice_judge.parse({'voiced': 9, 'mod': 1e9, 'snr': -1e9}) == {'voiced': 1.0, 'mod': 60.0, 'snr': -60.0, 'peak': 0.0}


# ── Through the socket ─────────────────────────────────────────────────────

def _writing(app, seed, as_user, voice=True):
    with app.app_context():
        exam = db.session.get(Exam, seed['exam'])
        settings = exam.get_proctor_settings()
        settings['voice_detection'] = voice
        exam.proctor_settings = json.dumps(settings)
        db.session.commit()
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
    return c, se.id, html


def _talk(app, c, se_id, n=3):
    sock = socketio.test_client(app, flask_test_client=c)
    for _ in range(n):
        sock.emit('audioLevel', {'studentExamId': se_id, 'voiced': 0.6, 'mod': 18, 'snr': 22, 'peak': 40})
    got = [m for m in sock.get_received() if m['name'] == 'proctor_result']
    sock.disconnect()
    return got


def test_socket_flags_talking_with_no_audio(app, seed, as_user):
    c, se_id, html = _writing(app, seed, as_user)
    assert 'js/pages/exam_voice.js"' in html and 'no audio is recorded' in html
    got = _talk(app, c, se_id)
    assert len(got) == 1 and got[0]['args'][0]['violation'] == 'voice_detected'
    with app.app_context():
        v = ExamViolation.query.filter_by(student_exam_id=se_id, violation_type='voice_detected').one()
        assert 'no audio recorded' in v.message
        se = db.session.get(StudentExam, se_id)
        assert se.total_violations == 1
        assert any(r['key'] == 'voice' for r in integrity.assess(se).reasons)


def test_socket_ignores_voice_when_off_or_paused(app, seed, as_user):
    c, se_id, html = _writing(app, seed, as_user, voice=False)
    assert 'js/pages/exam_voice.js"' not in html
    assert _talk(app, c, se_id) == []

    with app.app_context():
        exam = db.session.get(Exam, seed['exam'])
        settings = exam.get_proctor_settings()
        settings['voice_detection'] = True
        exam.proctor_settings = json.dumps(settings)
        from datetime import datetime
        db.session.get(StudentExam, se_id).paused_at = datetime.utcnow()
        db.session.commit()
    assert _talk(app, c, se_id) == []


def test_socket_ignores_another_students_attempt(app, seed, as_user):
    _, se_id, _ = _writing(app, seed, as_user)
    assert _talk(app, as_user('stud1'), se_id) == []
