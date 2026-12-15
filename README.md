# Netra-I — Secure Proctored Exam Platform

Netra-I runs exams (multiple-choice, short and long written answers, and practical SQL and
Python questions) on a college's own network with an AI invigilator built in. Students take the
exam in a normal browser, or in the Android app. Webcam and microphone checks flag an empty seat,
a second person, a different person, a head turned away, a phone, book, laptop or tablet, or
sustained talking; every attempt gets an integrity rating, invigilators watch a live console,
and faculty review each flag before marks are published.

It is a Flask + Socket.IO application with OpenVINO computer vision, designed to run on one
machine on a campus LAN, with no cloud services and no per-student cost.

| Document | Read it for |
|---|---|
| **README.md** (this file) | What it does, how to install and run it, where things live |
| [docs/README_OVERVIEW.md](docs/README_OVERVIEW.md) | A plain-language explanation for faculty, students and administrators |
| [docs/README_TECHNICAL.md](docs/README_TECHNICAL.md) | Architecture, data model, every route, the proctoring pipeline, security model, scaling |
| [docs/LAN_DEPLOYMENT_GUIDE.md](docs/LAN_DEPLOYMENT_GUIDE.md) | Running an exam over campus Wi-Fi/LAN with HTTPS |
| [docs/design-system.md](docs/design-system.md) | Colours, type, components and layouts for the redesigned UI |
| [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md) | The whole project explained for interviews and presentations: models, design decisions, numbers, questions and answers |
| [docs/audit/PHASE1_AUDIT.md](docs/audit/PHASE1_AUDIT.md) | Code audit: every finding, its priority and the fix |
| [docs/audit/VAPT_2026-12-03.md](docs/audit/VAPT_2026-12-03.md) | Security test (VAPT) of 3 December 2026: findings, fixes and what is still open |

---

## Features

### Three roles

| Role | What they do |
|---|---|
| **Admin** | Creates faculty accounts, sees every exam and student, restores deleted exams, has a SQL console and the full `/health` detail |
| **Faculty** | Creates exams and practical exams, uploads questions, imports students, runs the live console, marks written answers, reviews flags, publishes results |
| **Student** | Passes the pre-exam check (equipment, identity, ID card when asked), sits the exam, sees results once published |

Every role has **Updates** in the sidebar: exam created, submitted, auto-submitted, time ran out,
results out, exam ended, attempt invalidated. An unread count, a short popup when one arrives,
and **Clear all**.

### Exams
- Create one exam or a batch at once; questions from **CSV, Excel or JSON**
- **Question splitter** turns one question bank into several non-overlapping papers with balanced marks
- Per-student question and option shuffling, stored so a page refresh gives the same paper
- Optional **access key** that the teacher reads out in the hall; the paper is not sent to the browser until it is entered
- Exam window (start/end time), active/inactive switch, per-student or class-wide assignment
- Server-side timer, so refreshing never adds time. The **clock starts when the questions appear**: setup (camera, devices, calibration, ID card) is not counted, up to 15 minutes
- Answers auto-save; late answers are refused once time is up or the paper is submitted
- **Sections** (shuffled within each section), **mark for review** that survives a refresh, a question filter and a jump list before submitting
- **Written questions:** short answers marked automatically against accepted answers, long answers marked by hand on a marking page; results can't be published while answers are unmarked
- Optional on-screen **scientific calculator** (own parser, no `eval`)
- **Report a question:** students flag a broken question; faculty fix the key, give everyone the mark or drop it, and every attempt is re-marked
- **One exam, one computer:** a second device is refused and flagged; a crashed laptop can hand over after a minute
- **Live console:** a tile per student with a camera snapshot (pushed over Socket.IO, every 3 s), online state, time left, progress and integrity; message, pause/resume (the clock stops), extra time or end, for one student or everyone
- **Add time** for everyone (on the exam's page, and in a practical exam's workspace) gives each running attempt the minutes and moves the closing time by the same amount
- **Stuck students:** the camera has a *Try again* button with steps for each failure (blocked, not found, in use, not HTTPS); a banner shows when the connection drops (answers stay on the computer and are resent); faculty can **Move** a student to another computer at once from the live console

