"""The exam clock starts when the questions appear, not at Start."""
from datetime import datetime, timedelta

from backend.services import exam_service


class Attempt:
    def __init__(self, started):
        self.started_at, self.questions_at, self.completed = started, None, False


def test_setup_time_is_not_counted():
    t0 = datetime(2026, 12, 10, 10, 0)
    a = Attempt(t0)
    assert exam_service.begin_questions(a, now=t0 + timedelta(minutes=4))
    assert a.started_at == t0 + timedelta(minutes=4) and a.questions_at


def test_setup_is_capped_and_only_the_first_call_counts():
    t0 = datetime(2026, 12, 10, 10, 0)
    a = Attempt(t0)
    exam_service.begin_questions(a, now=t0 + timedelta(minutes=40))
    assert a.started_at == t0 + timedelta(seconds=exam_service.SETUP_ALLOWANCE_SEC)
    first = a.started_at
    assert not exam_service.begin_questions(a, now=t0 + timedelta(minutes=50))   # a reload
    assert a.started_at == first


def test_begin_endpoint_only_for_the_owner(app, seed, as_user):
    from backend.models import StudentExam
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
    r = c.post(f'/api/exam-begin/{se.id}', json={})
    assert r.status_code == 200 and isinstance(r.get_json()['remaining_seconds'], int)
    with app.app_context():
        assert StudentExam.query.get(se.id).questions_at is not None
    assert as_user('stud1').post(f'/api/exam-begin/{se.id}', json={}).status_code == 403
