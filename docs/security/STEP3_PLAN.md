# Protected exam content — step 3 plan: answer key sealed, marking run by the ESO

Follows [STEP2_PLAN.md](STEP2_PLAN.md). Written before coding (meeting plan, instruction 16).
Started 16 Dec 2026. Decisions in force: D5 (protected exams lose instant marks), D6 (students
see correct answers only after the marking run and publication).

## Scope

In: the answer key of a protected exam (the correct option of each MCQ, the accepted answers of
each short question) is sealed with the exam's **answer-key key**, separate from the paper key
and wrapped to the ESO's **processing** key, so even a released paper never gives access to it.
Marks for protected exams wait for a **marking run** the ESO starts after the exam closes.

Not yet: encrypted student responses (step 4); SQL/Python questions (step 5); showing a
protected exam's questions and correct answers to students after publication (needs a decision,
see the end).

## How it works

1. **Protect** (step 2's button) now also seals each question's key into `question.key_env`
   and clears `correct_answer` / `accepted_answers`. Whether a short question has accepted
   answers is kept in plain (`key_auto`), so hand-marking can be counted without the key.
   Exams protected during the step 2 preview keep their plain key and mark as before.
2. **Submit / force-end / time-out** on a protected exam close the attempt as today, but the
   score stays **pending** (score, percentage and passed empty; the total of points is known).
3. **Marking run** (ESO page, after the closing time or after staff ended the exam, with no
   attempt still running): passphrase + key file → the answer-key key is unwrapped in memory,
   every finished attempt is marked with the existing scoring code, the exam records
   `marked_at` / `marked_by`, the key is dropped. It can be run again (idempotent).
4. **Hand marking** of long answers keeps working before or after the run; after the run, totals
   are recomputed from the stored marks without the key.
5. **Publishing** is refused until the marking run has happened (on top of the existing "written
   answers still need marking" rule).
6. "Fix a question" stays refused for protected exams (re-running the marking is the way to
   apply a change later; changing a sealed key is a later step).

## Files

| File | Change |
|---|---|
| `backend/models.py`, `app.py` | `Question.key_env`, `Question.key_auto`, `Exam.marked_at`, `Exam.marked_by`; `marked_by_hand` uses `key_auto` for sealed questions |
| `backend/services/secure_exams.py` | seal the key in `protect()`; `mark(exam, kit, passphrase)`; `marking_problem(exam)`; flush guard also covers the key columns |
| `backend/services/exam_service.py` | `calculate_student_score(..., key=None)`: sealed questions use the key given, else stored marks after a run, else pending |
| `backend/routes/eso.py`, `templates/eso/dashboard.html`, `static/js/pages/eso.js` | marking panel and route; marking state per exam |
| `backend/routes/faculty.py`, `templates/faculty/view_exam.html` | publish guard; marking state in the Protected paper panel |
| `templates/student/result.html` | sealed questions shown as sealed, never the empty key |
| `tests/test_secure_exams.py` | below; the step 2 scoring test changes to "pending until the run" |

## Data and rollback

Additive: two question columns and two exam columns via `ensure_schema_columns`. Only exams
protected from now on are affected. Rollback: switch off `NETRA_SECURE_EXAMS`; protected exams
stay sealed and their marks wait (by design).

## Security effects

- After Protect the database, backups, archives and the SQL console hold neither the paper nor
  the key. The release (paper key) never yields the answer key: separate keys, separate wraps.
- The answer key exists in memory only during a marking run started by the ESO.
- Still open: student answers are plain text until step 4.

## Tests

Protect seals the key (columns cleared, no accepted answer in a dump or the SQL console); submit
leaves the score pending and every staff page still loads; publish refused before the run; run
refused while open, with a wrong factor, and audited; after the run the marks are right (MCQ,
short auto, short and long by hand); hand marking after the run keeps the auto marks; publish
allowed after; no secret in audit rows; the flush guard refuses a plain key in a protected exam.

## Decision needed (D6, second half)

To show students a protected exam's questions and correct answers after publication, the paper
and key must be readable at that point. Options: (a) the ESO **unseals** the exam after
publication (plain text back in the database from then on); (b) students see only their marks
and right/wrong per question, never the text. This step builds (b) and leaves (a) for the
owner's decision.

## Status (16 Dec 2026)

Built as planned, option (b) for D6: after publication students see their marks, right/wrong per
question and their own answers; question text, options and the key stay sealed (result page and
PDF). 7 tests in `tests/test_secure_marking.py`; two step 2 tests updated (scores now wait for
the run; the key column is empty). Full suite: 669 passed. Screens checked by the same separate
checker as step 2; its findings were fixed.

Left for later: encrypted student answers (step 4); SQL/Python questions, unsealing after
publication (D6 option a) and per-question analytics for protected exams (step 5).
