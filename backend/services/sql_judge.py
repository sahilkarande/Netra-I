"""SQL questions: run queries in a throwaway database and compare results.

A question holds tables (CREATE TABLE ...), one or more test cases (rows as
INSERT statements; the first is the sample students see, the others are
hidden) and the teacher's correct query. A student's answer is right when it
gives the same *result* as the correct query on every test case, however it
is written: a different JOIN order, a subquery instead of a join, aliases,
extra brackets all pass. Hidden test cases stop a query that is only right by
luck on the sample rows.

Two kinds of question:
  select   the answer is one SELECT; its result table is compared.
  modify   the answer is INSERT / UPDATE / DELETE statements; the named tables
           are compared afterwards.

Running (execute_job) happens in worker processes (sql_pool, sql_worker), never
in the web server: every run is a new in-memory SQLite database, with a time
limit, size limits, and an authorizer that allows reading only (select) or
reading and changing rows (modify), never ATTACH, PRAGMA or schema changes.
Comparing and marking (compare, grade) are plain Python and run anywhere.

The student's Run button uses the same SQLite engine in the browser (sql.js)
on the sample only; marks are always decided here.
"""
import hashlib
import json
import sqlite3
import time
from collections import Counter

# ── Limits ──────────────────────────────────────────────────────────────────
TIME_LIMIT = 2.0            # seconds for one query (or one batch of statements)
SETUP_TIME_LIMIT = 5.0      # seconds to build a test case's tables
MAX_ROWS = 2000             # rows kept from one result (grading)
SHOW_ROWS = 50              # rows kept for previews shown on pages
MAX_CELL = 500              # characters kept from one value
MAX_QUERY = 5000            # characters in an answer
MAX_SCHEMA = 20000          # characters of CREATE TABLE statements
MAX_CASE_DATA = 100000      # characters of INSERT statements per test case
MAX_CASES = 8

MODES = ('select', 'modify')
OPTION_DEFAULTS = {
    'order_matters': False,   # rows must come in the same order (ORDER BY questions)
    'names_matter': False,    # column names must match (otherwise only values)
    'ignore_case': False,     # 'Pune' == 'PUNE'
    'partial': True,          # marks per test case passed, else all or nothing
    'show_expected': True,    # students see the sample's expected result
}

# sqlite3 authorizer action codes (stable across versions)
_A = sqlite3
_READ_ONLY = {_A.SQLITE_SELECT, _A.SQLITE_READ, _A.SQLITE_FUNCTION, _A.SQLITE_RECURSIVE}
_CHANGE_ROWS = _READ_ONLY | {_A.SQLITE_INSERT, _A.SQLITE_UPDATE, _A.SQLITE_DELETE, _A.SQLITE_TRANSACTION,
                             _A.SQLITE_SAVEPOINT}
_NEVER = {_A.SQLITE_ATTACH, _A.SQLITE_DETACH, _A.SQLITE_PRAGMA}
_BLOCKED_FUNCTIONS = {'load_extension', 'readfile', 'writefile', 'edit', 'fts3_tokenizer'}


class JudgeError(Exception):
    """A query failed: the message is safe to show."""


# ── Running (inside a worker) ───────────────────────────────────────────────

def _connect(deadline_box):
    conn = sqlite3.connect(':memory:', isolation_level=None, check_same_thread=False)
    for limit, value in ((sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000), (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 200_000),
                         (sqlite3.SQLITE_LIMIT_ATTACHED, 0), (sqlite3.SQLITE_LIMIT_COLUMN, 200),
                         (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 200)):
        conn.setlimit(limit, value)
    conn.execute('PRAGMA max_page_count = 16384')      # 64 MB of rows at most
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline_box[0] else 0, 2000)
    return conn


def _authorizer(allowed):
    def check(action, arg1, arg2, dbname, source):
        if action in _NEVER:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or '').lower() in _BLOCKED_FUNCTIONS:
            return sqlite3.SQLITE_DENY
        if allowed is None or action in allowed:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return check


