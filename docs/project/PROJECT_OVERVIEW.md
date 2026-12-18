# 📊 PROJECT OVERVIEW

## Netra-I — A Secured Proctored Examination Platform

### 🎯 Purpose
An online examination system for a college that runs exams on computers in a lab or exam hall,
on its own local network, with no internet needed. A camera-based "digital invigilator" checks
every student during the exam, and staff watch the whole hall from a live console. It handles
multiple-choice, written, SQL and Python questions, and keeps every flagged moment with a
timestamp and, where useful, a photo for review.

The platform was built for an offline college tech fest: one ordinary machine on the hall's LAN
serves the exam pages, analyses the cameras and stores the results.

---

## 🏗️ Architecture

### Technology Stack
- **Backend:** Python 3.11+ (3.12 in Docker), Flask 3.1
- **Database:** SQLAlchemy 2.0 with SQLite in WAL mode (PostgreSQL schema-ready, untested)
- **Authentication:** Flask-Login, server-side sessions, per-session CSRF tokens
- **Realtime:** Flask-SocketIO 5.6 on eventlet (camera frames, live console, staff messages)
- **Computer vision (server):** OpenVINO 2025.4 and OpenCV — face detection, head pose, face
  re-identification, ID-card text detection and recognition, YOLOX-Nano for phones, books,
  laptops and tablets
- **Face sign-in (browser):** face-api.js, with liveness judged on the server
- **Code questions:** sql.js (SQLite in WebAssembly) and Pyodide 0.26.4 (CPython 3.12 in
  WebAssembly) to run answers in the browser; marking on the server in worker processes and a
  bubblewrap sandbox
- **PDF generation:** ReportLab
- **Frontend:** Jinja2 templates, an own design system (`static/css/ds`, light and dark themes),
  plain JavaScript; charts drawn as server-side SVG
- **Offline:** every library, font and model is stored in the project (`static/vendor`,
  `ai_models/`); nothing is loaded from the internet
- **Mobile:** a small Android WebView app that opens the exam server

### Design Pattern
- **Application Factory Pattern** for Flask (`create_app()` in `app.py`)
- **Blueprints + services:** 8 route blueprints (auth, admin, faculty, student, exam,
  sql_questions, practical, python_questions) over a service layer in `backend/services/`
- **Worker processes** for heavy work: camera analysis (vision workers), SQL marking, Python
  marking, so the web process never stalls
- **Role-Based Access Control** with department scoping
- **JSON endpoints** for autosave, the live console and the editors; **Socket.IO** for frames
  and pushes

---

## 👥 User Roles

There are exactly three roles.

### Admin
- Runs the installation; creates faculty accounts and resets their passwords
- Sees every exam and student across the college; restores deleted exams
- Has an SQL console for emergencies

### Faculty
- **Identification:** Employee ID
- **Capabilities:**
  - Create exams (multiple-choice, written, SQL, Python) and Practical exams
  - Import questions and students from CSV, Excel or JSON
  - Set proctoring rules per exam and save them as a default
  - Watch a running exam on the live console: snapshots, pause, messages, extra time, move a
    student to another computer, approve or reject an ID card
  - Mark written answers, fix wrong questions (every attempt is re-marked), review flags
  - Publish results and turn the leaderboard on or off
  - Faculty see their own department's exams and students only

### Students
- **Identification:** 12-digit PRN
- **Capabilities:**
  - Sign in with a password (face sign-in as an option once a face is enrolled)
  - Pass the pre-exam check, then take exams with proctoring
  - Run SQL and Python answers on sample data in the browser
  - See results and download a PDF once the faculty publishes them

---

## 🔑 Key Features

### 1. Authentication
- Sign-in by username, e-mail or PRN; lockouts per account and per computer that survive a
  restart
- Random temporary password per imported student, changed at first sign-in
- One-shot face enrolment, locked once stored; face sign-in with a liveness challenge
- OTP e-mail for self-registration (printed to the console when no mail server is set)
- Idle sessions signed out after 60 minutes; POST-only sign-out

### 2. Exam Management
- Multiple-choice, short and long written answers, SQL and Python questions; sections
- Question order and options shuffled per student
- Access key, exam window, chosen students or batches
- Extra time for everyone (running attempts are extended and the closing time moves) or for
  one student
- Calculator, marks for review, "report this question"
- The clock starts when the questions appear: setup (camera, devices, calibration, ID card) is
  not counted, up to 15 minutes
- Autosave of every answer; one attempt can be open on only one computer at a time
- **Practical exams** in their own area: a workspace with Database, Questions and Students &
  publish tabs, and three proctoring presets (Standard, Strict, Light)

### 3. Proctoring
- **Pre-exam check** on one screen in three steps: camera and microphone, device and
  connection, identity and monitoring; then instructions with a consent checkbox
