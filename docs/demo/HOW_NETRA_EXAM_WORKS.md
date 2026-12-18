# How a Netra-I protected exam works

![How a Netra-I protected exam works](netra-exam-flow.svg)

Netra-I runs proctored exams on the campus network, with no internet. A protected exam keeps the
paper secret from everyone who teaches or runs it, and gives each student a random paper.

## Who does what

| Role | What they do |
|---|---|
| **Faculty** | Creates the exam with its window and rules ("DBMS: 2 easy + 1 hard"), protects it, marks long answers, publishes results. Never uploads or sees the questions, and never learns who set them. |
| **Question contributor** | Adds questions with answers, with images if needed: one by one, or by importing an Excel, XML or JSON file with a ZIP of images. Each one is encrypted as it is saved; nobody can open it again. |
| **Exam security officer (ESO)** | Chooses who sets the questions of each exam. Holds the key (a USB file plus a passphrase). Releases the paper for the exam window and runs the marking afterwards. |
| **Student** | Writes the exam under live AI proctoring and sees the result once it is published. |
| **Administrator** | Runs the server and the accounts. Cannot read a question, an answer key or an answer. |

## The exam, step by step

**Before**

1. Faculty create the exam: opening and closing times, how many questions of each topic and
   difficulty a paper takes.
   The ESO invites the contributors (**Question setters** page). Faculty see only how many there are.
2. Contributors add questions (text, images, answers) to the sealed question bank. An import is
   checked row by row before anything is sealed.
3. Faculty **protect** the paper once the bank has enough questions.

**During**

4. The ESO **releases** the paper with the USB key and passphrase, from 15 minutes before the start.
5. Netra-I draws a **random paper** for each student: different questions, same total marks.
6. Students write the exam; every answer is encrypted as it is saved. A reload or a server restart
   gives the same paper and answers back.

**After**

7. The ESO runs the **marking**: the answer key and the answers are opened only now, and every
   paper is marked. If anything was changed in the database, the marking stops and it is logged.
8. Faculty mark the long answers and **publish**.
9. Students see their marks and their own answers. The questions stay sealed.

## Why it is safe

- Questions, their images, answer keys and answers are encrypted with **AES-256**; the keys stay with the ESO.
- The database, its backups and the admin's SQL console show only `[protected]`.
- Without both the USB key file **and** the passphrase, nothing can be opened.
- Faculty never learn who set the paper: only the ESO invites contributors and sees their names.
- Every release, marking run and refused attempt is recorded for the ESO.

## Try it yourself: full demo (developer)

Demo files are in `~/netra-demo-files/`: `demo-questions.xlsx` (12 DBMS questions, 3 with
images), `demo-images.zip`, `manual-question-image.png`, `manual-option-image.png`.
Use a separate browser profile or private window for each account.

**1. Create the exam (faculty, `sahil`)**

- New exam: give it a title, Duration 20 min, **Opens about 15 minutes from now, Closes 1 hour later**.
  The times are required to protect the paper; you can change them later in the Settings tab until a student starts.
- Question bank section: keep **Different per student**, then add 3 rules (all DBMS):
  - Easy, 2 questions, 1 point each
  - Medium, 1 question, 2 points
  - Hard, 1 question, 5 points
- Click **Create exam**.

**1b. Invite the contributor (ESO, `eso1`)**

- **Question setters** → find the exam → choose **Test Contributor** → **Invite**.

**2. Add questions (contributor, `contrib1`)**

- My exams → open the exam.
- **Import many questions**: choose `demo-questions.xlsx` and `demo-images.zip`, then **Check the file**.
  You see 12 rows; click **Seal 12 questions**.
- **Add a question** (one by hand): Multiple choice, DBMS, Easy, any text.
  - Add `manual-question-image.png` as the question image.
  - Option A: text "2NF"; Option B: `manual-option-image.png` as its image.
  - Correct option A, then **Save and seal**.

**3. Protect the paper (faculty, `sahil`)**

- Open the exam → **Paper** tab. The bank should show 7 easy, 3 medium and 3 hard questions.
- Click **Protect the paper** and confirm.

**4. Release the paper (ESO, `eso1`)**

- Releasing works from 15 minutes before the opening time, so right away if you set it as above.
- **Unlock**: pick the exam, enter the passphrase, choose the USB key file (`~/eso-test.kit` on the
  test server), then **Release**.

**5. Sit the exam (student, `demo.acc12`)**

