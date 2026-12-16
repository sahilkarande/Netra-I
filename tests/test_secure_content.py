"""Proof of concept for protected exam content (docs/security/SECURE_CONTENT_STEP0.md, step 1).

One test per check in step 2 of the encryption plan. Synthetic content only; nothing here
touches the application database or any existing page.
"""
import base64
import json
import logging
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend.services import secure_content as sc

PASS = 'correct horse battery staple 42'
PAPER = {101: 'SYNTH-Q1 Which planet is closest to the Sun?|Venus|Mercury|Mars|Earth',
         102: 'SYNTH-Q2 Write a query listing every employee in SYNTH_DEPT.'}
ANSWER_KEY = {101: 'SYNTH-KEY-B', 102: 'SYNTH-KEY SELECT name FROM emp WHERE dept = 7'}
RESPONSE = 'SYNTH-RESPONSE the student wrote this'
START = datetime(2026, 12, 20, 10, 0)
END = datetime(2026, 12, 20, 11, 0)
DURING = datetime(2026, 12, 20, 10, 30)


@pytest.fixture(scope='module')
def kit():
    kit_bytes, registry = sc.create_eso_kit(PASS)
    return kit_bytes, registry


@pytest.fixture()
def protected(kit):
    """An exam protected the way the Protect button would do it."""
    _, registry = kit
    record, paper_dek, key_dek = sc.new_exam_keys(registry, exam_id=7)
    paper = {qid: sc.seal(paper_dek, sc.PAPER, 7, qid, text.encode()) for qid, text in PAPER.items()}
    keys = {qid: sc.seal(key_dek, sc.KEY, 7, qid, text.encode()) for qid, text in ANSWER_KEY.items()}
    return record, paper, keys


def _secrets(kit_bytes):
    kit = json.loads(kit_bytes)
    return [PASS, kit['secret']]


# ── Encrypt and decrypt the paper and the answer key, separately ─────────────────────────

def test_paper_round_trip_after_eso_unlock(kit, protected):
    kit_bytes, registry = kit
    record, paper, _ = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    dek = vault.paper_dek(7, now=DURING)
    assert sc.open_(dek, sc.PAPER, 7, 101, paper[101]).decode() == PAPER[101]


def test_answer_key_round_trip_only_with_processing_key(kit, protected):
    kit_bytes, registry = kit
    record, _, keys = protected
    session = sc.ProcessingSession(registry, kit_bytes, PASS)
    key_dek = session.key_dek(record)
    assert sc.open_(key_dek, sc.KEY, 7, 102, keys[102]).decode() == ANSWER_KEY[102]


def test_paper_unlock_never_yields_the_answer_key(kit, protected):
    kit_bytes, registry = kit
    record, _, keys = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    with pytest.raises(sc.IntegrityError):
        sc.open_(vault.paper_dek(7, now=DURING), sc.KEY, 7, 102, keys[102])


def test_ciphertext_cannot_be_moved_to_another_question_or_exam(kit, protected):
    kit_bytes, registry = kit
    record, paper, _ = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    dek = vault.paper_dek(7, now=DURING)
    with pytest.raises(sc.IntegrityError):
        sc.open_(dek, sc.PAPER, 7, 102, paper[101])        # question 101's text as 102
    with pytest.raises(sc.IntegrityError):
        sc.open_(dek, sc.PAPER, 8, 101, paper[101])        # another exam


def test_each_exam_gets_its_own_keys(kit):
    _, registry = kit
    _, paper_a, key_a = sc.new_exam_keys(registry, exam_id=1)
    _, paper_b, key_b = sc.new_exam_keys(registry, exam_id=2)
    assert len({paper_a, key_a, paper_b, key_b}) == 4
    assert len(paper_a) == 32 and len(key_a) == 32


# ── Responses: the server can lock them but not open them ─────────────────────────────────

def test_response_sealed_to_processing_authority(kit):
    kit_bytes, registry = kit
    env = sc.seal_response(registry, exam_id=7, attempt_id=55, question_id=101, plaintext=RESPONSE.encode())
    assert RESPONSE not in env
    session = sc.ProcessingSession(registry, kit_bytes, PASS)
    assert session.open_response(7, 55, 101, env).decode() == RESPONSE


