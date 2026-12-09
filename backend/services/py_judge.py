"""Python questions: run a program on test inputs and compare its output.

A question holds test cases (an input given on stdin; the first is the
sample students see, the others are hidden) and the teacher's correct
program. Saving runs the correct program on every input and keeps the
expected outputs. A student's program passes a test case when its output is
the same (trailing spaces and blank lines at the end do not matter; case
can be ignored if the teacher says so).

Students' Run button works in their own browser (Pyodide, js/py_runner.js) on
the sample only. Marks are decided here, by running the program once per
test case in a sandbox:

  * bubblewrap: a new user, PID, network, IPC and mount namespace; no
    network at all; the system's /usr read-only; the project, /home and
    everything else invisible; an empty /work as the only writable place;
  * resource limits: CPU seconds, address space, file size, open files;
  * a wall-clock limit that kills the whole box;
  * inside Python, an audit hook that refuses new processes, ctypes and
    sockets (a fork bomb cannot start: the machine cannot cap processes
    per sandbox);
  * output capped.

Several boxes run at once at most (MAX_PARALLEL), so a hall submitting
together queues instead of overloading the server.
"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import time

PYTHON = os.getenv('NETRA_SANDBOX_PYTHON', '/usr/bin/python3')
BWRAP = shutil.which('bwrap')

TIME_LIMIT = 2.0            # CPU seconds per run (wall clock: 2x, + start-up)
MEMORY_MB = 256
MAX_OUTPUT = 64_000         # characters kept from stdout
MAX_INPUT = 20_000          # characters of one test case's input
MAX_CODE = 10_000
MAX_CASES = 10
MAX_PARALLEL = int(os.getenv('NETRA_PY_PARALLEL', '4'))
_slots = threading.BoundedSemaphore(MAX_PARALLEL)

OPTION_DEFAULTS = {
    'ignore_case': False,      # 'YES' == 'yes'
    'ignore_spaces': False,    # 'a  b' == 'a b' (all runs of spaces count as one)
    'partial': True,           # marks per test case passed
    'show_expected': True,     # students see the sample's expected output
}

# Runs first in the box: refuse anything that starts a process, loads native
# code or opens a socket. An audit hook cannot be removed by later code.
_GUARD = r'''
import sys
_BLOCK = ('os.fork', 'os.forkpty', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn',
          'subprocess.Popen', 'socket.', 'ctypes.', 'os.kill', 'os.putenv', 'pty.spawn', 'os.setuid')
_NAMES = {'os': 'starting programs', 'subprocess': 'starting programs', 'pty': 'starting programs',
          'socket': 'network access', 'ctypes': 'ctypes', 'import': 'ctypes'}
def _guard(event, args):
    if event.startswith(_BLOCK) or (event == 'import' and args and str(args[0]).split('.')[0] in ('ctypes', '_ctypes')):
        raise PermissionError('Not allowed in this exam: ' + _NAMES.get(event.split('.')[0], event))
sys.addaudithook(_guard)
del _guard
_src = open('/work/main.py', encoding='utf-8').read()
_code = compile(_src, 'main.py', 'exec')
del _src
exec(_code, {'__name__': '__main__', '__builtins__': __builtins__})
'''


def available():
    return bool(BWRAP) and os.path.exists(PYTHON)


def _limits():
    import resource
    cpu = int(TIME_LIMIT) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    mem = MEMORY_MB * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.setsid()


def _command(workdir):
    cmd = [BWRAP, '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
           '--symlink', 'usr/bin', '/bin', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
           '--bind', workdir, '/work', '--chdir', '/work', '--unshare-all', '--die-with-parent', '--new-session',
           '--clearenv', '--setenv', 'PATH', '/usr/bin', '--setenv', 'HOME', '/work',
           '--setenv', 'PYTHONIOENCODING', 'utf-8', '--setenv', 'PYTHONHASHSEED', '0']
    return cmd + [PYTHON, '-I', '-S', '-B', '/work/guard.py']


def run(code, stdin=''):
    """Run one program on one input. Returns {ok, stdout, error, ms, timed_out}."""
    if not available():
        return {'ok': False, 'error': 'The Python sandbox is not available on this server.', 'unavailable': True}
    code = str(code or '')
    if len(code) > MAX_CODE:
        return {'ok': False, 'error': f'The program is too long (over {MAX_CODE} characters).'}
    with _slots:
        workdir = tempfile.mkdtemp(prefix='netra-py-')
        try:
            with open(os.path.join(workdir, 'main.py'), 'w', encoding='utf-8') as fh:
                fh.write(code)
            with open(os.path.join(workdir, 'guard.py'), 'w', encoding='utf-8') as fh:
                fh.write(_GUARD)
            started = time.monotonic()
            try:
                proc = subprocess.Popen(_command(workdir), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, preexec_fn=_limits, close_fds=True)
            except OSError as exc:
                return {'ok': False, 'error': f'The sandbox could not start: {exc}', 'unavailable': True}
            timed_out = False
            try:
                out, err = proc.communicate(str(stdin or '')[:MAX_INPUT].encode(), timeout=TIME_LIMIT * 2 + 1.5)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill(proc)
                out, err = proc.communicate()
            ms = round((time.monotonic() - started) * 1000)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    stdout = out.decode('utf-8', 'replace')[:MAX_OUTPUT]
    stderr = err.decode('utf-8', 'replace')
    if timed_out or proc.returncode in (-9, -24, 137, 152):
        return {'ok': False, 'timed_out': True, 'stdout': stdout, 'ms': ms,
                'error': f'The program took longer than {TIME_LIMIT:g} s and was stopped. Check for a loop that never ends.'}
    if proc.returncode != 0:
        return {'ok': False, 'stdout': stdout, 'ms': ms, 'error': _clean_error(stderr)}
    return {'ok': True, 'stdout': stdout, 'ms': ms}


def _kill(proc):
    try:
        os.killpg(proc.pid, 9)
    except OSError:
        proc.kill()


def _clean_error(stderr):
    """The last lines of the traceback, without the sandbox's own frames."""
    lines = stderr.strip().splitlines()
    for line in reversed(lines):
        if line.startswith('PermissionError: Not allowed in this exam'):
            return line.split(': ', 1)[1]
    if any('MemoryError' in l for l in lines):
        return 'The program used too much memory.'
    # drop the guard's frames: everything before the student's file appears
    start = next((i for i, l in enumerate(lines) if 'File "main.py"' in l), None)
    if start is not None:
        lines = ['Traceback (most recent call last):'] + lines[start:]
    if not lines:
        return 'The program stopped with an error.'
    return '\n'.join(lines[-6:])[:1200]


