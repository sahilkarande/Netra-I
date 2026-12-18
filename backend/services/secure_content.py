"""Protected exam content: encryption, key custody and audit (proof of concept).

Design and decisions: docs/security/SECURE_CONTENT_STEP0.md (D1-D5 settled 15 Dec 2026).
Not wired into any route yet. No Flask here, so it can be tested on its own.

Keys
----
* ESO kit: a file on the ESO's USB stick plus a passphrase only the ESO knows. Both are needed
  (scrypt(passphrase) and the file's random secret are mixed with HKDF). The kit holds two
  private keys, wrapped with AES-256-GCM under keys derived from both factors:
    - release key (X25519): unwraps each exam's paper key at the start of the exam window
    - processing key (X25519): unwraps answer keys and opens student responses for marking
* Registry: what the server keeps about a kit. Public keys and ids only.
* Per exam: a random 256-bit paper key and a separate random 256-bit answer-key key.
  The paper key is wrapped to the release public key, the answer-key key to the processing
  public key, so the server can protect an exam at any time but cannot open it alone.
* Responses are sealed to the processing public key (fresh X25519 key per record): the server
  can lock an answer but not read it back.

Every ciphertext is bound (AES-GCM associated data) to its purpose, exam and record, so it
cannot be moved to another question, student or exam without failing authentication.

Limits (written down, not hidden): plaintext and unlocked keys live in this process's memory
while in use, and Python cannot reliably wipe memory. Root on the live server while an exam is
unlocked is out of scope (decision D1).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

log = logging.getLogger(__name__)

# Purposes: separate keys and separate associated data for each
PAPER = 'paper'
KEY = 'answer-key'
RESPONSE = 'response'

VERSION = 1
MIN_PASSPHRASE = 12
UNLOCK_LEAD = timedelta(minutes=15)     # same as the pre-exam setup allowance
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
_SYM = 'AES-256-GCM'
_ASYM = 'X25519-HKDF-SHA256-AES-256-GCM'


class SecureContentError(Exception):
    """Base class: every refusal from this module."""


class AuthorizationError(SecureContentError):
    """Wrong passphrase, wrong USB key file, or a kit that does not belong to this server."""


class IntegrityError(SecureContentError):
    """Ciphertext or package was changed, moved, or opened with the wrong key."""


class Locked(SecureContentError):
    """The exam's paper key is not unlocked (never, or its window has ended)."""


class OutsideWindow(SecureContentError):
    """Unlock asked for outside the exam's window."""


class Revoked(SecureContentError):
    """The kit or the exam key has been revoked."""


# ── Audit ────────────────────────────────────────────────────────────────────────────────
# The sink receives event names and ids only: never plaintext, passphrases or key bytes.

_audit_sink = None


def set_audit_sink(sink):
    """sink(event, **fields) or None. The app will point this at an audit table."""
    global _audit_sink
    _audit_sink = sink


def _audit(event, **fields):
    log.info('secure_content %s %s', event, ' '.join(f'{k}={v}' for k, v in sorted(fields.items())))
    if _audit_sink is not None:
        _audit_sink(event, **fields)


# ── Primitives ───────────────────────────────────────────────────────────────────────────

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode('ascii'), validate=True)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)     # the app stores naive UTC


def _aad(purpose, exam_id, record_id) -> bytes:
    return f'netra|v{VERSION}|{purpose}|exam={exam_id}|rec={record_id}'.encode()


def _sym_seal(key: bytes, plaintext: bytes, aad: bytes) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return json.dumps({'v': VERSION, 'alg': _SYM, 'n': _b64(nonce), 'ct': _b64(ct)}, separators=(',', ':'))


def _sym_open(key: bytes, envelope: str, aad: bytes) -> bytes:
    try:
        env = json.loads(envelope)
        if env.get('alg') != _SYM:
            raise IntegrityError('unexpected envelope type')
        return AESGCM(key).decrypt(_unb64(env['n']), _unb64(env['ct']), aad)
    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
        raise IntegrityError('content failed authentication') from exc


def _raw_public(pk: X25519PublicKey) -> bytes:
    return pk.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _raw_private(sk: X25519PrivateKey) -> bytes:
    return sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())


def _wrap_key(shared: bytes, epk: bytes, pk: bytes, aad: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=epk + pk, info=b'netra-seal|' + aad).derive(shared)


def _asym_seal(public_b64: str, plaintext: bytes, aad: bytes) -> str:
    """Encrypt to a public key: only the holder of the private key can open it."""
    pk_bytes = _unb64(public_b64)
    eph = X25519PrivateKey.generate()
    epk = _raw_public(eph.public_key())
    key = _wrap_key(eph.exchange(X25519PublicKey.from_public_bytes(pk_bytes)), epk, pk_bytes, aad)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return json.dumps({'v': VERSION, 'alg': _ASYM, 'epk': _b64(epk), 'n': _b64(nonce), 'ct': _b64(ct)},
                      separators=(',', ':'))