def _setup_rules(action, arg1, arg2, dbname, source):
    """Teachers build tables: anything except files, other databases and settings."""
    if action in _NEVER:
        # PRAGMA foreign_keys is harmless and common in table scripts
        if action == sqlite3.SQLITE_PRAGMA and (arg1 or '').lower() == 'foreign_keys':
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or '').lower() in _BLOCKED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def cell(value):
    """A result value as plain JSON: numbers, text, or None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value if abs(value) < 2 ** 53 else str(value)
    if isinstance(value, float):
        return value if value == value and value not in (float('inf'), float('-inf')) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return '0x' + bytes(value)[:64].hex()
    return str(value)[:MAX_CELL]


def _friendly(exc, mode):
    text = str(exc)
    low = text.lower()
    if 'interrupted' in low:
        return f'The query took longer than {TIME_LIMIT:g} s and was stopped. Check for a missing join condition.'
    if 'not authorized' in low:
        return ('Only SELECT queries are allowed in this question.' if mode == 'select'
                else 'Only INSERT, UPDATE and DELETE on the existing tables are allowed in this question.')
    if 'one statement at a time' in low:
        return 'Write one query only (a single SELECT).'
    if 'database or disk is full' in low:
        return 'The query made too much data.'
    return text[:300]


def _fetch(cur, limit):
    columns = [d[0] for d in (cur.description or [])]
    rows = cur.fetchmany(limit + 1)
    truncated = len(rows) > limit
    return columns, [[cell(v) for v in r] for r in rows[:limit]], truncated


def _table_names(conn):
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]


def _snapshot(conn, tables, limit):
    out = {}
    for name in tables:
        quoted = '"' + name.replace('"', '""') + '"'
        try:
            columns, rows, truncated = _fetch(conn.execute(f'SELECT * FROM {quoted}'), limit)
        except sqlite3.Error:
            out[name] = {'error': f'Table {name} is missing.'}
            continue
        out[name] = {'columns': columns, 'rows': rows, 'truncated': truncated}
    return out


def execute_job(job):
    """Build one test case and run one query on it. Runs in a worker.

    job: {setup: [sql, ...], mode, sql, check_tables, limit, describe}
    Returns {ok, columns, rows, truncated, error, ms} for select;
            {ok, tables: {name: {columns, rows}}, error, ms} for modify;
            plus {schema: [...]} when describe is set (table previews).
    """
    started = time.monotonic()
    deadline = [started + SETUP_TIME_LIMIT]
    mode = job.get('mode') if job.get('mode') in MODES else 'select'
    limit = max(1, min(int(job.get('limit') or MAX_ROWS), MAX_ROWS))
    conn = _connect(deadline)
    try:
        conn.set_authorizer(_setup_rules)
        for script in job.get('setup') or []:
            try:
                conn.executescript(script or '')
            except sqlite3.Error as exc:
                return {'ok': False, 'setup_error': True,
                        'error': 'The tables could not be built: ' + _friendly(exc, mode),
                        'ms': _ms(started)}
        result = {'ok': True}
        if job.get('describe'):
            conn.set_authorizer(None)          # our own PRAGMA table_info, not anyone's SQL
            result['schema'] = describe(conn)

        sql = (job.get('sql') or '').strip()
        if not sql:
            result['ms'] = _ms(started)
            return result
        deadline[0] = time.monotonic() + TIME_LIMIT
        if mode == 'select':
            conn.set_authorizer(_authorizer(_READ_ONLY))
            try:
                cur = conn.execute(sql.rstrip().rstrip(';'))
                columns, rows, truncated = _fetch(cur, limit)
            except (sqlite3.Error, sqlite3.Warning, ValueError) as exc:
                return {'ok': False, 'error': _friendly(exc, mode), 'ms': _ms(started)}
            if not columns:
                return {'ok': False, 'error': 'The query returned no table. Write a SELECT.', 'ms': _ms(started)}
            result.update(columns=columns, rows=rows, truncated=truncated)
        else:
            conn.set_authorizer(_authorizer(_CHANGE_ROWS))
            try:
                conn.executescript(sql)
            except (sqlite3.Error, sqlite3.Warning, ValueError) as exc:
                return {'ok': False, 'error': _friendly(exc, mode), 'ms': _ms(started)}
            conn.set_authorizer(None)
            deadline[0] = time.monotonic() + SETUP_TIME_LIMIT
            result['tables'] = _snapshot(conn, job.get('check_tables') or _table_names(conn), limit)
        result['ms'] = _ms(started)
        return result
    finally:
        conn.close()


def run_jobs(jobs):
    """Run a list of jobs. Once a query runs out of time, the same query is not
    run again on the remaining test cases: it would only time out again."""
    results, slow = [], set()
    for job in jobs:
        sql = (job.get('sql') or '').strip()
        if sql and sql in slow:
            results.append({'ok': False, 'timed_out': True, 'error': _friendly(Exception('interrupted'), job.get('mode')),
                            'ms': 0})
            continue
        try:
            res = execute_job(job)
        except MemoryError:
            res = {'ok': False, 'error': 'The query used too much memory.'}
        except Exception as exc:          # never let one query end the worker
            res = {'ok': False, 'error': f'Checker error: {type(exc).__name__}'}
        if not res.get('ok') and 'took longer' in (res.get('error') or ''):
            slow.add(sql)
        results.append(res)
    return results


def describe(conn):
    """Each table with its columns (and types) and its first rows."""
    out = []
    for name in _table_names(conn):
        quoted = '"' + name.replace('"', '""') + '"'
        cols = [{'name': r[1], 'type': r[2] or ''} for r in conn.execute(f'PRAGMA table_info({quoted})')]
        count = conn.execute(f'SELECT COUNT(*) FROM {quoted}').fetchone()[0]
        _, rows, _ = _fetch(conn.execute(f'SELECT * FROM {quoted}'), SHOW_ROWS)
        out.append({'name': name, 'columns': cols, 'rows': rows, 'count': count})
    return out


def _ms(started):
    return round((time.monotonic() - started) * 1000, 1)


# ── Comparing (anywhere) ────────────────────────────────────────────────────

def _key(value, ignore_case):
    """Values compare as SQL people expect: 2 == 2.0, floats to 6 decimals,
    NULL equals NULL, text exactly (or ignoring case)."""
    if value is None:
        return (0, '')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = round(float(value), 6)
        return (1, repr(number + 0.0))
    text = str(value)
    return (2, text.casefold() if ignore_case else text)


def _row_key(row, ignore_case):
    return tuple(_key(v, ignore_case) for v in row)


def _show_row(row):
    return '(' + ', '.join('NULL' if v is None else str(v) for v in row) + ')'


def compare(expected, got, options, mode='select'):
    """(ok, message). expected/got are execute_job results."""
    if not got.get('ok'):
        return False, got.get('error') or 'The query failed.'
    if mode == 'modify':
        for name, want in (expected.get('tables') or {}).items():
            have = (got.get('tables') or {}).get(name) or {}
            if have.get('error'):
                return False, have['error']
            ok, message = _compare_tables(want, have, dict(options, order_matters=False, names_matter=False))
            if not ok:
                return False, f'Table {name}: {message}'
        return True, 'The tables match.'
    return _compare_tables(expected, got, options)


def _compare_tables(want, have, options):
    ignore_case = options.get('ignore_case')
    wc, hc = want.get('columns') or [], have.get('columns') or []
    if len(wc) != len(hc):
        return False, f'Expected {len(wc)} column{"s" if len(wc) != 1 else ""}, the query returned {len(hc)}.'
    if options.get('names_matter') and [c.lower() for c in wc] != [c.lower() for c in hc]:
        return False, 'The column names differ: expected ' + ', '.join(wc) + '.'
    if have.get('truncated') and not want.get('truncated'):
        return False, f'The query returned far too many rows (over {MAX_ROWS}).'
    wr, hr = want.get('rows') or [], have.get('rows') or []
    if len(wr) != len(hr):
        return False, f'Expected {len(wr)} row{"s" if len(wr) != 1 else ""}, the query returned {len(hr)}.'
    wk = [_row_key(r, ignore_case) for r in wr]
    hk = [_row_key(r, ignore_case) for r in hr]
    if Counter(wk) != Counter(hk):
        missing = list((Counter(wk) - Counter(hk)).elements())
        if missing:
            idx = wk.index(missing[0])
            return False, 'Some rows are different, for example ' + _show_row(wr[idx]) + ' is missing.'
        return False, 'Some rows are different.'
    if options.get('order_matters') and wk != hk:
        return False, 'The right rows, but in the wrong order.'
    return True, 'The result matches.'


# ── Question spec (stored as JSON on the question) ─────────────────────────

def _text(value, limit):
    return str(value or '').replace('\r\n', '\n').strip()[:limit]


def normalise_spec(raw):
    """Clean a spec from the teacher's form. Returns (spec, errors)."""
    raw = raw if isinstance(raw, dict) else {}
    errors = []
    mode = raw.get('mode') if raw.get('mode') in MODES else 'select'
    schema = _text(raw.get('schema'), MAX_SCHEMA + 1)
    if not schema:
        errors.append('Write the CREATE TABLE statements for the tables.')
    elif len(schema) > MAX_SCHEMA:
        errors.append(f'The table statements are too long (over {MAX_SCHEMA} characters).')
    cases = []
    for i, c in enumerate((raw.get('cases') or [])[:MAX_CASES + 1]):
        if not isinstance(c, dict):
            continue
        data = _text(c.get('data'), MAX_CASE_DATA + 1)
        if len(data) > MAX_CASE_DATA:
            errors.append(f'Test case {i + 1} has too much data.')
        name = _text(c.get('name'), 60) or ('Sample' if not cases else f'Hidden {len(cases)}')
        cases.append({'name': name, 'data': data, 'visible': not cases})   # only the first is shown
    if not cases:
        errors.append('Add at least one test case (the sample rows).')
    if len(cases) > MAX_CASES:
        errors.append(f'At most {MAX_CASES} test cases.')
        cases = cases[:MAX_CASES]
    solution = _text(raw.get('solution'), MAX_QUERY + 1)
    if not solution:
        errors.append('Write the correct query.')
    elif len(solution) > MAX_QUERY:
        errors.append(f'The correct query is too long (over {MAX_QUERY} characters).')
    check_tables = [t for t in (str(x).strip() for x in (raw.get('check_tables') or [])) if t][:20]
    options = {k: bool(raw.get(k, d)) for k, d in OPTION_DEFAULTS.items()}
    if mode == 'modify':
        options['order_matters'] = options['names_matter'] = False
    spec = dict(mode=mode, schema=schema, cases=cases, solution=solution, check_tables=check_tables, **options)
    # Practical exams: the question uses the exam's shared database
    spec['shared'] = bool(raw.get('shared'))
    return spec, errors


