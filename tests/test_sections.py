"""Exam sections: upload, paper order, shuffling within a section, results."""
import io
import json

from backend.database import db
from backend.models import Exam, Question, StudentAnswer, StudentExam
from backend.services import question_splitter
from backend.services.exam_service import (assign_shuffle, calculate_student_score,
                                           group_by_section, paper_order, section_names)


def _add_sections(app, seed):
    """Paper: q1, q2 (seed, no section) become 'SQL'; add two 'Networks' questions."""
    with app.app_context():
        for qid in (seed['q1'], seed['q2']):
            db.session.get(Question, qid).section = 'SQL'
        extra = [Question(exam_id=seed['exam'], question_text=f'N{i}', option_a='a', option_b='b',
                          correct_answer='A', points=2, section='Networks') for i in (1, 2)]
        db.session.add_all(extra)
        db.session.commit()
        return [q.id for q in extra]


def test_parser_reads_section_column():
    csv = (b'section,question,a,b,answer\n'
           b'  Networks   basics ,What is TCP?,x,y,A\n'
           b',No section,x,y,B\n')
    questions, errors = question_splitter.validate_questions('q.csv', csv)
    assert not errors
    assert [q['section'] for q in questions] == ['Networks basics', None]
    ok, _, loose = question_splitter.parse_questions('q.json', json.dumps(
        [{'topic': 'Maths', 'question': 'x', 'a': '1', 'b': '2'}]).encode())
    assert ok and loose[0]['section'] == 'Maths'


def test_upload_stores_sections(app, seed, as_user):
    data = {'file': (io.BytesIO(b'section,question,a,b,answer\nAptitude,2+2?,4,5,A\n'), 'q.csv')}
    as_user('faca').post(f"/faculty/exam/{seed['exam']}/upload", data=data,
                         content_type='multipart/form-data')
    with app.app_context():
        assert Question.query.filter_by(question_text='2+2?').one().section == 'Aptitude'


def test_section_helpers_keep_sections_together(app, seed):
    extra = _add_sections(app, seed)
    with app.app_context():
        qs = Question.query.filter_by(exam_id=seed['exam']).all()
        assert section_names(qs) == ['SQL', 'Networks']
        shuffled = [qs[3], qs[0], qs[2], qs[1]]
        grouped = group_by_section(shuffled, paper_order(qs))
        assert [q.section for q in grouped] == ['SQL', 'SQL', 'Networks', 'Networks']
        # order inside a section is kept
        assert [q.id for q in grouped if q.section == 'Networks'] == [qs[3].id, qs[2].id]
        assert extra


def test_shuffle_never_mixes_sections(app, seed):
    _add_sections(app, seed)
    with app.app_context():
        se = db.session.get(StudentExam, seed['attempt'])
        by_id = {q.id: q.section for q in Question.query.filter_by(exam_id=seed['exam'])}
        for _ in range(20):
            assign_shuffle(se)
            order = [by_id[qid] for qid in se.get_question_order()]
            assert order == ['SQL', 'SQL', 'Networks', 'Networks']


def test_exam_page_shows_sections(app, seed, as_user):
    _add_sections(app, seed)
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert 'id="secJump"' in html and '1. SQL (2)' in html and '2. Networks (2)' in html
    assert 'class="q-sec-tag"' in html and 'id="smSecAns1"' in html
    assert '"name": "Networks", "start": 2' in html


def test_exam_without_sections_has_no_section_ui(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert 'id="secJump"' not in html and 'const SECTIONS = [];' in html


def test_result_and_analytics_show_section_scores(app, seed, as_user):
    n1, n2 = _add_sections(app, seed)
    with app.app_context():
        for qid, key in ((seed['q1'], 'A'), (n1, 'A'), (n2, 'B')):
            db.session.add(StudentAnswer(student_exam_id=seed['attempt'], question_id=qid, selected_answer=key))
        db.session.commit()
        calculate_student_score(seed['attempt'])
        db.session.get(Exam, seed['exam']).results_published = True
        db.session.commit()

    html = as_user('stud1').get(f"/student/exam/{seed['attempt']}/result").get_data(as_text=True)
    assert 'By section' in html
    assert 'SQL <span class="nx-help nx-num">· 1/2 correct' in html
    assert '>2/4<' in html            # Networks: 2 of 4 points

    html = as_user('faca').get(f"/faculty/exam/{seed['exam']}/analytics").get_data(as_text=True)
    assert 'id="sections-title"' in html and '>50%<' in html
