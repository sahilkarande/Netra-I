"""The exam page is mostly inline JavaScript; a syntax error there stops an
exam for everyone. Render it and parse every inline script with node."""
import re
import shutil
import subprocess
import tempfile

import pytest

NODE = shutil.which('node')


@pytest.mark.skipif(not NODE, reason='node is not installed')
@pytest.mark.parametrize('features', [False, True])
def test_exam_page_inline_scripts_parse(app, seed, as_user, features):
    if features:   # sections, calculator and a reported question all switched on
        from backend.database import db
        from backend.models import Exam, Question
        with app.app_context():
            exam = db.session.get(Exam, seed['exam'])
            exam.allow_calculator = True
            import json as _json
            settings = exam.get_proctor_settings()
            settings['voice_detection'] = True
            exam.proctor_settings = _json.dumps(settings)
            db.session.get(Question, seed['q1']).section = 'Part "A" </script>'
            db.session.add(Question(exam_id=seed['exam'], question_text='Explain `x`', option_a='', option_b='',
                                    correct_answer='', question_type='long', points=3))
            db.session.commit()
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    if features:
        se = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
        import re as _re
        se_id = int(_re.search(r'seId: (\d+)', se).group(1))
        c.post('/api/report-question', json={'student_exam_id': se_id, 'question_id': seed['q2'],
                                             'reason': 'typo'})
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    if features:
        assert 'id="secJump"' in html and 'id="calc-panel"' in html and 'wa-long' in html and 'exam_voice.js"' in html
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    assert scripts
    for i, js in enumerate(scripts):
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as f:
            f.write(js)
        r = subprocess.run([NODE, '--check', f.name], capture_output=True, text=True)
        assert r.returncode == 0, f'inline script {i}: {r.stderr[:800]}'