def jobs_for(spec, sql, cases=None, describe_tables=False, limit=MAX_ROWS):
    picked = spec['cases'] if cases is None else cases
    return [{'setup': [spec['schema'], c['data']], 'mode': spec['mode'], 'sql': sql,
             'check_tables': spec.get('check_tables') or [], 'limit': limit, 'describe': describe_tables}
            for c in picked]


def prepare(spec, run):
    """Run the correct query on every test case and store the expected results.

    run(jobs) -> results (the pool). Returns (spec, errors). The spec gains
    'expected' (one result per case), 'preview' (the sample's tables, for
    students) and 'version' (changes whenever anything that affects marking
    changes, so stored marks know when to be redone).
    """
    results = run(jobs_for(spec, spec['solution'], describe_tables=True))
    errors, expected = [], []
    for case, res in zip(spec['cases'], results):
        if res.get('setup_error'):
            errors.append(f'{case["name"]}: {res.get("error")}')
        elif not res.get('ok'):
            errors.append(f'{case["name"]}: the correct query fails: {res.get("error")}')
        elif res.get('truncated'):
            errors.append(f'{case["name"]}: the correct query returns more than {MAX_ROWS} rows.')
        expected.append({k: res.get(k) for k in ('ok', 'columns', 'rows', 'truncated', 'tables')})
    if errors:
        return spec, errors
    if spec['mode'] == 'modify' and not spec.get('check_tables'):
        spec['check_tables'] = sorted((expected[0].get('tables') or {}).keys())
    sample = results[0]
    spec['preview'] = sample.get('schema') or []
    spec['expected'] = expected
    spec['version'] = _version(spec)
    return spec, []


