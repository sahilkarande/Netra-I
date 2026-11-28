"""On-screen calculator: only when the exam allows it, and its parser never evals."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.database import db
from backend.models import Exam

CALC = Path(__file__).resolve().parents[1] / 'frontend' / 'static' / 'js' / 'pages' / 'exam_calculator.js'
NODE = shutil.which('node')


def _take(app, seed, as_user, allow):
    with app.app_context():
        db.session.get(Exam, seed['exam']).allow_calculator = allow
        db.session.commit()
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    return c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)


def test_calculator_hidden_unless_allowed(app, seed, as_user):
    html = _take(app, seed, as_user, False)
    assert 'id="calc-panel"' not in html and 'exam_calculator.js' not in html


def test_calculator_shown_when_allowed(app, seed, as_user):
    html = _take(app, seed, as_user, True)
    assert 'id="calc-panel"' in html and 'id="btn-calc"' in html and 'exam_calculator.js' in html


def test_create_exam_saves_calculator_choice(app, seed, as_user):
    fac = as_user('faca')
    fac.post('/faculty/exam/create', data={'title': 'Physics', 'duration_minutes': '30',
                                           'passing_score': '40', 'allow_calculator': 'true'})
    with app.app_context():
        assert Exam.query.filter_by(title='Physics').one().allow_calculator is True
    fac.post('/faculty/exam/create', data={'title': 'History', 'duration_minutes': '30', 'passing_score': '40'})
    with app.app_context():
        assert Exam.query.filter_by(title='History').one().allow_calculator is False


CASES = [
    ('2 + 3 × 4', 14), ('(2+3)×4', 20), ('2^3^2', 512), ('−2^2', -4), ('2^-1', 0.5),
    ('10 mod 3', 1), ('5!', 120), ('50%', 0.5), ('sin(30)', 0.5), ('cos(60)', 0.5),
    ('sqrt(16)+log(100)', 6), ('Ans×2', 8), ('1÷4', 0.25), ('2×10^3', 2000), ('π', 3.141592653589793),
]
ERRORS = ['1÷0', '2+', 'sqrt(-1)', 'alert(1)', 'constructor(1)', '__proto__', 'this', '(1']


@pytest.mark.skipif(not NODE, reason='node is not installed')
def test_calculator_parser():
    script = f"""
      const c = require({json.dumps(str(CALC))});
      const out = {{ok: [], errors: []}};
      for (const [e] of {json.dumps(CASES)}) out.ok.push(c.evaluate(e, {{ans: 4}}));
      for (const e of {json.dumps(ERRORS)}) {{ try {{ c.evaluate(e); out.errors.push(null); }} catch (x) {{ out.errors.push(x.message); }} }}
      out.fmt = [c.format(0.1 + 0.2), c.format(c.evaluate('sin(180)'))];
      console.log(JSON.stringify(out));
    """
    r = subprocess.run([NODE, '-e', script], capture_output=True, text=True, check=True)
    out = json.loads(r.stdout)
    for (expr, want), got in zip(CASES, out['ok']):
        assert abs(got - want) < 1e-9, expr
    assert all(out['errors']), dict(zip(ERRORS, out['errors']))
    assert out['fmt'] == ['0.3', '0']
    assert 'eval(' not in CALC.read_text().replace('evaluate(', '')
    assert 'Function(' not in CALC.read_text()
