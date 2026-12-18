"""Protected exams, step 8 (docs/security/STEP8_PLAN.md): sealed images and bulk import for
question contributors. Synthetic content only.
"""
import io
import json
import sqlite3
import zipfile

import pytest
from PIL import Image

from backend.database import db
from backend.models import Exam, Question
from backend.services import bank_import
from tests.conftest import _user
from tests.test_question_bank import _bank_exam, _drawn
from tests.test_secure_exams import _db_path, _protect, _unlock, eso, switched_on  # noqa: F401

WORD = 'SYNTHIMPORTQ'


def _png(color=(200, 30, 30), size=(40, 30)):
    out = io.BytesIO()
    Image.new('RGB', size, color).save(out, 'PNG')
    return out.getvalue()


def _zip(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def _rows(n=3, image=None):
    rows = [{'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'question': f'{WORD}-m{i}',
             'option_a': f'{WORD} no', 'option_b': f'{WORD} yes', 'correct': 'B'} for i in range(n)]
    rows.append({'kind': 'short', 'section': 'DBMS', 'difficulty': 'hard', 'question': f'{WORD}-s',
                 'accepted': ['one', 'two']})
    if image:
        rows.append({'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'question': '',
                     'question_image': f'pics/{image}', 'image_a': image, 'option_b': f'{WORD} text',
                     'correct': 'A'})
    return rows


def _check(client, exam_id, name, body, images=None):
    data = {'file': (io.BytesIO(body), name)}
    if images is not None:
        data['images'] = (io.BytesIO(images), 'images.zip')
    return client.post(f'/contributor/exam/{exam_id}/import', data=data, content_type='multipart/form-data')


def _token(html):
    import re
    m = re.search(r'name="token" value="([^"]+)"', html)
    return m.group(1) if m else None


def _count(app, exam_id):
    with app.app_context():
        return Question.query.filter_by(exam_id=exam_id).count()


def test_image_is_redrawn_and_bad_files_refused():
    uri = bank_import.normalise_image(_png(size=(3000, 1000)))
    assert uri.startswith('data:image/jpeg;base64,')
    import base64
    with Image.open(io.BytesIO(base64.b64decode(uri.split(',', 1)[1]))) as im:
        assert max(im.size) == bank_import.MAX_SIDE
    out = io.BytesIO()
    Image.new('RGBA', (10, 10), (0, 0, 0, 0)).save(out, 'PNG')
    assert bank_import.normalise_image(out.getvalue()).startswith('data:image/png;base64,')
    for bad in (b'', b'<svg xmlns="http://www.w3.org/2000/svg"/>', b'GIF89a broken', b'x' * (6 * 1024 * 1024)):
        with pytest.raises(ValueError):
            bank_import.normalise_image(bad)


def test_manual_question_with_images_is_sealed_and_shown_to_the_student(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user, easy=2, hard=1)
    c = as_user('cont1')
    r = c.post(f'/contributor/exam/{exam_id}/question', content_type='multipart/form-data', data={
        'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'text': '',
        'option_a': '', 'option_b': f'{WORD} words', 'correct': 'A',
        'image_q': (io.BytesIO(_png((10, 200, 10))), 'q.png'), 'image_a': (io.BytesIO(_png()), 'a.png')})
    assert r.status_code == 302
    assert 'Saved and sealed' in c.get(f'/contributor/exam/{exam_id}').get_data(as_text=True)
    with app.app_context():
        q = Question.query.filter_by(exam_id=exam_id).order_by(Question.id.desc()).first()
        assert q.question_text == '[protected]' and q.option_a == '[protected]' and q.option_c == ''
        qid = q.id
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    assert 'data:image' not in dump and WORD not in dump
    # an image-only option is not enough without the correct option having content
    r = c.post(f'/contributor/exam/{exam_id}/question', content_type='multipart/form-data', data={
        'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'text': 'x', 'option_a': 'a', 'option_b': 'b',
        'correct': 'C'})
    assert _count(app, exam_id) == 4
    # a broken image is refused and nothing saved
    c.post(f'/contributor/exam/{exam_id}/question', content_type='multipart/form-data', data={
        'kind': 'long', 'section': 'DBMS', 'difficulty': 'easy', 'text': 'y',
        'image_q': (io.BytesIO(b'not an image'), 'q.png')})
    assert _count(app, exam_id) == 4

    # same paper for all so the image question is surely drawn: 3 easy (2 + image one) + 1 hard
    with app.app_context():
        exam = db.session.get(Exam, exam_id)
        exam.bank_rules = json.dumps([{'section': 'DBMS', 'difficulty': 'easy', 'count': 3, 'points': 1},
                                      {'section': 'DBMS', 'difficulty': 'hard', 'count': 1, 'points': 1}])
        db.session.commit()
    assert _protect(as_user, exam_id).status_code == 302
    assert _unlock(as_user('eso1'), exam_id, eso).status_code == 302
    student = as_user('stud2')
    student.post(f'/start-exam/{exam_id}')
    page = student.get(f'/exam/{exam_id}/take').get_data(as_text=True)
    assert f'data-qid="{qid}"' in page
    assert 'class="q-img" src="data:image/jpeg;base64,' in page
    assert 'data-ia="data:image/jpeg;base64,' in page
    assert f'{WORD} words' in page


def test_bulk_import_json_xml_xlsx_with_images(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user, easy=0, hard=0)
    c = as_user('cont1')
    images = _zip({'pics/er.png': _png(), 'readme.txt': b'hi'})

    # JSON: check page lists every row, nothing saved yet
    body = json.dumps({'questions': _rows(2, image='ER.PNG')}).encode()
    html = _check(c, exam_id, 'q.json', body, images).get_data(as_text=True)
    assert 'Seal 4 questions' in html and '(image only)' in html
    assert _count(app, exam_id) == 0
    r = c.post(f'/contributor/exam/{exam_id}/import/seal', data={'token': _token(html)})
    assert r.status_code == 302 and _count(app, exam_id) == 4
    # the token is spent
    assert c.post(f'/contributor/exam/{exam_id}/import/seal', data={'token': _token(html)}).status_code == 302
    assert _count(app, exam_id) == 4

    # XML: accepted may repeat
    xml = ('<questions>' + ''.join(
        f'<question><kind>short</kind><section>DBMS</section><difficulty>easy</difficulty>'
        f'<question>{WORD}-x{i}</question><accepted>a</accepted><accepted>b</accepted></question>'
        for i in range(3)) + '</questions>').encode()
    html = _check(c, exam_id, 'q.xml', xml).get_data(as_text=True)
    c.post(f'/contributor/exam/{exam_id}/import/seal', data={'token': _token(html)})
    assert _count(app, exam_id) == 7

    # Excel: the sample file itself imports once its images are given
    body, _, _ = bank_import.sample_file('xlsx')
    pics = _zip({n: _png() for n in ('er-one-to-many.png', 'er-many-to-many.png', 'er-one-to-one.png',
                                     'unnormalised-table.jpg')})
    html = _check(c, exam_id, 'sample.xlsx', body, pics).get_data(as_text=True)
    assert 'Seal 4 questions' in html
    c.post(f'/contributor/exam/{exam_id}/import/seal', data={'token': _token(html)})
    assert _count(app, exam_id) == 11
    with app.app_context():
        assert all(q.question_text == '[protected]' and q.contributed_by for q in
                   Question.query.filter_by(exam_id=exam_id))
    dump = '\n'.join(sqlite3.connect(_db_path(app)).iterdump())
    assert WORD not in dump and 'data:image' not in dump and 'Database Management' not in dump


def test_bulk_import_is_all_or_nothing(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user, easy=0, hard=0)
    c = as_user('cont1')
    rows = _rows(2)
    rows[1]['correct'] = 'D'                                 # no option D
    rows.append({'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'question': 'pic',
                 'image_a': 'missing.png', 'option_b': 'b', 'correct': 'B'})
    html = _check(c, exam_id, 'q.json', json.dumps(rows).encode()).get_data(as_text=True)
    assert 'Question 2:' in html and 'Question 4:' in html and 'Nothing was saved' in html
    assert _token(html) is None and _count(app, exam_id) == 0
    # unreadable files and wrong types
    for name, body in (('q.xlsx', b'not excel'), ('q.json', b'{oops'), ('q.csv', b'a,b'),
                       ('q.xml', b'<!DOCTYPE x [<!ENTITY a "aaaa">]><questions><question>&a;</question></questions>')):
        r = _check(c, exam_id, name, body)
        assert r.status_code == 302, name
    assert _count(app, exam_id) == 0
    # cancel drops a checked import
    html = _check(c, exam_id, 'q.json', json.dumps(_rows(1)).encode()).get_data(as_text=True)
    token = _token(html)
    c.post(f'/contributor/exam/{exam_id}/import/cancel')
    c.post(f'/contributor/exam/{exam_id}/import/seal', data={'token': token})
    assert _count(app, exam_id) == 0
    # another contributor cannot use someone else's import, nor faculty reach the routes
    html = _check(c, exam_id, 'q.json', json.dumps(_rows(1)).encode()).get_data(as_text=True)
    assert as_user('cont2').post(f'/contributor/exam/{exam_id}/import/seal',
                                 data={'token': _token(html)}).status_code == 404
    assert as_user('faca').post(f'/contributor/exam/{exam_id}/import/seal',
                                data={'token': _token(html)}).status_code == 403
    assert _count(app, exam_id) == 0


def test_samples_download_and_bank_closes_on_protect(app, seed, eso, as_user):
    exam_id = _bank_exam(app, seed, as_user)
    c = as_user('cont1')
    for fmt in bank_import.FORMATS:
        r = c.get(f'/contributor/import-sample.{fmt}')
        assert r.status_code == 200 and 'attachment' in r.headers['Content-Disposition']
    assert c.get('/contributor/import-sample.csv').status_code == 404
    rows = bank_import.read_rows('s.json', bank_import.sample_file('json')[0])
    assert len(rows) == 4 and rows[2]['accepted'] == 'Database Management System|Database Management Systems'
    assert len(bank_import.read_rows('s.xml', bank_import.sample_file('xml')[0])) == 4
    page = c.get(f'/contributor/exam/{exam_id}').get_data(as_text=True)
    assert 'Import many questions' in page and 'enctype="multipart/form-data"' in page
    assert _protect(as_user, exam_id).status_code == 302
    page = c.get(f'/contributor/exam/{exam_id}').get_data(as_text=True)
    assert 'Import many questions' not in page
    r = _check(c, exam_id, 'q.json', json.dumps(_rows(1)).encode())
    assert r.status_code == 302 and _count(app, exam_id) == 6


def test_new_exam_is_a_bank_exam_with_no_upload(app, seed, eso, as_user):
    from backend.models import ExamContributor
    from tests.conftest import _user
    with app.app_context():
        _user('cont1', 'contributor')
        db.session.commit()
        cont = db.session.execute(db.text("SELECT id FROM users WHERE username='cont1'")).scalar()
    fac = as_user('faca')
    page = fac.get('/faculty/exam/create').get_data(as_text=True)
    assert 'Question bank' in page and 'data-bank-only' in page and 'data-mode="split"' not in page
    assert 'Question splitter' not in page
    # a bad rule keeps the form and creates nothing
    with app.app_context():
        before = Exam.query.count()
    r = fac.post('/faculty/exam/create', data={'title': 'Bad rules', 'duration_minutes': '30', 'passing_score': '40',
                                               'rule_section': 'DBMS', 'rule_difficulty': 'easy', 'rule_count': '0',
                                               'rule_points': '1'})
    assert r.status_code == 400 and 'value="DBMS"' in r.get_data(as_text=True)
    with app.app_context():
        assert Exam.query.count() == before
    r = fac.post('/faculty/exam/create', data={
        'title': 'Bank from the start', 'duration_minutes': '30', 'passing_score': '40', 'bank_mode': 'same',
        'rule_section': ['DBMS', 'SQL'], 'rule_difficulty': ['easy', 'hard'], 'rule_count': ['3', '1'],
        'rule_points': ['1', '2'], 'contributor_id': [str(cont)]})
    assert r.status_code == 302 and '/faculty/exam/' in r.headers['Location'] and 'upload' not in r.headers['Location']
    with app.app_context():
        exam = Exam.query.filter_by(title='Bank from the start').one()
        assert exam.is_bank and exam.bank_mode == 'same' and exam.bank_total_points() == 5
        assert ExamContributor.query.filter_by(exam_id=exam.id).count() == 0   # faculty cannot invite
        exam_id = exam.id
    page = fac.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)
    assert 'Add questions' not in page and 'Upload questions' not in page
    assert fac.get(f'/faculty/exam/{exam_id}/upload').status_code == 302
    # batch: each exam gets the rules, question files are ignored
    r = fac.post('/api/faculty/batch-create-exams', data={
        'exams_json': json.dumps([{'title': 'Batch A'}, {'title': 'Batch B'}]), 'duration_minutes': '30',
        'passing_score': '40', 'bank_mode': 'per_student', 'rule_section': 'DBMS', 'rule_difficulty': 'easy',
        'rule_count': '2', 'rule_points': '1', 'contributor_id': str(cont),
        'file_0': (io.BytesIO(b'question,option_a,option_b,correct_answer\nq,a,b,A\n'), 'q.csv')},
        content_type='multipart/form-data')
    assert r.status_code == 200, r.get_data(as_text=True)
    with app.app_context():
        for title in ('Batch A', 'Batch B'):
            e = Exam.query.filter_by(title=title).one()
            assert e.is_bank and Question.query.filter_by(exam_id=e.id).count() == 0
            assert ExamContributor.query.filter_by(exam_id=e.id).count() == 0