### Practical exams (SQL and Python)
- A separate **Practical exams** area in the sidebar. Each exam has a workspace with three tabs: **Database**, **Questions**, **Students & publish**, and three proctoring presets (Standard, Strict, Light)
- **SQL questions:** tables, test cases (the first is the sample, the rest hidden) and the correct query. An answer is right when its result matches the correct query's on every test case, however it is written. Students press *Run* to try the sample in the browser (sql.js, no server load); marks are given on the server in sandboxed worker processes (a fresh in-memory database, 2 s per query, an authorizer that allows only what the question needs). Questions can be made in a 4-step editor or uploaded as JSON (type `sql`; sample: [docs/samples/sql_practical_set_1.json](docs/samples/sql_practical_set_1.json), 12 questions, 36 points)
- **Python questions:** test inputs (sample + hidden), the correct program and optional starter code; output is compared line by line, with part marks per test case. *Run* works in the browser (Pyodide in a Web Worker, stopped after 4 s). Marks are given on the server in a **bubblewrap** sandbox per test case: no network, the project and `/etc` hidden, read-only system, CPU/memory/file limits, a wall-clock kill, and an audit hook that refuses new processes, sockets and `ctypes`. At most 4 run at once; about 20 ms per run
- Hidden test cases and the correct answer never reach the browser

