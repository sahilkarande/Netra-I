"""Written questions: short answers (auto or hand marked) and long answers."""
import io
import json

from backend.database import db
from backend.models import Exam, Question, StudentAnswer, StudentExam
from backend.services import question_splitter
from backend.services.exam_service import answer_matches, calculate_student_score


def _written(app, seed, accepted=('Paris',)):
    """Adds a short (2 points) and a long (5 points) question to the seed exam."""
    with app.app_context():
        short = Question(exam_id=seed['exam'], question_text='Capital of France?', option_a='', option_b='',
                         correct_answer='', question_type='short', points=2,
                         accepted_answers=json.dumps(list(accepted)) if accepted else None)
        long_ = Question(exam_id=seed['exam'], question_text='Explain TCP.', option_a='', option_b='',
                         correct_answer='', question_type='long', points=5)
        db.session.add_all([short, long_])
        db.session.commit()
        return short.id, long_.id


def _start(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    with app.app_context():
        se = StudentExam.query.filter_by(student_id=seed['s2'], exam_id=seed['exam']).one()
    return c, se.id


# ── Matching ───────────────────────────────────────────────────────────────

def test_answer_matching_is_fair_but_exact_enough():
    assert answer_matches('  paris. ', ['Paris'])
    assert answer_matches('New   Delhi', ['new delhi'])
    assert answer_matches('2.50', ['2.5']) and answer_matches('1,000', ['1000'])
    assert not answer_matches('Pariss', ['Paris'])
    assert not answer_matches('', ['Paris'])
    assert answer_matches('Lyon', ['Paris', 'Lyon'])


# ── File format ────────────────────────────────────────────────────────────

def test_upload_reads_types_and_accepted_answers(app, seed, as_user):
    csv = (b'type,question,a,b,answer,points\n'
           b'short,Capital of France?,,,Paris | paris city,2\n'
           b'essay,Explain TCP.,,,,5\n'
           b'mcq,2+2?,4,5,A,1\n')
    questions, errors = question_splitter.validate_questions('q.csv', csv)
    assert not errors
    assert [q['type'] for q in questions] == ['short', 'long', 'mcq']
    assert questions[0]['accepted'] == ['Paris', 'paris city'] and questions[1]['accepted'] == []

    bad, errs = question_splitter.validate_questions('q.csv', b'type,question\nquiz,Hmm?\n')
    assert not bad and 'is not mcq, short, long or sql' in errs[0]

    as_user('faca').post(f"/faculty/exam/{seed['exam']}/upload",
                         data={'file': (io.BytesIO(csv), 'q.csv')}, content_type='multipart/form-data')
    with app.app_context():
        q = Question.query.filter_by(question_text='Capital of France?').one()
        assert q.kind == 'short' and q.get_accepted() == ['Paris', 'paris city'] and not q.marked_by_hand
        assert Question.query.filter_by(question_text='Explain TCP.').one().marked_by_hand


# ── Taking the exam ────────────────────────────────────────────────────────

def test_exam_page_shows_text_boxes_and_saves_text(app, seed, as_user):
    short, long_ = _written(app, seed)
    c, se_id = _start(app, seed, as_user)
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert 'class="wa-input"' in html and 'class="wa-input wa-long"' in html
    assert 'maxlength="200"' in html and 'maxlength="5000"' in html

    essay = 'TCP is <b>reliable</b>.\nIt uses a three-way handshake.' + 'x' * 6000
    r = c.post('/api/save-answer', json={'student_exam_id': se_id,
                                         'answers': {str(short): ' paris ', str(long_): essay, str(seed['q1']): 'a'}})
    assert r.status_code == 200
    with app.app_context():
        rows = {a.question_id: a for a in StudentAnswer.query.filter_by(student_exam_id=se_id)}
        assert rows[short].answer_text == 'paris' and rows[short].selected_answer is None
        assert len(rows[long_].answer_text) == 5000 and rows[long_].answer_text.startswith('TCP is <b>')
        assert rows[seed['q1']].selected_answer == 'A'

    # Shown back (escaped) after a refresh
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    assert 'value="paris"' in html and 'TCP is &lt;b&gt;reliable' in html

    # Clearing removes it
    c.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(short): None}})
    with app.app_context():
        assert StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=short).one().answer_text is None


# ── Marking ────────────────────────────────────────────────────────────────

def _submit_with(app, seed, as_user, answers):
    c, se_id = _start(app, seed, as_user)
    c.get(f"/exam/{seed['exam']}/take")
    c.post('/api/save-answer', json={'student_exam_id': se_id, 'answers': {str(k): v for k, v in answers.items()}})
    c.post(f"/submit_exam/{se_id}")
    return se_id


