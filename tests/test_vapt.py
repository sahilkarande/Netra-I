"""Security check (VAPT, 2026-12-03): the holes found and closed.

VAPT-1  evidence photos reachable through /static/./violations or js/../
VAPT-2  five wrong passwords from anywhere locked a student out of their exam
VAPT-3  formulas in exported spreadsheets
VAPT-5  CSRF failure bounced the browser back to another site
VAPT-6  content security policy
plus: every route as every role (other faculty, other student, visitor).
"""
import os
import re

import pytest

from backend.database import db
from backend.models import Exam, Question, StudentExam
from backend.services import account_service
from tests.conftest import PASSWORD


# ── VAPT-1 evidence ─────────────────────────────────────────────────────────

@pytest.fixture
def evidence_file(app):
    root = os.path.join(app.root_path, 'frontend', 'static', 'violations', '_vapt_test')
    if not os.path.isdir(os.path.dirname(root)):
        root = os.path.join(app.static_folder, 'violations', '_vapt_test')
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, 'x.jpg')
    with open(path, 'wb') as f:
        f.write(b'evidence')
    yield '_vapt_test/x.jpg'
    os.remove(path)
    os.rmdir(root)


@pytest.mark.parametrize('prefix', ['/static/violations/', '/static/./violations/', '/static/js/../violations/',
                                    '/static/js/..%2fviolations/', '/static/js/%2e%2e/violations/',
                                    '/static/%76iolations/'])
def test_evidence_never_served_from_static(app, seed, as_user, evidence_file, prefix):
    url = prefix + evidence_file
    for client in (app.test_client(), as_user('stud1'), as_user('faca'), as_user('admin1')):
        r = client.get(url)
        assert r.status_code in (403, 404), (url, r.status_code)
        assert b'evidence' not in r.data


def test_other_static_files_still_served(app):
    r = app.test_client().get('/static/js/ds/updates.js')
    assert r.status_code == 200


# ── VAPT-2 lockout ──────────────────────────────────────────────────────────

def _try(client, user, pw, ip):
    return client.post('/login', data={'username': user, 'password': pw},
                       environ_base={'REMOTE_ADDR': ip})


def test_strangers_cannot_lock_a_student_out(app, seed):
    attacker = app.test_client()
    for _ in range(8):
        _try(attacker, 'stud2', 'wrong', '10.0.0.66')
    assert _try(attacker, 'stud2', PASSWORD, '10.0.0.66').status_code == 429     # attacker's machine is locked
    student = app.test_client()
    assert _try(student, 'stud2', PASSWORD, '10.0.0.12').status_code == 302      # the student still gets in


def test_one_computer_cannot_spray_a_batch(app, seed):
    c = app.test_client()
    for i in range(30):
        _try(c, f'nobody{i}', 'wrong', '10.0.0.77')
    assert _try(c, 'stud1', PASSWORD, '10.0.0.77').status_code == 429


def test_guessing_one_account_from_one_computer_is_limited(app, seed):
    c = app.test_client()
    for _ in range(5):
        _try(c, 'stud1', 'wrong', '10.0.0.5')
    assert _try(c, 'stud1', PASSWORD, '10.0.0.5').status_code == 429


# ── VAPT-3 spreadsheets ─────────────────────────────────────────────────────

@pytest.mark.parametrize('value', ['=HYPERLINK("http://x","y")', '+1+1', '-2+3', '@SUM(A1)', '\t=1'])
def test_csv_cell_defuses_formulas(value):
    assert account_service.csv_cell(value) == "'" + value


def test_csv_cell_keeps_normal_text():
    assert account_service.csv_cell('Asha Patil') == 'Asha Patil'
    assert account_service.csv_cell(None) == ''


def test_student_export_defuses_formulas(app, seed, as_user):
    with app.app_context():
        from backend.models import User
        db.session.get(User, seed['s1']).full_name = '=HYPERLINK("http://evil","x")'
        db.session.commit()
    body = as_user('faca').get('/faculty/export_students').get_data(as_text=True)
    assert '\'=HYPERLINK' in body and '\n=HYPERLINK' not in body and ',=HYPERLINK' not in body


# ── VAPT-5 / 6 ──────────────────────────────────────────────────────────────

def test_csrf_failure_does_not_bounce_to_another_site(app, seed):
    app.config['CSRF_ENABLED'] = True
    try:
        r = app.test_client().post('/login', data={'username': 'x'},
                                   headers={'Referer': 'http://evil.example/phish'})
        assert r.status_code == 302 and 'evil.example' not in r.headers['Location']
        r = app.test_client().post('/login', data={'username': 'x'},
                                   headers={'Referer': 'http://localhost/login'})
        assert r.headers['Location'].endswith('/login')
    finally:
        app.config['CSRF_ENABLED'] = False


