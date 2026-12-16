# Protected exams, step 7: sealed question bank, random papers

Planned and built 16 Dec 2026. Contributors can add MCQ, short and long questions (SQL/Python in a bank: later). Tests: `tests/test_question_bank.py`. Goal: nobody who teaches or runs the exam knows the questions,
and nobody at all knows which questions a paper will contain.

## Decisions

| # | Question | Decision |
|---|---|---|
| D12 | Who writes the questions? | **Question contributors**, a new role `contributor` (e.g. outside examiners). They add questions with answers to an exam's sealed bank. Each question is sealed the moment it is saved; a contributor never sees the bank or other contributors' questions, and cannot reopen a question after saving it. |
| D13 | Same paper for all, or different per student? | **Faculty choose per exam**: "different set per student" or "same paper for everyone" (drawn once when the ESO releases it). |
| D14 | How is the random pick kept fair? | Contributors tag each question with a **section and difficulty**. Faculty set **counts per section and difficulty** (e.g. "DBMS: 10 easy, 5 hard MCQ; SQL: 2"). Faculty see only how many questions each tag holds, never the questions. |

## How it works

1. **Faculty** create the exam (title, times, students), set the rules (D14) and the mode (D13),
   and invite contributors. They never see a question.
2. **Contributors** log in and add questions (any kind Netra has, with the answer key) to the
   exams they are invited to. Text and options are sealed to the ESO's release key and the
   answer key to the processing key as each question is saved (as `p1:` answers are), so even the
   server cannot read them back, and the plain paper is never in the database, its log or backups (fixes the step 6 note
   "backups before Protect hold the paper").
3. **Protect** checks the bank has enough questions for every rule (warns below 2x for "different
   per student") and locks the bank.
4. **ESO release**: the paper key opens; each student's questions are drawn at random by the
   rules when they start (or once for everyone). The draw is stored per attempt, so a reload or a
   restart gives the same questions back.
5. **Marking run** marks each student's own set. Results and analytics count only the questions
   each student got.

## Open points (defaults unless decided otherwise)

- Contributor accounts are created by the admin; the admin still cannot read questions.
- Hand marking of long answers: faculty see the answer and the marks, not the question (as now).
- A question that is wrong after the exam can be dropped or made free by the ESO run, per
  question, without anyone reading the bank (uses the existing "free / dropped" scoring).

## Size

New role and accounts, contributor editor (sealed on save), rules and mode on the exam, random
draw per attempt, marking and results per drawn set, tests. Larger than steps 4-6.
