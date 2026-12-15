# Netra-I — A Secured Proctored Examination Platform 

What This Project Is

**A secure online exam system with an AI invigilator built in.**

Netra-I lets a college run written exams on computers instead of paper, while a camera-based
"digital invigilator" watches for the same things a human invigilator watches for — a student
leaving their seat, someone else appearing in frame, eyes drifting off the screen, a second
screen plugged in.

**New in November 2026:** an integrity rating for every attempt, a live console for invigilators
(camera snapshots, pause, messages, extra time), exam sections, written answers with a marking
page, a calculator, a "report this question" button, phone and book detection, talking detection
that never records sound, protection against opening one exam on two computers, and enough
capacity for about 300 students on one ordinary machine. Each is explained below.

**New in December 2026:** **practical exams** with SQL and Python questions, kept apart from
multiple-choice exams; a full security check of the whole system; an exam page in three
columns with the camera and a lasting list of warnings on the right; face sign-in that shows its
instructions just under the webcam; phones caught faster and more often; classmates in a lecture
hall no longer counted as "another person"; extra time that really extends a running exam; help
for students whose camera or network fails; an **Updates** list for everyone, with a *Clear all*
button; and an optional **ID-card check** at the start: the student holds their college ID card
up to the camera, the PRN, name and photo are checked, and anything unclear goes to the
invigilator to approve or reject.

Later in December: the server now checks **from the camera itself** that the person writing is
the one who started; the exam **clock starts only when the questions appear**, so the setup steps
don't eat into the time; students tick a **consent box** before they begin; an **Android phone
app** opens the exam server; and administrators have a **pre-exam check**, automatic **backups**
every five minutes, a **health page**, and a server that **restarts itself**. See section 8.

This document explains the project without any technical jargon. If you want database tables,
API routes and architecture, read **[README_TECHNICAL.md](README_TECHNICAL.md)** instead. For
installation, see the main **[README](../README.md)**.

---

## Table of Contents