def _asym_open(sk: X25519PrivateKey, envelope: str, aad: bytes) -> bytes:
    try:
        env = json.loads(envelope)
        if env.get('alg') != _ASYM:
            raise IntegrityError('unexpected envelope type')
        epk = _unb64(env['epk'])
        pk = _raw_public(sk.public_key())
        key = _wrap_key(sk.exchange(X25519PublicKey.from_public_bytes(epk)), epk, pk, aad)
        return AESGCM(key).decrypt(_unb64(env['n']), _unb64(env['ct']), aad)
    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
        raise IntegrityError('content failed authentication') from exc


# ── ESO kit ──────────────────────────────────────────────────────────────────────────────

def _normalise(passphrase: str) -> bytes:
    return unicodedata.normalize('NFC', passphrase or '').encode('utf-8')


def _kit_keks(kit: dict, passphrase: str):
    """Both factors -> one key per purpose. Wrong passphrase or file gives different keys."""
    try:
        salt, secret, kit_id = _unb64(kit['salt']), _unb64(kit['secret']), bytes.fromhex(kit['kit_id'])
    except (KeyError, ValueError, TypeError) as exc:
        raise AuthorizationError('not an ESO key file') from exc
    stretched = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(_normalise(passphrase))
    ikm = stretched + secret

    def kek(purpose):
        return HKDF(hashes.SHA256(), 32, salt=kit_id, info=f'netra-kit|v{VERSION}|{purpose}'.encode()).derive(ikm)

    return kek('release'), kek('processing')


def create_eso_kit(passphrase: str):
    """New ESO kit. Returns (bytes for the USB key file, public registry for the server).

    The server keeps only the registry. The file and the passphrase never go in the database.
    """
    if len(passphrase or '') < MIN_PASSPHRASE:
        raise ValueError(f'The ESO passphrase must be at least {MIN_PASSPHRASE} characters.')
    kit = {'format': 'netra-eso-kit', 'v': VERSION, 'kit_id': os.urandom(16).hex(),
           'salt': _b64(os.urandom(16)), 'secret': _b64(os.urandom(32))}
    release_kek, processing_kek = _kit_keks(kit, passphrase)
    release, processing = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    kit['release_sk'] = _sym_seal(release_kek, _raw_private(release), _aad('kit-release', 0, kit['kit_id']))
    kit['processing_sk'] = _sym_seal(processing_kek, _raw_private(processing),
                                     _aad('kit-processing', 0, kit['kit_id']))
    registry = {'format': 'netra-eso-registry', 'v': VERSION, 'kit_id': kit['kit_id'],
                'release_pk': _b64(_raw_public(release.public_key())),
                'processing_pk': _b64(_raw_public(processing.public_key())),
                'created': _now().isoformat(timespec='seconds'), 'revoked': False}
    _audit('kit_created', kit_id=kit['kit_id'])
    return json.dumps(kit, indent=1).encode(), registry


def _open_kit(registry: dict, kit_bytes: bytes, passphrase: str, which: str) -> X25519PrivateKey:
    if registry.get('revoked'):
        raise Revoked('this ESO kit has been revoked')
    try:
        kit = json.loads(kit_bytes)
    except (ValueError, TypeError) as exc:
        raise AuthorizationError('not an ESO key file') from exc
    if not isinstance(kit, dict) or kit.get('format') != 'netra-eso-kit' or kit.get('kit_id') != registry.get('kit_id'):
        raise AuthorizationError('this key file does not belong to the registered ESO')
    release_kek, processing_kek = _kit_keks(kit, passphrase)
    kek, field, pk_field = ((release_kek, 'release_sk', 'release_pk') if which == 'release'
                            else (processing_kek, 'processing_sk', 'processing_pk'))
    try:
        raw = _sym_open(kek, kit[field], _aad(f'kit-{which}', 0, kit['kit_id']))
    except (IntegrityError, KeyError) as exc:
        raise AuthorizationError('wrong passphrase or key file') from exc
    sk = X25519PrivateKey.from_private_bytes(raw)
    if _b64(_raw_public(sk.public_key())) != registry.get(pk_field):
        raise AuthorizationError('key file does not match the registered ESO')
    return sk


# ── Per-exam keys ────────────────────────────────────────────────────────────────────────