- **Camera, checked on the server** every few seconds (640×480 frames): no face, another person
  (only someone close to the camera counts, so classmates behind do not), looking away, phone,
  book, laptop or tablet
- **Identity:** the face at the first calibration is stored and later frames are compared with
  it on the server; the browser also checks against the registered face on every frame
- **ID card at the start** (per exam): PRN, name and card photo read on the server; anything
  unclear goes to the invigilator
- **Talking detection** from speech features computed in the browser; no sound is recorded
- **Browser checks:** tab switches, a second screen, external devices, copy and paste,
  developer tools
- **Rules per case:** for each kind of problem the teacher chooses to watch it or not, and
  whether it counts toward an automatic submit (warning limit 1–100, tab limit 1–20)
- **Integrity rating** High / Medium / Low per attempt with the reasons

### 4. Live Console and Updates
- A tile per student with a snapshot every 3 s, online state, warnings and integrity
- Pause and resume, messages to one student or everyone, extra time, end an attempt
- One timeline of everything flagged in an attempt, with evidence photos
- **Updates** in the sidebar for every role (exam created, submitted, auto-submitted, time ran
  out, results out, exam ended, attempt invalidated), with an unread count and *Clear all*

### 5. Analytics and Reports
- Exam analytics: score bands, question accuracy, section scores, reported questions
- Batch report across exams, exported as PDF; student profiles; leaderboard
- PDF result for each student

### 6. Operations
- Survives a restart: answers, timers, pauses, warnings, the identity face and the calibration
  are kept in the database
- SQLite backup every 5 minutes, newest 48 kept
- `/health` page; new exam starts wait when the server is full (busy guard)
- systemd user service that restarts the server; `scripts/preflight.py` runs 15 checks before
  an exam

---

## 📦 Core Components

### Models (`backend/models.py`, 14 models)
- **User** (all three roles), **Exam**, **Question**, **StudentExam** (the attempt),
  **StudentAnswer**
- **ActivityLog**, **ExamCalibration**, **ExamViolation** (proctoring)
- **Notification** (Updates), **QuestionReport**, **LoginThrottle**
- **FaceEnrollment**, **FaceLoginAttempt**, **FaceAuditLog**

### Routes (`backend/routes/`)
- `auth.py` — sign-in, registration and OTP, password change, face sign-in, Updates
- `admin.py` — faculty accounts, all students and exams, deleted-exam restore, SQL console
- `faculty.py` — exams, students, live console, marking, question fixes, review, reports
- `student.py` — dashboard, result, PDF, leaderboard, profile
- `exam.py` — the exam runtime, ID card upload, clock start, Socket.IO handlers
- `sql_questions.py`, `python_questions.py`, `practical.py` — code questions and Practical exams
- `GET /health`

### Services (`backend/services/`)
- Exams: `exam_service`, `exam_builder`, `question_splitter`, `text_format`, `time_service`
- Proctoring: `proctor_service`, `vision_pool`, `vision_worker`, `proctor_vision/`,
  `identity_watch`, `id_card`, `voice_judge`, `proctor_rules`, `integrity`, `attempt_events`
- Staff: `live_console`, `dashboard_service`, `notifications`, `pdf_generator`
- Code marking: `sql_judge`, `sql_pool`, `sql_worker`, `py_judge`
- Accounts and safety: `account_service`, `face_service`, `liveness_service`, `throttle`,
  `attempt_device`, `retention`
- Operations: `backup`, `health`

### Scripts (`scripts/`)
- **create_admin.py:** create or promote an admin
- **backup_db.py:** integrity-checked SQLite backup by hand
- **download_models.py:** fetch the vision models (SHA-256 checked)
- **preflight.py:** checks before an exam
- **install_service.sh:** install the systemd service
- **load_test.py:** simulated students against a running server
- **generate_lan_cert.sh / start_lan_exam.sh:** HTTPS on the LAN

---

## 🔐 Security Features

### Authentication
- Werkzeug password hashing; random secret key kept per installation
- Lockouts per account and computer (5), per computer (30), per account everywhere (50), each
  in 10 minutes, stored in the database
- Face sign-in with server-side liveness; the face record is locked once enrolled

### Proctoring
- Every Socket.IO event checks that the attempt belongs to the sender
- Questions withheld until the access key is accepted
- One attempt, one device
- Identity during the exam judged on the server from the frames

### Data Protection
- CSRF token on every state-changing request; `SameSite=Lax`, HTTP-only cookies
- Evidence photos only through a staff-only, department-scoped route
- Student SQL runs in worker processes on an in-memory database with a read-only authorizer
- Student Python runs in a bubblewrap sandbox: no network, project hidden, read-only system,
  limits on time, memory and output