1. [The problem it solves](#1-the-problem-it-solves)
2. [Who uses it](#2-who-uses-it)
3. [How an exam actually runs](#3-how-an-exam-actually-runs)
4. [What the AI invigilator watches for](#4-what-the-ai-invigilator-watches-for)
5. [What the faculty controls](#5-what-the-faculty-controls)
6. [What the student sees](#6-what-the-student-sees)
7. [Privacy — what is recorded and what is not](#7-privacy--what-is-recorded-and-what-is-not)
8. [Where it runs](#8-where-it-runs)
9. [What it is not](#9-what-it-is-not)
10. [Honest limitations](#10-honest-limitations)
11. [Glossary](#11-glossary)

---

## 1. The problem it solves

Running an exam for a few hundred students traditionally means printing papers, arranging a hall,
putting one invigilator per 30 students, collecting sheets, and then spending days marking them.

Online exams fix the paperwork but create a new problem: **nobody is watching.** A student at a
laptop can open another tab, keep notes beside the keyboard, or have a friend sitting off-camera.

Netra-I addresses both halves:

| Traditional problem | How Netra-I handles it |
|---|---|
| Printing, distributing, collecting papers | Everything on screen; nothing to print |
| One invigilator per ~30 students | The camera watches every student individually |
| Days of manual marking | Scored the instant the student submits |
| "Did anyone cheat?" is a guess | Every flagged moment is logged with a timestamp |
| Results take a week to compile | Faculty publishes with one click |

---

## 2. Who uses it

There are three kinds of people in the system, and each sees a completely different screen.

```mermaid
graph TD
    A[Admin] -->|creates accounts for| B[Faculty]
    B -->|creates and owns| C[Exams]
    B -->|imports and manages| D[Students]
    D -->|sit| C
    C -->|produce| E[Results and Reports]
    B -->|reviews and publishes| E
    E -->|visible to| D

    style A fill:#7c3aed,color:#fff
    style B fill:#2563eb,color:#fff
    style D fill:#059669,color:#fff
    style C fill:#d97706,color:#fff
    style E fill:#475569,color:#fff
```

**Admin** — the person who runs the installation. Creates faculty accounts, can see every exam
across the whole college, and has a direct database window for emergencies.

**Faculty** — a teacher. Creates exams, uploads questions from a spreadsheet, imports their
student list, watches exams while they run, reviews anything the AI flagged, and decides when
marks become visible.

**Student** — sits the exam. Logs in, passes an equipment check, answers the questions,
submits, and later sees their result if the faculty has published it.

An important design choice: **departments are walled off from each other.** A teacher sees their
own exams and those of colleagues in the same course or department, never another department's.
One department's question paper, results and evidence photos are invisible to another's. Only the
admin sees everything.

---

## 3. How an exam actually runs

### Before the exam — the faculty's work

```mermaid
graph LR
    A[Create exam:<br/>title, duration,<br/>pass mark] --> B[Upload questions<br/>from a spreadsheet]
    B --> C[Import student list<br/>from a spreadsheet]
    C --> D[Choose proctoring<br/>strictness]
    D --> E[Generate an<br/>access key]
    E --> F[Exam is ready]

    style A fill:#1e3a5f,color:#e0e7ff
    style B fill:#1e3a5f,color:#e0e7ff
    style C fill:#1e3a5f,color:#e0e7ff
    style D fill:#1e3a5f,color:#e0e7ff
    style E fill:#1e3a5f,color:#e0e7ff
    style F fill:#065f46,color:#d1fae5
```

Questions come from a CSV or Excel file — one row per question, with the question text, four
options, and which one is correct. A hundred questions is one file and one upload.

The same file can also:

- **split the paper into sections** (say "Networking", "Operating systems", "Aptitude"). Students
  meet the sections in order, and questions are shuffled only inside each section;
- **contain written questions.** A *short answer* is a word or a number ("Which protocol finds a
  MAC address?"). If the teacher lists the accepted answers, it is marked automatically:
  capital letters, extra spaces and a final full stop don't matter, and "2.50" counts as "2.5".
  A *long answer* is a paragraph, which the teacher marks by hand.

A teacher can also switch on an **on-screen scientific calculator** for exams that need one.

Student lists work the same way. Each student gets an account automatically, with their own
random temporary password. Right after the import the teacher downloads a sheet listing those
passwords (it can be downloaded once) and hands each student their line. Students must change
the password the first time they log in. Nobody shares a default password, so nobody can sign in
as a classmate who hasn't logged in yet.

On shared lab computers a login never outlives the browser: closing it signs the student out,
and a session left idle for an hour ends by itself, so the next person at that seat starts fresh.

### During the exam — the student's journey

```mermaid
graph TD
    A[Student logs in] --> B{First login ever?}
    B -->|Yes| C[Sets own password + hint,<br/>registers face once]
    B -->|No| D[Dashboard: list of exams]
    C --> D
    D --> E[Clicks Start]
    E --> F{Access key<br/>required?}
    F -->|Yes| G[Types the key<br/>the teacher read out]
    F -->|No| H[Equipment check]
    G --> H
    H --> I{Camera, microphone,<br/>network all OK?}
    I -->|No| J[Told exactly what<br/>to fix, can retry]
    J --> H
    I -->|Yes| V[Identity check:<br/>follow head movements]
    V --> W{Live person matching<br/>the registered face?}
    W -->|No| X[Cannot start —<br/>attempt is logged]
    W -->|Yes| K[Face calibration:<br/>look straight ahead]
    K --> CO[Reads the instructions,<br/>ticks the consent box]
    CO --> L[Questions appear —<br/>the clock starts now]
    L --> M[Answer questions<br/>Answers save by themselves]
    M --> N{Time up, or<br/>student submits?}
    N --> O[Scored immediately]
    O --> P{Faculty has<br/>published results?}
    P -->|Yes| Q[Sees score, answer<br/>breakdown, PDF]
    P -->|No| R[Sees Submitted —<br/>awaiting results]

    style A fill:#1e3a5f,color:#e0e7ff
    style L fill:#065f46,color:#d1fae5
    style O fill:#7c2d12,color:#fed7aa
    style Q fill:#065f46,color:#d1fae5
    style R fill:#334155,color:#e2e8f0
    style X fill:#7f1d1d,color:#fecaca
```

The **access key** is checked before anything else. Until the right key is typed, the questions are
not even sent to the student's computer, so nobody can read the paper early or from home. Five
wrong guesses lock the student out of key entry for ten minutes.

The **equipment check** is the part students notice most. Before anyone can start, the system
verifies the camera works, the microphone picks up sound, the internet is stable, and no second
monitor is plugged in. It is deliberately strict — it is far better to catch a broken webcam
before the exam than twenty minutes in.

The **face calibration** step takes about half a second. The student looks straight at the screen
and the system memorises their normal head position. Everything afterwards is measured as a
deviation from *their own* baseline, not from some fixed idea of "looking straight". A student who
naturally sits with their head slightly tilted is not penalised for it.

**Instructions and consent.** Just before the paper opens, the student sees one plain sheet: the
rules, what is monitored (camera, microphone) and what is kept. They tick a box saying they have
read it and agree, and only then can they press *Begin*. The tick is logged.

**The clock starts when the questions appear**, not when the student presses Start. Setting up —
camera, microphone, face calibration, the ID card — is not counted, up to 15 minutes. After 15
minutes the clock runs anyway, so nobody can sit on the setup screens with the paper loaded. A
reload does not restart the clock.

**One exam, one computer.** Once a student opens the paper, that computer holds it. If the same
account opens it on a second computer, it is refused and the teacher is told. If the first
computer crashes, the student can carry on from another one after about a minute, with every
saved answer.

The **identity check** happens on exams that use the camera. The student is asked to look at the
camera and turn their head in a direction chosen at random. The server confirms that a real, moving
person is there (a photo or a phone screen held up to the camera fails), and that it is the same
person who registered their face on first login. If it does not match, the exam will not open and
the attempt is flagged for the teacher. During the exam the same comparison quietly repeats, so a
swap halfway through is also caught.

The server also checks this **by itself, from the camera pictures** it already receives. At the
first face calibration it remembers the student's face. About every four seconds it compares the
face in front of the camera with it. If three of the last four checks clearly show someone else, the
teacher gets a "different person" flag with the photo, about 12 to 16 seconds after a swap. A
calibration done later by a different person (say after a page reload) is flagged at once. It only
compares when exactly one face is close to the camera, so a classmate behind is never the
"different person".

### During the exam — the invigilator's view

Teachers open a **live console** for the exam: a grid with one tile per student writing. Each tile
shows a small camera snapshot (refreshed about every 10 seconds), whether the student's computer
is still connected, time left, how many questions they have answered, their flags and their
integrity rating. Students who need a look are listed first.

From the console a teacher can:

- **send a message** to one student or to everyone ("10 minutes left", "please face the camera").
  It appears on the student's screen until they press OK;
- **pause** one student or the whole hall, for a fire alarm or a power cut. The clock really
  stops, the student sees a "your exam is paused" screen, and the time is given back on resume;
- **give one student extra time**, or **end** one student's attempt;
- **move a student to another computer** at once, if theirs breaks. The student signs in on the
  new computer and carries on with every saved answer and the time they had left;
- **approve or reject an ID card** the system was not sure about, looking at the photo.

### After the exam — the faculty's review

The moment a student submits, the paper is marked. Faculty then get a dashboard showing every
student's score, how long they took, and — importantly — **anything the AI flagged**, with
timestamps.

Each attempt gets an **integrity rating**: High, Medium or Low, with a score out of 100 and the
reasons ("2 × another person in view · 4 × left the exam window"). Serious things such as a
different face count for a lot at once; small things such as one glance away count for very
little, and repeating the same small thing can never sink the score on its own. The rating
decides who gets reviewed first. It never decides anything by itself.

**Written answers** are marked on a marking page, one question at a time, with points and
optional feedback the student will see. Results cannot be published while any written answer is
still unmarked, so nobody's unmarked answer is published as zero.

**Reported questions.** During the exam a student can press *Report* on a question ("no option is
correct", "two options are correct", "unclear"…). The teacher sees the reports and can fix the
answer key, give everyone the mark, drop the question, or dismiss the report. Every submitted
paper is re-marked immediately.

Faculty can look at a flagged attempt and decide it was nothing (a student rubbing their eyes) or
decide it was serious and **invalidate** that attempt with a written reason. The reason is stored
alongside the result, so the decision is auditable later.

Only when faculty press **Publish** do students see their marks.

---

## 4. What the AI invigilator watches for

Every few seconds, the student's browser quietly takes a small snapshot from the webcam and
sends it to the server. The server looks at it, decides whether anything is wrong, and **throws
the snapshot away** unless it found a problem. (The live console keeps only the newest small
snapshot per student, in memory, replaced every few seconds and never saved.)

```mermaid
graph LR
    A[Webcam snapshot<br/>every few seconds] --> B[Server examines it]
    B --> C{Anything wrong?}
    C -->|No| D[Discarded<br/>immediately]
    C -->|Yes| E[Gentle warning<br/>on student's screen]
    E --> F[Logged with<br/>time and reason]
    F --> G{Too many<br/>warnings?}
    G -->|No| A
    G -->|Yes| H[Exam auto-submits]

    style A fill:#1e3a5f,color:#e0e7ff
    style D fill:#334155,color:#e2e8f0
    style E fill:#78350f,color:#fed7aa
    style H fill:#7f1d1d,color:#fecaca
```

### What it looks for

**Nobody in front of the camera.** If the seat is empty for longer than the allowed gap, that is
flagged. Brief absences — reaching for a glass of water — are tolerated by the timeout.

**Another person close by.** A second face counts only if it is close to the camera: at least
about half as wide as the student's own face, so someone sitting beside or leaning over them. In
a lecture hall the rows behind are always full of faces; in a rehearsal 70 of 71 "second face"
alarms were exactly that, and now none of them count.

**Head turned away for too long.** Measured against the student's own calibrated baseline, and
only counted if it *persists*. A quick glance down at the keyboard is normal and ignored; staring
off to the left for several seconds is not.

**A phone, a book, or a laptop or tablet in view.** On by default. A phone held up clearly is
flagged the first time it is seen; something less clear gets a second look one second later and
counts if it is seen again. Keyboards, mice and monitors are never a problem: in a lab they are
on every desk. Laptops need a stricter check, because the back of a cubicle panel once looked
like one. It needs one small model file that the installer downloads once.

**ID card at the start.** Optional, per exam. Before the exam the student holds their college ID
card next to their face. The system reads the PRN and name on the card and compares the photo on
it with the student's face. A clear match is marked as checked; anything else (glare, a covered
photo, a different PRN) goes to the invigilator, who sees the photo and approves or rejects it. It
never turns a student away on its own.

**Talking.** Optional, per exam. The microphone is never recorded: the student's own browser
measures whether the sound looks like speech (in the voice range, rising and falling like
syllables, louder than the room) and sends only those few numbers. A fan, a hum, a cough or a
chair scraping is not talking. It has to last several seconds before it counts. The flag comes
with the student's camera snapshot, so the teacher sees who was talking, but never hears
anything.

### The browser also watches itself

Separately from the camera, the exam page notices if the student switches to another tab, leaves
full-screen, or tries to record the screen. Tab switches are counted, and the faculty sets how
many are allowed before it becomes a problem.

### It is designed to be forgiving

This is a deliberate philosophy in the system, visible in the actual wording it uses:

- Warnings say *"Gentle reminder (3/25): Please face the screen"* — not accusations.
- The default allowance is **25 warnings** before anything is auto-submitted. That is a lot of
  rope, on purpose.
- There is a **cooldown** between warnings, so one bad moment cannot burn through five warnings
  in five seconds.
- Each *type* of problem has its own cooldown, so a face warning does not mask a separate
  second-person warning.
- The system **adapts** as the exam goes on. If a student gradually settles into a slightly
  different posture, the baseline drifts with them.

The intent throughout is that the AI flags things for a human to judge — it is not meant to be
judge and executioner.

---

## 5. What the faculty controls

**Exam setup:** title, description, how many minutes, pass percentage, whether questions are
shuffled per student.

**Who can sit it:** everybody, or a hand-picked list. Optionally an access key — a short code the
teacher reads out in the hall, so nobody can start early or from home.

**Proctoring strictness:** three levels.

| Level | Behaviour | Good for |
|---|---|---|
| **Low** | Must turn head far before it counts; only clear faces detected | Home exams, patchy webcams |
| **Medium** | Balanced — the default | Most exams |
| **High** | Small movements count; detects faces at low confidence | High-stakes, supervised halls |

Faculty also choose, case by case, what is watched and what counts toward the automatic submit:
face not visible, another person, a different person (not the registered student), looking away,
phone or book, talking, developer tools, copy and paste, a second screen and external devices
(headsets, external cameras). A second screen or external devices can be **allowed** for an exam.

| Limit | Allowed values | Default |
|---|---|---|
| Warnings before the exam is submitted | 1 to 100, or switched off | 25 |
| Tab switches before the exam is submitted | 1 to 20, or switched off | 5 |

A case that is watched but not ticked for auto-submit is still flagged and shown to staff; it
just never ends the exam. Each faculty can save these settings as **their default** for new exams.

**Seeing everything:** for every student, staff can open one list of everything flagged — tab
switches, a different face, a phone, developer tools, copy and paste, a second screen — with the
time and, for camera flags, the photo.

**Live control while the exam runs:** the live console (above) — messages, pause and resume,
extra time for one student — plus extending everyone's time and ending the exam for everybody.

**Extra tools per exam:** the calculator, phone and book detection, and talking detection.

**Results visibility:** two separate switches, and the relationship between them matters.

```mermaid
graph TD
    A[Results: OFF] -->|Student sees| B[Nothing —<br/>no score, no PDF,<br/>no leaderboard]
    C[Results: ON<br/>Leaderboard: Closed] -->|Student sees| D[Own score, own answer<br/>breakdown, own PDF]
    E[Results: ON<br/>Leaderboard: Open] -->|Student sees| F[Everything, including<br/>class rankings]

    style A fill:#7f1d1d,color:#fecaca
    style C fill:#78350f,color:#fed7aa
    style E fill:#065f46,color:#d1fae5
```

**Results must be ON first.** The leaderboard shows marks, so turning it on by itself would leak
scores that were meant to stay hidden — the system refuses to do that and warns the faculty.

These switches work two ways: from the dashboard they flip *every* exam at once, and from an
individual exam page they flip just that one.

**Updates:** everyone — admin, faculty and students — has an *Updates* item in the sidebar with a
count of what is new: an exam was created, a paper was submitted (or submitted automatically, shown
in red), time ran out, results are out, an exam ended, an attempt was invalidated. A short popup
appears when one arrives. *Clear all* empties the list for that person only.

**Reports:** a printable PDF per student with their answers and any proctoring notes, a
batch report across a whole class, and CSV exports.

### Practical exams (SQL and Python)

Hands-on exams have their own area, **Practical exams**, separate from the multiple-choice pages.
**Python** exams work the same way without a database: for each question the teacher gives a few
inputs (one sample, the rest hidden) and the correct program; a student's program passes when it
prints the same output. Students press **Run** to try it on the sample in their own browser; the
marks come from running their program on the server in a sealed box (no network, no files, no other
programs, a few seconds and a little memory). For SQL:

1. **Create** with a short form: title, language (SQL or Python), timing, pass mark and
   one of three proctoring choices: Standard, Strict or Light (no camera).
2. **Database:** write the tables once for the whole exam, with a *sample* set of rows students
   see and *hidden* sets that catch answers which only work on the sample.
3. **Questions:** for each, the question and the correct query. Any query that gives the same
   result passes, however it is written. A teacher can paste a wrong answer to see exactly how it
   would be marked. Questions can also come from a JSON file (a sample paper of 12 questions is in
   `docs/samples/sql_practical_set_1.json`).
4. **Students & publish:** all students or chosen batches, the access key, open or closed, and
   extra time for everyone.

A Python practical has no Database step: each question has its own test inputs.

Students press **Run** to try their query on the sample rows, in their own browser, and see their
result beside the expected one. Marks are worked out on the server after they submit, on every
set of rows, with part marks per set if the teacher wants.

---

## 6. What the student sees

**Dashboard** — their name, PRN, which exams are available, which are done, and their overall
performance so far.

**The exam screen** — on a wide screen, three columns: the question grid and progress on the
left, one question at a time in the middle, and on the right the camera, the proctoring status
and a **list of warnings that stays** (pop-up warnings fade after a few seconds, the list does
not). Answers save automatically in the background; there is no "save" button to forget.

Also on the exam screen:

- **Mark for review**, kept even after a refresh, and a filter to show only unanswered or marked
  questions. Before submitting, the student sees which questions are unanswered or marked and can
  jump straight to them;
- **sections**, with a section picker and a count of answered questions per section;
- **text boxes** for written questions, with a character count;
- a **Report** button on every question;
- the **calculator**, when the exam allows it;
- a **pause screen** and **messages** from the invigilator when they use the live console;
- for **SQL questions**: the sample tables, an editor and a **Run** button;
- for **Python questions**: starter code, an editor and a **Run** button that tries the program on
  the sample input in the browser and shows the output beside the expected one;
- if the **connection drops**, a banner says to keep answering (answers are kept on the computer
  and sent when it returns); if the **camera fails**, a plain reason and a *Try camera again*
  button; if the computer breaks, the invigilator can let them **move to another computer**
  straight away, with answers and time kept.

**ID card** (when the exam asks for it): in the pre-exam check, *Show my ID card* opens the camera
at the top of the screen with a guide box, counts down 3 seconds and takes one picture. The student
sees "ID card checked" or "Your invigilator will check your card", and can continue either way.

**Face sign-in** shows the camera and the current step ("Turn your head slowly to the left") at
the top middle of the screen, just under the webcam, so the student never looks away from it to
read the instructions.

**Updates** — the same sidebar list as staff have: submitted, auto-submitted, time ran out, results
out, attempt invalidated. *Clear all* empties it.

**Phone app** — on an Android phone the college can install the Netra-I app instead of using the
browser. It opens the college's exam server directly, with the camera and microphone, and the
pre-exam check fits a phone screen. A phone's own microphones are not mistaken for a headset.

**During the exam the site navigation disappears** — no logout button, no back link. The exam
screen is the only screen.

**Afterwards** — if results are published: their score, which questions they got right and wrong,
where they placed if the leaderboard is open, and a downloadable PDF. If results are not yet
published: a clear "submitted, awaiting results" message rather than a confusing blank page.

---

## 7. Privacy — what is recorded and what is not

This deserves a straight answer, because students will ask.

### What is NOT kept

- **The camera is not recorded.** There is no video file of the exam anywhere.
- **The routine snapshots are not kept.** A snapshot arrives every few seconds, is examined in
  memory, and is discarded. Only snapshots taken *at the moment of a flagged violation* are kept.
- **Identity-check images are not kept.** The few frames sent during the identity check are
  examined and discarded. During the exam the browser sends a list of numbers describing the face
  for comparison, and that is not stored either.
- **The microphone is not recorded.** When talking detection is on, the browser sends four
  numbers every two seconds describing the sound (how speech-like, how loud compared with the
  room). Nothing that was said can be recovered from them.
- **Live console snapshots are not kept.** Only the newest small snapshot per student is held in
  memory while the exam runs; it is never written to disk and is gone when the attempt ends.

### What IS kept

- **A photo at each flagged moment.** When the AI raises a warning, that one frame is saved as a
  JPEG with the violation type stamped on it, filed under the exam and the student's PRN. This is
  the evidence a faculty member needs to judge whether a flag was real.
- **A written log line per flag** — what type, when, and the head-angle numbers behind it.
- **Counts** — total warnings, tab switches, how many times no face was visible.
- **The calibration baseline** — three numbers describing the student's normal head position.
- **The face from the first calibration, as numbers** — 256 numbers (about 1 KB) the server uses
  to check during the exam that the same person is still there. Not a picture. It is kept with that
  one attempt, so the check survives a server restart.
- **The ID card photo**, when the exam asks for the card. It is kept and deleted together with the
  evidence photos.
- **One face registration per student.** A short list of 128-number vectors (about 1.5 KB)
  describing facial geometry — not a picture, and a picture cannot be reconstructed from it. It is
  recorded once, at first login, and is required for exams that use the camera. Students cannot
  change it themselves, so nobody can quietly register a stand-in. A teacher or admin can reset
  it, and every reset is permanently logged with who did it and why. Password login always works;
  signing in by face is an optional convenience.
- **A log of identity checks** — when, pass or fail, and why a check was rejected.
- **Answers and score**, obviously.

So: **no continuous recording, but flagged moments are photographed.** That is the honest summary,
and it is worth telling students up front.

### Who can see it

Only faculty with access to that exam (the owner and colleagues in the same department), and the
admin. Faculty from other departments cannot. Other students certainly cannot — the evidence
photos are not reachable by link, even for someone who guesses the file name.

### When it is deleted

Evidence photos are kept for **30 days after results are published**, so a student who disputes
a result still has evidence to look at, and are then deleted automatically. A teacher can delete
an individual photo at any time while reviewing. Logs, counts and scores are kept with the result.

A deleted exam is not gone at once: an administrator can restore it, with all its attempts and
answers, for 30 days.

---

## 8. Where it runs

Netra-I is built to run **on a college's own machine** — a lab PC or a small server — with
students connecting over the campus network. No cloud account, no per-student fee, no data
leaving the building.

```mermaid
graph TD
    S[Server<br/>one machine in the college] ---|campus Wi-Fi / LAN| A[Student laptop 1]
    S ---|campus Wi-Fi / LAN| B[Student laptop 2]
    S ---|campus Wi-Fi / LAN| C[Student laptop 3]
    S ---|campus Wi-Fi / LAN| D[... more students]
    S ---|campus Wi-Fi / LAN| F[Faculty laptop<br/>watching live]

    style S fill:#7c3aed,color:#fff
    style F fill:#2563eb,color:#fff
```

Students just open a browser and type an address. Nothing to install on their machines.

**On a phone.** There is also a small Android app. It does nothing but open the exam server, with
camera and microphone allowed. Because the exam server uses its own home-made security certificate,
the app accepts that certificate only for the one server address it was built for, and opens any
other link in the phone's normal browser. If the server's address changes, the app has to be
rebuilt (the pre-exam check below warns about this).

One practical note: **browsers only allow camera access over a secure connection.** For students
on other machines, the server must be started in its secure mode, or their cameras will refuse to
turn on. The project ships a script that sets this up.

It can also run in Docker. On an ordinary 8-thread laptop that was busy with other programs,
one server handled **300 students** with each camera checked about every 7 seconds, and **400**
with pages still instant and checks about every 10 seconds. When the machine is short of power it
checks each student a little less often rather than falling behind. When it is completely full,
a student who presses Start is asked to try again in a minute; students already writing are never
turned away.

### Before an exam — the administrator's checklist

- **Run the pre-exam check.** One command checks 15 things and marks each PASS, WARN or FAIL: no
  admin account uses a common password, the security certificate is set up and its key is
  private, only the exam port is open to the network, the server's address matches the phone app, the AI
  model files and offline libraries are all there, the Python sandbox works, there is enough disk
  space and memory, the clock is right, enough connections are allowed, the database is healthy,
  backups have a place to go, the login key survives a restart, and the server is running. Fix every
  FAIL before the exam.
- **Backups happen by themselves.** While the server runs it copies the database every five
  minutes and keeps the newest 48 copies (four hours). The copies can go to a USB stick. Restoring
  one is: stop the server, copy the newest file into place, start it again.
- **The server restarts itself.** It can be installed as a service that starts with the computer
  and comes back within a few seconds if it ever stops. After a restart nothing is lost: answers,
  timers, pauses, warnings, each student's calibration and their face for the identity check are
  all kept, and the students' pages reconnect and carry on.
- **The health page** (`/health`) says "ok" or "busy" to anyone. The administrator, or someone
  at the server itself, sees the details: how busy the camera checks are, how often each camera is
  being checked, memory, disk, open connections, how many students are writing, and when the last
  backup was made.

---

## 9. What it is not

Being clear about this avoids disappointment:

- **Not a lockdown browser.** It runs in a normal browser and watches for suspicious behaviour;
  it does not take over the student's computer. A determined person with a second physical device
  is outside what any browser-based tool can catch.
- **Not a plagiarism checker.** It watches people, not text.
- **Not a proof of cheating.** It produces *flags for a human to judge*. The faculty decides.
- **Not a video conferencing tool.** The live console shows a small snapshot every few seconds,
  not a video feed, and nothing is recorded.

---

## 10. Honest limitations

Worth knowing before planning a large exam:

**Camera checks need CPU.** Every student's frames are examined on the server. One ordinary
machine handled about 300 students with checks every 7 seconds; more students simply means each
one is checked a little less often. Phone detection is on by default and costs extra work per
picture, so switching it off for an exam that does not need it lets each camera be checked more
often.

**Camera quality matters.** A dim room or a cheap webcam produces more false flags. The three
strictness levels exist largely to compensate for this.

**Some checks are new and should be tried in a rehearsal first.** Phone detection was tuned on
photos from a real rehearsal (every visible phone found, no false alarms), but the new faster
timing has not yet been tried live; talking detection was tuned on simulated sound.

**ID cards are read by a webcam.** Small print, glare and cheap cameras send more cards to the
invigilator to check by eye; the photo comparison only advises. Not yet tried with real cards.

**SQL runs on SQLite.** Standard SQL works (joins, grouping, subqueries, window functions), but
functions that exist only in MySQL or Oracle do not. Python programs read input and print output;
other libraries than Python's own are not available, and drawing or files are not checked.

**Face sign-in trusts the browser for *who* it is.** It checks on the server that a live person
is at the camera, but the face match at sign-in is computed in the browser. A skilled attacker
with a victim's photo could fake that part; password sign-in is the strong path. *During the
exam* this gap is closed: the server compares the face in the camera pictures itself.

**The phone app is built for one address.** It trusts the exam server's certificate only at that
address. If the college changes the server's address, the app must be rebuilt and installed again.

**Security check.** A full check of every page found and fixed one serious hole (evidence photos
reachable by a crafted address). The report is in `docs/audit/VAPT_2026-12-03.md`, with a few
things only the administrator can do, such as changing the default admin password.

**No internet needed.** Everything the exam pages use, including the face-recognition files, is
served by the exam server itself, so an exam hall network can be completely cut off from the
internet.

**Storage grows between publications.** Every flagged moment is a JPEG on disk. They are removed
30 days after results are published, but an exam whose results are never published keeps its
photos.

**Older student accounts are shared.** Students imported from now on belong to the department
that imported them. Accounts created before that, and students who registered themselves, have
no owner yet, so every teacher can see them until an administrator assigns one.

---

## 11. Glossary

| Term | Plain meaning |
|---|---|
| **Proctoring** | Invigilating — watching students during an exam |
| **Calibration** | The half-second at the start where the system learns your normal head position |
| **Violation / flag** | A moment the AI thought looked wrong. Not a verdict — a note for the teacher |
| **Access key** | A short code the teacher reads out so nobody starts the exam early |
| **PRN** | The 12-digit roll number identifying a student |
| **Auto-submit** | The exam submitting itself, because time ran out or too many warnings piled up |
| **Invalidate** | A faculty decision that an attempt does not count, with a written reason |
| **Publish results** | The switch that makes marks visible to students |
| **Leaderboard** | Class rankings by score. Needs results published first |
| **Tab switch** | Leaving the exam page for another tab or window. Counted |
| **Head pose** | Which way your head is pointing, in degrees |
| **LAN** | The college's own network. Fast, local, private |
| **Face registration** | The one-time recording of a student's face geometry at first login, used to confirm identity before camera exams |
| **Liveness check** | Turning your head as instructed, so the system knows a real person is there rather than a photo |
| **Integrity rating** | High / Medium / Low per attempt, from its flags, with the reasons. Decides who is reviewed first, never a verdict |
| **Live console** | The invigilator's screen during an exam: snapshots, status, messages, pause, extra time |
| **Section** | A named part of the paper, such as "Aptitude" |
| **Short / long answer** | A typed answer: a word or number (can be marked automatically), or a paragraph (marked by the teacher) |
| **Question report** | A student telling the teacher a question looks wrong, during the exam |
| **Mark for review** | A bookmark a student puts on a question to come back to |
| **Practical exam** | An exam where students write SQL queries or Python programs, which are run and marked on hidden test data |
| **Sandbox** | A sealed box on the server where a student's program runs with no network, no files and a strict time limit |
| **ID card check** | Showing the college ID card to the camera at the start; PRN, name and photo are compared |
| **Updates** | The sidebar list of what happened (submitted, results out, …), with *Clear all* |
| **Pre-exam check** | A command the administrator runs before an exam that checks 15 things and says what to fix |
| **Health page** | A web page that says whether the server is fine or busy |

---

## Where to go next

- **[README](../README.md)** — installation, configuration and project layout.
- **[README_TECHNICAL.md](README_TECHNICAL.md)** — architecture, database schema, every API route,
  the proctoring pipeline in detail, and a measured analysis of the scaling ceiling.
- **[LAN_DEPLOYMENT_GUIDE.md](LAN_DEPLOYMENT_GUIDE.md)** — running it on a campus network.
