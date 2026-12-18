# Protected exam content — step 2 plan: protect the paper, ESO unlock, student delivery

Follows [SECURE_CONTENT_STEP0.md](SECURE_CONTENT_STEP0.md) §6.4 item 2 and the
[proof of concept](KEY_LIFECYCLE.md). Written before coding, as the meeting plan asks
(instruction 16). Started 16 Dec 2026.

## Scope

In: the ESO account and kit, a **Protect** button for faculty, an ESO page to unlock and lock an
exam's paper for its window, the student exam page reading the decrypted paper, audit rows.

Not yet (later steps): the answer key stays in plain text (step 3), so **step 2 is a preview,
not for real exams**; encrypted responses and packages (step 4); SQL and Python questions,
written-answer marking, PDFs and result pages for protected exams (step 5). Exams with SQL or
Python questions cannot be protected in this step.

**Feature switch:** `NETRA_SECURE_EXAMS=1` shows the Protect button and the ESO pages. Off by
default, so nothing changes for anyone until it is turned on.

## How it works

1. **ESO setup, on the server console, by the ESO:** `python scripts/create_eso.py --kit /media/usb/netra-eso.kit`
   asks for a username, e-mail, password and the passphrase (twice), creates a user with role
   `eso`, writes the key file to the USB stick (mode 600) and stores the public registry. The
   admin never types or sees the passphrase. Only one active kit at a time; replacing it needs
   `--revoke-existing` (audited; exams protected with the old kit then stay locked).
2. **Faculty protects an exam** (own exam, open/close times set, has questions, only MCQ / short /
   long, no attempt started): each question's text and options are sealed with the exam's paper
   key into `question.paper_env`; the plain columns are replaced with a marker. From then on
   uploads, edits, fixes and new questions are refused for that exam, on the server.
3. **ESO unlocks** from 15 minutes before the start until the end: passphrase + key file upload
   on the ESO page. The paper key is held in server memory until the window ends (extended when
   the closing time is moved or a running attempt has extra time). **Lock** drops it at once; a
   server restart drops it too.
4. **Student** passes the usual checks; if the paper is locked they see "waiting for the paper to
   be released" and the clock does not start. Once unlocked, the server decrypts each question in
   memory for that page only (never written back to the database).
5. **Delete / restore:** a protected exam can be deleted (archived as ciphertext) but not restored
   in this step: restore gives new ids, and every ciphertext is bound to its exam and question id.

## Files

| File | Change |
|---|---|
| `backend/models.py` | `EsoKit`, `ExamKey`, `SecureAudit` tables; `Exam.is_protected`, `protected_at`, `protected_by`; `Question.paper_env` |
| `app.py` | the new columns in `LATE_COLUMNS`; audit sink |
| `backend/services/secure_content.py` | `KeyVault.extend()` |
| `backend/services/secure_exams.py` (new) | glue: active kit, protect, unlock/lock, decrypt for a page, edit guard, audit rows |
| `backend/routes/eso.py` (new) + `templates/eso/dashboard.html` | ESO page |
| `backend/routes/faculty.py`, `sql_questions.py`, `python_questions.py`, `practical.py` | Protect route; refuse edits to protected exams |
| `backend/routes/exam.py` | waiting page / decrypted paper |
| `backend/routes/auth.py`, `templates/partials/sidebar.html` | `eso` sign-in redirect and menu |
| `backend/services/retention.py` | refuse restoring a protected exam |
| `scripts/create_eso.py` (new) | console setup |
| `tests/test_secure_exams.py` (new) | below |

## Data and rollback

Additive only: three new tables (made by `create_all`) and four nullable columns (added at
start-up by `ensure_schema_columns`, the existing pattern). No existing row changes until a
faculty member presses Protect. Rollback: turn the switch off; the new columns and tables are
ignored. Exams already protected stay locked and unreadable without the ESO kit (that is the
point); there is no unprotect.

## Security effects

- Database, backups, deleted-exam archives and the admin SQL console hold only ciphertext and the
  marker for protected papers; the registry holds public keys only.
- Server-side checks on every route that edits questions, not hidden buttons.
- `eso` is not staff: no faculty or admin page; admin and faculty get no ESO page.
- The answer key is still plain text in this step (step 3).
- Root on the live server while unlocked is out of scope (D1).

## Tests (`tests/test_secure_exams.py`)

Allowed and forbidden paths, through the real routes and the real test database:
ESO creation and single active kit; Protect refused for another department, missing window,
started attempts, SQL/Python, switch off; after Protect the database file, a full SQL dump, the
admin SQL console and every faculty page contain no question text; edits refused (upload, fix,
SQL/Python save, delete question); student sees the waiting page and no clock start while locked;
wrong passphrase / wrong file / outside window refused and audited; after unlock the student sees
the questions and the database still holds none; lock and window end lock it again; ESO cannot
open staff pages and staff cannot open ESO pages; restore of a protected exam refused; audit rows
hold no secrets. The existing 645 tests stay green.

## Status (16 Dec 2026)

Built as planned. 16 tests in `tests/test_secure_exams.py` (plus 20 in `test_secure_content.py`);
full suite 662 passed. Screens checked by a separate checker against the project's own pages
(one planted difference found during calibration); its findings were fixed: one name for the
security key, the Protect panel shows why it cannot be used instead of a button that would be
refused, labels and wording aligned with the other pages.

Try it: set `NETRA_SECURE_EXAMS=1`, run `scripts/create_eso.py --kit <usb>/netra-eso.kit` on the
server console, protect an MCQ exam that has opening and closing times, sign in as the ESO and
release it. Remember this step still keeps the answer key in plain text: not for real exams yet.

Left for later: answer-key protection and the marking run (step 3), encrypted responses (step 4),
SQL/Python questions, PDFs and result pages for protected exams (step 5), restoring a deleted
protected exam, a shared drop-zone script (five pages now repeat it).