def new_exam_keys(registry: dict, exam_id: int):
    """Create an exam's two keys. Returns (record to store, paper key, answer-key key).

    Use the two keys to seal the paper and the answer key, then drop them: only the wrapped
    copies in the record are kept.
    """
    if registry.get('revoked'):
        raise Revoked('this ESO kit has been revoked')
    paper_dek, key_dek = AESGCM.generate_key(256), AESGCM.generate_key(256)
    # Response key (step 4): seals student answers. Wrapped to the release key, so a release
    # also opens it for the exam window, and to the processing key, for the marking run.
    resp_dek = AESGCM.generate_key(256)
    record = {'format': 'netra-exam-key', 'v': VERSION, 'exam_id': exam_id, 'kit_id': registry['kit_id'],
              'paper_dek': _asym_seal(registry['release_pk'], paper_dek, _aad(PAPER + '-dek', exam_id, 0)),
              'key_dek': _asym_seal(registry['processing_pk'], key_dek, _aad(KEY + '-dek', exam_id, 0)),
              'resp_dek_release': _asym_seal(registry['release_pk'], resp_dek, _aad(RESPONSE + '-dek', exam_id, 1)),
              'resp_dek': _asym_seal(registry['processing_pk'], resp_dek, _aad(RESPONSE + '-dek', exam_id, 2)),
              'status': 'active', 'created': _now().isoformat(timespec='seconds')}
    del resp_dek
    _audit('exam_keys_created', exam_id=exam_id, kit_id=registry['kit_id'])
    return record, paper_dek, key_dek


def seal(dek: bytes, purpose: str, exam_id: int, record_id, plaintext: bytes) -> str:
    return _sym_seal(dek, plaintext, _aad(purpose, exam_id, record_id))


def open_(dek: bytes, purpose: str, exam_id: int, record_id, envelope: str) -> bytes:
    return _sym_open(dek, envelope, _aad(purpose, exam_id, record_id))


def seal_question(registry: dict, exam_id: int, question_id: int, paper: bytes, key: bytes):
    """Question bank (step 7): seal a contributor's question as it is saved. The paper goes to
    the release key, the answer key to the processing key; the server cannot open either again.
    Returns (paper envelope, key envelope)."""
    return (_asym_seal(registry['release_pk'], paper, _aad(PAPER, exam_id, question_id)),
            _asym_seal(registry['processing_pk'], key, _aad(KEY, exam_id, question_id)))


def sealed_to_kit(envelope) -> bool:
    """An envelope sealed to an ESO public key (bank question), not with an exam key."""
    try:
        return json.loads(envelope or '{}').get('alg') == _ASYM
    except (TypeError, ValueError):
        return False


def _check_record(record: dict, registry: dict):
    if record.get('status') == 'revoked':
        raise Revoked('this exam key has been revoked')
    if record.get('kit_id') != registry.get('kit_id'):
        raise AuthorizationError('exam was protected for a different ESO kit')


# ── Unlocked paper keys (in memory, until the window ends) ───────────────────────────────

class KeyVault:
    """Paper keys unlocked by the ESO. Lives in server memory only; a restart forgets them."""

    def __init__(self):
        self._keys = {}                 # exam_id -> (paper dek, expires_at, response dek or None)
        self._lock = threading.Lock()

    def unlock_paper(self, record, registry, kit_bytes, passphrase, window_start, window_end, now=None,
                     bank=None):
        """bank: [(question id, envelope)] of bank questions sealed to the release key; they are
        opened with it here and returned as {question id: plaintext} (step 7)."""
        now = now or _now()
        opened = {}
        exam_id = record.get('exam_id')
        try:
            _check_record(record, registry)
            if registry.get('revoked'):
                raise Revoked('this ESO kit has been revoked')
            if not (window_start - UNLOCK_LEAD <= now <= window_end):
                raise OutsideWindow('outside the exam window')
            sk = _open_kit(registry, kit_bytes, passphrase, 'release')
            dek = _asym_open(sk, record['paper_dek'], _aad(PAPER + '-dek', exam_id, 0))
            resp = (_asym_open(sk, record['resp_dek_release'], _aad(RESPONSE + '-dek', exam_id, 1))
                    if record.get('resp_dek_release') else None)
            for qid, envelope in bank or ():
                opened[qid] = _asym_open(sk, envelope, _aad(PAPER, exam_id, qid))
        except SecureContentError as exc:
            _audit('unlock_refused', exam_id=exam_id, reason=type(exc).__name__)
            raise
        with self._lock:
            self._keys[exam_id] = (dek, window_end, resp)
        _audit('paper_unlocked', exam_id=exam_id, kit_id=registry['kit_id'], until=window_end.isoformat())
        return opened

    def paper_dek(self, exam_id, now=None) -> bytes:
        return self._entry(exam_id, now)[0]

    def response_dek(self, exam_id, now=None):
        """The exam's response key while the paper is released, or None if it has none.
        Raises Locked like paper_dek."""
        return self._entry(exam_id, now)[2]

    def _entry(self, exam_id, now=None):
        now = now or _now()
        with self._lock:
            entry = self._keys.get(exam_id)
            if entry and now > entry[1]:
                del self._keys[exam_id]
                entry = None
                expired = True
            else:
                expired = False
        if expired:
            _audit('paper_locked', exam_id=exam_id, reason='window_ended')
        if not entry:
            raise Locked('the paper for this exam is locked')
        return entry

    def extend(self, exam_id, new_end):
        """Keep an unlocked paper key until new_end (the closing time moved, or a running
        attempt has extra time). Never unlocks, never shortens."""
        with self._lock:
            entry = self._keys.get(exam_id)
            if not entry or new_end <= entry[1]:
                return False
            self._keys[exam_id] = (entry[0], new_end, entry[2])
        _audit('paper_extended', exam_id=exam_id, until=new_end.isoformat())
        return True

    def unlocked_until(self, exam_id, now=None):
        """When the paper locks again, or None if it is locked. No key leaves the vault."""
        now = now or _now()
        with self._lock:
            entry = self._keys.get(exam_id)
        return entry[1] if entry and now <= entry[1] else None

    def lock(self, exam_id):
        with self._lock:
            had = self._keys.pop(exam_id, None) is not None
        if had:
            _audit('paper_locked', exam_id=exam_id, reason='locked')


