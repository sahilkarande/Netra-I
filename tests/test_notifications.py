"""Sidebar updates: who gets what, unread counts, marking read."""
import json

from backend.database import db
from backend.models import Exam, Notification, StudentExam, User


def _feed(c):
    r = c.get('/api/notifications')
    assert r.status_code == 200 and 'no-store' in r.headers['Cache-Control']
    return r.get_json()


def _texts(c):
    return [i['text'] for i in _feed(c)['items']]


def test_exam_created_reaches_creator_admin_and_students(app, seed, as_user):
    c = as_user('faca')
    r = c.post('/faculty/exam/create', data={'title': 'Networks', 'duration_minutes': '30',
                                              'passing_score': '40', 'proctor_settings_json': json.dumps({})})
    assert r.status_code == 302
    assert 'Exam “Networks” created' in _texts(c)
    assert any('created “Networks”' in t for t in _texts(as_user('admin1')))
    assert 'New exam: “Networks”' in _texts(as_user('stud1'))
    # other faculty are not told
    assert not any('Networks' in t for t in _texts(as_user('facb')))


def test_submit_tells_student_and_teacher(app, seed, as_user):
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    s.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    s.post(f'/submit_exam/{se_id}', data={'answers': '{}'})
    mine = _feed(s)['items'][0]
    assert mine['text'] == 'You submitted “SQL Basics”' and mine['tone'] == 'success' and mine['unread']
    assert any('submitted “SQL Basics”' in t for t in _texts(as_user('faca')))


def test_limit_auto_submit_is_red(app, seed, as_user):
    s = as_user('stud2')
    s.post(f"/start-exam/{seed['exam']}")
    s.get(f"/exam/{seed['exam']}/take")
    with app.app_context():
        se_id = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one().id
    s.post(f'/submit_exam/{se_id}', data={'answers': '{}', 'auto': '1'})
    item = _feed(s)['items'][0]
    assert 'automatically' in item['text'] and item['tone'] == 'danger'


def test_results_published_once(app, seed, as_user):
    f = as_user('faca')
    assert f.post(f"/api/faculty/publish-results/{seed['exam']}").get_json()['success']
    f.post(f"/api/faculty/publish-results/{seed['exam']}")              # again: no second notice
    with app.app_context():
        n = Notification.query.filter_by(user_id=seed['s1']).filter(Notification.text.like('Results for%')).count()
    # stud1 has a finished attempt in the seed
    assert n == 1


def test_unread_and_mark_seen(app, seed, as_user):
    with app.app_context():
        from backend.services import notifications
        notifications.notify('One', user_id=seed['s1'])
        notifications.notify('Two', 'danger', role='student')
        db.session.commit()
    c = as_user('stud1')
    d = _feed(c)
    assert d['unread'] == 2 and [i['text'] for i in d['items']] == ['Two', 'One']
    assert c.post('/api/notifications/seen', json={'upto': d['newest']}).get_json()['success']
    assert _feed(c)['unread'] == 0
    assert _feed(as_user('stud2'))['unread'] == 1          # the role-wide one, not the personal one


def test_sidebar_has_updates(app, seed, as_user):
    page = as_user('stud1').get('/student/dashboard').get_data(as_text=True)
    assert 'id="nxUpdates"' in page and 'js/ds/updates.js' in page


def test_clear_all_hides_only_for_me(app, seed, as_user):
    with app.app_context():
        from backend.services import notifications
        notifications.notify('For all students', role='student')
        db.session.commit()
    s1, s2 = as_user('stud1'), as_user('stud2')
    assert s1.post('/api/notifications/clear').get_json()['success']
    d = _feed(s1)
    assert d['items'] == [] and d['unread'] == 0
    assert _texts(s2) == ['For all students']                 # others keep theirs
    with app.app_context():
        from backend.services import notifications
        notifications.notify('Later', role='student')
        db.session.commit()
    assert _texts(s1) == ['Later']                            # new ones still arrive