def test_mistyped_year_is_refused_not_dropped():
    from werkzeug.datastructures import MultiDict
    from backend.services import exam_builder
    base = {'title': 'T', 'duration_minutes': '30', 'passing_score': '40'}
    for bad in ('202615-12-17T10:42', '1999-01-01T10:00', '2026-13-40T10:00'):
        errors, _ = exam_builder.validate(MultiDict({**base, 'end_time': bad}))
        assert any('closing time is not a valid date' in e for e in errors), bad
    errors, data = exam_builder.validate(MultiDict({**base, 'start_time': '2026-12-17T10:00', 'end_time': '2026-12-17T12:00'}))
    assert not errors and data['start_time'] and data['end_time']


def test_faculty_change_exam_times_until_students_start(app, seed, as_user):
    from datetime import timedelta
    from backend.models import StudentExam
    with app.app_context():
        exam = Exam(title='Window', duration_minutes=30, creator_id=seed['fac_a'], is_active=True)
        db.session.add(exam)
        db.session.commit()
        exam_id = exam.id
    fac = as_user('faca')
    assert 'Exam window' in fac.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)
    fac.post(f'/faculty/exam/{exam_id}/window', data={'start_time': '2026-12-20T10:00', 'end_time': '2026-12-20T11:00'})
    with app.app_context():
        e = db.session.get(Exam, exam_id)
        assert e.start_time and e.end_time - e.start_time == timedelta(hours=1)
    for bad in ({'start_time': '202615-12-20T10:00', 'end_time': ''},
                {'start_time': '2026-12-20T12:00', 'end_time': '2026-12-20T11:00'}):
        fac.post(f'/faculty/exam/{exam_id}/window', data=bad)
        with app.app_context():
            assert db.session.get(Exam, exam_id).end_time - db.session.get(Exam, exam_id).start_time == timedelta(hours=1)
    with app.app_context():
        db.session.add(StudentExam(exam_id=exam_id, student_id=seed['s2'], status='started'))
        db.session.commit()
    fac.post(f'/faculty/exam/{exam_id}/window', data={'start_time': '', 'end_time': ''})
    with app.app_context():
        assert db.session.get(Exam, exam_id).start_time is not None
    assert 'already started' in fac.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)