- Once it opens, click **Start**. You get 4 random questions, possibly ones with images.
- Answer and **Submit**. Another student gets a different paper.

**6. Close and mark**

- `sahil`: **Overview** tab → **End for everyone**, or wait for the closing time.
- `eso1`: **Mark an exam** with the same passphrase and key file.
- `sahil`: open **Marking** and give marks for the long answer.
- `sahil`: **Students** tab → **Publish results**.

**7. See the result (`demo.acc12`)**: marks and own answers; the questions stay sealed.

**Check that nobody else can read the questions**

- As `sahil` or the admin, the questions appear only as "Sealed" before release.
- `contrib1` sees only tags after saving.

## Sample data on the demo server

The demo server has sample data so the app looks in use. Passwords are not written here: the
contributors' temporary passwords are in `~/netra-demo-files/contributor-accounts.txt` (readable
only by you), and each contributor sets a new password at first login.

**Accounts**

| Role | Accounts |
|---|---|
| Faculty | `sahil`, `nishad.kharote` |
| Question contributor | `contrib1` (Test Contributor), plus the five below |
| ESO | `eso1` |
| Student | 100 students, including demo accounts such as `demo.acc01`, `demo.acc02` and `demo.acc12` |
| Administrator | `admin` |

**Contributors and their subjects**

| Contributor | Username | Subjects |
|---|---|---|
| Rohan Deshpande | `rohan.deshpande` | Python, Java |
| Vikram Shah | `vikram.shah` | Linux, Cloud |
| Anita Rao | `anita.rao` | SQL, Big Data |
| Dr. Meera Kulkarni | `meera.kulkarni` | Statistics, Machine Learning |
| Priya Nair | `priya.nair` | Data Visualization, Machine Learning |

**Exams (all created by `sahil`)**

Contributors were invited by the ESO; faculty see only the count.

| Exam | Subjects | Contributors | Bank | Opens (hall time) |
|---|---|---|---|---|
| DBMS Test Exam | DBMS | `contrib1` | 13, from the walk-through above | 17 Dec (ended) |
| PG-DBDA Module Test: Programming and Linux | Python, Java, Linux | Rohan, Vikram | 24 | 20 Dec, 10:00 to 12:00 |
| PG-DBDA Module Test: Databases, Big Data and Cloud | SQL, Big Data, Cloud | Anita, Vikram | 24 | 21 Dec, 10:00 to 12:00 |
| PG-DBDA Module Test: Statistics, ML and Visualization | Statistics, ML, Data Visualization | Meera, Priya | 24 | 22 Dec, 10:00 to 12:00 |
| SQL Practical Exam - Testing | SQL (practical) | none | not a bank exam | no window |

- Each PG-DBDA bank has 8 questions per subject: 4 easy, 2 medium and 2 hard, mixing multiple
  choice, short and long answers. All are sealed.
- Each student's paper takes, per subject: 2 easy (1 point each), 1 medium (2 points) and 1 hard
  (4 points). That is 12 questions and 24 points, different for every student.
- None of the three is protected yet.

## Quick demo with a PG-DBDA exam (about 10 minutes)

Use this when showing Netra-I to others; it needs no files.

1. **Faculty (`sahil`)**: open *PG-DBDA Module Test: Programming and Linux*.
   - **Settings** tab → **Exam window**: Opens about 15 minutes from now, Closes 1 hour later → **Save times**.
   - **Paper** tab: show the bank (Python, Java and Linux, each with 4 easy, 2 medium and 2 hard questions,
     all "Sealed") → **Protect the paper**.
2. **ESO (`eso1`)** (optional): open **Question setters** to show who sets each exam; `sahil`
   sees only "2 contributors invited".
   **Contributor (`rohan.deshpande`)** (optional): open the exam, show that his saved questions
   show only their tags, and add one more question, with an image if you like.
   Do this before step 1's protect, as a protected bank is locked.
3. **ESO (`eso1`)**: **Unlock** the exam with the passphrase and `~/eso-test.kit` → **Release**.
4. **Two students** (two private windows, for example `demo.acc01` and `demo.acc02`): **Start** once it opens.
   Show that each one gets 12 different questions with the same 24 points.
5. **Close and mark**: `sahil` → **End for everyone**; `eso1` → **Mark an exam**; `sahil` marks
   the long answers and **Publishes**.
6. **Show the safety**: as `admin`, the questions show only `[protected]`.
