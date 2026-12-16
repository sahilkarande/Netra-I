# Protected exam content — step 4 plan: student answers sealed

Follows [STEP3_PLAN.md](STEP3_PLAN.md). Written before coding (meeting plan, instruction 16).
Started 16 Dec 2026. Decision D8 (16 Dec): the ESO's marking run opens the answers and writes a
readable copy for hand marking and results; the sealed copy stays the original.

## Scope

Exams protected from now on also seal every student answer as it is saved. Exams protected
before this step keep plain answers (their key record has no response key).

## How it works

1. **Protect** makes a third exam key, the **response key**, wrapped twice: to the ESO's release
   key (so a release also opens it, for the exam window only) and to the processing key (for
   the marking run).
2. **Saving an answer** (autosave and submit go through one function, `_apply_answers`): the
   answer is sealed into `student_answer.answer_env`, bound to exam, attempt and question. The
   plain columns hold only a marker (`*` / `[sealed]`) so "answered" counts keep working, or
   nothing when the answer was cleared.
   - Normal case: sealed with the response key held in memory since the release.
   - If the paper is locked at that moment (server restart, early lock): sealed to the
     processing public key instead (`seal_response`), so the save still succeeds. Such an
     answer cannot be shown again before marking; the open exam page still has it and sends it
     again at submit.
3. **Reload during the exam**: the student's saved answers are opened in memory with the held
   response key, as the paper is.
4. **Marking run** (step 3) first opens every answer with the processing key and writes the
   readable copy, then marks. A re-run always starts again from the sealed copy, so a changed
   plain copy is overwritten.
5. **Before the run** the faculty marking page shows no answers (redirect with a message).
6. **Encrypted backup** (D9): the ESO can download the sealed answers of an exam as a response
   package (`build_package`, verified by digest). Unreadable without the kit. E-mailing it is a
   later step.

## Files

| File | Change |
|---|---|
| `backend/services/secure_content.py` | response key in `new_exam_keys`; vault holds it with the paper key; `ProcessingSession.response_dek` |
| `backend/models.py`, `app.py` | `StudentAnswer.answer_env` |
| `backend/services/secure_exams.py` | `seals_answers`, `seal_answers`, `open_answers`, run opens answers; flush guard for answers |
| `backend/routes/exam.py` | `_apply_answers` seals; `take_exam` restores from sealed answers |
| `backend/routes/faculty.py` | marking page waits for the run |
| `backend/routes/eso.py`, `templates/eso/dashboard.html` | download the encrypted response package |
| `tests/test_secure_answers.py` | below |

## Data and rollback

Additive: one column. Rollback: switch off `NETRA_SECURE_EXAMS`; sealed answers stay sealed and
are opened by the marking run (by design).

## Security effects

- After the window closes, the database, backups and the SQL console hold no student answer of
  a protected exam until the marking run. Nobody can change an answer unseen: the sealed copy is
  authenticated and bound to its attempt and question, and the run reads only that.
- During the window the live server can read answers in memory (same as the paper, D4).
- After the run, the readable copy is plain (D8); the sealed copy stays.

## Tests

Saved answers are sealed (dump, SQL console); reload restores them during the window; a save
while locked still works and is opened by the run; the run gives the right marks; a changed
plain copy is overwritten by a re-run; marking page refused before the run, works after;
package download only for the ESO, verifies and opens with the kit; no secret in audit rows.

## Status (16 Dec 2026)

Built as planned. A sealed answer that fails its check (moved or changed in the database) stops
the marking run, is audited as "Answer failed its check" and is not counted as a wrong
passphrase. 8 tests in `tests/test_secure_answers.py`; full suite 677 passed. Screens checked by
the same separate checker; its findings were fixed.

The download is a backup copy of the sealed rows (verified by digest); restoring it into a
database is not built. Left for later: e-mailing the encrypted copy, SQL/Python questions,
assigned evaluators (D8 second half), D11.