def test_only_the_eso_knows_who_sets_the_paper(app, seed, eso, as_user):
    from backend.models import ExamContributor
    with app.app_context():
        _user('hidden.setter', 'contributor', full_name='Hidden Setter')
        db.session.commit()
        cont = db.session.execute(db.text("SELECT id FROM users WHERE username='hidden.setter'")).scalar()
        exam = Exam(title='Secret setters', duration_minutes=30, creator_id=seed['fac_a'], is_active=True,
                    bank_mode='per_student', bank_rules='[]')
        db.session.add(exam)
        db.session.commit()
        exam_id = exam.id
    fac = as_user('faca')
    for page in (fac.get('/faculty/exam/create'), fac.get(f'/faculty/exam/{exam_id}')):
        text = page.get_data(as_text=True)
        assert 'Hidden Setter' not in text and 'hidden.setter' not in text
    assert fac.post(f'/eso/exam/{exam_id}/contributors', data={'user_id': str(cont)}).status_code in (302, 403)
    assert fac.get('/eso/contributors').status_code == 302
    with app.app_context():
        assert ExamContributor.query.filter_by(exam_id=exam_id).count() == 0
    e = as_user('eso1')
    assert 'Hidden Setter' in e.get('/eso/contributors').get_data(as_text=True)
    e.post(f'/eso/exam/{exam_id}/contributors', data={'user_id': str(cont)})
    with app.app_context():
        assert ExamContributor.query.filter_by(exam_id=exam_id, user_id=cont).count() == 1
    text = fac.get(f'/faculty/exam/{exam_id}').get_data(as_text=True)
    assert '1 contributor invited' in text and 'Hidden Setter' not in text
    assert 'Secret setters' in as_user('hidden.setter').get('/contributor').get_data(as_text=True)
    e.post(f'/eso/exam/{exam_id}/contributors', data={'user_id': str(cont), 'action': 'remove'})
    with app.app_context():
        assert ExamContributor.query.filter_by(exam_id=exam_id).count() == 0