# ── Comparing ──────────────────────────────────────────────────────────────

def _norm(text, options):
    lines = str(text or '').replace('\r\n', '\n').split('\n')
    if options.get('ignore_spaces'):
        lines = [' '.join(l.split()) for l in lines]
    else:
        lines = [l.rstrip() for l in lines]
    while lines and not lines[-1]:
        lines.pop()
    out = '\n'.join(lines)
    return out.lower() if options.get('ignore_case') else out


def compare(expected, got, options):
    """(ok, message) for one test case."""
    if not got.get('ok'):
        return False, got.get('error') or 'The program failed.'
    want, have = _norm(expected, options), _norm(got.get('stdout'), options)
    if want == have:
        return True, 'The output matches.'
    if not want:
        return False, 'Nothing should be printed for this input.'
    if not have:
        return False, 'The program printed nothing.'
    wl, hl = want.split('\n'), have.split('\n')
    for i, (a, b) in enumerate(zip(wl, hl), start=1):
        if a != b:
            return False, f'Line {i} differs: expected "{a[:80]}", the program printed "{b[:80]}".'
    if len(hl) < len(wl):
        return False, f'The output is too short: {len(hl)} line(s) instead of {len(wl)}.'
    return False, f'The output is too long: {len(hl)} line(s) instead of {len(wl)}.'


# ── Question spec ──────────────────────────────────────────────────────────