def test_response_package_round_trip_and_tamper_detection(kit):
    kit_bytes, registry = kit
    records = [(55, 101, sc.seal_response(registry, 7, 55, 101, b'SYNTH-A1')),
               (56, 101, sc.seal_response(registry, 7, 56, 101, b'SYNTH-A2'))]
    package = sc.build_package(exam_id=7, records=records)
    assert b'SYNTH-A1' not in package and b'SYNTH-A2' not in package

    session = sc.ProcessingSession(registry, kit_bytes, PASS)
    opened = session.open_package(package, exam_id=7)
    assert [(a, q, p) for a, q, p in opened] == [(55, 101, b'SYNTH-A1'), (56, 101, b'SYNTH-A2')]

    data = json.loads(package)
    data['records'][0]['attempt_id'] = 56                     # move an answer to another student
    with pytest.raises(sc.IntegrityError):
        session.open_package(json.dumps(data).encode(), exam_id=7)
    with pytest.raises(sc.IntegrityError):
        session.open_package(package, exam_id=8)              # package for another exam


# ── Tampering is detected ─────────────────────────────────────────────────────────────────

def test_modified_ciphertext_fails_authentication(kit, protected):
    kit_bytes, registry = kit
    record, paper, _ = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    env = json.loads(paper[101])
    ct = bytearray(base64.b64decode(env['ct']))
    ct[0] ^= 1
    env['ct'] = base64.b64encode(bytes(ct)).decode()
    with pytest.raises(sc.IntegrityError):
        sc.open_(vault.paper_dek(7, now=DURING), sc.PAPER, 7, 101, json.dumps(env))


# ── Without the ESO kit nobody (faculty, admin, a stolen database) can decrypt ────────────

def test_nothing_is_readable_before_unlock(protected):
    record, paper, _ = protected
    vault = sc.KeyVault()
    with pytest.raises(sc.Locked):
        vault.paper_dek(7, now=DURING)


