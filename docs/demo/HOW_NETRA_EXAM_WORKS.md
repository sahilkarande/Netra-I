# How a Netra-I protected exam works

![How a Netra-I protected exam works](netra-exam-flow.svg)

Netra-I runs proctored exams on the campus network, with no internet. A protected exam keeps the
paper secret from everyone who teaches or runs it, and gives each student a random paper.

## Who does what

| Role | What they do |
|---|---|
| **Question contributor** | Adds questions with answers. Each one is encrypted as it is saved; nobody can open it again. |
| **Faculty** | Creates the exam, sets the rules ("DBMS: 2 easy + 1 hard"), protects it, marks long answers, publishes results. Never sees the questions. |
| **Exam security officer (ESO)** | Holds the key (a USB file plus a passphrase). Releases the paper for the exam window and runs the marking afterwards. |
| **Student** | Writes the exam under live AI proctoring and sees the result once it is published. |
| **Administrator** | Runs the server and the accounts. Cannot read a question, an answer key or an answer. |

## The exam, step by step

**Before**

1. Contributors add questions to the sealed question bank.
2. Faculty set how many questions of each topic and difficulty a paper takes, then **protect** it.

**During**

3. The ESO **releases** the paper with the USB key and passphrase, from 15 minutes before the start.
4. Netra-I draws a **random paper** for each student: different questions, same total marks.
5. Students write the exam; every answer is encrypted as it is saved. A reload or a server restart
   gives the same paper and answers back.

**After**

6. The ESO runs the **marking**: the answer key and the answers are opened only now, and every
   paper is marked. If anything was changed in the database, the marking stops and it is logged.
7. Faculty mark the long answers and **publish**.
8. Students see their marks and their own answers. The questions stay sealed.

## Why it is safe

- Questions, answer keys and answers are encrypted with **AES-256**; the keys stay with the ESO.
- The database, its backups and the admin's SQL console show only `[protected]`.
- Without both the USB key file **and** the passphrase, nothing can be opened.
- Every release, marking run and refused attempt is recorded for the ESO.