def _version(spec):
    keep = {k: spec.get(k) for k in ('mode', 'schema', 'cases', 'solution', 'check_tables', *OPTION_DEFAULTS)}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def answer_key(spec, sql):
    """Same answer to the same version of the question = same key, so a mark
    is not worked out again when nothing changed."""
    sql = _text(sql, MAX_QUERY)
    return hashlib.sha256((spec.get('version', '') + '\0' + sql).encode()).hexdigest()[:20]


def grade(spec, sql, run):
    """Mark one answer on every test case. Returns a detail dict:
    {passed, total, fraction, cases: [{name, visible, ok, message}], key}.
    'error' is set instead when the checker itself was unavailable."""
    sql = _text(sql, MAX_QUERY)
    key = answer_key(spec, sql)
    cases = spec.get('cases') or []
    expected = spec.get('expected') or []
    if not expected or len(expected) != len(cases):
        return {'error': 'the question has not been checked by its teacher yet', 'key': key}
    if not sql:
        return {'passed': 0, 'total': len(cases), 'fraction': 0.0, 'cases': [], 'key': key}
    try:
        results = run(jobs_for(spec, sql))
    except Exception as exc:                       # pool down: not marked, retried later
        return {'error': f'checker unavailable: {exc}', 'key': key}
    out = []
    for case, want, got in zip(cases, expected, results):
        if got.get('worker_error'):
            return {'error': got['worker_error'], 'key': key}
        ok, message = compare(want, got, spec, spec.get('mode', 'select'))
        out.append({'name': case['name'], 'visible': case.get('visible', False), 'ok': ok, 'message': message})
    passed = sum(1 for c in out if c['ok'])
    total = len(out)
    if spec.get('partial', True):
        fraction = passed / total if total else 0.0
    else:
        fraction = 1.0 if total and passed == total else 0.0
    return {'passed': passed, 'total': total, 'fraction': fraction, 'cases': out, 'key': key}


def student_view(spec):
    """What the exam page may know: the sample only. Hidden cases, their rows,
    their expected results and the correct query never leave the server."""
    sample = (spec.get('cases') or [{}])[0]
    view = {'mode': spec.get('mode', 'select'), 'schema': spec.get('schema', ''),
            'sample': sample.get('data', ''), 'tables': spec.get('preview') or [],
            'check_tables': spec.get('check_tables') or [],
            'hidden': max(0, len(spec.get('cases') or []) - 1)}
    for k in ('order_matters', 'names_matter', 'ignore_case'):
        view[k] = bool(spec.get(k))
    if spec.get('show_expected', True) and spec.get('expected'):
        expected = dict(spec['expected'][0])
        if view['mode'] == 'select' and not view['names_matter'] and expected.get('columns'):
            # A header such as "AVG(salary)" would give the answer away; the
            # names only matter when the question asks for them
            expected['columns'] = [f'column {i + 1}' for i in range(len(expected['columns']))]
        view['expected'] = expected
    return view
