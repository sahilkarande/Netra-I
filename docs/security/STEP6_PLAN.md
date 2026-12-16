# Protected exams, step 6: security tests and rehearsal

Started 16 Dec 2026. Build order §6.4 item 6 in `SECURE_CONTENT_STEP0.md`.

## 1. End-to-end security tests (`tests/test_secure_e2e.py`)

Through the real routes, one exam with MCQ, short, long and SQL questions (and Python where
the sandbox exists), with marker words in the paper, the key and the answers:

- **Nothing leaks at any stage**: before release, during the exam, after closing, after the
  marking run, after publishing. At each stage the database dump, a real backup file, the log
  files and the pages of the admin, the other department's faculty, the setting faculty, another
  student and the ESO are searched. The paper shows only on the writing student's exam page
  while released; answers only after marking; the key only after publishing.
- **Tampering**: a paper record moved to another question stops the exam page with a clear
  message (no crash) and is audited; a changed key record on release is reported as failing its
  check, not as a wrong passphrase, and does not count toward the lockout.
- **Guessing**: repeated wrong passphrases lock the ESO out, even with the right one after.
- **Server restart mid-exam**: students wait, saves still work, the ESO releases again, and the
  marks are right.

## 2. Fixes the tests call for

- Exam page: a paper that fails its check shows "Paper failed its security check" (audited
  `paper_failed_check`) instead of an error page.
- Release: a key record that fails its check gets its own message, no lockout count.

## 3. Before the fest

- `scripts/check_secure_setup.py`: read-only check of the live install (switch on, one active
  ESO key, no plain paper, key or answers in protected exams, file permissions of `.env`, the
  database and `certs/key.pem`).
- `docs/security/REHEARSAL.md`: the dry run on the real server with a dummy exam, step by step,
  with what each person does and what they should see.

## Status (16 Dec 2026)

Built. The tests found three real problems, all fixed:

- After Protect, the overwritten plain paper stayed in the SQLite write-ahead log and free
  pages. Now `PRAGMA secure_delete=ON` on every connection and the log is emptied right after
  protecting (`secure_exams.flush_old_copies`). Backups taken before protecting still hold the
  paper: protect early.
- A moved or changed paper record crashed the exam page; now "Paper failed its security check",
  audited `paper_failed_check`.
- A changed key record on release counted as a wrong passphrase; now its own message, shown in
  Recent activity as "Key record failed its check", no lockout count.

6 tests in `tests/test_secure_e2e.py`; full suite 687 passed. `scripts/check_secure_setup.py`
and `REHEARSAL.md` added. Screens checked by the separate checker; its findings were fixed.
