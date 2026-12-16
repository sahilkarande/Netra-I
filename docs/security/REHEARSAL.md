# Protected exams: rehearsal before the fest

A dry run on the real exam server with a dummy exam, a few days before the fest. It takes about
an hour. People: the **ESO** (with both USB sticks), one **faculty** member, two or three
**students** on lab machines, and the **admin**.

## 0. The day before

- [ ] `venv/bin/python scripts/check_secure_setup.py` shows **0 failed**. Fix every warning: no
      key file left on the server, `chmod 600` on the database and `certs/key.pem`.
- [ ] `venv/bin/python -m pytest -q tests/test_secure_*.py` passes on the exam server itself.
- [ ] The ESO has the key file on two USB sticks, kept apart, and knows the passphrase by heart.
- [ ] The HoD escrow copy (D7) is sealed and stored. *(Not built yet: until it is, a lost
      passphrase means protected exams that are not yet marked cannot be opened.)*

## 1. Faculty: set up and protect (the day before the rehearsal exam)

- [ ] Make a dummy exam with one question of each kind you will use (MCQ, short, long, SQL,
      Python), opening times set, students assigned.
- [ ] On the exam page, **Protect** the paper. The questions now show "Sealed".
- [ ] Try to edit a question: it is refused.

## 2. ESO: release (from 15 minutes before opening)

- [ ] Log in as the ESO, open **Exam security**, choose the exam, enter the passphrase and pick
      the key file from the USB stick. It shows "Released until …".
- [ ] Try once with a wrong passphrase first: "Wrong passphrase or security key file."
- [ ] Take the USB stick out again.

## 3. Students: write

- [ ] Before the release, a student opening the exam sees "Paper not released yet".
- [ ] After it, the paper shows. Answer every question; run the SQL and Python samples.
- [ ] One student reloads the page: all answers come back.
- [ ] **Restart test**: the admin restarts the server once during the exam. Students see "Paper
      not released yet" on reload; the ESO releases again; students carry on with their answers.
- [ ] All students submit.

## 4. ESO: mark (after closing)

- [ ] Faculty open the marking page first: "The answers are sealed until …".
- [ ] The ESO runs **Mark an exam** with the passphrase and key file. It reports the attempts.
- [ ] Download the encrypted answers once and keep the file with the exam records.

## 5. Faculty: finish and publish

- [ ] Hand-mark the long answers (and any short answers without accepted answers).
- [ ] Publish. Students see their marks and their own answers; the paper stays "Sealed".

## 6. Check nothing leaked

- [ ] `venv/bin/python scripts/check_secure_setup.py` again: 0 failed.
- [ ] Admin: in the SQL console, `SELECT question_text FROM question WHERE exam_id = <id>` shows
      only `[protected]`.
- [ ] ESO: **Recent activity** lists Protected, Released, Marked, Encrypted answers downloaded,
      and no "failed its check" line.

## If something goes wrong on the day

| What | Do |
|---|---|
| "Paper failed its security check" on a student screen | Stop that exam; tell the ESO. The database was changed. Check **Recent activity** and the server logs. |
| ESO locked out after wrong passphrases | Wait 10 minutes, then try again carefully. |
| USB stick lost | Use the second stick. |
| Server restarted mid-exam | The ESO releases the paper again; students reload. Answers are kept. |