# ── Responses and packages ───────────────────────────────────────────────────────────────

def _response_aad(exam_id, attempt_id, question_id) -> bytes:
    return _aad(RESPONSE, exam_id, f'{attempt_id}:{question_id}')


def seal_response(registry: dict, exam_id: int, attempt_id: int, question_id: int, plaintext: bytes) -> str:
    """Lock one answer for the processing authority. The server cannot open it again."""
    return _asym_seal(registry['processing_pk'], plaintext, _response_aad(exam_id, attempt_id, question_id))


def _digest(exam_id, records) -> str:
    canonical = json.dumps([exam_id, records], sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(canonical).hexdigest()


def build_package(exam_id: int, records) -> bytes:
    """records: [(attempt_id, question_id, sealed response)]. Each record verifies on its own."""
    rows = [{'attempt_id': a, 'question_id': q, 'env': env} for a, q, env in records]
    package = {'format': 'netra-response-package', 'v': VERSION, 'package_id': uuid.uuid4().hex,
               'exam_id': exam_id, 'created': _now().isoformat(timespec='seconds'),
               'records': rows, 'digest': _digest(exam_id, rows)}
    _audit('package_built', exam_id=exam_id, package_id=package['package_id'], records=len(rows))
    return json.dumps(package, indent=1).encode()


class ProcessingSession:
    """Result processing: opens answer keys and responses with the ESO's processing key."""

    def __init__(self, registry, kit_bytes, passphrase):
        try:
            self._sk = _open_kit(registry, kit_bytes, passphrase, 'processing')
        except SecureContentError as exc:
            _audit('processing_refused', kit_id=registry.get('kit_id'), reason=type(exc).__name__)
            raise
        self._registry = registry
        _audit('processing_opened', kit_id=registry['kit_id'])

    def key_dek(self, record) -> bytes:
        _check_record(record, self._registry)
        dek = _asym_open(self._sk, record['key_dek'], _aad(KEY + '-dek', record.get('exam_id'), 0))
        _audit('answer_key_opened', exam_id=record.get('exam_id'))
        return dek

    def response_dek(self, record):
        """The exam's response key (step 4), or None for exams protected before it."""
        _check_record(record, self._registry)
        if not record.get('resp_dek'):
            return None
        return _asym_open(self._sk, record['resp_dek'], _aad(RESPONSE + '-dek', record.get('exam_id'), 2))

    def open_bank_key(self, exam_id, question_id, envelope) -> bytes:
        """The answer key of a bank question, sealed to the processing key when it was saved."""
        return _asym_open(self._sk, envelope, _aad(KEY, exam_id, question_id))

    def open_response(self, exam_id, attempt_id, question_id, envelope) -> bytes:
        return _asym_open(self._sk, envelope, _response_aad(exam_id, attempt_id, question_id))

    def open_package(self, package_bytes: bytes, exam_id: int):
        """Verify and open a package. Returns [(attempt_id, question_id, plaintext)]."""
        try:
            package = json.loads(package_bytes)
            rows = package['records']
            ok = (package.get('format') == 'netra-response-package' and package.get('exam_id') == exam_id
                  and package.get('digest') == _digest(package['exam_id'], rows))
        except (ValueError, KeyError, TypeError) as exc:
            raise IntegrityError('not a response package') from exc
        if not ok:
            _audit('package_refused', exam_id=exam_id, package_id=package.get('package_id'))
            raise IntegrityError('package failed verification')
        opened = [(r['attempt_id'], r['question_id'],
                   self.open_response(exam_id, r['attempt_id'], r['question_id'], r['env'])) for r in rows]
        _audit('package_opened', exam_id=exam_id, package_id=package['package_id'], records=len(opened))
        return opened