- Exported spreadsheets are protected against formula injection
- A security check (VAPT, 3 December 2026) tested 91 routes as 6 roles; its findings are in
  `docs/audit/VAPT_2026-12-03.md`

---

## 📊 Database Schema Overview

### Tables
1. **users** — all three roles, password and face settings, Updates read state, default
   proctoring rules
2. **exam** — access, timing, proctoring settings, visibility, kind (`mcq` or `practical`)
3. **question** — multiple-choice, short, long, SQL or Python; sections; code question specs
4. **student_exam** — the attempt: score, status, timing, pauses, extra time, device, ID card,
   identity face, calibration
5. **student_answer** — answers, marks, feedback, per-test-case detail
6. **activity_log**, **exam_calibration**, **exam_violation** — proctoring data
7. **notification**, **question_report**, **login_throttle**
8. **face_enrollment**, **face_login_attempt**, **face_audit_log**

### Relationships
- One-to-Many: User → Exams (created)
- One-to-Many: User → StudentExams (taken)
- One-to-Many: Exam → Questions
- One-to-Many: Exam → StudentExams
- One-to-Many: StudentExam → StudentAnswers, ActivityLogs, ExamViolations, QuestionReports
- One-to-One: StudentExam → ExamCalibration; User → FaceEnrollment

There is no migration tool (Alembic); new columns are added at start-up.

---

## 🚀 Deployment

### Requirements
- Python 3.11 or newer
- A machine on the exam hall's LAN; measured on an 8-thread laptop
- HTTPS (a self-signed certificate is enough) so browsers allow the camera
- bubblewrap for marking Python questions

### Installation Steps
1. Install dependencies (`pip install -r requirements.txt`)
2. Copy `.env.example` to `.env` and adjust
3. Create an admin (`python scripts/create_admin.py`)
4. Fetch the models (`python scripts/download_models.py`, and `--id-card`)
5. Make a LAN certificate and run `python app.py --ssl`, or install the service
6. Run `scripts/preflight.py` before every exam

### Production Considerations
- Install as a systemd service so it restarts itself
- Point `NETRA_BACKUP_DIR` at a USB stick or a second disk
- Keep `instance/` (database, secret key) and the evidence folder on backed-up storage
- Change the admin password, close other services on the machine, keep the TLS key private
  (`preflight.py` checks all three)
- Rehearse once with real webcams and the internet unplugged

---

## 📈 Performance

### Optimization
- Camera frames analysed in separate vision worker processes; the web process stays free
- The server tells each page when to send its next frame, so a busy server slows evenly
  instead of queueing
- Indexes on the frequently used foreign keys; SQLite in WAL mode
- Answers run in the browser (sql.js, Pyodide), so students' Run button costs the server nothing

### Scalability
- Measured: 300 students with each camera checked about every 7 s on a busy 8-thread laptop;
  400 with checks about every 10 s
- SQLite kept up at 400 students
- One web process (Redis is declared but not wired); more vision workers help on machines
  with more cores

---

## 🛠️ Development

### Code Structure
- Routes stay thin; the rules live in services
- Pages keep their behaviour in `static/js/pages/<page>.js` (the exam page still has its proctoring script inline)
- One design system for every page

### Best Practices
- Text from the server is set with `textContent`, never `innerHTML`
- No `eval` (the calculator has its own parser)
- Logging to `instance/logs/netra.log` with a reference on every response

### Testing
- **626 automated tests** in 28 modules (`venv/bin/python -m pytest`, about 4.5 minutes), plus
  a voice simulator in `tests/js/`
- Covers security and every role on every route, the exam runtime, proctoring rules, the vision
  workers, SQL and Python marking, the ID card, restart and backups, offline assets and the
  design system's contrast
- Not automated: the camera, liveness and face match in a real browser

---

## 📱 User Interface

### Design Principles
- Quiet surfaces, one accent colour for actions, separate colours for status
- Light and dark themes, both designed; text pairings meet WCAG AA
- Works on desktop, tablet and phone widths
- No emoji in the interface; Bootstrap Icons only

### Pages
- Landing page with an animated exam hall
- Sign-in on one screen: brand rail, form, camera with instructions
- Dashboards (admin, faculty, student) with the Updates panel
- Pre-exam check, then the exam page in three columns (questions | question | camera and
  warnings)
- Live console, marking, analytics, batch report, leaderboard
- SQL and Python question editors in four steps; Practical exams workspace

---

## 🔄 Workflow

### Student Workflow
1. Sign in with PRN and the temporary password → set a new password and enrol the face
2. Open the exam → enter the access key if there is one
3. Pre-exam check (camera, microphone, devices, connection, identity, ID card if asked)
4. Read the instructions, tick the consent box → Begin; the clock starts now
5. Answer (autosaved); Run SQL or Python answers on the sample data
6. Submit → see the result and download the PDF once results are published

