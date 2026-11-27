"""Integrity score (services/integrity.py): Netra-I's answer to Mettl's Credibility Index."""

from backend.database import db
from backend.models import ActivityLog, Exam, ExamViolation, StudentExam
from backend.services import integrity


# ── The arithmetic ─────────────────────────────────────────────────────────

def test_clean_attempt_is_high_100():
    r = integrity.score_counts({})
    assert (r.score, r.band, r.reasons) == (100, 'high', [])
    assert not r.needs_review


def test_one_face_mismatch_counts_far_more_than_one_look_away():
    mismatch = integrity.score_counts({'identity': 1})
    glance = integrity.score_counts({'looking_away': 1})
    assert mismatch.score < 70 and mismatch.band == 'medium'
    assert glance.score > 90 and glance.band == 'high'


def test_penalty_saturates_so_one_signal_cannot_take_everything():
    # 50 look-aways never cost more than the signal's weight
    many = integrity.score_counts({'looking_away': 50})
    assert many.score >= 100 - integrity.SIGNALS['looking_away'].weight
    # but more is always worse than fewer
    assert many.score < integrity.score_counts({'looking_away': 3}).score


def test_signals_add_up_to_low_and_reasons_are_ordered():
    r = integrity.score_counts({'extra_person': 3, 'tab_switch': 5, 'no_face': 2}, auto_ended=True)
    assert r.band == 'low' and r.score < 50
    points = [x['points'] for x in r.reasons]
    assert points == sorted(points, reverse=True)
    assert r.reasons[0]['key'] == 'extra_person'
    assert any(x['key'] == 'auto_ended' for x in r.reasons)
    assert '3 × another person in view' in r.summary


def test_score_never_below_zero_and_bands_at_boundaries():
    assert integrity.score_counts({k: 99 for k in integrity.SIGNALS}, auto_ended=True).score == 0
    assert integrity.band_for(80) == 'high'
    assert integrity.band_for(79) == 'medium'
    assert integrity.band_for(50) == 'medium'
    assert integrity.band_for(49) == 'low'
    assert integrity.band_for(None) == 'na'


# ── From the database ──────────────────────────────────────────────────────

def _flag(attempt_id, kind, n=1):
    for _ in range(n):
        db.session.add(ExamViolation(student_exam_id=attempt_id, violation_type=kind, severity='medium'))


def test_assess_reads_violations_activity_and_tab_count(app, seed):
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        _flag(se.id, 'multiple_faces', 2)
        _flag(se.id, 'cell_phone')
        _flag(se.id, 'face_mismatch')
        db.session.add(ActivityLog(student_exam_id=se.id, activity_type='devtools_detected'))
        db.session.add(ActivityLog(student_exam_id=se.id, activity_type='tab_switch'))  # not double counted
        se.total_violations = 4
        se.tab_switch_count = 2
        db.session.commit()

        r = integrity.assess(se)
        keys = {x['key']: x['count'] for x in r.reasons}
        assert keys == {'extra_person': 2, 'device': 1, 'identity': 1, 'devtools': 1, 'tab_switch': 2}
        assert r.band == 'low'


def test_counter_ahead_of_rows_still_counts(app, seed):
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        _flag(se.id, 'no_face')
        se.total_violations = 5          # four flags with no stored row
        db.session.commit()
        keys = {x['key']: x['count'] for x in integrity.assess(se).reasons}
        assert keys == {'no_face': 1, 'other': 4}


def test_auto_ended_by_tab_limit_or_termination(app, seed):
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        exam = db.session.get(Exam, seed['exam'])
        se.tab_switch_count = exam.max_tab_switches
        db.session.commit()
        assert integrity.assess(se).auto_ended

        se.tab_switch_count = 0
        se.proctoring_status = 'terminated'
        db.session.commit()
        assert integrity.assess(se).auto_ended


def test_not_applicable_when_proctoring_off_and_nothing_happened(app, seed):
    with app.app_context():
        exam = db.session.get(Exam, seed['exam'])
        exam.enable_proctoring = False
        db.session.commit()
        se = db.session.get(StudentExam, seed['attempt'])
        assert integrity.assess(se).band == 'na'

        # Browser signals still count with the camera off
        se.tab_switch_count = 1
        db.session.commit()
        assert integrity.assess(se).band == 'high'


def test_assess_many_uses_constant_queries(app, seed):
    from sqlalchemy import event
    with app.app_context():
        exam = db.session.get(Exam, seed['exam'])
        attempts = StudentExam.query.filter_by(exam_id=exam.id).all()
        seen = []
        listener = lambda *a, **k: seen.append(1)  # noqa: E731
        event.listen(db.engine, 'before_cursor_execute', listener)
        try:
            integrity.assess_many(attempts, exam)
        finally:
            event.remove(db.engine, 'before_cursor_execute', listener)
        assert len(seen) == 2


# ── Where staff see it ─────────────────────────────────────────────────────

def _make_low(app, seed):
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        _flag(se.id, 'multiple_faces', 3)
        _flag(se.id, 'face_mismatch')
        se.total_violations = 4
        db.session.commit()


def test_analytics_shows_integrity_and_flags_low_attempt(app, seed, as_user):
    _make_low(app, seed)
    html = as_user('faca').get(f"/faculty/exam/{seed['exam']}/analytics").get_data(as_text=True)
    assert '>Integrity<' in html
    assert 'nx-badge--danger" title="Integrity' in html
    assert '1 flagged' in html
    assert 'another person in view' in html


def test_review_api_returns_breakdown(app, seed, as_user):
    _make_low(app, seed)
    data = as_user('faca').get(f"/api/proctor/status/{seed['attempt']}").get_json()
    ig = data['integrity']
    assert ig['band'] == 'low' and ig['score'] < 50
    assert ig['reasons'][0]['points'] >= ig['reasons'][-1]['points']


def test_review_api_is_staff_scoped(app, seed, as_user):
    # Faculty from another department cannot read it
    assert as_user('facb').get(f"/api/proctor/status/{seed['attempt']}").status_code == 404


def test_view_exam_and_dashboard_use_integrity(app, seed, as_user):
    _make_low(app, seed)
    fac = as_user('faca')
    assert 'title="Integrity' in fac.get(f"/faculty/exam/{seed['exam']}").get_data(as_text=True)
    assert '1 attempt flagged for review' in fac.get('/faculty/dashboard').get_data(as_text=True)

    # Once reviewed, it leaves the dashboard's to-do list
    fac.post(f"/api/faculty/review-exam/{seed['attempt']}", json={'action': 'accept'})
    assert 'flagged for review' not in fac.get('/faculty/dashboard').get_data(as_text=True)
