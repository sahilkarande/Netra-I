"""Sealed question bank and random papers (docs/security/STEP7_PLAN.md).

Contributors add sealed questions tagged with a section and a difficulty. Faculty set rules
("DBMS, easy: 10 questions of 1 point") and whether each student gets a different draw or
everyone the same one. Only plain tags are used here: the questions themselves stay sealed.
"""
import json
import secrets

from backend.database import db
from backend.models import Exam, Question

MAX_RULES = 30
MAX_COUNT = 200
_rng = secrets.SystemRandom()


def _tag(section, difficulty):
    return ((section or '').strip(), (difficulty or '').strip().lower())


def normalise_rules(raw):
    """[{section, difficulty, count, points}] from a form. Returns (rules, errors)."""
    rules, errors, seen = [], [], set()
    for row in (raw or [])[:MAX_RULES + 1]:
        section, difficulty = _tag(row.get('section'), row.get('difficulty'))
        if not section and not str(row.get('count') or '').strip():
            continue                                  # an empty row
        try:
            count = int(row.get('count') or 0)
            points = float(row.get('points') or 1)
        except (TypeError, ValueError):
            errors.append(f'"{section or "?"}": the count and points must be numbers.')
            continue
        if not section:
            errors.append('Every rule needs a section.')
        elif len(section) > 80:
            errors.append(f'"{section[:20]}…": the section name is too long.')
        if difficulty not in Exam.DIFFICULTIES:
            errors.append(f'"{section}": choose easy, medium or hard.')
        if not 1 <= count <= MAX_COUNT:
            errors.append(f'"{section}": take between 1 and {MAX_COUNT} questions.')
        if not 0 < points <= 100:
            errors.append(f'"{section}": points must be above 0 and at most 100.')
        if (section.lower(), difficulty) in seen:
            errors.append(f'"{section}, {difficulty}" is listed twice.')
        seen.add((section.lower(), difficulty))
        rules.append({'section': section, 'difficulty': difficulty, 'count': count, 'points': points})
    if len(rules) > MAX_RULES:
        errors.append(f'At most {MAX_RULES} rules.')
    return rules, errors


def tag_counts(exam):
    """{(section, difficulty): questions in the bank}. Tags only, never content."""
    rows = (db.session.query(Question.section, Question.difficulty, db.func.count(Question.id))
            .filter(Question.exam_id == exam.id).group_by(Question.section, Question.difficulty))
    out = {}
    for section, difficulty, n in rows:
        key = _tag(section, difficulty)
        key = (key[0].lower(), key[1])
        out[key] = out.get(key, 0) + n
    return out


def _pool(exam):
    """{(section lower, difficulty): [question ids]}"""
    out = {}
    for qid, section, difficulty, scoring in (db.session.query(Question.id, Question.section, Question.difficulty,
                                                               Question.scoring)
                                              .filter(Question.exam_id == exam.id)):
        if (scoring or 'normal') == 'dropped':
            continue
        s, d = _tag(section, difficulty)
        out.setdefault((s.lower(), d), []).append(qid)
    return out


def bank_problem(exam):
    """Why the bank cannot make a paper yet, or None."""
    rules = exam.get_bank_rules()
    if not rules:
        return 'Set how many questions of each section and difficulty the paper takes.'
    pool = _pool(exam)
    short = [f'{r["section"]}, {r["difficulty"]}: {len(pool.get((r["section"].lower(), r["difficulty"]), []))} of {r["count"]}'
             for r in rules if len(pool.get((r['section'].lower(), r['difficulty']), [])) < r['count']]
    if short:
        return 'The bank does not have enough questions yet (' + '; '.join(short) + ').'
    return None


def thin_rules(exam):
    """Rules whose pool is under twice the count: 'different per student' gives similar papers."""
    pool = _pool(exam)
    return [r for r in exam.get_bank_rules()
            if len(pool.get((r['section'].lower(), r['difficulty']), [])) < 2 * r['count']]


def apply_points(exam):
    """Each bank question counts the points of its rule, so every paper has the same total."""
    by_tag = {(r['section'].lower(), r['difficulty']): r['points'] for r in exam.get_bank_rules()}
    for q in Question.query.filter_by(exam_id=exam.id):
        s, d = _tag(q.section, q.difficulty)
        if (s.lower(), d) in by_tag:
            q.points = by_tag[(s.lower(), d)]


def draw(exam):
    """A random paper by the rules: a list of question ids."""
    pool = _pool(exam)
    picked = []
    for r in exam.get_bank_rules():
        ids = pool.get((r['section'].lower(), r['difficulty']), [])
        picked += _rng.sample(ids, min(r['count'], len(ids)))
    return picked


def _ids(text):
    try:
        data = json.loads(text or '[]')
    except (TypeError, ValueError):
        return []
    return [int(x) for x in data if isinstance(x, int)] if isinstance(data, list) else []


def drawn_ids(student_exam):
    """The question ids of this attempt's paper, or None for an ordinary exam (every question).
    A 'per_student' attempt is drawn the first time it is needed and kept (not committed here)."""
    exam = student_exam.exam
    if not exam or not exam.is_bank:
        return None
    if exam.bank_mode == 'same':
        if not exam.bank_draw:
            exam.bank_draw = json.dumps(draw(exam))
        return _ids(exam.bank_draw)
    if not student_exam.drawn_questions:
        student_exam.drawn_questions = json.dumps(draw(exam))
    return _ids(student_exam.drawn_questions)


def attempt_questions(student_exam, questions):
    """Only the questions on this attempt's paper (all of them for an ordinary exam)."""
    ids = drawn_ids(student_exam)
    if ids is None:
        return list(questions)
    keep = set(ids)
    return [q for q in questions if q.id in keep]