def test_security_headers(app):
    r = app.test_client().get('/login')
    csp = r.headers['Content-Security-Policy']
    for d in ("frame-ancestors 'self'", "object-src 'none'", "base-uri 'self'", "form-action 'self'"):
        assert d in csp
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['X-Frame-Options'] == 'SAMEORIGIN'


def test_updates_only_follow_links_on_this_site(app):
    js = open(os.path.join(app.static_folder, 'js', 'ds', 'updates.js')).read()
    assert "/^\\/(?![\\/\\\\])/.test(it.link)" in js


# ── Access: every route, every role ────────────────────────────────────────

def test_other_faculty_cannot_change_an_exam(app, seed, as_user):
    b, e = as_user('facb'), seed['exam']
    with app.app_context():
        x = db.session.get(Exam, e)
        before = (x.duration_minutes, x.is_active, x.force_ended)
    for url, data in [(f'/faculty/exam/{e}/extend_time', {'minutes': '30'}), (f'/faculty/exam/{e}/force_end', {}),
                      (f'/faculty/exam/{e}/update_access', {'is_active': '0'}), (f'/faculty/exam/{e}/generate_key', {}),
                      (f"/faculty/exam/{e}/question/{seed['q1']}/fix", {'correct_answer': 'D'}),
                      (f'/api/faculty/publish-results/{e}', {}), (f'/faculty/exam/{e}/delete', {})]:
        b.post(url, data=data)
    with app.app_context():
        x = db.session.get(Exam, e)
        assert x is not None and (x.duration_minutes, x.is_active, x.force_ended) == before
        assert db.session.get(Question, seed['q1']).correct_answer == 'A'


def test_student_cannot_touch_another_students_attempt(app, seed, as_user):
    s2, a = as_user('stud2'), seed['attempt']
    for method, url in [('GET', f'/api/check-exam-status/{a}'), ('POST', f'/api/update-tabcount/{a}'),
                        ('POST', f'/api/log-activity/{a}'), ('GET', f'/student/exam/{a}/download-pdf')]:
        assert s2.open(url, method=method, json={}).status_code in (302, 403, 404), url
    assert s2.post('/api/save-answer', json={'student_exam_id': a, 'answers': {str(seed['q1']): 'B'}}).status_code in (403, 404, 409)
    s2.post(f'/submit_exam/{a}', data={'answers': '{}'})
    with app.app_context():
        assert db.session.get(StudentExam, a).score == 1


def _routes(app):
    for r in app.url_map.iter_rules():
        if r.endpoint == 'static':
            continue
        for m in sorted(r.methods - {'HEAD', 'OPTIONS'}):
            yield r.rule, m


PUBLIC = {'/', '/health', '/login', '/register', '/logout', '/verify-otp', '/resend-otp', '/password-hint',
          '/face/challenge', '/face/login', '/face/available'}


def _url(rule, seed):
    subs = {'exam_id': seed['exam'], 'student_exam_id': seed['attempt'], 'student_id': seed['s1'],
            'faculty_id': seed['fac_a'], 'question_id': seed['q1'], 'violation_id': 1, 'token': 'abc', 'name': 'abc'}
    return re.sub(r'<(?:[a-z]+:)?([a-z_]+)>', lambda m: str(subs.get(m.group(1), 1)), rule)


def test_visitors_reach_only_public_pages(app, seed):
    c = app.test_client()
    for rule, method in _routes(app):
        if rule in PUBLIC:
            continue
        r = c.open(_url(rule, seed), method=method, json={})
        assert r.status_code in (302, 401, 403), (method, rule, r.status_code)
        if r.status_code == 302:
            assert '/login' in r.headers['Location'], (method, rule, r.headers['Location'])


def test_students_reach_no_staff_or_admin_page(app, seed, as_user):
    c = as_user('stud2')
    for rule, method in _routes(app):
        if not (rule.startswith('/admin') or rule.startswith('/faculty') or rule.startswith('/api/faculty')
                or rule.startswith('/api/proctor')):
            continue
        r = c.open(_url(rule, seed), method=method, json={})
        assert r.status_code in (302, 403, 404), (method, rule, r.status_code)
        if r.status_code == 302:
            assert '/faculty' not in r.headers['Location'] and '/admin' not in r.headers['Location']


def test_faculty_reach_no_admin_page(app, seed, as_user):
    c = as_user('faca')
    for rule, method in _routes(app):
        if rule.startswith('/admin'):
            r = c.open(_url(rule, seed), method=method, json={})
            assert r.status_code in (302, 403), (method, rule, r.status_code)
