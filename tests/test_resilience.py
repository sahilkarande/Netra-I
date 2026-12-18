"""Restart, backups, health and the busy guard."""
import os
import sqlite3


def test_calibration_survives_a_restart():
    from backend.services.proctor_vision.openvino_vision import ProctorState
    from backend.services.vision_worker import calibration_state, restore_calibration
    a = ProctorState(session_id='a')
    a.baseline_yaw, a.baseline_pitch, a.baseline_roll = 4.0, -3.0, 1.0
    a.baseline_cx = a.baseline_cy = a.baseline_w = a.baseline_h = 100.0
    a.start_objects = [('mobile_phone', (1, 2, 30, 40))]
    saved = calibration_state(a)
    b = ProctorState(session_id='b')
    restore_calibration(b, saved)
    assert b.baseline_yaw == 4.0 and b.start_objects == [('mobile_phone', (1, 2, 30, 40))]
    restore_calibration(b, 'junk')                      # bad data changes nothing
    assert b.baseline_yaw == 4.0


def test_calibration_is_stored_and_handed_back(app, seed, as_user, monkeypatch):
    from backend.database import db
    from backend.models import StudentExam
    from backend.services import proctor_service, vision_pool
    from backend.socket_io import socketio
    state = {'baseline_yaw': 2.0, 'start_objects': [['book', [1, 2, 3, 4]]]}
    monkeypatch.setattr(vision_pool.VisionPool, 'calibrate', lambda self, cfg, jpeg: (True, [], {'state': state}))
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    sock = socketio.test_client(app, flask_test_client=c)
    sock.emit('calibrationBinary', {'studentExamId': se_id, 'frame': b'\xff\xd8x'})
    sock.disconnect()
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        proctor_service._vision_configs.pop(se_id, None)          # as after a restart
        assert proctor_service.vision_config(se, se.exam)['calibration'] == state


def test_backup_makes_a_consistent_copy_and_keeps_a_few(app, tmp_path, monkeypatch):
    from backend.services import backup
    src = tmp_path / 'live.db'
    with sqlite3.connect(src) as c:
        c.execute('CREATE TABLE t (x)')
        c.execute('INSERT INTO t VALUES (42)')
    monkeypatch.setattr(backup, 'database_file', lambda a: str(src))
    monkeypatch.setenv('NETRA_BACKUP_DIR', str(tmp_path / 'b'))
    monkeypatch.setattr(backup, 'BACKUP_KEEP', 2)
    for i in range(3):
        monkeypatch.setattr(backup.time, 'strftime', lambda f, i=i: f'2026120{i}-000000')
        path = backup.backup_now(app)
    kept = sorted(os.listdir(tmp_path / 'b'))
    assert kept == ['netra-20261201-000000.db', 'netra-20261202-000000.db']
    with sqlite3.connect(path) as c:
        assert c.execute('SELECT x FROM t').fetchone()[0] == 42


def test_health_is_short_for_strangers(app):
    client = app.test_client()
    r = client.get('/health', environ_base={'REMOTE_ADDR': '10.0.0.9'})
    assert r.status_code == 200 and set(r.get_json()) == {'status'}
    full = client.get('/health', environ_base={'REMOTE_ADDR': '127.0.0.1'}).get_json()
    assert {'vision', 'memory_mb', 'files', 'backup'} <= set(full)


def test_a_full_server_asks_new_students_to_wait(app, seed, as_user, monkeypatch):
    from backend.models import StudentExam
    from backend.services import health
    monkeypatch.setattr(health, 'busy_reason', lambda a, s=None: 'The camera checks are at full capacity.')
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    with app.app_context():
        assert StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).count() == 0


def test_file_limit_is_raised():
    import resource
    from backend.services.health import raise_file_limit
    assert raise_file_limit() >= resource.getrlimit(resource.RLIMIT_NOFILE)[0]