### Proctoring
- **Pre-exam check** on one screen in three steps: camera and microphone, device and connection, identity and monitoring. It fits a phone screen. Before *Begin*, a plain instruction sheet and a **consent checkbox** (logged)
- **Webcam checks on the server** (OpenVINO, 640×480 frames): no face, more than one face, head turned away for a sustained period, and **phone/book detection** (YOLOX-Nano), on by default for new exams. A clear phone or book (score 0.5 or more) is flagged on its first sighting; a weaker one needs 2 of 3 checks. **Laptops and tablets** count as a second device (score 0.6, always 2 of 3). The phone check runs first on every frame, so a phone held over the face is caught; when one frame shows several problems the most serious is reported
- **Lecture-hall rule:** a second face counts only if it is at least about half as wide as the student's face (0.55 / 0.5 / 0.45 by sensitivity), so classmates in the rows behind are ignored
- Anything phone-like already in view at calibration is treated as background and noted for the teacher (`object_at_start`), not counted in the integrity score
- **Talking detection** without recording: the browser sends four speech measurements every 2 s and the server decides
- **Integrity rating** per attempt (High / Medium / Low with reasons) to decide who is reviewed first
- Camera analysis runs in **separate worker processes** and paces itself to the CPU, so pages stay fast with a full hall
- Per-student **calibration**, so a naturally tilted head is not penalised, plus a baseline that adapts as the student settles
- Gentle, rate-limited warnings ("Gentle reminder 3/25") with per-type cooldowns
- **Rules per case:** for each kind of problem the teacher chooses whether it is watched and whether it counts toward the automatic submit. Warning limit 1–100, tab-switch limit 1–20, each can be switched off; a teacher can save the block as their default. The server, not the browser, decides when the limit is reached
- One staff timeline per attempt of everything flagged (camera, identity, browser and staff events)
- A photo is saved **only at a flagged moment**; there is no video recording. Evidence is kept 30 days after results are published; deleted exams can be restored for 30 days
- Browser guards: tab-switch counting, full-screen enforcement, copy/paste and context-menu blocking, screen-recording interception, external-monitor and virtual-camera detection
- **Identity:** students register their face once, with a liveness challenge (random head movements checked server-side) that rejects photos and screens. Camera-proctored exams verify the student against that registration before the paper opens and re-check during the exam.
- **Identity on the server:** at the first calibration the face is stored as a 256-number fingerprint (`face-reidentification-retail-0095`). Every 4 s the face in the frame is compared with it; 3 of the last 4 below 0.3 flags `face_mismatch`. A later calibration by someone else is flagged at once. This does not trust anything the browser sends. (Face *sign-in* on the login page still uses the browser's descriptor.)
- **ID card at the start** (per-exam switch; on in the practical *Strict* preset): the student holds their college ID card next to their face. The server reads the PRN (up to 2 misread digits allowed) and the name, and compares the card photo with the live face. Verified needs the PRN and the photo; anything else goes to the invigilator, who approves or rejects on the live console. 3 tries; the photo is kept and deleted with the evidence

### Results
- Instant scoring on submit
- Faculty review screen: violation timeline with evidence photos, then **accept** or **invalidate** an attempt with a written reason
- Separate switches for **publishing results** and **opening the leaderboard** (the leaderboard needs results published first)
- PDF result per student, batch report, CSV export, question-level analytics

### Security
- Passwords hashed with PBKDF2; imported students get a **random** temporary password (handed out from a one-time credentials sheet) and must set their own on first login
- Throttling on password login, OTP codes, exam access keys, face sign-in and password hints (5 failures → 10-minute lockout), stored so a restart doesn't reset it
- A log file (`instance/logs/netra.log`) with a reference code on every error page
- CSRF tokens on every state-changing request
- No long-lived login cookies: sessions end with the browser or after 60 idle minutes, which matters on shared lab PCs
- Every faculty route is staff-only; faculty act only on their department's exams and students
- Evidence photos are only served to staff who can access that exam
- Socket.IO connections are same-origin only, and every event is checked against the logged-in student
- Random per-installation session key when `SECRET_KEY` is not set
- Audited twice: the [Phase 1 audit](docs/audit/PHASE1_AUDIT.md) and a [VAPT pass](docs/audit/VAPT_2026-12-03.md) (3 December 2026). Each lists what was fixed and what is still open. Still to do on the exam
  machine: an admin password that is not a common one, `chmod 600 certs/key.pem`, and closing other open ports
  (`scripts/preflight.py` checks all three). Still to decide: minimum password length 8 for
  students (now 6) and whether self-registration stays open

---

## Quick start

**Requirements:** Python 3.11+ (3.12 recommended) and a webcam for testing the exam page. Linux, macOS and Windows all work for the app itself; marking Python questions (bubblewrap), the systemd service and `scripts/preflight.py` need Linux.

```bash
git clone <repo-url> Netra-I
cd Netra-I
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                # optional; every setting has a default
```

**AI models.** The model files are not in git. The server uses six sets, all in `ai_models/`:

| Model | Used for |
|---|---|
| `face-detection-adas-0001` (.xml/.bin) | Faces in every frame |
| `head-pose-estimation-adas-0001` (.xml/.bin) | Looking away |
| `face-reidentification-retail-0095` (.xml/.bin) | 256-number face fingerprint: ID card photo vs face, and identity during the exam |
| `horizontal-text-detection-0001` (.xml/.bin) | Finding words on the ID card |
| `text-recognition-0014` (.xml/.bin) | Reading the PRN and name on the ID card |
| `yolox_nano.onnx` | Phone, book, laptop and tablet |

The first two come from the [Open Model Zoo](https://github.com/openvinotoolkit/open_model_zoo);
copy them in by hand. Without them, face detection falls back to an OpenCV Haar cascade and
head-pose checks are off. The server prints a banner saying which detectors are degraded.
The rest are fetched by a script, each checked against a fixed SHA-256 (a file that does not
match is deleted, never used):

```bash
python scripts/download_models.py           # YOLOX-Nano (Apache-2.0, 3.7 MB, about 6 ms a frame)
python scripts/download_models.py --tiny    # or YOLOX-Tiny instead (20 MB, ~6x the CPU)
python scripts/download_models.py --id-card # text detection + reading, face re-id (25 MB)
python scripts/download_models.py --check   # verify what is installed, download nothing
```

For an offline hall, run it on a connected machine and copy `ai_models/` across. Without
YOLOX, the *Phone or book* switch on *New exam* says it is not available. Without the
`--id-card` set, the ID card check and the identity check on the server cannot run.
Keyboards, mice and monitors are never counted as objects: in a lab they are on every desk.
Voice detection needs no model: the browser sends four speech measurements every 2 s, never
audio.

**Python questions** are marked in a bubblewrap sandbox: install it if `bwrap` is missing
(`sudo apt install bubblewrap`; it is already on Ubuntu 24.04). Without it, Python questions
cannot be checked or marked; `scripts/preflight.py` says so.

**Create the first admin and start the server:**

```bash
python scripts/create_admin.py --username admin --email admin@example.com --password '<choose one>'
python app.py
```

Open <http://localhost:8800>. The database (`instance/exam_platform.db`) is created on first start.

Cameras only work on `localhost` or over HTTPS. To run an exam for other machines on the network:

```bash
bash scripts/generate_lan_cert.sh   # once: writes certs/cert.pem and certs/key.pem
chmod 600 certs/key.pem             # keep the private key private (preflight checks this)
python app.py --ssl                 # or: bash scripts/start_lan_exam.sh
```

See [docs/LAN_DEPLOYMENT_GUIDE.md](docs/LAN_DEPLOYMENT_GUIDE.md) for the student-side browser steps
and the checks to run before an exam.

> **Works with no internet.** Every library, font and face-recognition model is served from
> `frontend/static/vendor/` (Bootstrap, Bootstrap Icons, Chart.js, face-api, fonts, PapaParse,
> Pyodide 0.26.4, Socket.IO, sql.js, SheetJS), so an exam hall network needs no outside connection.
> `tests/test_offline.py` fails if anything starts loading from the internet again.

---

## Typical workflow

1. **Admin** creates faculty accounts (*Manage Faculty*).
2. **Faculty** imports students from CSV/Excel (*Manage Students → Import*; a template is downloadable there). Students without a password in the file get a random temporary one: download the credentials sheet from the banner that appears after the import (it is offered once) and hand each student their line. On first login they set their own password and register their face.
3. **Faculty** creates an exam (or a practical exam under *Practical exams*), uploads questions (see [docs/samples/](docs/samples/)), picks proctoring strictness and the rules per case, and notes the generated access key.
4. **Students** start the exam from their dashboard, enter the key, pass the pre-exam check (and show their ID card if the exam asks), accept the rules, and answer. The clock starts when the questions appear.
5. **Faculty** watches live, then reviews flagged attempts on the exam's *Analytics* page and accepts or invalidates them.
6. **Faculty** publishes results; students then see scores, breakdowns and PDFs.

Question file columns: `question, option_a, option_b, option_c, option_d, correct_answer, points`
(`correct_answer` is A–D; `points` defaults to 1).

---

## Configuration

All settings come from environment variables (or `.env`). See [.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | random, stored in `instance/.secret_key` | Signs session cookies |
| `DATABASE_URL` | `sqlite:///exam_platform.db` (in `instance/`) | Any SQLAlchemy URL. SQLite (WAL) kept up with 400 students in the load test. PostgreSQL is schema-ready but untested and its driver is not installed |
| `PORT` | `8800` | HTTP port |
| `FLASK_DEBUG` | `false` | Werkzeug debugger for local development only; when on, the server listens on 127.0.0.1 and other machines cannot connect. Never on with `--ssl` |
| `HOST` | `0.0.0.0` | Interface to listen on (ignored in debug mode) |
| `APP_TIMEZONE` | `Asia/Kolkata` | Time zone of the exam hall (IANA name). Exam open/close times are typed and shown in this zone and stored in UTC |
| `SESSION_IDLE_MINUTES` | `60` | Sign out a session idle this long |
| `USE_SSL` | `false` | Mark session cookies HTTPS-only. Set to `true` when running behind an HTTPS proxy (nginx); `--ssl` sets this automatically |
| `TRUST_PROXY` | off | `1`/`true`: read the client address from `X-Forwarded-For`. Set it behind nginx (otherwise every request looks like it comes from the server itself); leave it off on a LAN with no proxy, where any browser could fake that header |
| `MAX_CONTENT_LENGTH` | 16 MB | Upload limit |
| `MAX_CONNECTIONS` | `4000` | Most open connections (eventlet's own default is 1024; each student holds one) |
| `SOCKETIO_CORS_ORIGINS` | *(same-origin only)* | Extra allowed Socket.IO origins, comma-separated |
| `NETRA_FRAME_INTERVAL_SEC` | `3.0` | Seconds between inspected webcam frames per student; a busy server stretches it |
| `NETRA_MODEL_DIR` | `ai_models/` | Location of model files |
| `NETRA_VISION_WORKERS` | `auto` (one per 8 CPU threads, 1–8) | Vision worker processes for camera checks; `0` = in the web process |
| `NETRA_OV_THREADS` | CPU threads / workers | OpenVINO threads per vision worker |
| `NETRA_VISION_TIMEOUT` | `20` | Longest wait (seconds) for a vision worker's reply |
| `NETRA_MAX_FRAME_AGE` | `3` | A queued frame older than this (seconds) is skipped instead of judged late |
| `NETRA_OBJECT_MODEL` | *(first of yolox_nano.onnx, yolox_tiny.onnx, yolov4-tiny in `ai_models/`)* | A specific phone/book detection model |
| `LIVE_THUMB_SECONDS` | `3` | How often the live console's in-memory camera snapshot is refreshed |
| `DEVICE_STALE_SECONDS` | `60` | An attempt quiet this long may continue on another computer without the faculty's *Move* |
| `NETRA_SQL_WORKERS` | `2` (0–8) | Processes that mark SQL questions; `0` = in the web process |
| `NETRA_SQL_MEMORY_MB` | `512` | Memory limit of one SQL worker |
| `NETRA_SANDBOX_PYTHON` | `/usr/bin/python3` | The Python run inside the bubblewrap sandbox |
| `NETRA_PY_PARALLEL` | `4` | Python sandboxes running at once |
| `NETRA_BACKUP_DIR` | `instance/backups` | Where the automatic database copies go. Point it at a USB stick or a second disk |
| `NETRA_BACKUP_EVERY` | `300` | Seconds between automatic database copies |
| `NETRA_BACKUP_KEEP` | `48` | Copies kept (4 hours at 5 minutes) |
| `NETRA_MIN_MEMORY_MB` / `NETRA_MIN_DISK_MB` | `400` / `1000` | Below these, new exam starts wait ("try again in a minute"); students already writing are never refused |
| `EVIDENCE_RETENTION_DAYS` | `30` | Evidence photos kept this long after results are published |
| `DELETED_EXAM_RETENTION_DAYS` | `30` | Deleted exams can be restored for this long |
| `LOG_DIR` | `instance/logs` | Folder for `netra.log` |
| `LOG_LEVEL` | `INFO` | Log level of the web process and the workers |
| `LOG_MAX_MB` / `LOG_BACKUPS` | `10` / `5` | Log file size before it rotates, rotated files kept |
| `SLOW_REQUEST_MS` | `2000` | Requests slower than this are logged as warnings |
| `NETRA_APP_IP` | `10.212.5.225` | Used by `scripts/preflight.py` only: the server address built into the Android app |
| `SMTP_SERVER`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `FROM_EMAIL` | — | OTP email for self-registration. Without them the OTP is printed to the console |

Per-exam settings (duration, pass mark, shuffling, access key, camera/head-pose/object/voice/tab
checks, ID card at the start, rules per case, warning and tab-switch limits, sensitivity
low/medium/high) are chosen on the *Create Exam* page; practical exams pick a preset (Standard,
Strict, Light) instead.

---

## Project structure

```
Netra-I/
├── app.py                    # Application factory, start-up checks, CLI entry (python app.py [--ssl])
├── wsgi.py                   # Entry point for gunicorn
├── requirements.txt
├── pytest.ini
├── Dockerfile · docker-compose.yml · .dockerignore
├── .env.example              # Every configuration variable, documented
│
├── backend/
│   ├── database.py           # SQLAlchemy + Flask-Login instances
│   ├── models.py             # All tables (users, exams, attempts, violations, face data, audit)
│   ├── socket_io.py          # Socket.IO instance and origin policy
│   ├── security.py           # CSRF protection
│   ├── logging_setup.py      # log format, rotating file, request references
│   ├── routes/               # One blueprint per area (+ GET /health in routes/__init__.py)
│   │   ├── auth.py           #   login, registration/OTP, password change, face sign-in
│   │   ├── student.py        #   dashboard, results, PDF, leaderboard, profile
│   │   ├── exam.py           #   exam runtime, pre-exam check, ID card + Socket.IO proctoring handlers
│   │   ├── faculty.py        #   exams, students, results, live control, review, evidence
│   │   ├── practical.py      #   practical exams: list, new, workspace (Database / Questions / Students & publish)
│   │   ├── sql_questions.py  #   SQL question editor, check and save
│   │   ├── python_questions.py  # Python question editor, check and save
│   │   └── admin.py          #   faculty accounts, all students/exams, SQL console
│   ├── services/             # Logic with no HTTP in it
│   │   ├── exam_builder.py       # validation + defaults shared by single and batch create
│   │   ├── exam_service.py       # scoring and per-student shuffle
│   │   ├── question_splitter.py  # one bank → several papers
│   │   ├── proctor_service.py    # violation logging, vision config, evidence
│   │   ├── proctor_rules.py      # rules per case: watched or not, counts toward auto-submit
│   │   ├── attempt_events.py     # one staff timeline of everything flagged
│   │   ├── vision_pool.py / vision_worker.py   # camera analysis in worker processes
│   │   ├── proctor_vision/openvino_vision.py   # the computer-vision engine
│   │   ├── proctor_vision/object_detector.py   # phone/book detector
│   │   ├── identity_watch.py     # identity check on every frame (browser fingerprint, 2 of 3)
│   │   ├── id_card.py            # ID card: read PRN and name, card photo vs face
│   │   ├── sql_judge.py / sql_pool.py / sql_worker.py   # SQL marking in sandboxed worker processes
│   │   ├── py_judge.py           # Python marking in a bubblewrap sandbox
│   │   ├── integrity.py          # integrity rating
│   │   ├── live_console.py       # live console: feed, snapshots, pause, messages
│   │   ├── voice_judge.py        # talking detection
│   │   ├── attempt_device.py     # one attempt, one device
│   │   ├── retention.py          # evidence retention, exam archives and restore
│   │   ├── throttle.py           # persistent lockouts
│   │   ├── notifications.py      # Updates in the sidebar
│   │   ├── backup.py             # automatic database copies every 5 minutes
│   │   ├── health.py             # /health figures and the busy guard
│   │   ├── time_service.py       # hall time zone vs UTC in the database
│   │   ├── account_service.py    # temp passwords, faculty scoping of students, safe deletion
│   │   ├── dashboard_service.py  # faculty dashboard summaries (read-only)
│   │   ├── student_dashboard_service.py  # student dashboard states (read-only)
│   │   ├── face_service.py       # face enrolment, matching, lockout, audit
│   │   ├── liveness_service.py   # liveness challenges and anti-spoof checks
│   │   └── pdf_generator.py      # result and batch PDFs
│   └── utils/email_utils.py  # OTP email (console fallback)
│
├── frontend/
│   ├── templates/            # Jinja2 pages: layouts/, partials/, components/, auth pages, admin/, faculty/, student/, practical/
│   │                         # layouts/, partials/, components/ = design-system shell and macros
│   └── static/
│       ├── css/  js/  images/
│       ├── css/ds/  js/ds/       # design system (see docs/design-system.md)
│       ├── vendor/           # every third-party library, font and face model (offline)
│       └── violations/       # evidence photos, written at runtime (gitignored, staff-only)
│
├── ai_models/                # model files, six sets (not in git)
├── tests/                    # pytest suite (626 tests in 28 modules, + tests/js helpers)
├── scripts/
│   ├── preflight.py          # 15 checks before an exam (PASS / WARN / FAIL)
│   ├── install_service.sh    # install deploy/netra.service as a systemd user service
│   ├── download_models.py    # YOLOX and the ID-card models, SHA-256 checked
│   ├── generate_lan_cert.sh · start_lan_exam.sh   # LAN HTTPS certificate + launcher
│   └── create_admin.py · backup_db.py · load_test.py · repair_proctor_settings.py
├── deploy/
│   ├── netra.service         # systemd user service: restart on failure, 65535 open files
│   └── nginx_netra_i.conf · deploy_nginx.sh   # nginx reverse-proxy template + installer
├── mobile/android/           # Android app: a WebView for the exam server, built by build.sh (APK and keystore not in git)
├── presentation/             # project deck (build_deck.js → Netra-I_Presentation.pptx) and canva_prompt.md
├── docs/                     # Overview, technical reference, LAN guide, audit/, diagrams, samples
├── archive/                  # Old code no longer used, kept for reference (see archive/README.md)
│
├── certs/                    # TLS certificate + key (gitignored)
├── instance/                 # SQLite database + generated secret key (gitignored)
├── data/                     # Local question banks and student lists (gitignored)
└── backup/                   # Local database backups (gitignored)
```

---

## Testing

```bash
pip install pytest
python -m pytest                    # 626 tests, about 4.5 minutes
```

The suite runs against a throwaway SQLite database. Besides pages, results visibility,
registration/OTP and Socket.IO authorisation, `tests/test_phase1_hardening.py` holds one regression
test per finding of the [Phase 1 audit](docs/audit/PHASE1_AUDIT.md) — CSRF, sessions, role and
department scoping, temporary passwords, deletion, deadlines, timer sync, answer durability,
upload validation, backups — `tests/test_vapt.py` does the same for the VAPT findings, and
`tests/test_offline.py` guards the no-internet requirement. SQL, Python, practical exams, the ID
card, identity on the server, the clock start, Updates and restarts (`test_resilience.py`) have
their own modules. The Python sandbox tests try known attacks (processes, sockets, files,
`ctypes`) and expect each to be refused.
The camera and face-check screens need a real browser and webcam, so do a manual run before
exam day.

---

## Deployment

| Setup | How |
|---|---|
| Single machine, LAN | `bash scripts/start_lan_exam.sh` (HTTPS from `certs/`) |
| As a service (recommended for an exam) | `sh scripts/install_service.sh`: installs `deploy/netra.service` as a systemd user service that runs `python app.py --ssl`, restarts within 3 s if it stops, and keeps running when nobody is logged in. Status: `systemctl --user status netra`; log: `journalctl --user -u netra -f`. The service file expects the project at `~/Project2/Netra-I`; edit it otherwise |
| Behind nginx | `bash deploy/deploy_nginx.sh`, then run the app **without** `--ssl` on port 8800, with `USE_SSL=true` and `TRUST_PROXY=1` |
| Docker | `docker compose up --build` (gunicorn + eventlet, one worker) |
| Android phones and tablets | `mobile/android/`: a small app that opens the exam server in a WebView with camera and microphone, and accepts any certificate error from that address (trust by address, no certificate pinning), so the self-signed certificate works. The address (`10.212.5.225:8800`) is fixed in `src/in/cdac/netra/MainActivity.java`; if the server's address changes, edit it and rebuild with `sh mobile/android/build.sh` (Android SDK build tools 35.0.0 and platform 34, no Gradle) |

Before a real exam:

- Run `venv/bin/python scripts/preflight.py` on the exam server. It makes 15 checks and changes
  nothing: admin password (fails if it is a common one), TLS key permissions, other open ports, server running, server address
  vs the Android app, AI models, offline libraries, Python sandbox, disk, memory, clock, open-file
  limit, database, where backups go, session key. Fix every FAIL; fix a WARN if you can.
- Set `SECRET_KEY` explicitly if you run more than one process or restore from backup.
- Keep `instance/` and `frontend/static/violations/` on persistent storage.
- The server copies the SQLite database by itself every 5 minutes (SQLite online backup, safe
  while students write) and keeps the newest 48. Set `NETRA_BACKUP_DIR` to a USB stick or second
  disk so a dead disk does not take the answers with it. To restore: stop the server, copy the
  newest file over `instance/exam_platform.db`, start it again. `python scripts/backup_db.py
  --dest <folder>` still makes an extra copy by hand.
- Run one full rehearsal exam on the actual hardware and network.

**After a restart** (crash, power cut, service restart) students carry on: answers, timers,
pauses, warnings, the stored face and the calibration are in the database and handed back to the
vision worker; the pages reconnect and keep sending frames.

**Health.** `GET /health` answers `{"status": "ok"}` or `{"status": "busy"}` to anyone. An admin,
or a request from the server itself, also gets the detail: vision workers, frames waiting, check
interval, load, memory, disk, open files, active students and the last backup. When the server is
full (the vision workers cannot keep up even at the longest interval, memory under 400 MB, disk
under 1 GB, or open files over 85% of the limit), new exam starts are asked to try again in a
minute; students already writing are never refused. The open-file limit is raised to the hard
limit at start-up.

Capacity: camera checks run in separate vision worker processes, so pages stay fast however
busy the cameras are. Measured on a busy 8-thread laptop: **300 students** with each camera
checked about every 7 s, **400** with pages still instant and checks about every 10 s. When the
server is short of CPU it checks each student a little less often rather than falling behind.
Re-measure on your own hardware with `scripts/load_test.py`; see the technical reference,
section 14.

---

## License

Provided as-is for educational use.