def _score(app, se_id):
    with app.app_context():
        se = db.session.get(StudentExam, se_id)
        return se.score, se.total_points


def test_short_answer_auto_marked_long_waits_for_a_person(app, seed, as_user):
    short, long_ = _written(app, seed)
    se_id = _submit_with(app, seed, as_user, {seed['q1']: 'A', short: 'Paris.', long_: 'Packets.'})
    assert _score(app, se_id) == (3, 9)          # q1 1 + short 2; long waits

    fac = as_user('faca')
    html = fac.get(f"/faculty/exam/{seed['exam']}/analytics").get_data(as_text=True)
    assert '1 written answer to mark' in html and 'Mark answers (1)' in html

    # Publishing is refused while something is unmarked
    r = fac.post(f"/api/faculty/publish-results/{seed['exam']}")
    assert r.status_code == 409 and 'still need marking' in r.get_json()['error']

    page = fac.get(f"/faculty/exam/{seed['exam']}/marking?question={long_}").get_data(as_text=True)
    assert 'Packets.' in page and 'To mark' in page
    with app.app_context():
        aid = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=long_).one().id

    fac.post(f"/faculty/exam/{seed['exam']}/marking", data={'question': long_, f'mark-{aid}': '3.5',
                                                            f'fb-{aid}': 'Mention the handshake.'})
    assert _score(app, se_id) == (6.5, 9)
    with app.app_context():
        a = db.session.get(StudentAnswer, aid)
        assert a.marked_at and a.feedback == 'Mention the handshake.' and not a.is_correct

    # Out-of-range marks are refused
    fac.post(f"/faculty/exam/{seed['exam']}/marking", data={'question': long_, f'mark-{aid}': '7'})
    assert _score(app, se_id) == (6.5, 9)

    assert fac.post(f"/api/faculty/publish-results/{seed['exam']}").get_json()['success']


def test_teacher_can_overrule_and_restore_automatic_mark(app, seed, as_user):
    short, _ = _written(app, seed)
    se_id = _submit_with(app, seed, as_user, {short: 'Paree'})
    assert _score(app, se_id)[0] == 0
    with app.app_context():
        aid = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=short).one().id
    fac = as_user('faca')
    url = f"/faculty/exam/{seed['exam']}/marking"
    fac.post(url, data={'question': short, f'mark-{aid}': '2'})
    assert _score(app, se_id)[0] == 2
    fac.post(url, data={'question': short, f'mark-{aid}': ''})     # back to automatic
    assert _score(app, se_id)[0] == 0


def test_short_answer_without_accepted_list_is_hand_marked(app, seed, as_user):
    short, _ = _written(app, seed, accepted=())
    se_id = _submit_with(app, seed, as_user, {short: 'Paris'})
    assert _score(app, se_id)[0] == 0
    with app.app_context():
        from backend.services.exam_service import awaiting_marking
        assert awaiting_marking([se_id]) == {se_id: 1}


def test_marking_is_scoped_to_the_exam_owner(app, seed, as_user):
    _written(app, seed)
    r = as_user('facb').get(f"/faculty/exam/{seed['exam']}/marking")
    assert r.status_code == 302 and '/marking' not in r.headers['Location']


def test_result_page_shows_text_marks_and_feedback(app, seed, as_user):
    short, long_ = _written(app, seed)
    se_id = _submit_with(app, seed, as_user, {short: 'Paris', long_: 'It retransmits lost data.'})
    with app.app_context():
        a = StudentAnswer.query.filter_by(student_exam_id=se_id, question_id=long_).one()
        a.points_earned, a.feedback = 4, 'Good, add flow control.'
        from datetime import datetime
        a.marked_at = datetime.utcnow()
        db.session.commit()
        calculate_student_score(se_id, finalize=False)
        db.session.get(Exam, seed['exam']).results_published = True
        db.session.commit()
    html = as_user('stud2').get(f"/student/exam/{se_id}/result").get_data(as_text=True)
    assert 'It retransmits lost data.' in html and 'Good, add flow control.' in html
    assert '4 of 5 points' in html and 'Part marks' in html and '2 of 2 points' in html


def test_bulk_publish_skips_exams_with_unmarked_answers(app, seed, as_user):
    _, long_ = _written(app, seed)
    _submit_with(app, seed, as_user, {long_: 'Something'})
    r = as_user('faca').post('/faculty/set_results_visibility', json={'visible': True})
    assert 'left unpublished' in r.get_json()['message']
    with app.app_context():
        assert not db.session.get(Exam, seed['exam']).results_published