def normalise_spec(raw):
    raw = raw if isinstance(raw, dict) else {}
    errors = []
    cases = []
    for c in (raw.get('cases') or [])[:MAX_CASES + 1]:
        if not isinstance(c, dict):
            continue
        text = str(c.get('input') or '').replace('\r\n', '\n')
        if len(text) > MAX_INPUT:
            errors.append(f'Test case {len(cases) + 1} has too much input.')
        name = str(c.get('name') or '').strip()[:60] or ('Sample' if not cases else f'Hidden {len(cases)}')
        cases.append({'name': name, 'input': text[:MAX_INPUT], 'visible': not cases})
    if not cases:
        errors.append('Add at least one test case (the sample input).')
    if len(cases) > MAX_CASES:
        errors.append(f'At most {MAX_CASES} test cases.')
        cases = cases[:MAX_CASES]
    solution = str(raw.get('solution') or '').replace('\r\n', '\n').rstrip()
    if not solution.strip():
        errors.append('Write the correct program.')
    elif len(solution) > MAX_CODE:
        errors.append(f'The correct program is too long (over {MAX_CODE} characters).')
    starter = str(raw.get('starter') or '').replace('\r\n', '\n').rstrip()[:MAX_CODE]
    options = {k: bool(raw.get(k, d)) for k, d in OPTION_DEFAULTS.items()}
    return dict(cases=cases, solution=solution, starter=starter, **options), errors


def _version(spec):
    keep = {k: spec.get(k) for k in ('cases', 'solution', *OPTION_DEFAULTS)}
    return hashlib.sha256(repr(sorted(keep.items())).encode()).hexdigest()[:16]


def prepare(spec):
    """Run the correct program on every input; keep the expected outputs."""
    errors, expected = [], []
    for case in spec['cases']:
        res = run(spec['solution'], case['input'])
        if res.get('unavailable'):
            return spec, [res['error']]
        if not res.get('ok'):
            errors.append(f'{case["name"]}: the correct program fails: {res.get("error")}')
        expected.append(res.get('stdout', ''))
    if not errors and not any(e.strip() for e in expected):
        errors.append('The correct program prints nothing for any test case.')
    if errors:
        return spec, errors
    spec['expected'] = expected
    spec['version'] = _version(spec)
    return spec, []


def answer_key(spec, code):
    return hashlib.sha256((spec.get('version', '') + '\0' + str(code or '')).encode()).hexdigest()[:20]


def grade(spec, code):
    """{passed, total, fraction, cases: [{name, visible, ok, message}], key}, or {'error'}."""
    key = answer_key(spec, code)
    cases, expected = spec.get('cases') or [], spec.get('expected') or []
    if not expected or len(expected) != len(cases):
        return {'error': 'the question has not been checked by its teacher yet', 'key': key}
    if not str(code or '').strip():
        return {'passed': 0, 'total': len(cases), 'fraction': 0.0, 'cases': [], 'key': key}
    out, slow = [], False
    for case, want in zip(cases, expected):
        if slow:
            got = {'ok': False, 'error': f'The program took longer than {TIME_LIMIT:g} s and was stopped.'}
        else:
            got = run(code, case['input'])
            if got.get('unavailable'):
                return {'error': got['error'], 'key': key}
            slow = bool(got.get('timed_out'))
        ok, message = compare(want, got, spec)
        out.append({'name': case['name'], 'visible': case['visible'], 'ok': ok, 'message': message})
    passed = sum(1 for c in out if c['ok'])
    total = len(out)
    fraction = (passed / total if total else 0.0) if spec.get('partial', True) else (1.0 if passed == total else 0.0)
    return {'passed': passed, 'total': total, 'fraction': fraction, 'cases': out, 'key': key}


def student_view(spec):
    """The sample only: hidden inputs, their outputs and the correct program stay here."""
    sample = (spec.get('cases') or [{}])[0]
    view = {'sample_input': sample.get('input', ''), 'starter': spec.get('starter', ''),
            'hidden': max(0, len(spec.get('cases') or []) - 1),
            'ignore_case': bool(spec.get('ignore_case')), 'ignore_spaces': bool(spec.get('ignore_spaces'))}
    if spec.get('show_expected', True) and spec.get('expected'):
        view['expected'] = spec['expected'][0]
    return view