def test_wrong_passphrase_is_refused(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    with pytest.raises(sc.AuthorizationError):
        sc.KeyVault().unlock_paper(record, registry, kit_bytes, 'wrong passphrase entirely', START, END, now=DURING)
    with pytest.raises(sc.AuthorizationError):
        sc.ProcessingSession(registry, kit_bytes, 'wrong passphrase entirely')


def test_passphrase_without_the_usb_key_file_is_refused(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    other_kit, _ = sc.create_eso_kit(PASS)                   # same passphrase, different USB file
    with pytest.raises(sc.AuthorizationError):
        sc.KeyVault().unlock_paper(record, registry, other_kit, PASS, START, END, now=DURING)
    forged = json.loads(kit_bytes)
    forged['secret'] = base64.b64encode(b'\0' * 32).decode()
    with pytest.raises(sc.AuthorizationError):
        sc.KeyVault().unlock_paper(record, registry, json.dumps(forged).encode(), PASS, START, END, now=DURING)


def test_short_passphrase_rejected_at_kit_creation():
    with pytest.raises(ValueError):
        sc.create_eso_kit('short')


# ── Authorization window, expiry and revocation ───────────────────────────────────────────

def test_unlock_outside_the_window_is_refused(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    too_early = START - sc.UNLOCK_LEAD - timedelta(minutes=1)
    with pytest.raises(sc.OutsideWindow):
        sc.KeyVault().unlock_paper(record, registry, kit_bytes, PASS, START, END, now=too_early)
    with pytest.raises(sc.OutsideWindow):
        sc.KeyVault().unlock_paper(record, registry, kit_bytes, PASS, START, END, now=END + timedelta(seconds=1))
    # the setup lead before the start is allowed
    sc.KeyVault().unlock_paper(record, registry, kit_bytes, PASS, START, END, now=START - sc.UNLOCK_LEAD)


def test_unlocked_key_expires_at_window_end(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    with pytest.raises(sc.Locked):
        vault.paper_dek(7, now=END + timedelta(seconds=1))
    with pytest.raises(sc.Locked):                            # and it stays gone
        vault.paper_dek(7, now=DURING)


def test_extend_keeps_an_unlocked_key_longer_but_never_unlocks(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    vault = sc.KeyVault()
    assert vault.extend(7, END + timedelta(minutes=20)) is False      # locked: nothing to extend
    with pytest.raises(sc.Locked):
        vault.paper_dek(7, now=DURING)
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    assert vault.unlocked_until(7, now=DURING) == END
    assert vault.extend(7, END - timedelta(minutes=5)) is False       # never shortens
    assert vault.extend(7, END + timedelta(minutes=20)) is True
    vault.paper_dek(7, now=END + timedelta(minutes=10))
    assert vault.unlocked_until(7, now=END + timedelta(minutes=30)) is None


def test_lock_forgets_the_key(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    vault = sc.KeyVault()
    vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
    vault.lock(7)
    with pytest.raises(sc.Locked):
        vault.paper_dek(7, now=DURING)


def test_revoked_kit_or_exam_is_refused(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    with pytest.raises(sc.Revoked):
        sc.KeyVault().unlock_paper(record, dict(registry, revoked=True), kit_bytes, PASS, START, END, now=DURING)
    with pytest.raises(sc.Revoked):
        sc.ProcessingSession(dict(registry, revoked=True), kit_bytes, PASS)
    with pytest.raises(sc.Revoked):
        sc.KeyVault().unlock_paper(dict(record, status='revoked'), registry, kit_bytes, PASS, START, END, now=DURING)


def test_exam_key_record_bound_to_its_exam(kit, protected):
    kit_bytes, registry = kit
    record, _, _ = protected
    swapped = dict(record, exam_id=8)                         # someone edits the row's exam id
    with pytest.raises(sc.IntegrityError):
        sc.KeyVault().unlock_paper(swapped, registry, kit_bytes, PASS, START, END, now=DURING)


# ── What lands in the database, the SQL console and the logs ──────────────────────────────

def test_database_dump_and_sql_queries_show_no_plaintext_or_keys(kit, protected):
    kit_bytes, registry = kit
    record, paper, keys = protected
    response = sc.seal_response(registry, 7, 55, 101, RESPONSE.encode())

    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE question (id INTEGER, exam_id INTEGER, paper TEXT, answer_key TEXT)')
    db.execute('CREATE TABLE exam_key (exam_id INTEGER, record TEXT)')
    db.execute('CREATE TABLE eso_kit (kit_id TEXT, registry TEXT)')
    db.execute('CREATE TABLE student_answer (attempt_id INTEGER, question_id INTEGER, answer TEXT)')
    for qid in PAPER:
        db.execute('INSERT INTO question VALUES (?, 7, ?, ?)', (qid, paper[qid], keys[qid]))
    db.execute('INSERT INTO exam_key VALUES (7, ?)', (json.dumps(record),))
    db.execute('INSERT INTO eso_kit VALUES (?, ?)', (registry['kit_id'], json.dumps(registry)))
    db.execute('INSERT INTO student_answer VALUES (55, 101, ?)', (response,))

    dump = '\n'.join(db.iterdump())
    rows = repr([db.execute(f'SELECT * FROM {t}').fetchall()
                 for t in ('question', 'exam_key', 'eso_kit', 'student_answer')])
    forbidden = list(PAPER.values()) + list(ANSWER_KEY.values()) + [RESPONSE, 'SYNTH'] + _secrets(kit_bytes)
    for text in (dump, rows):
        for secret in forbidden:
            assert secret not in text
    # the registry holds public keys only
    assert set(registry) <= {'format', 'v', 'kit_id', 'release_pk', 'processing_pk', 'created', 'revoked'}


def test_no_plaintext_or_secrets_in_logs_or_audit(kit, caplog):
    kit_bytes, registry = kit
    events = []
    previous = sc._audit_sink
    sc.set_audit_sink(lambda event, **fields: events.append((event, fields)))
    try:
        with caplog.at_level(logging.DEBUG):
            record, paper_dek, key_dek = sc.new_exam_keys(registry, exam_id=9)
            env = sc.seal(paper_dek, sc.PAPER, 9, 1, b'SYNTH-LOGCHECK')
            vault = sc.KeyVault()
            vault.unlock_paper(record, registry, kit_bytes, PASS, START, END, now=DURING)
            sc.open_(vault.paper_dek(9, now=DURING), sc.PAPER, 9, 1, env)
            with pytest.raises(sc.AuthorizationError):
                sc.KeyVault().unlock_paper(record, registry, kit_bytes, 'nope nope nope nope', START, END, now=DURING)
            session = sc.ProcessingSession(registry, kit_bytes, PASS)
            session.key_dek(record)
            vault.lock(9)
    finally:
        sc.set_audit_sink(previous)          # the app's own sink, for the tests that follow

    names = [e for e, _ in events]
    assert {'exam_keys_created', 'paper_unlocked', 'unlock_refused', 'processing_opened',
            'answer_key_opened', 'paper_locked'} <= set(names)
    text = caplog.text + repr(events)
    dek_forms = [paper_dek.hex(), key_dek.hex(), base64.b64encode(paper_dek).decode(),
                 base64.b64encode(key_dek).decode()]
    for secret in ['SYNTH-LOGCHECK'] + _secrets(kit_bytes) + dek_forms:
        assert secret not in text
