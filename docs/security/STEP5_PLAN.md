# Protected exams, step 5: SQL and Python questions

Started 16 Dec 2026. Build order §6.4 item 5 in `SECURE_CONTENT_STEP0.md`. Written marking,
the result page and PDFs were already handled in steps 3 and 4, so this step is the SQL and
Python questions.

## What changes

1. **Protect** accepts exams with SQL and Python questions (still not practical exams, whose
   shared database lives on the exam row).
2. **Paper**: what the student may see of a code question (the sample tables and rows, the
   starter program, the sample's expected result, how many hidden cases) is sealed with the
   paper key, next to the question text. The browser's Run button still works on the sample.
3. **Answer key**: the whole spec (correct query or program, hidden cases and their expected
   results) is sealed with the answer-key key. The plain `sql_spec` column is cleared, and the
   flush guard refuses a plain spec in a protected exam.
4. **Marking run** opens the spec in memory and runs every answer on every test case, as for an
   ordinary exam. An answer the checker could not run waits and is tried again by the next run.
5. **Faculty screens**: the marking page shows "Sealed" instead of the correct query and the
   case count; the SQL and Python editors send faculty back to the exam page.

## Files

| File | Change |
|---|---|
| `backend/services/secure_exams.py` | code kinds protectable; seal view and spec; guard on `sql_spec`; `PaperView.code_view` |
| `backend/services/exam_service.py` | `_mark_sql` / `_mark_python` take the opened spec |
| `backend/routes/exam.py` | the student view of a protected code question comes from the opened paper |
| `backend/routes/sql_questions.py`, `python_questions.py` | editor pages refuse protected exams |
| `frontend/templates/faculty/marking.html` | sealed code question: no correct query, no count |

## Tests

A protected exam with SQL and Python questions: no correct query, hidden rows or expected
results in the database; the exam page gets the sample view while released; the marking run
gives the same marks as an unprotected copy; a plain spec is refused by the guard.

## Risk

The marking run is one request. Python answers run in the sandbox one by one, so a large exam
takes longer to mark; the page waits until it is done.

## Status (16 Dec 2026)

Built as planned. 4 tests in `tests/test_secure_code.py`; the step 2 refusal test now uses a
practical exam (still refused). Full suite 680 passed plus that one updated test; security, page
and design tests 217 passed after the fix. Marking page checked by the separate checker; its one
wording finding was fixed.