### Faculty Workflow
1. Sign in → Dashboard
2. Import students; create an exam or a Practical exam; add or import questions
3. Choose the proctoring rules (or a preset); open the exam and share the access key
4. Watch the live console during the exam
5. Mark written answers, fix reported questions, review flagged attempts
6. Publish results

---

## 📊 Analytics Features

### Exam Analytics
- Attempts, pass rate, average score, score bands
- Question accuracy and section scores
- Integrity rating per attempt with the reasons
- Reported questions and the fixes made

### Student Analytics
- Dashboard with a bar per result against the pass mark; profile with every published result
- Batch report across several exams
- Leaderboard (only when results are published and the teacher turns it on)

---

## 🎨 Customization

### Configurable Settings
- Duration, window, pass mark, access key, who may sit
- Proctoring per exam: camera checks, sensitivity, voice, ID card, tab switches, what counts
  toward an automatic submit; saved as the teacher's default
- Results and leaderboard visibility; where the student goes after submitting
- Server settings through environment variables (time zone, backups, workers, retention)

### Extendable Features
- New question types plug into the same marking path as SQL and Python
- New proctoring cases are added in `proctor_rules.py`
- Components and tokens of the design system are documented in `docs/design-system.md`

---

## 📚 Documentation

### Available Guides
- `README.md` — installation and configuration
- `docs/README_OVERVIEW.md` — the project without jargon
- `docs/README_TECHNICAL.md` — architecture, data model, API, proctoring, security, scaling
- `docs/LAN_DEPLOYMENT_GUIDE.md` — running it on the exam hall's network
- `docs/design-system.md` — the interface's tokens and components
- `docs/audit/` — Phase 1 audit and the security check (VAPT)
- `docs/INTERVIEW_NOTES.md` — notes for presenting the project

### Code Documentation
- A docstring at the top of every service explaining why it works the way it does
- Comments where a number or rule came from a measurement

---

## 🎯 Target Users

### Educational Institutions
- Colleges running lab exams, practicals and tech-fest contests on their own network
- Training centres without reliable internet

### Use Cases
- Multiple-choice and written internal exams
- SQL and Python practical exams
- Contests at a tech fest
- Placement-style tests in a lab

---

## ✅ Quality Assurance

### Code Quality
- Automated tests for every audit finding and every security-check finding that was fixed
- Design-system guardrails in the test suite (contrast, tokens instead of literal colours)

### Security
- Phase 1 audit: all P0 and P1 items fixed (no Alembic yet); P2 items fixed except the
  leaderboard scope (partly)
- Security check (VAPT, December 2026): VAPT-1 to 5 fixed; VAPT-8 partly fixed (face sign-in
  on the login page still trusts the browser's face descriptor); VAPT-7, 9 and 10 are settings
  on the exam machine that `preflight.py` reports; VAPT-11 and 12 wait for a decision

### Performance
- Load test with simulated students (`scripts/load_test.py`)
- Phone detection checked on 86 real rehearsal frames: every visible phone found, no false
  alarms
- Server identity checked on rehearsal pictures of 19 students

---

## 🔮 Future Roadmap

### Planned Features
- Roadmap step 6: public, multi-organisation use and Docker hardening (not started)
- Face sign-in judged fully on the server
- A leaderboard limited to the student's own department, without PRNs

### Improvements
- Alembic migrations
- PostgreSQL tested end to end
- Redis so more than one web process can run
- A Content-Security-Policy that also restricts scripts (needs the last inline scripts moved)

---

## 📞 Support

### Help Resources
- `scripts/preflight.py` says what to fix before an exam
- `/health` shows the server's state during one
- `instance/logs/netra.log`, with the reference shown on every error page
- `journalctl --user -u netra -f` when it runs as a service

### Common Tasks
- Reset a student's password or face (faculty), a faculty password (admin)
- Restore a deleted exam within 30 days (admin)
- Restore the database: stop the server, copy the newest backup over
  `instance/exam_platform.db`, start
- Move a stuck student to another computer from the live console

---

## 🏆 Success Metrics

### Platform Metrics
- Students per machine with each camera checked often enough (target: 300+)
- Flags that were real (phones found, no false alarms on rehearsal frames)
- Exams finished without lost answers, including across a restart

### User Satisfaction
- Students who get through the pre-exam check without help
- Time for faculty to mark and publish
- Invigilators' trust in the live console

---

**Status:** Roadmap steps 1–5 done and in use for rehearsals; step 6 not started. Open items
are listed in `docs/README_TECHNICAL.md` §13.

**Version:** branch `fix/phase2-hardening`  
**Last Updated:** 15 December 2026
