"""The exam page is mostly inline JavaScript; a syntax error there stops an
exam for everyone. Render it and parse every inline script with node."""
import re
import shutil
import subprocess
import tempfile

import pytest

NODE = shutil.which('node')


@pytest.mark.skipif(not NODE, reason='node is not installed')
def test_exam_page_inline_scripts_parse(app, seed, as_user):
    c = as_user('stud2')
    c.post(f"/start-exam/{seed['exam']}")
    html = c.get(f"/exam/{seed['exam']}/take").get_data(as_text=True)
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    assert scripts
    for i, js in enumerate(scripts):
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as f:
            f.write(js)
        r = subprocess.run([NODE, '--check', f.name], capture_output=True, text=True)
        assert r.returncode == 0, f'inline script {i}: {r.stderr[:800]}'
