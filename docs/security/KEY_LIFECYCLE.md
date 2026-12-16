# Protected exam content — key lifecycle (proof of concept)

Step 1 of [SECURE_CONTENT_STEP0.md](SECURE_CONTENT_STEP0.md). Code:
[backend/services/secure_content.py](../../backend/services/secure_content.py). Tests:
[tests/test_secure_content.py](../../tests/test_secure_content.py) (19, synthetic data only).
**Not wired into any page yet.** Library: `cryptography` 51.0.1 (AES-256-GCM, X25519, HKDF-SHA256,
scrypt); no custom algorithms.

Built on the decisions of 15 Dec 2026: protect against faculty, the admin and anyone holding
database or backup copies (D1); unlocking needs a passphrase **and** a USB key file (D2); a
separate `eso` role (D3); decryption on the server, in memory, in the exam window (D4);
protection is per exam and protected exams lose instant marks (D5).

## Keys

| Key | What it protects | Where it lives | Who can use it |
|---|---|---|---|
| ESO passphrase | Half of the kit | ESO's head; at least 12 characters | ESO |
| ESO key file (`kit`) | Other half: random 32-byte secret, salt, the two wrapped private keys | ESO's USB stick | ESO, only with the passphrase |
| Release key pair (X25519) | Wraps each exam's paper key | Private half wrapped in the key file; public half in the server's registry | Unwrapped only during *Unlock* |
| Processing key pair (X25519) | Wraps answer-key keys; seals responses | Same | Unwrapped only for a processing run |
| Paper key (per exam, 256-bit) | Question text, options, statements, sample tables | Wrapped to the release public key in the exam key record | Server memory from Unlock to window end |
| Answer-key key (per exam, 256-bit, separate) | Correct options, accepted answers, hidden tests, correct queries | Wrapped to the processing public key | Server memory during a processing run |
| Response seal (per answer) | One student answer | A fresh X25519 key per record, sealed to the processing public key | Processing run only; the server cannot reopen what it sealed |

The two halves of the kit are combined as `HKDF(scrypt(passphrase) ‖ file secret)`, one derived
key per purpose. The passphrase alone, or the file alone, opens nothing.

The server's **registry** holds only the kit id, the two public keys, a creation time and a
`revoked` flag. The database never holds a passphrase, a key file, a private key or an
unwrapped exam key (`test_database_dump_and_sql_queries_show_no_plaintext_or_keys`).

Every ciphertext carries associated data `netra|v1|<purpose>|exam=<id>|rec=<record>`, so it
cannot be moved to another question, student, exam or purpose without failing authentication.

## Lifecycle

1. **Kit creation** (once per ESO): `create_eso_kit(passphrase)` → key file for the USB stick +
   registry for the server. In the real feature this runs from the server console by the ESO,
   so the admin never sees the passphrase (open point under D3).
2. **Protect an exam** (any time, no ESO needed): `new_exam_keys(registry, exam_id)` makes the two
   exam keys; the server seals the paper with one and the answer key with the other, stores the
   record (wrapped keys only) and drops the plain keys.
3. **Unlock** (ESO, from 15 minutes before the start until the end): `KeyVault.unlock_paper(...)`
   checks revocation, the window, the kit id, both factors and the public key, then holds the
   paper key in memory until the window ends. Outside the window → `OutsideWindow`; wrong
   passphrase or file → `AuthorizationError`.
4. **Exam**: the server opens each question with the held paper key for eligible students.
   Answers are sealed with `seal_response` as they arrive.
5. **Window end**: the paper key is dropped (`Locked` after that); `lock(exam_id)` drops it early.
   A server restart also drops it: the ESO unlocks again.
6. **Package** (D9): `build_package` bundles sealed answers; every record verifies on its own,
   plus a SHA-256 digest of the whole. Processing uses it internally. Encrypted copies may be
   e-mailed to the ESO's registered address after the exam (from a connected machine) and
   downloaded from the ESO's login, as off-site backups. They are unreadable without the kit.
7. **Processing**: `ProcessingSession(registry, key file, passphrase)` opens the answer-key key and
   the responses in memory; the existing scoring then runs. Built in step 3 as the ESO's
   **marking run** (`/eso`, "Mark an exam"): after the exam closes and no attempt is running, the
   answer key is opened in memory, every finished attempt is marked, and the key is dropped.
   Until then marks are pending and results cannot be published. Step 4: the run first opens
   the sealed student answers and writes a readable copy (D8); the sealed copy stays the original.
   Answers are sealed with a per-exam **response key**, wrapped to the release key (held in memory
   with the paper key during the window, so a reload restores the student's answers) and to the
   processing key; a save while the paper is locked is sealed to the processing public key.

## Revocation, rotation, loss

| Event | What to do | Status in the proof of concept |
|---|---|---|
| ESO leaves / kit suspected copied | Set `revoked` on the registry: no unlock, no processing, no new exams for that kit | Implemented and tested |
| One exam compromised | Set the exam key record's `status` to `revoked` | Implemented and tested |
| New ESO / rotation | New kit; re-wrap each exam's keys from the old kit to the new one in a run where both are present | **Not built yet** |
| Key file or passphrase lost | Use the second USB copy (file lost) or the HoD escrow (passphrase lost). Without either, protected exams not yet processed are lost | Decided (D7, 16 Dec); **escrow not built yet** |
| Backup of the key file | A second USB stick with a copy of the key file, kept in a different place; useless without the passphrase | Decided (D7); procedure: copy the file when the kit is created |
| HoD escrow | The kit's private keys wrapped again with the HoD's own passphrase, sealed; opening it is an audited emergency step | Decided (D7); **not built yet** |
| E-mail | Only encrypted packages and notifications. Keys and key files are never e-mailed, stored on the server, or kept in any login | Decided (D7, D9) |

## Known limits

- Plain keys and plaintext exist in the Netra-I process's memory while in use; Python cannot
  reliably wipe memory. Root on the live server during an unlocked exam is out of scope (D1).
- The package digest is not signed; integrity per answer comes from the authenticated encryption.
  A server signature is for D9 (transport between centres).
- scrypt cost is N=2^15, r=8 (about 32 MiB, ~0.1 s per unlock), kept low enough for a laptop.
- Audit events go to the log and to a sink the app will point at an audit table; they carry ids
  and reasons only (`test_no_plaintext_or_secrets_in_logs_or_audit`).

## Offline install

`cryptography` and `cffi` are pinned in `requirements.txt`. For the offline exam machine, download
the wheels once on a connected machine (`pip download cryptography==51.0.1 cffi==2.1.1`) and
install them from the copied folder with `pip install --no-index --find-links <folder> ...`.
