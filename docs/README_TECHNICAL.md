# Netra-I — Technical Reference

Architecture, data model, API surface, the proctoring pipeline, the security model, and a
measured analysis of where the system breaks under load.

For a non-technical description, read **[README_OVERVIEW.md](README_OVERVIEW.md)**. For
installation and configuration, read the main **[README](../README.md)**.

> **Accuracy note.** Everything here was read from the source and checked against the test suite
> (`tests/`, 626 tests in 28 modules). Where behaviour is incomplete, §13 says so explicitly.
>
> **What changed recently** (Phase 2 hardening and roadmap steps 1–5, November 2026): one device
> per attempt, persistent lockouts, a log file with request references, evidence kept 30 days
> after publishing and restorable exam deletion, the integrity score, marks for review,
> calculator, question reports with re-marking, sections, written answers with a marking page,
> the live staff console (snapshots, pause, messages, extra time), server-judged voice
> detection, phone/book detection, and vision worker processes for scale.
> **December 2026:** rules per case, Updates, the pre-exam check, SQL and Python questions,
> Practical exams, the ID card check, identity checked on the server, the clock starting when
> the questions appear, the Android app, and the operations work (restart, backups, `/health`,
> busy guard, systemd service, preflight). §18 lists them with pointers into this document.

---

## Table of Contents

1. [Stack and versions](#1-stack-and-versions)
2. [Repository layout](#2-repository-layout)
3. [Runtime architecture](#3-runtime-architecture)
4. [Application bootstrap](#4-application-bootstrap)
5. [Data model](#5-data-model)
6. [Authentication](#6-authentication)
7. [Authorization and data isolation](#7-authorization-and-data-isolation)
8. [Exam lifecycle](#8-exam-lifecycle)
9. [The proctoring pipeline](#9-the-proctoring-pipeline)
10. [Socket.IO event contract](#10-socketio-event-contract)
11. [HTTP API surface](#11-http-api-surface)
12. [Security model](#12-security-model)
13. [Known gaps](#13-known-gaps)
14. [Scaling analysis](#14-scaling-analysis)
15. [Deployment](#15-deployment)
16. [Development and testing](#16-development-and-testing)
17. [Operational scripts](#17-operational-scripts)
18. [Recent changes](#18-recent-changes)
- [Running an exam safely (Dec 2026)](#running-an-exam-safely-dec-2026)

---

## 1. Stack and versions

| Layer | Technology | Pinned version |
|---|---|---|
| Language | Python | ≥ 3.11 (pandas 3 / numpy 2.3 require it); Docker image uses 3.12 |
| Web framework | Flask | 3.1.2 |
| ORM | SQLAlchemy / Flask-SQLAlchemy | 2.0.46 / 3.1.1 |
| Auth | Flask-Login | 0.6.3 |
| Realtime | Flask-SocketIO | 5.6.0 |
| Async driver | eventlet | ≥ 0.35.0 |
| Vision runtime | OpenVINO | 2025.4.1 |
| Vision fallback / image ops | opencv-python | 4.13.0.90 |
| Numerics / imports | numpy / pandas | 2.3.5 / 3.0.0 |
| PDF | reportlab / fpdf | 4.4.9 / 1.7.2 |
| Client-side face descriptors | face-api.js (vendored, `static/vendor/face-api`) | 0.22.2 |
| Phone/book detection | YOLOX-Nano ONNX via OpenVINO (optional download, Apache-2.0) | 0.1.1rc0 |
| ID card and server identity | Open Model Zoo text detection + recognition, face-reidentification-retail-0095 (`download_models.py --id-card`) | — |
| SQL Run in the browser | sql.js (SQLite in WebAssembly, vendored) | — |
| Python Run in the browser | Pyodide (CPython 3.12 in WebAssembly, vendored) | 0.26.4 |
| Python marking sandbox | bubblewrap (`bwrap`, system package) | — |
| Database | SQLite (WAL) by default, any SQLAlchemy URL | — |
| Tests | pytest | not pinned |

---

## 2. Repository layout

```
Netra-I/
├── app.py                          # factory, schema top-up, secret key, request guards, CLI entry
├── wsgi.py                         # gunicorn entry point
├── requirements.txt · pytest.ini · .env.example
├── Dockerfile · docker-compose.yml · .dockerignore
│
├── backend/
│   ├── database.py                 # db = SQLAlchemy(), login_manager, SQLite WAL pragma
│   ├── models.py                   # 14 models
│   ├── socket_io.py                # SocketIO() singleton + origin policy
│   ├── security.py                 # CSRF token issue + check
│   ├── logging_setup.py            # log format, rotating file, request references
│   ├── routes/                     # 8 blueprints + /health (~5 800 lines)
│   │   ├── __init__.py             #   registers the blueprints; GET /health
│   │   ├── auth.py      (879)      #   login, register/OTP, password change, face sign-in & checks, Updates API
│   │   ├── admin.py     (445)      #   faculty CRUD + password reset, all students/exams, deleted-exam restore, SQL console
│   │   ├── faculty.py  (2415)      #   exams, students, live console, marking, question fixes, review, ID-card photo
│   │   ├── student.py   (360)      #   dashboard, result, PDF, leaderboard, profile
│   │   ├── exam.py     (1009)      #   exam runtime, ID card upload, clock start + Socket.IO handlers
│   │   ├── sql_questions.py (192)  #   SQL question editor and checker
│   │   ├── python_questions.py (163) # Python question editor and checker
│   │   └── practical.py (327)      #   Practical exams: list, create, workspace
│   ├── services/
│   │   ├── exam_builder.py      (260)   # one validation path for single + batch exam creation
│   │   ├── exam_service.py              # scoring, shuffle, deadlines, overdue-attempt sweeper
│   │   ├── account_service.py           # temp passwords, student scoping, safe deletion
│   │   ├── question_splitter.py (281)   # split one bank into N papers (stateless)
│   │   ├── proctor_service.py           # violation logging, per-attempt vision config, evidence
│   │   ├── vision_pool.py               # server side: sends frames to vision workers, pacing
│   │   ├── vision_worker.py             # worker process: proctoring engines for its students
│   │   ├── integrity.py                 # High/Medium/Low integrity score per attempt
│   │   ├── live_console.py              # live console feed, snapshots, pause, messages, time
│   │   ├── voice_judge.py               # talking detection from speech features
│   │   ├── attempt_device.py            # one attempt, one device
│   │   ├── throttle.py                  # persistent lockouts (login, OTP, key, face, hints)
│   │   ├── retention.py                 # evidence retention, deleted-exam archives and restore
│   │   ├── dashboard_service.py         # faculty dashboard figures and to-do items
│   │   ├── student_dashboard_service.py # one state per exam on the student dashboard
│   │   ├── proctor_rules.py             # per-case rules: watch / auto-submit, limits, saved defaults
│   │   ├── attempt_events.py            # one staff timeline of everything flagged in an attempt
│   │   ├── identity_watch.py            # browser fingerprint compared on every frame (2 of 3)
│   │   ├── id_card.py                   # ID card at the start: text, PRN/name, card photo vs face
│   │   ├── notifications.py             # sidebar Updates: who gets what, unread, clear
│   │   ├── sql_judge.py · sql_pool.py · sql_worker.py  # SQL questions marked in worker processes
│   │   ├── py_judge.py                  # Python questions marked in a bubblewrap sandbox
│   │   ├── backup.py                    # SQLite online backup every 5 min, newest 48 kept
│   │   ├── health.py                    # /health figures, busy guard, open-file limit
│   │   ├── time_service.py              # hall local time (APP_TIMEZONE) vs stored UTC
│   │   ├── text_format.py               # question text: escaped, code blocks added back
│   │   ├── face_service.py      (537)   # enrolment, matching, lockout, audit
│   │   ├── liveness_service.py  (514)   # challenge-response + presentation-attack detection
│   │   ├── pdf_generator.py     (801)   # reportlab result + batch reports
│   │   └── proctor_vision/
│   │       ├── openvino_vision.py       # the computer-vision engine
│   │       └── object_detector.py       # shared phone/book detector (YOLOX / YOLOv4-tiny)
│   └── utils/
│       └── email_utils.py       (319)   # OTP + result emails, console fallback
│
├── frontend/
│   ├── templates/                  # 44 Jinja2 templates
│   │   ├── layouts/                # app, auth, exam and public shells (design system)
│   │   ├── components/ui.html      # shared macros (button, badge, integrity badge, stat, page header, empty state, score chart)
│   │   ├── student/take_exam.html  # 3 411 lines — the exam runtime
│   │   ├── practical/              # Practical exams: list, new, workspace
│   │   ├── faculty/sql_question.html, python_question.html  # 4-step question editors
│   │   ├── faculty/live.html       # live console
│   │   ├── faculty/marking.html    # marking written answers
│   │   ├── student/exam_key.html   # access-key gate
│   │   └── admin/ faculty/ student/
│   └── static/
│       ├── css/ds/                 # design system: tokens, base, layout, components, exam, public
│       ├── js/   ds/app.js, ds/updates.js, pages/<page>.js (incl. exam_calculator, exam_voice, exam_sql,
│       │         exam_python, exam_id_card, live_console, practical), sql_runner.js (sql.js),
│       │         py_runner.js (Pyodide in a Web Worker), face_liveness.js
│       ├── vendor/                 # all third-party JS/CSS/fonts + face-api models (offline)
│       ├── images/
│       └── violations/             # evidence JPEGs, runtime-only, gitignored, staff-only
│
├── ai_models/                      # OpenVINO IR files + yolox_nano.onnx (gitignored; scripts/download_models.py)
├── tests/                          # pytest suite — 28 modules, 626 tests (+ tests/js/voice_sim.js)
├── scripts/                        # create_admin, backup_db, load_test, download_models, preflight,
│                                   #   install_service, repair_proctor_settings, LAN cert + launcher
├── deploy/                         # nginx template + installer; netra.service (systemd user service)
├── mobile/android/                 # Android WebView app for the exam server (build.sh; APK and keystore not committed)
├── presentation/                   # Netra-I_Presentation.pptx, build_deck.js, canva_prompt.md
├── docs/                           # this file, overview, design system, LAN guide, audit/, diagrams/, samples/, project/
├── archive/                        # retired code, not imported (see archive/README.md)
├── certs/                          # cert.pem + key.pem for --ssl (gitignored)
├── instance/                       # exam_platform.db, .secret_key, logs/, backups/ (gitignored)
├── data/  backup/                  # local question banks, student lists, DB backups (gitignored)
```

---

## 3. Runtime architecture

![Architecture](diagrams/architecture.svg)

Three tiers, one process.

**Browser.** `take_exam.html` is a self-contained runtime: a `CFG` object injected server-side,
a state machine, a capture loop, browser-level guards (tab visibility, fullscreen, focus,
`getDisplayMedia` interception, device enumeration), and face-api.js for identity descriptors.
It talks to the server over HTTP(S) for answers and over a Socket.IO WebSocket for camera frames
and live control events.

**Server.** A Flask process under eventlet. Five blueprints handle HTTP; Socket.IO handlers take
binary frames and push live events (force-end, pause, messages, extra time) into per-exam and
per-attempt rooms. Camera frames are analysed in separate **vision worker processes**
(`services/vision_pool.py`, `services/vision_worker.py`), so the event loop keeps serving pages
while frames are judged — see [§14](#14-scaling-analysis). With `NETRA_VISION_WORKERS=0` (the
tests) analysis runs in-process.

**Persistence.** SQLite by default via `DATABASE_URL`, in WAL mode. Evidence photos are written to
`frontend/static/violations/`. OpenVINO models load from `ai_models/` (or `NETRA_MODEL_DIR`) and
are compiled once per process.

**Time.** Every stored datetime is naive UTC. Exam open/close times are typed and shown in the hall's
zone (`APP_TIMEZONE`, default `Asia/Kolkata`); `backend/services/time_service.py` converts on save
(`local_to_utc`) and on display (the `localtime` Jinja filter). Exams saved before this rule held local
time; start-up converts those once (`convert_exam_times_to_utc` in `app.py`, keyed on `exam.times_utc`).

Redis appears in `docker-compose.yml` but **nothing in the application connects to it.** There is
no `message_queue` argument on `SocketIO()`, so multi-worker Socket.IO is not currently possible.

---

## 4. Application bootstrap

`create_app()` in [app.py](../app.py) is the factory.

```python
app = Flask(__name__,
            template_folder='frontend/templates',
            static_folder='frontend/static')
```

**Configuration:**

| Key | Source | Default |
|---|---|---|
| `SECRET_KEY` | `SECRET_KEY`, else `load_secret_key()` | random 256-bit key persisted to `instance/.secret_key` (0600) |
| `SQLALCHEMY_DATABASE_URI` | `DATABASE_URL` | `sqlite:///exam_platform.db` → `instance/exam_platform.db` |
| `MAX_CONTENT_LENGTH` | `MAX_CONTENT_LENGTH` | 16 MB |
| `SESSION_COOKIE_SECURE` | `--ssl` flag or `USE_SSL=true` | `False` |
| `SESSION_COOKIE_HTTPONLY` / `SAMESITE` | — | `True` / `Lax` |
| `PERMANENT_SESSION_LIFETIME` | — | 3600 s |

**Boot sequence:**

1. `db.init_app` · `login_manager.init_app` (`session_protection = 'strong'`)
2. `socketio.init_app`
3. `@app.after_request` — `Permissions-Policy: camera=(self), microphone=(self), …` and `no-store`
4. `register_blueprints(app)` — the eight blueprints (auth, admin, faculty, student, exam, sql_questions, practical, python_questions) and `GET /health`
5. `db.create_all()`
6. `ensure_schema_columns()` — the migration substitute (below)
7. `@app.before_request` guards — `protect_violation_evidence` and `force_password_change`
8. Print the route table

### Environment variables

Every variable is optional. `.env.example` lists the common ones; the rest are read where they
are used. Defaults below are the ones in the code.

| Variable | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | random, kept in `instance/.secret_key` | signs session cookies |
| `DATABASE_URL` | `sqlite:///exam_platform.db` | any SQLAlchemy URL (PostgreSQL untested, see §13) |
| `HOST` / `PORT` | `0.0.0.0` / `8800` | listen address (`127.0.0.1` when `FLASK_DEBUG` is on) |
| `FLASK_DEBUG` | `false` | development only; ignored with `--ssl` |
| `USE_SSL` | `false` | secure cookies behind an HTTPS proxy |
| `TRUST_PROXY` | off | `1`/`true`: read the client address from `X-Forwarded-For` (ProxyFix). **Set it behind nginx** (§15); leave it off on a LAN with no proxy, where any browser could set the header |
| `APP_TIMEZONE` | `Asia/Kolkata` | the hall's time zone; the database stores UTC (`services/time_service.py`) |
| `SESSION_IDLE_MINUTES` | `60` | sign out an idle session |
| `MAX_CONTENT_LENGTH` | 16 MB | largest upload |
| `MAX_CONNECTIONS` | `4000` | eventlet connection cap (its own default is 1024) |
| `SOCKETIO_CORS_ORIGINS` | empty (same origin) | extra Socket.IO origins, comma-separated |
| `SMTP_SERVER` / `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `FROM_EMAIL` | `smtp.gmail.com` / `587` / — | OTP and result e-mail; without credentials the OTP is printed to the console |
| `NETRA_FRAME_INTERVAL_SEC` | `3.0` | seconds between camera frames per student, before pacing stretches it |
| `NETRA_MODEL_DIR` | `ai_models/` | where the model files are |
| `NETRA_OBJECT_MODEL` | first of `yolox_nano.onnx`, `yolox_tiny.onnx`, YOLOv4-tiny found | path to a YOLOX ONNX file to use instead |
| `NETRA_VISION_WORKERS` | `auto` (one per 8 CPU threads, 1–8) | vision worker processes; `0` = in the web process (tests) |
| `NETRA_OV_THREADS` | CPU threads / workers | OpenVINO threads per worker |
| `NETRA_VISION_TIMEOUT` | `20` s | longest wait for a worker's reply |
| `NETRA_MAX_FRAME_AGE` | `3` s | a frame that waited longer in a worker's queue is skipped |
| `LIVE_THUMB_SECONDS` | `3` | live-console snapshot interval per student |
| `DEVICE_STALE_SECONDS` | `60` | an attempt quiet this long may move to another device |
| `NETRA_SQL_WORKERS` | `2` (0–8) | SQL marking processes; `0` = in the web process |
| `NETRA_SQL_MEMORY_MB` | `512` | memory limit of one SQL worker |
| `NETRA_SANDBOX_PYTHON` | `/usr/bin/python3` | the Python run inside the bubblewrap sandbox |
| `NETRA_PY_PARALLEL` | `4` | Python sandboxes running at once |
| `NETRA_BACKUP_DIR` | `instance/backups` | where database copies go (use a USB stick or second disk) |
| `NETRA_BACKUP_EVERY` | `300` s | backup interval |
| `NETRA_BACKUP_KEEP` | `48` | copies kept (4 hours at 5 minutes) |
| `NETRA_MIN_MEMORY_MB` / `NETRA_MIN_DISK_MB` | `400` / `1000` | below these, new exam starts wait (busy guard, §15) |
| `EVIDENCE_RETENTION_DAYS` | `30` | evidence kept after results are published |
| `DELETED_EXAM_RETENTION_DAYS` | `30` | deleted exams restorable for this long |
| `LOG_DIR` | `instance/logs` | folder for `netra.log` |
| `LOG_LEVEL` | `INFO` | log level (web process and workers) |
| `LOG_MAX_MB` / `LOG_BACKUPS` | `10` / `5` | log file size before it rotates, rotated files kept |
| `SLOW_REQUEST_MS` | `2000` | slower requests are logged as warnings |
| `NETRA_APP_IP` | `10.212.5.225` | `scripts/preflight.py` only: the address built into the Android app |

### Schema migration strategy

There is **no Alembic**. `db.create_all()` creates missing *tables* but never adds *columns* to
existing ones. `ensure_schema_columns()` walks `LATE_COLUMNS` — covering `exam`,
`student_exam`, `question`, `student_answer`, `users`, `face_enrollment` and
`face_login_attempt` — and issues `ALTER TABLE … ADD COLUMN` for anything missing. The DDL is
written for SQLite; `portable_ddl()` turns `DATETIME` into `TIMESTAMP` and boolean `0`/`1`
defaults into `false`/`true` on other databases (PostgreSQL). Each addition is wrapped in try/except with rollback, so a partial failure does not
abort boot. It is additive only: no type changes, drops or down-migrations. Introducing Alembic
is a prerequisite for a multi-environment deployment.

### Request guards

```python
@app.before_request
def csrf_protect():               # backend/security.py — token on every POST/PUT/PATCH/DELETE

@app.before_request
def enforce_idle_timeout():       # sign out after SESSION_IDLE_MINUTES without a request

@app.before_request
def protect_violation_evidence():
    # /static/violations/* → 403 unless the user is faculty or admin

@app.before_request
def force_password_change():
    # students with password_changed == False may only reach the change-password page
    # (and the face-enrolment endpoints that live on it); XHR gets a 403 JSON instead
```

---

## 5. Data model

![Data model](diagrams/data-model.svg)

Fourteen models in [backend/models.py](../backend/models.py).

### `users`

One table for all three roles, discriminated by `role`.

| Column | Notes |
|---|---|
| `prn_number` | 12-digit, unique, nullable — students. Blank imports are stored as `NULL`, never `''` |
| `employee_id` | unique, nullable — faculty |
| `password_changed` / `_at` / `password_hint` | first-login flow; `must_change_password` is a derived property |
| `default_results_published` / `default_show_leaderboard` | faculty preferences inherited by new exams |
| `otp` / `otp_created_at` | 6 digits from `secrets`, 600 s TTL enforced in `verify_otp()` |
| `created_by` | staff member who created a student account (import); scopes faculty access. `NULL` for self-registered and pre-existing accounts |

### `exam`

Owned by `creator_id`.

- **Access:** `allow_all_students`, `allowed_students` (comma-separated ID string), `access_key`,
  `is_active`, `start_time` / `end_time`
- **Proctoring:** `enable_proctoring`, `max_violations`, `max_tab_switches`, `exam_mode`
  (`classroom` | `home`), `proctor_settings` (JSON text, merged over `PROCTOR_DEFAULTS`)
- **Visibility:** `results_published` (+ `_at`, `_by`), `show_leaderboard`, `post_exam_redirect`
- **Tools:** `allow_calculator` (on-screen scientific calculator, off by default)
- **Live state:** `status` (`ended` after force-end, `active` after reactivation), `force_ended`

Derived properties encode the visibility rule:

```python
@property
def results_visible_to_students(self):
    return bool(self.results_published)

@property
def leaderboard_visible_to_students(self):
    # the leaderboard exposes marks, so it also needs results published
    return bool(self.show_leaderboard) and self.results_visible_to_students
```

### `student_exam`

The attempt — the hub every runtime table hangs off.

- **Scoring:** `score`, `total_points`, `percentage`, `passed`, `time_taken_minutes`
- **Lifecycle:** `status` (`in_progress` = pre-created at import, `started`, `submitted`),
  `started_at`, `submitted_at`, `completed`
- **Shuffle:** `question_order` (JSON list of IDs), `option_mapping` (JSON `{qid: ['C','A','D','B']}`)
- **Proctoring:** `total_violations`, `no_face_count`, `multiple_faces_count`, `tab_switch_count`,
  `proctoring_status` (`active` | `terminated`), `calibration_completed`
- **Review:** `is_invalidated`, `faculty_review_note`, `reviewed_by`, `reviewed_at`
- **One device:** `device_token` (held in the claiming browser's session), `device_switches`
- **Marks for review:** `marked_questions` (JSON list of question IDs)
- **Live console:** `extra_seconds` (time given to this student), `paused_at`, `paused_seconds`,
  `pause_reason`; `is_paused` property
- `result_visible_to_student` — published *and* not invalidated
- **Constraints:** unique `(student_id, exam_id)`; `student_answer` is unique on
  `(student_exam_id, question_id)`. Both are added to existing databases at start-up by
  `ensure_schema_indexes()`, together with indexes on the hot foreign keys. SQLite foreign keys
  are enforced (`PRAGMA foreign_keys=ON`).

### Runtime tables

| Model | Purpose |
|---|---|
| `question` | Cascades on exam delete. `correct_answer` is A–D, `points` default 1. `question_type` (`mcq` \| `short` \| `long` \| `sql` \| `python`; written and code types store `''` in the option and key columns), `accepted_answers` (JSON list, short answers), `sql_spec` (JSON: tables, test cases, correct query, options, expected results, `shared`; Python questions keep their test inputs, correct program and starter code here too), `section`, `scoring` (`normal` \| `free` \| `dropped`, set by a question fix) |
| `student_answer` | `selected_answer`, `is_correct`, `points_earned`. Unanswered questions are materialised at scoring time with `selected_answer = "0"`. Written answers: `answer_text`, `marked_by`, `marked_at` (set when a person gave the mark), `feedback`. SQL answers: `auto_detail` (JSON per test case: passed, message, a key so unchanged answers are not re-run) |
| `question_report` | A student's report that a question is wrong: `reason` (`no_correct`, `many_correct`, `unclear`, `typo`, `other`), `note`, `status` (`open` \| `resolved` \| `dismissed`), `resolved_by/at`. Unique per (attempt, question) |
| `exam` (late columns) | `kind` (`mcq` \| `practical`), `practical_spec` (JSON: language, the exam's shared tables and test cases) |
| `student_exam` (late columns) | `id_card_status` (`verified` \| `review` \| `approved` \| `rejected`), `id_card_detail` (JSON: reasons, PRN/name/photo results, words read), `id_card_path`, `id_card_at`, `id_card_tries`; `face_ref` (256 float32 from the first calibration, identity on the server), `questions_at` (when the questions first appeared; the clock starts here), `calibration_state` (JSON: head-pose baseline and objects already in view, handed back to the vision worker after a restart) |
| `users` (late columns) | `notifications_seen_id`, `notifications_cleared_id` (Updates: read up to / cleared up to), `proctor_defaults` |
| `notification` | One Update for the sidebar: to one user (`user_id`) or to every user with a `role`; `text`, `tone` (`success` \| `danger` \| `info`), `link`, `created_at` |
| `login_throttle` | Persistent lockout counters keyed by identifier or IP (`key`, `count`, `window_start`); survive restarts |
| `activity_log` | Client-reported events (tab switches, recording attempts) and a mirror of every proctoring violation |
| `exam_calibration` | Three floats — baseline yaw, pitch, roll |
| `exam_violation` | Type, severity, message, pose numbers, `faces_detected`, `evidence_path` |

### Face tables

| Model | Purpose |
|---|---|
| `face_enrollment` | 1:1 with a user. 2–5 packed float32 128-dim descriptors (`LargeBinary`, 512 B each). `is_locked` (set on enrolment), `enrolled_by`, `reset_by`/`reset_at`, liveness score and method |
| `face_login_attempt` | Every face sign-in / exam check: identifier, distance, reason, IP, liveness outcome, spoof score, per-frame detail JSON, `stage` (`enroll` \| `login` \| `exam`) |
| `face_audit_log` | Permanent record of every enrol / reset / delete — subject, actor, actor role, reason, IP |

---

## 6. Authentication

Flask-Login, cookie sessions, `session_protection = 'strong'`.

### Password login

`POST /login` accepts one identifier matched against username, email (lower-cased), PRN or roll
ID. Passwords are `pbkdf2:sha256`. On success:

1. `is_verified == False` → OTP verification page
2. `must_change_password` → `/change-password`
3. otherwise → role dashboard

Failures are counted per identifier (`pw:<identifier>`); after **5** the identifier is locked for
**10 minutes** and the endpoint returns 429.

> `roll_id` is not unique. If two students share one, `.first()` picks one arbitrarily — prefer
> username, email or PRN.

### Sessions

Sessions are browser-session cookies (`HttpOnly`, `SameSite=Lax`, `Secure` under `--ssl`). No
"remember me" cookie is issued, so closing the browser ends the login, and
`enforce_idle_timeout` signs out a session idle for `SESSION_IDLE_MINUTES` (default 60) — the
exam page polls, so an exam in progress never looks idle. Login and logout clear the session.
This matters because lab PCs are shared between exam batches.

### Self-registration and OTP

`POST /register` **always creates a `student`** — any posted `role` is ignored. Faculty are
created only by an admin. The PRN, if supplied, must be 12 digits and unique; blank optional
fields are stored as `NULL`. The account is created unverified with a CSPRNG OTP, and
`send_otp_email(email, otp, username, role)` delivers it (printed to the console when SMTP is not
configured). Self-registered users chose their own password, so they are not forced to change it.

`POST /verify-otp` uses `User.verify_otp()`, which enforces the 600-second expiry. Wrong codes
count toward a per-email lockout (5 / 10 min). `POST /resend-otp` issues a fresh code for an
unverified account.

### First-login password flow

```mermaid
stateDiagram-v2
    [*] --> Created: faculty imports student
    Created --> Forced: password_changed = false
    Forced --> Active: new password + hint saved
    Active --> Forced: faculty resets password
    Active --> [*]
```

`POST /change-password` validates, in order: all fields present → current password correct →
confirmation matches → ≥ 6 characters → differs from current → hint rules. The hint is mandatory
for students, ≤ 255 characters, and rejected if it contains the new password. `POST
/password-hint` returns one generic 404 for "no account" and "no hint", so it cannot enumerate
users, and the client renders the hint with `textContent`.

Imported students without a password column get a **random** 10-character temporary password
(`account_service.generate_temp_password`). The generated list is written once to
`instance/credentials/<token>.csv`, bound to the importing session, and deleted when downloaded
from the banner on *Manage Students*.

A faculty reset (`/faculty/change-student-password/<id>`, students in scope only) sets a new
random temporary password, returned once in the response and shown in the modal, and clears
`password_changed`, `password_changed_at` and `password_hint`.

### Face enrolment and sign-in

Implemented in [face_service.py](../backend/services/face_service.py) and
[liveness_service.py](../backend/services/liveness_service.py); routes in
[auth.py](../backend/routes/auth.py); client in `frontend/static/js/face_liveness.js`.

**Liveness first, identity second.** Every face operation starts with `POST /face/challenge`,
which issues a single-use nonce and a random head-movement sequence (TTL 45 s, minimum 1.2 s).
The client returns one frame plus a face-api.js descriptor per step. The server then:

1. measures head yaw/pitch itself with the OpenVINO head-pose model and checks each requested
   movement (≥ 10° turn, ≥ 7° tilt) — client-reported geometry is never trusted;
2. scores every frame for presentation attacks — moiré, specular glare, print texture (LBP),
   colour gamut, device borders, plus an optional MiniFASNet model
   (`ai_models/anti-spoof-minifasnet.onnx`) when present;
3. checks temporal consistency — frames must differ (dHash), arrive with plausible spacing, and
   show one person throughout.

Only a sequence that passes liveness is ever compared against an enrolment.

**Matching** is server-side and 1:1 against the claimed account:

| Control | Value |
|---|---|
| Frontal match threshold | **0.52** euclidean |
| Turned-head frames (swap detection only) | 0.68 |
| Enrolment samples | 2–5, pairwise ≤ 0.55 (one person) |
| Descriptor validation | 128 finite floats, L2 norm 0.5–2.0 |
| Rate limit | 5 failures → 10-minute lockout per identifier |
| Enumeration | one generic message for no-user / not-enrolled / wrong face |

**Enrolment is one-shot.** It happens on the change-password page, and the record is locked as
soon as it is stored. A student cannot replace or delete it; faculty/admin can reset it via
`POST /faculty/student/<id>/reset-face` with a mandatory reason, and every change is written to
`face_audit_log`.

**Bounds.** RGB-only liveness raises the cost from "hold up a phone" to "produce a bespoke video
that satisfies a random challenge inside the time limit"; it is not proof of physical presence.
A descriptor cannot be rotated, so face sign-in never replaces the password.

---

## 7. Authorization and data isolation

Role checks are inline in each route. Faculty-to-exam access goes through two helpers in
[faculty.py](../backend/routes/faculty.py):

```python
_get_faculty_exams()          # exams this user may see
_faculty_can_access_exam(e)   # admin → yes; creator → yes;
                              # same course/department as the creator → yes
```

Isolation is therefore **per department**, not per individual faculty member. Everything
attempt-scoped — result pages and PDFs (`student._can_view_attempt`), proctoring status, review,
evidence images, force-end, staff submission, enrolment during import — goes through
`_faculty_can_access_exam`. Force-ending a single attempt additionally requires that the attempt
belongs to the exam in the URL.

Every faculty route carries `@staff_required`, and both helpers return nothing for non-staff —
students carry course/department fields too, so the department match must never be reached for
them.

Account-level actions are constrained by **target role** (only `student` accounts) and by
**scope** (`account_service.scoped_students_query`): a faculty member sees and manages students
created by their department (`users.created_by`), students who sat one of the department's exams,
and accounts with no recorded owner (pre-existing or self-registered). Out-of-scope IDs return
404. This applies to the student list, export, profile, edit, password reset, face reset/history,
deletion, exam assignment and the batch report. Admin is unrestricted.

Deletion goes through `account_service.delete_students` / `delete_faculty`, which remove or
detach every dependent row (attempts, answers, logs, violations and their evidence files, face
data) in one transaction. A faculty member who still owns exams cannot be deleted.

Student-to-exam assignment is `Exam.is_assigned`, a property that reads `current_user` directly
and splits `allowed_students` (a comma-separated ID string — cannot be indexed or joined; an
association table is the right shape at scale).

### SQL console

`/admin/sql_console` and `/admin/sql_console/run` are **admin-only**. `SELECT`, `PRAGMA` and
`WITH` run on a plain connection and return at most 1 000 rows (binary columns are summarised as
`<N bytes>`); anything else runs inside `engine.begin()`. Treat admin access as full database
access. Results are rendered with `textContent`.

---

## 8. Exam lifecycle

```mermaid
sequenceDiagram
    participant S as Student browser
    participant F as Flask
    participant D as Database

    S->>F: POST /start-exam/<id>
    F->>F: role, assignment, is_active, window, force_ended
    F->>D: find-or-create StudentExam (status=started, started_at=now)
    F-->>S: 302 /exam/<id>/take

    S->>F: GET /exam/<id>/take
    alt access key set and not yet entered
        F-->>S: exam_key.html (no questions)
        S->>F: POST /exam/<id>/verify-key
        F-->>S: {success}, page reloads
    end
    F-->>S: take_exam.html + CFG + proctor_settings

    Note over S: equipment check
    S->>F: POST /face/challenge + /face/verify-exam
    F-->>S: identity confirmed (or blocked + flagged)
    S->>F: WS join_exam, calibrationBinary
    F-->>S: calibration_result
    S->>F: POST /api/exam-begin/<se_id> (questions on screen)
    F-->>S: remaining_seconds (clock starts now)

    loop every FRAME_INTERVAL_SEC
        S->>F: WS frameBinary
        F-->>S: proctor_result
    end

    loop on each answer
        S->>F: POST /api/save-answer
    end

    S->>F: POST /submit_exam/<se_id>
    F->>F: calculate_student_score()
    F-->>S: 302 → result or dashboard
```

### Starting

Pre-created attempts (from import) are assignments, not attempts: they are not shown as
"in progress", and `/take` redirects anything not in `started` back to the dashboard, so the
clock never starts before Start and a closed or force-ended exam cannot be opened.

`/start-exam/<id>` acts only on **POST** (a GET redirects to the dashboard), so a link on another
site cannot start a student's clock. Only students may start. A new attempt requires the exam to
be active, inside its `start_time`/`end_time` window, and not force-ended; an attempt already in
`started` state can always be resumed. An attempt pre-created at import (`in_progress`) has its
`started_at` reset when the student actually starts.

### Access key

If `exam.access_key` is set, `take_exam` renders `student/exam_key.html` instead of the paper
until `session['exam_key_verified_<id>']` is set by `/verify-key` (case-insensitive compare;
5 wrong keys → 10-minute lockout). The questions are never sent to the browser before that.

### Timing

All timing goes through `exam_service.attempt_deadline()`:

```
deadline = started_at + duration + extra_seconds + paused_seconds (+ now − paused_at while paused)
```

**The clock starts when the questions appear** (`5556f1e`). Start records `started_at`, then
the page runs the setup: camera and microphone, devices, calibration and, if the exam asks for
it, the ID card. When the questions are first shown the page calls `POST /api/exam-begin/<se_id>`;
`exam_service.begin_questions()` moves `started_at` forward by the setup time, at most
`SETUP_ALLOWANCE_SEC` (15 minutes), and stores `questions_at`. Only the first call counts, so a
reload never resets the clock; beyond 15 minutes of setup the clock runs anyway, so nobody can
sit on the setup screens with the paper in the page.

Time left is computed on the server on every page load and status poll; refreshing does not
grant time and the client countdown is display only. `extend_time` (1–600 minutes,
`live_console.add_time_to_exam`) adds the minutes to `extra_seconds` of every attempt running
now, with a note on each, and moves `exam.end_time` by the same amount so the window does not cut
the extension short; students who start later get the normal duration. The live console adds
`extra_seconds` to one student. While an attempt is paused the deadline moves with the clock, so the time left is
frozen and the overdue sweep skips it.

### Answers

`/api/save-answer` accepts writes only from the student who owns the attempt, from the device
that holds it, only while it is not completed or paused, and only until the deadline + 120 s.
Question IDs not on this exam's paper are ignored. Option answers are truncated to 10
characters; written answers are stored in `answer_text`, trimmed, up to 200 (short) or 5 000
(long) characters. The same request may carry `marked: [question ids]`, the questions marked for
review, which are stored on the attempt so they survive a refresh.

### Deadlines and abandoned attempts

`exam_service.finalize_overdue_attempts()` closes any `started` attempt whose
`started_at + duration + 120 s` has passed: it is marked submitted *at its deadline* and scored
from the answers saved so far. It runs lazily on the student dashboard, faculty exam views, the
status poll and Start, and as a background task every 60 s (`start_attempt_sweeper`, started by
`app.py` and `wsgi.py`).

The status endpoint returns `remaining_seconds` computed on the server; the exam page resyncs
its countdown to it on every poll, and `extend_time` emits `time_extended` so open pages poll at
once.

### Answer durability

Every change is written to `localStorage` (`netra:answers:<attempt>`) before it is sent. On
load, local edits are re-applied over the server's copy and pushed again. Failed saves retry
with exponential backoff (2 s → 30 s) behind a visible "not saved yet" message. Cleared answers
are sent as `null` and cleared on the server. The submit form carries the full answer map, which
is saved in the same request as scoring (refused after the deadline + grace).

### Scoring

`calculate_student_score(se_id, finalize=True)` iterates **every question**, creating
`StudentAnswer` rows for unanswered ones, and sets `percentage` and `passed` against
`exam.passing_score`:

| Question | Marking |
|---|---|
| `mcq` | `.upper()` compare with `correct_answer` |
| `short` with accepted answers | automatic: case, spacing and a final full stop ignored; numbers compared as numbers (`"2.50" == "2.5"`, `"1,000" == "1000"`) |
| `short` without accepted answers, `long` | waits for a person; earns 0 until marked |
| any, `marked_at` set | the mark a person gave always wins (clamped to the question's points) |
| `scoring = 'free'` | everyone gets the points |
| `scoring = 'dropped'` | left out of score and total |

`finalize=False` re-marks without touching status or times; `rescore_exam()` uses it after a
question fix or a manual mark. `/submit_exam` is **POST-only**, scores only the first time, and
may be called by the owner or by staff with access to the exam.

### Force-end

| Action | Effect |
|---|---|
| `POST /faculty/exam/<id>/force_end` | Scores every `started` attempt, sets `exam.force_ended = True`, `status = 'ended'`, emits `exam_force_ended` to room `exam_<id>` |
| `POST /faculty/exam/<id>/force_end_student/<se_id>` | Scores that attempt and emits `student_force_ended` to room `attempt_<se_id>` |
| `POST /faculty/exam/<id>/update_access` with `is_active=true` | Clears `force_ended`, sets `status='active'`, emits `exam_reactivated` |

Clients that miss the socket event still pick it up from `/api/check-exam-status`, which reports
`force_ended` when either the exam is force-ended or the attempt is already completed.

### Results visibility

```mermaid
flowchart TD
    A[Student requests result] --> B{exam.results_published}
    B -->|false| C[Score, PDF, leaderboard<br/>all withheld]
    B -->|true| D{student_exam.is_invalidated}
    D -->|true| E[Withheld — invalidation notice]
    D -->|false| F[Score + breakdown + PDF]
    F --> G{exam.show_leaderboard}
    G -->|true| H[Leaderboard also visible]
    G -->|false| I[Leaderboard withheld]
```

The **global** toggles (`/faculty/set_results_visibility`, `/faculty/set_leaderboard` without
`exam_id`) apply to every exam the faculty can access and persist the choice to `users.default_*`
for exams created later; with `exam_id` they touch one exam. A student's own profile page also
filters out unpublished attempts. `POST /api/faculty/publish-results/<id>` publishes; it is
**refused (409) while written answers are unmarked**, so nobody's unmarked answer is published as
0, and the bulk toggle skips such exams. Evidence images are kept for
`EVIDENCE_RETENTION_DAYS` (30) after publishing, then removed by the retention sweep.

### Review

`POST /api/faculty/review-exam/<se_id>` with `{action: 'invalidate'|'accept', note}`.
Invalidation requires a note. Both record `reviewed_by` / `reviewed_at`.

### One attempt, one device

`services/attempt_device.py`. Opening the paper claims the attempt for that browser
(`device_token` in the attempt and in the browser session). A second device is refused with a
409 page while the first is active; it may take over once the first has been silent for
`DEVICE_STALE_SECONDS` (60), which covers a crashed laptop. Both events are logged as flags
(`second_device`, `device_switch`). Saves, polls and socket events from the device that no longer
holds the attempt get `{"moved": true}`, and that page stops without submitting.

### Sections, marks for review, calculator

- **Sections.** `question.section` groups the paper. Sections keep their paper order and
  shuffling happens within a section (`group_by_section`, `assign_shuffle`). The exam page gets
  `[{name, start, count}]`: a section picker, a grid grouped by section with answered counts, a
  section tag on each question, and a per-section table in the submit dialog. Results and
  analytics show scores by section.
- **Marks for review** are saved with the autosave and the local journal; the question grid
  filters All / Not answered / Marked; the submit dialog lists unanswered and marked questions
  as jump buttons.
- **Calculator** (`exam.allow_calculator`): `js/pages/exam_calculator.js`, a recursive-descent
  parser (trig in DEG/RAD and inverse, log/ln, roots, powers, n!, %, mod, π, e, Ans, ×10ˣ). It
  never uses `eval` or `Function`. Tested under node.

### Written answers and marking

Question files may carry `type` (`mcq`, `short`, `long`; also `essay`, `descriptive`,
`fill in the blank` …) and, for short answers, accepted answers in the answer column separated by
`|`. The exam page shows a text box or text area with a character count; paste stays blocked.
`/faculty/exam/<id>/marking` shows one written question at a time, unmarked answers first, with
points (0 to the question's points, step 0.25), feedback, `0` / `Full` shortcuts and "save and go
to the next unmarked". Clearing a mark returns a short answer to automatic marking. Every
touched attempt is re-marked at once. Students see their text, the accepted answers, their
points and the feedback; states `Awaiting marking` and `Part marks`.

### SQL questions

A question of type `sql` (made on `/faculty/exam/<id>/sql-question`, or uploaded in a JSON file) holds, in
`question.sql_spec` (JSON): the tables (`CREATE TABLE`), up to 8 test cases (rows as `INSERT`s;
the first is the sample students see, the rest are hidden), the correct query, and options
(row order matters, column names matter, ignore case, part marks per test case, show the
sample's expected result). Two kinds: **select** (one SELECT; its result table is compared) and
**modify** (INSERT / UPDATE / DELETE; the named tables are compared afterwards).

An answer is right when its **result** equals the correct query's on every test case, however
it is written. Values compare as SQL people expect: `2 == 2.0`, floats to 6 decimals, NULL
equals NULL. Saving runs the correct query on every case and stores the expected results
(`expected`), the sample's tables (`preview`) and a `version`; editing re-marks the exam.

In a JSON question file, an SQL question is `{"type": "sql", "question", "points", "answer"
(the correct query), "mode" ("select" / "modify"), "check_tables", options...}` with `"tables"`
and `"test_cases"` (a list of `{name, data}`; the first is the sample). A paper may give
`tables` and `test_cases` once at the top, `{"tables": ..., "test_cases": [...], "questions":
[...]}`, for every question in it. Upload and preview run each correct query on its test cases;
a failing one stops the whole file. Example: `docs/samples/sql_practical_set_1.json`.

Where things run (`backend/services/sql_judge.py`, `sql_pool.py`, `sql_worker.py`):

| | Where | Why |
|---|---|---|
| Student's Run (sample only) | the browser: `js/sql_runner.js` in a Web Worker with sql.js (SQLite 3 in WebAssembly, `static/vendor/sql.js`, 700 KB), stopped after 3 s | no server load, instant |
| Marks (every test case) | the server, at submit, in `NETRA_SQL_WORKERS` (default 2) worker processes | a browser can be tampered with; hidden cases never leave the server |
| Teacher's Run / Mark this answer / Save | the server, same workers | same checker that marks |

Each server run is a new in-memory SQLite database with a 2 s limit per query, size limits
(values 1 MB, 64 MB of rows, 2000 result rows) and an authorizer: select questions may only
read; modify questions may change rows; nobody may ATTACH, PRAGMA, load extensions or change
the schema. Workers cap their own memory (`NETRA_SQL_MEMORY_MB`, 512) and talk JSON, not
pickle. A query that times out is not run again on the other cases. The exam page receives
only `student_view()`: schema, sample rows, the sample's expected result (column headers
neutral unless names matter) and the number of hidden cases; never the hidden rows or the
correct query. Each answer's per-case result is kept in `student_answer.auto_detail`; a mark a
teacher gives on the marking page overrules it. If the checker is down at submit, the answer
waits (counted as "to mark") and is marked on the next re-mark.

### Python questions

Type `python` (`Question.CODE_KINDS` with `sql`; spec in `question.sql_spec`). The teacher writes
test **inputs** (stdin; the first is the sample, the rest hidden, up to 10), the correct program,
optional starter code and options (ignore case, ignore extra spaces, part marks, show the sample's
expected output). Saving runs the correct program on every input and stores the outputs. A student
passes a case when the output matches; trailing spaces and blank lines at the end never matter.

| | Where | How |
|---|---|---|
| Student's Run (sample only) | the browser: `js/py_runner.js`, a Web Worker with Pyodide 0.26.4 (CPython 3.12, `static/vendor/pyodide`, 14 MB) | loaded during the pre-exam check (~2.5 s); fresh namespace per run; `input()` reads the sample; stopped after 4 s |
| Marks, teacher's Check | the server: `services/py_judge.py` | one sandbox per test case |

**The sandbox:** `bwrap` (bubblewrap, already on Ubuntu 24.04) with every namespace unshared (no
network at all, own PIDs), `/usr` read-only, the project, `/home` and `/etc` invisible, an empty
`/work`; rlimits for CPU (3 s), memory (256 MB), file size (1 MB), open files; a wall-clock kill of
the whole process group; output capped at 64 000 characters; and inside Python an audit hook that
refuses `os.fork`/`system`/`exec`/`spawn`, `subprocess`, sockets and `ctypes` (the machine cannot cap
processes per sandbox, so a fork bomb must not start). At most 4 sandboxes run at once
(`NETRA_PY_PARALLEL`). A program that times out is not run on the other cases. Measured: ~20 ms per
run; all attacks in `tests/test_python_questions.py` refused.

Editor: `/faculty/exam/<id>/python-question[/<qid>]` (4 steps: question, test inputs, correct
program, check & save), `POST /api/faculty/python/check`. Practical exams in Python have no Database
tab. Marking, results and the marking page use the same per-test-case detail as SQL.

### Practical exams

A separate area for hands-on exams (`backend/routes/practical.py`, sidebar "Practical exams"),
apart from the MCQ pages. `exam.kind = 'practical'`; `exam.practical_spec` holds the language
(SQL or Python, chosen on the create form) and, for SQL, the exam's shared database (tables + test cases).

| Page | What |
|---|---|
| `/faculty/practical` | the teacher's practical exams as cards: status (draft, open, closed, ended), questions, points, attempts |
| `/faculty/practical/new` | short form: title, language, instructions, timing, pass mark, proctoring preset (Standard / Strict / Light). Created closed, with an access key |
| `/faculty/practical/<id>` | workspace, three tabs: **Database** (tables, test cases, Check with a preview per case, Save), **Questions** (cards; add/edit opens the SQL or Python question editor), **Students & publish** (timing, preset, all students or chosen batches, open/closed switch, access key, delete). A Python practical has no Database tab |

New questions use the exam's database (`sql_spec.shared`); the server always takes the saved
database for them, never the page's copy, and the editor shows "Uses this exam's database" with an
option to give one question its own tables. Saving the database re-checks every shared question's
correct answer on the new data first and saves nothing if one fails; otherwise they all move onto
it and the exam is re-marked. The MCQ exam page redirects practical exams to the workspace; live
console, analytics and marking are shared.

### ID card at the start

Per exam (`proctor_settings.id_card_check`, the *ID card at the start* switch; on in the practical
*Strict* preset). In the pre-exam check the student holds their college ID card next to their face;
after a 3 s countdown one frame (native camera resolution, JPEG) goes to
`POST /api/exam/<attempt>/id-card` and is read in a vision worker (`services/id_card.py`, op
`id_card`):

| Step | Model (Open Model Zoo, `scripts/download_models.py --id-card`) | Notes |
|---|---|---|
| Find words | `horizontal-text-detection-0001` (704×704) | ~50 ms |
| Read words | `text-recognition-0014` (32×128 grey, CTC, 37 symbols: blank, digits **1–9 then 0**, a–z) | stretched word crops |
| PRN | — | ≤ 2 wrong digits of 12; neighbouring words joined; lookalikes (s→5, o→0, l→1 …) in mostly-digit words |
| Name | — | share of name parts found, one letter off allowed |
| Photo vs face | `face-detection-adas-0001` + `face-reidentification-retail-0095` (256-d, cosine) | live face = largest; card photo = the other face nearest the card's text |

**Verified** needs the PRN and the photo: similarity ≥ 0.6, or 0.3–0.6 with the name matching.
Everything else is **review**, with reasons; nobody is turned away. Proceed waits only until the card
was shown once; 3 tries. The photo is stored with the evidence (`student_exam.id_card_path`, deleted
with it). The live console tile shows **ID ✓ / ID ? / ID ✗**; the dialog shows the photo and reasons,
**Approve** or **Reject** (`id_approve` / `id_reject`); rejecting adds a high `id_card_rejected` flag
(identity case, integrity) with the photo as evidence. Staff photo route:
`GET /faculty/attempt/<id>/id-card.jpg` (scoped, `no-store`). Face similarity measured on rehearsal
frames: same student 0.46–0.77, different students mostly ~0.2 (so it only advises).

### Question reports

During the exam a student can report a question (reason + optional note;
`POST /api/report-question`, one per question per attempt, editable, withdrawable). Analytics
lists reported questions with the options, current key, reasons and notes, and four fixes via
`POST /faculty/exam/<id>/question/<qid>/fix`: **set the answer**, **give everyone the mark**
(`scoring='free'`), **drop the question** (`scoring='dropped'`), **dismiss**. Any fix re-marks
every finished attempt. Open reports show on the analytics banner and the dashboard to-do list.

### Deleted exams and retention

Deleting an exam first writes the whole exam (questions, attempts, answers, flags, activity,
calibration, question reports) to `instance/deleted_exams/exam-<id>-<stamp>.json`; if that fails
nothing is deleted. Admins restore from *All exams → Recently deleted* for
`DELETED_EXAM_RETENTION_DAYS` (30): ids are remapped, including the JSON in `question_order`,
`option_mapping` and `marked_questions`; attempts by students who no longer exist are skipped.
`retention.start_sweeper` runs every 6 h and removes expired evidence and archives.

---

## 9. The proctoring pipeline

![Proctoring pipeline](diagrams/proctoring-pipeline.svg)

### Client capture

**Before the paper** the page shows the pre-exam check on one screen in three columns
(`f00c9e3`): 1 camera and microphone, 2 device and connection, 3 identity and exam monitoring
(face check, calibration and, when the exam asks for it, the ID card). On a phone the columns
stack and each card takes its full height. Then a plain instruction sheet with a **consent
checkbox**: *Begin* stays disabled until it is ticked, and the consent is written to the activity
log (`consent`). The clock starts when the questions appear (§8 *Timing*).

```javascript
const FRAME_W = 640, FRAME_H = 480;
S.sendFrame = () => {
    ctx.drawImage(vid, 0, 0, FRAME_W, FRAME_H);
    Promise.all([
        new Promise(res => cvs.toBlob(b => res(b ? b.arrayBuffer() : null), 'image/jpeg', 0.7)),
        faceFingerprint(cvs)
    ]).then(([buf, face]) => {
        const msg = { studentExamId: CFG.seId, frame: buf };
        if (face) msg.face = face;                     // identity fingerprint, see §9
        S.socket.emit('frameBinary', msg);
    });
    S._frameT = setTimeout(S.sendFrame, S.frameDelay + 3000);   // fallback only
};
socket.on('proctor_result', d => {
    // the server says when it wants the next frame, counted from this reply
    S.frameDelay = clamp(d.next_ms, 1000, 20000);
    clearTimeout(S._frameT); S._frameT = setTimeout(S.sendFrame, S.frameDelay);
});
```

Binary `ArrayBuffer` over the WebSocket — no base64 overhead. Frames are 640×480 (a held phone
scored 0.33 at 320×240, below every threshold). The
loop only runs when `CFG.proctor.camera_enabled !== false` and pauses while staff have paused
the attempt. A busy server asks for frames less often (`next_ms`), so the page never uploads
frames that would only be thrown away.

### Server handling

[exam.py](../backend/routes/exam.py) `handle_frame_binary`:

1. `_owned_active_attempt(studentExamId)` — authenticated, owns the attempt, holds the device,
   not completed; anything else is dropped silently
2. pacing **before** decoding: `vision_pool.frame_interval()` is the per-student interval the
   workers can sustain (4 s, stretched up to 15 s for a full hall). A frame that is more than 15%
   early gets `{skipped, next_ms}` and is never decoded
3. a live-console snapshot is taken if one is due (decoded only then); a paused attempt stops here
4. the handler commits its DB session (holding no connection while it waits), then
   `vision_pool.check_frame(cfg, jpeg)` sends the frame to the student's vision worker and waits
   cooperatively. Each student always uses the same worker, which keeps their calibration and
   warning history. A student has one frame in flight; a frame that waited longer than
   `NETRA_MAX_FRAME_AGE` (3 s) in the worker's queue is skipped, not judged late
5. on `WARNING`/`TERMINATE`: increment `total_violations`, `log_proctor_event(…, evidence_path)`
   (writes `exam_violation` + `activity_log`), emit `proctor_result` with `violation`,
   `total_violations`, `terminated` and `next_ms`; otherwise `{success, faces, next_ms}`.
   `TERMINATE` also sets `proctoring_status='terminated'` and the client auto-submits

Every frame gets exactly one reply. The pool logs a one-line summary each minute (students
active, interval, analysis ms, judged / stale / dropped).

### The detectors

`OpenVINOProctor.check_frame()` in
[openvino_vision.py](../backend/services/proctor_vision/openvino_vision.py):

| Detector | Mechanism | Trigger | Measured cost |
|---|---|---|---|
| **Face presence** | `face-detection-adas-0001`, Haar fallback | 0 faces beyond `no_face_timeout_sec` | ~15 ms |
| **Multiple faces** | same detector, count > 1 | immediate | included above |
| **Head pose** | `head-pose-estimation-adas-0001` | \|Δyaw\| or \|Δpitch\| over threshold, sustained for `deviation_min_duration` | ~0.7 ms |
| **Phone / book** | YOLOX-Nano ONNX via OpenVINO (or YOLOX-Tiny, or YOLOv4-tiny via OpenCV), shared by all students | COCO class 67 (cell phone) or 73 (book) above the sensitivity threshold, **in 2 of the last 3 checks** | ~6 ms |
| **Talking** | speech features from the browser, judged in `voice_judge.py` (below) | 3 of the last 5 two-second windows are speech | — |

Compiled models are cached module-wide by `(path, device)` and shared by every attempt in a
process — the first instance pays ~214 ms to compile, later ones ~0 ms. Only `ProctorState` is
per-student. If a requested detector cannot load, `_report_degraded_features()` prints a banner,
and the *New exam* form says when no phone model is installed.

**Phone / book detection** (`proctor_vision/object_detector.py`). YOLOX input is letterboxed to
416×416 with grey (114) padding, BGR, 0–255; the raw `[3549, 85]` output is decoded on the
stride-8/16/32 grids, scored as objectness × class, and filtered with NMS. Watched: phone, book,
and laptop/tablet (a second device; a laptop needs 0.6 and always 2 of 3, because the back of a
lab cubicle panel scored 0.45). Keyboards, mice and monitors are not watched: in a lab they are
on every desk. The score thresholds are 0.35 / 0.30 / 0.25 for low / medium / high (phones held
up to a webcam scored 0.40–0.65 in the December rehearsal). When the whole frame shows nothing,
the middle of the frame (where hands and a held phone are) is looked at again zoomed in (~7 ms).
**A clear phone or book (≥ 0.5) is flagged on its first sighting**; a weaker one needs 2 of the
last 3 checks, and the server asks for the next frame after 1 s instead of 3 s
(`exam.QUICK_FRAME_SEC`), so it is confirmed or cleared quickly. Object detection is on by default
for new exams. The check runs on **every** frame, before face detection, because a
phone held up usually hides the face; when one frame shows several problems the most serious is
reported (another person, then phone/book, then no face, then looking away). At **calibration**
anything phone- or book-like already in view (scored with a low bar, 0.15) is remembered as
background and later detections in the same place are ignored — a PC tower with lit RGB fans was
the one real false alarm in hall photos — and the teacher gets an `object_at_start` note that does
not affect the integrity score. **One flag per place:** something that has not moved since it was
flagged is not flagged again; a phone that moves is. The evidence image has the box drawn on it. Fetch the model with `scripts/download_models.py` (SHA-256 checked). On 211 real
exam-hall frames from 42 students it raised no flag at low or medium; a calculator, gamepad and
headphones were never a phone. On the 86 real frames of the December rehearsal every visible
phone was found, with no false alarms (`b958043`).

**Talking detection** (`js/pages/exam_voice.js` + `services/voice_judge.py`). No audio leaves the
computer. Every 100 ms the browser takes the spectrum and computes level, the share of power in
the speech band (300–3400 Hz) and spectral flatness; every 2 s it sends four numbers: `voiced`
(share of frames that look like speech and stand ≥ 8 dB above the room's floor, the 20th
percentile of the last 30 s), `mod` (loudness standard deviation; syllables rise and fall, fans do
not), `snr` and `peak`. The server calls a window speech when `voiced`, `mod` and `snr` pass the
sensitivity (low 0.40 / 5 dB / 12 dB … high 0.20 / 3 / 8) and flags `voice_detected` when 3 of the
last 5 windows are speech, then not again for 60 s. The flag's evidence is the student's current
camera snapshot. Calibrated with synthetic sound (`tests/js/voice_sim.js`): speech scores
voiced ≈ 0.6, a loud fan, mains hum, a clap and a quiet room score 0.

### Sensitivity presets

| | yaw | pitch | face conf | object conf |
|---|---|---|---|---|
| **low** | 50.0° | 45.0° | 0.50 | 0.70 |
| **medium** | 30.0° | 25.0° | 0.35 | 0.55 |
| **high** | 12.0° | 12.0° | 0.10 | 0.10 |

`exam_builder.SENSITIVITY_PRESETS` also sets the timing defaults per level (no-face timeout,
warning cooldown, minimum deviation duration: 8/5/2 s for low/medium/high).

### Baseline adaptation, cooldowns, escalation

When the head is inside tolerance the baseline drifts toward the current pose (α = 0.05 for the
first ~25 frames, 0.02 afterwards). A warning must pass both a **global** cooldown and a
**per-type** cooldown, so a stream of `looking_away` cannot mask `multiple_faces`. Each warning
increments `warning_count`; at `max_warnings` (default 25) the engine returns `TERMINATE`.
Message copy is deliberately non-accusatory (`"Gentle reminder (3/25): Please face the screen"`).

### Evidence capture

On a warning, `_capture_evidence()` annotates the frame and writes:

```
frontend/static/violations/<Exam_Title>_<YYYY-MM-DD_HH-MM>/<PRN>/<session>_<type>_<ts>_<uid>.jpg
```

The path is stored on the `exam_violation` row. Staff fetch images through
`GET /faculty/violation/<id>/evidence`, which checks exam access and resolves the stored path
**inside** the violations directory only; direct `/static/violations/…` URLs return 403 to
everyone except staff.

### Identity during the exam

Before the paper opens, `/face/verify-exam` runs the full liveness + 1:1 match against the
student's enrolment; a mismatch blocks the start and records a `face_mismatch_at_start` violation.
During the exam the check runs on **every camera frame** (`services/identity_watch.py`): the page
computes the face descriptor of the frame it is about to send and attaches it to the
`frameBinary` message (512 bytes); the server compares it in memory with the registered samples
(cached per student for 5 minutes) at the swap threshold (0.68). It flags `face_mismatch`, with
the frame as evidence, when **2 of the last 3** fingerprints mismatch, so a stand-in is caught
in two checks (6–9 s, where it used to take two 45 s polls). A frame without one clear face
(score ≥ 0.6) carries no fingerprint and counts neither way, so a hand or a phone over the face
is never a "different person". After a flag the next needs a fresh 2 of 3 and 30 s.
`/face/exam-check` remains for older pages. Descriptors are compared, never stored.

**On the server too (Dec 2026).** The browser's descriptor could be faked by someone who edits
the page, so the vision worker also checks the face itself, from the frame it already decodes
(`proctor_vision/openvino_vision.py`, `_identity_check`). At the **first calibration** the face is
turned into 256 numbers by `face-reidentification-retail-0095` and stored in
`student_exam.face_ref` (1 KB; sent with the worker config, so it survives a restart). Every 4 s,
when exactly one face is near the camera and it is at least 60 px wide, the frame's face is
compared (cosine) with the reference and up to 5 later clear matches (≥ 0.6, kept for changing
light). Below 0.3 against all of them is a mismatch; **3 of the last 4** flag `face_mismatch`
(severity high, frame as evidence), about 12–16 s after a swap, then not again for 30 s. A later
calibration (page reloaded, another device) is compared with the stored face and flagged at once
below 0.3. Browser and server share the 30 s quiet time, so one swap is reported once. Measured
on rehearsal pictures of 19 students: no false flag on their own pictures; 290 of 342 simulated
swaps caught within 6 checks. Cost: ~2 ms per check on the worker.

At enrolment the frontal capture must show the **whole face**: the box at least 2% inside every
edge, at least 15% of the frame wide, and not tall and narrow (width/height ≥ 0.55, a half-hidden
face). The page refuses to capture a partial face and says why; the server checks the frontal
frame again (`face_service.full_face_problem`) and answers with the same plain instruction.

### Evidence retention

Evidence photos are kept for `EVIDENCE_RETENTION_DAYS` (default 30) after results are published,
so a dispute raised after results still has evidence, then deleted by the retention sweep.
Faculty can delete single images at any time from the review dialog.

### Integrity score

`services/integrity.py` gives every attempt a score from 0 to 100 and a band — **High** (≥ 80),
**Medium** (≥ 50), **Low** — from data already stored. Each signal has a weight (the most it can
take off) and a pace; its penalty saturates:

```
penalty_i = weight_i × (1 − e^(−count_i / pace_i))        score = 100 − Σ penalty_i − 20·[auto-ended]
```

| Signal | Weight | Pace |
|---|---|---|
| face did not match the registered student | 60 | 1 |
| another person in view | 45 | 2 |
| phone or book in view | 45 | 1.5 |
| opened on a second device | 35 | 1 |
| left the exam window (tab switches) | 35 | 3 |
| developer tools opened | 30 | 1 |
| no face in view | 30 | 3 |
| other / unexplained flag | 30 | 3 |
| looked away | 25 | 4 |
| talking picked up by the microphone | 25 | 3 |
| copy, paste or blocked shortcut | 15 | 3 |
| moved to another device | 10 | 2 |

One face mismatch costs a lot; one glance costs little; fifty glances never cost more than the
weight. Flags the attempt counts but has no row for still count as "other". It is computed in two
grouped queries for any number of attempts and never stored, so it always reflects the current
evidence. Analytics sorts by it and explains each deduction in the review dialog; the dashboard's
"flagged for review" means Medium or Low and not yet reviewed. It is a triage aid, never a
verdict.

### Rules per case and the auto-submit limit

`services/proctor_rules.py`. Each case can be watched or not and, separately, counted toward the
automatic submit: face not visible, another person, different person, looking away, phone or book,
talking, developer tools, copy/paste/shortcuts, second screen, external device. Screens and
devices have **Allow** switches (`allow_multi_screen`, `allow_external_devices`): allowed means
not blocked before the exam and not recorded during it.

| Limit | Range | Default | Off |
|---|---|---|---|
| Warnings before auto-submit (`max_warnings`, `warning_limit_on`) | 1–100 | 25 | flags are kept, the exam never ends for them |
| Tab switches before auto-submit (`max_tab_switches`, `tab_limit_on`) | 1–20 | 5 | switches are kept and counted |

Out-of-range values are refused (form and server), never silently changed. The **server** decides:
after every stored flag `after_flag()` counts the attempt's flags of the ticked cases and marks
the attempt terminated at the limit; the reply carries `counted`, `limit`, `terminated` and the
page submits. The vision worker no longer ends exams itself. A faculty can save the whole block
as **their default** for new exams (`users.proctor_defaults`, `POST/DELETE
/api/faculty/proctor-defaults`); *Reset to standard* clears it.

Cooldowns are per case only: a "no face" warning no longer holds back a phone or another person
(those wait at most 8 s between warnings). Detection strength now really sets the timings
(the presets used to be hidden by fixed defaults).

### Live console

`/faculty/exam/<id>/live` (`services/live_console.py`, `js/pages/live_console.js`) shows one tile
per student writing with a snapshot, online state (contact in the last 30 s, from heartbeats and
device touches), time left, answered, flags, tab switches, integrity and last flag; students
needing attention first.

Updates are **pushed**: the page joins the Socket.IO room `live_<exam id>` (`join_live`, staff
with access to the exam only). A new snapshot (`live_thumb`) replaces that tile's image at once;
a flag, tab switch or browser event (`live_changed`) makes the page refresh the feed at once (at
most once a second for a whole hall). It still polls every 5 s for clocks and presence; the feed
takes about 80 ms for 300 students. Snapshots are the newest frame shrunk to 240 px, made by
the vision worker from the frame it is already decoding (no image work in the web process),
kept **in memory only**, one per student, every `LIVE_THUMB_SECONDS` (3), never written to disk,
dropped when the attempt ends. **Flags** on a tile opens that student's full timeline (below).

Actions per student (`POST /api/faculty/attempt/<se_id>/action`): `message`, `pause` (with a
reason), `resume`, `time` (+minutes), `end`. For everyone (`POST /api/faculty/exam/<id>/broadcast`):
`message`, `pause`, `resume`. Messages are stored as `activity_log` rows (`staff_message`) and
pushed over the socket; the status poll returns any the page missed (`?after=<id>`), and the page
remembers which it showed. A paused page shows a full-screen notice; its clock, saving and flags
stop.

### Everything flagged, for staff

`services/attempt_events.py` joins camera and identity flags (`exam_violation`, with evidence)
and browser and staff events (`activity_log`: tab switches, developer tools, copy and paste,
blocked shortcuts, second screen, external device, messages, pauses) into one timeline, newest
first, with a count per kind; the `proctor_*` copies are left out so nothing appears twice.
`GET /api/proctor/status/<se_id>` returns it (`events`, `counts`, `flag_total`); the analytics
review dialog and the live console's **Flags** dialog show it (`js/attempt_events.js`), flags by
default or everything.

### Browser-side guards

Independent of the camera: `visibilitychange` tab counting (the server only lets the count go
up), fullscreen enforcement, copy/paste and context-menu blocking, `getDisplayMedia` interception
with a black overlay, and device enumeration for external monitors, virtual cameras and audio
devices.

---

## 10. Socket.IO event contract

Configured in [socket_io.py](../backend/socket_io.py): `async_mode='eventlet'`,
`ping_timeout=60`, `ping_interval=25`, `max_http_buffer_size=10_000_000`.
`cors_allowed_origins` is **same-origin only** unless `SOCKETIO_CORS_ORIGINS` lists extra
origins. Behind a proxy, `X-Forwarded-Proto`/`X-Forwarded-Host` are honoured when comparing
origins (the provided nginx config sets them).

Every client→server handler resolves `studentExamId` through `_owned_active_attempt()` and
ignores the event unless the logged-in user owns an uncompleted attempt.

### Client → server

| Event | Payload | Handler |
|---|---|---|
| `join_exam` | `{exam_id, student_exam_id}` | joins rooms `exam_<exam_id>` and `attempt_<se_id>` |
| `calibrationBinary` | `{studentExamId, frame}` | sent to the student's vision worker: one face → `calibrate([frame] * 5)`, sets `calibration_completed` |
| `frameBinary` | `{studentExamId, frame, face?}` | the pipeline in §9; `face` = 512-byte descriptor for the identity check |
| `join_live` | `{exam_id}` | staff only: joins `live_<exam_id>` for live-console pushes |
| `heartbeat` | `{studentExamId}` | records liveness in `_heartbeat_registry` (live console "online") |
| `audioLevel` | `{studentExamId, voiced, mod, snr, peak}` | speech features every 2 s → `voice_judge` (only when the exam has voice detection on) |

### Server → client

| Event | Payload | Sent to |
|---|---|---|
| `calibration_result` | `{success, message}` | caller |
| `proctor_result` | `{success, message?, violation?, total_violations?, counted?, limit?, terminated?, faces?, identity?, skipped?, next_ms}` — one per frame (plus one for an identity flag) | caller |
| `live_joined` | `{exam_id}` | caller (staff) |
| `live_thumb` | `{id, at}` — a new snapshot | room `live_<exam_id>` |
| `live_changed` | `{id, what}` — a flag or browser event | room `live_<exam_id>` |
| `attempt_paused` | `{student_exam_id, reason}` | room `attempt_<se_id>` |
| `attempt_resumed` | `{student_exam_id, remaining_seconds}` | room `attempt_<se_id>` |
| `staff_message` | `{id, text, from, at}` | room `attempt_<se_id>` |
| `time_extended` | `{exam_id}` or `{student_exam_id, minutes}` | room `exam_<id>` or `attempt_<se_id>` |
| `heartbeat_ack` | `{timestamp}` | caller |
| `exam_force_ended` | `{exam_id}` | room `exam_<id>` |
| `student_force_ended` | `{student_exam_id}` | room `attempt_<se_id>` |
| `exam_reactivated` | `{exam_id}` | room `exam_<id>` |

---

## 11. HTTP API surface

All routes except `/`, `/login`, `/register`, OTP, `/password-hint`, the public face sign-in
endpoints and `/health` require login.

### Health — [routes/\_\_init\_\_.py](../backend/routes/__init__.py)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | `{"status": "ok" \| "busy"}` for anyone; the full snapshot (`services/health.py`: vision workers, waiting frames, check interval, load, memory, disk, open files, active students, last backup, and the busy reason) for an admin or a request from the server itself (`127.0.0.1` / `::1`). Always 200 |

### Auth — [auth.py](../backend/routes/auth.py)

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | landing page or role redirect |
| GET/POST | `/register` | self-registration (student only) + OTP |
| GET/POST | `/verify-otp` | OTP confirmation (throttled) |
| POST | `/resend-otp` | new OTP for an unverified account |
| GET/POST | `/login` | username / email / PRN (throttled; roll ID no longer accepted) |
| POST | `/logout` | sign out (GET only redirects home, so a link cannot sign you out) |
| GET/POST | `/change-password` | forced for first-login students |
| POST | `/password-hint` | hint lookup, non-enumerating; 3 per account and 20 per IP per 10 min |
| GET | `/check-password-status` | JSON |
| GET | `/api/notifications` | Updates for this user: list and unread count (`no-store`) |
| POST | `/api/notifications/seen` | mark Updates read |
| POST | `/api/notifications/clear` | Clear all, for this user only |
| POST | `/face/challenge` | liveness challenge (`login` public; `enroll`/`exam` signed-in) |
| POST | `/face/enroll` | one-shot enrolment after liveness |
| GET | `/face/status` | own enrolment state |
| POST | `/face/delete` | refused once locked; staff use reset instead |
| POST | `/face/available` | does this identifier have a face? (non-enumerating) |
| POST | `/face/login` | liveness → 1:1 match → sign in |
| POST | `/face/verify-exam` | pre-exam liveness + identity gate |
| POST | `/face/exam-check` | in-exam descriptor comparison |

### Student — [student.py](../backend/routes/student.py)

| Method | Path | Purpose |
|---|---|---|
| GET | `/student/dashboard` | exams, published results, stats |
| GET | `/student/exam/<se_id>/result` | owner (published, not invalidated) or staff with exam access |
| GET | `/student/exam/<se_id>/download-pdf` | same rule |
| GET | `/student/<id>/profile` | own profile (published attempts only) or staff |
| GET | `/global_leaderboard` | students: exams with leaderboard + results on; staff: all |

### Exam runtime — [exam.py](../backend/routes/exam.py)

| Method | Path | Purpose |
|---|---|---|
| POST | `/start-exam/<exam_id>` | open or resume an attempt (GET redirects) |
| GET | `/exam/<exam_id>/take` | key gate or the runtime page |
| POST | `/api/exam-begin/<se_id>` | the questions are on screen: start the clock (once; setup up to 15 min not counted), returns `remaining_seconds` |
| POST | `/api/exam/<se_id>/id-card` | one ID-card picture (base64 JPEG ≤ 2 MB, 3 tries), read in a vision worker |
| POST | `/exam/<exam_id>/verify-key` | access key (throttled) |
| POST | `/api/save-answer` | autosave of answers and marks for review (owner, current device, in time, not paused or submitted) |
| POST | `/api/report-question` | report a question as wrong (reason, note); empty reason withdraws |
| POST | `/submit_exam/<se_id>` | score and finalise |
| POST | `/api/update-tabcount/<se_id>` | monotonic tab-switch count |
| POST | `/api/log-activity/<se_id>` | client event log |
| GET | `/api/check-exam-status/<se_id>` | force-end, remaining time, pause state, staff messages since `?after=` |

### Faculty — [faculty.py](../backend/routes/faculty.py)

*Exams* — `GET /faculty/dashboard` · `GET|POST /faculty/exam/create` ·
`POST /api/faculty/batch-create-exams` · `GET /faculty/exam/<id>` ·
`GET /faculty/exam/<id>/analytics` · `POST /faculty/exam/<id>/delete` ·
`POST|DELETE /api/faculty/proctor-defaults` (save / clear this teacher's default proctoring rules) ·
`GET|POST /faculty/exam/<id>/upload` · `POST /faculty/exam/<id>/preview_questions`

*Question splitter* — `GET /faculty/split-questions` · `POST /faculty/split-questions/preview` ·
`POST /faculty/split-questions/download` (ZIP of CSV or JSON sets)

*Live console* — `GET /faculty/exam/<id>/live` · `GET /api/faculty/exam/<id>/live` ·
`GET /faculty/attempt/<se_id>/snapshot.jpg` · `POST /api/faculty/attempt/<se_id>/action`
(`message`, `pause`, `resume`, `time`, `end`, `release` — Move to another computer, `id_approve`,
`id_reject`) · `POST /api/faculty/exam/<id>/broadcast` · `GET /faculty/attempt/<se_id>/id-card.jpg`

*Marking and question fixes* — `GET|POST /faculty/exam/<id>/marking` ·
`POST /faculty/exam/<id>/question/<qid>/fix`

*Live control* — `POST /faculty/exam/<id>/force_end` ·
`POST /faculty/exam/<id>/force_end_student/<se_id>` · `POST /faculty/exam/<id>/extend_time` ·
`POST /faculty/exam/<id>/generate_key` · `POST /faculty/exam/<id>/clear_key` ·
`POST /faculty/exam/<id>/update_access`

*Visibility* — `GET /faculty/visibility-state` · `POST /faculty/set_leaderboard` ·
`POST /faculty/set_results_visibility` · `POST /api/faculty/publish-results/<exam_id>`

*Review and evidence* — `GET /api/proctor/status/<se_id>` ·
`POST /api/faculty/review-exam/<se_id>` · `GET /faculty/violation/<id>/evidence` ·
`DELETE|POST /api/faculty/violation/<id>/evidence`

*Students* — `GET /faculty/students` · `POST /faculty/import_students` ·
`GET /faculty/export_students` · `GET /faculty/download_template` ·
`GET|POST /faculty/student/<id>/edit` · `GET /faculty/student/<id>/profile` ·
`POST /faculty/delete_student/<id>` · `POST /faculty/delete_students` ·
`POST /faculty/change-student-password/<id>` · `POST /faculty/student/<id>/reset-face` ·
`GET /faculty/student/<id>/face-history`

*Reports* — `GET /faculty/student_report` · `POST /faculty/student_report/pdf` (returns
`{pdf_b64, filename}`, built from the same rows as the page; hand edits are flagged "(edited)")

*Credentials* — `GET /faculty/credentials/<token>` (one-time download of temporary passwords
from the last import, bound to the importing session)

### Admin — [admin.py](../backend/routes/admin.py)

`GET /admin/dashboard` · `GET /admin/manage-faculty` · `POST /admin/create-faculty` ·
`POST /admin/faculty/<id>/reset-password` (new temporary password, shown once) ·
`POST /admin/delete-faculty/<id>` · `GET /admin/students` (search, batch, department filters) ·
`GET /admin/all-exams` · `POST /admin/deleted-exams/<name>/restore` ·
`GET /admin/sql_console` · `POST /admin/sql_console/run`

### Bulk import formats

Student and question import accept **CSV, XLSX/XLS and JSON**. CSV falls back from `utf-8` to
`utf-8-sig` (Excel BOM). Excel is read with `dtype=str` so PRNs are not coerced to floats. JSON
must be a top-level array. Question columns are matched tolerantly
(`question`/`question_text`/`text`, `option_a`/`a`/`option1`, `correct_answer`/`answer`, …).
Optional question columns: `section` (also `topic`, `part`), `type` (`mcq`, `short`, `long`),
and for short answers accepted answers in the answer column separated by `|`.
Sample files are in [docs/samples/](samples/).

---

### SQL questions and practical exams — [sql_questions.py](../backend/routes/sql_questions.py), [practical.py](../backend/routes/practical.py)

| Method | Path | Purpose |
|---|---|---|
| GET | `/faculty/exam/<id>/sql-question[/<qid>]` | the 4-step SQL question editor |
| POST | `/api/faculty/exam/<id>/sql-question[/<qid>]` | save: runs the correct query on every test case, stores expected results, re-marks if changed |
| POST | `/api/faculty/exam/<id>/sql-question/<qid>/delete` | only before anyone answered |
| POST | `/api/faculty/sql/check` | run the correct query (and a trial answer) on every case |
| GET | `/faculty/practical`, `/faculty/practical/new`, `/faculty/practical/<id>?tab=` | list, create, workspace |
| POST | `/api/faculty/practical/<id>/database` | check (and with `save`, store) the shared database; all-or-nothing for shared questions |
| POST | `/api/faculty/practical/<id>/settings` | timing, preset, who can sit, open/closed |
| POST | `/faculty/exam/<id>/extend_time` | extra time for every running attempt (form or JSON); moves `end_time` too |
| GET | `/faculty/exam/<id>/python-question[/<qid>]` | the 4-step Python question editor |
| POST | `/api/faculty/exam/<id>/python-question[/<qid>]`, `.../delete` | save (runs the correct program in the sandbox) / delete before anyone answered |
| POST | `/api/faculty/python/check` | run the correct program (and a trial answer) on every input |
| GET | `/faculty/attempt/<attempt>/id-card.jpg` | staff of the exam: the ID-card photo (`no-store`) |
| POST | `/api/faculty/attempt/<attempt>/action` | also `id_approve` / `id_reject` |

---

## 12. Security model

| Threat | Control |
|---|---|
| Forged session cookies | No hard-coded secret; random per-installation key or `SECRET_KEY` |
| Cross-site request forgery | Per-session token on every POST/PUT/PATCH/DELETE (`backend/security.py`), added automatically to fetch and forms by `partials/csrf.html` |
| Shared lab PCs | No remember-me cookie; session ends with the browser or after `SESSION_IDLE_MINUTES` idle |
| Remote code execution via debugger | Debug off by default; when on, bound to 127.0.0.1 only |
| Students acting as staff | `@staff_required` on every faculty route; access helpers reject non-staff |
| Predictable first-login passwords | Random per-student temporary passwords on import and reset |
| Clickjacking / MIME sniffing | `X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`, `nosniff`, `Referrer-Policy: same-origin` |
| Privilege escalation via signup | `/register` creates students only |
| Staff account takeover by faculty | Edit / password reset / delete restricted to `role == 'student'`; edit rejects duplicate emails |
| Password / OTP / access-key / face guessing | Per-identifier 5-failure, 10-minute lockouts, stored in `login_throttle` so a restart does not reset them |
| Password-hint harvesting | Hint lookups throttled per account and per IP, and logged |
| Sign-out by a cross-site link | `/logout` is POST-only |
| One attempt on two machines | Device claim per attempt; a second device is refused and flagged |
| Calculator input running code | Own expression parser; no `eval` / `Function` |
| Snapshot leakage | Live snapshots in memory only, staff-scoped route, `no-store` |
| Answer key leakage through the marking UI | Marking, question fixes and reports scoped by `_faculty_can_access_exam` |
| Predictable OTPs | `secrets.choice`, 10-minute expiry |
| Cross-department data access | `_faculty_can_access_exam` on every exam- and attempt-scoped route |
| Database exfiltration via SQL console | Admin-only |
| Public evidence photos | `/static/violations/*` blocked for non-staff; scoped evidence route with path containment |
| Spoofed proctoring events | Every Socket.IO handler verifies attempt ownership |
| Cross-site WebSocket hijacking | Same-origin Socket.IO by default |
| Cross-site actions on GET | Starting and submitting exams are POST-only; cookies are `SameSite=Lax` |
| Reading the paper early | Questions withheld until the access key is accepted; exam window and active flag enforced |
| Editing answers after the fact | Saves refused after submission or time-up; foreign question IDs ignored |
| Stored XSS via names/notes | Jinja autoescaping; JSON-in-attribute via `tojson`; review modal and SQL console escape / use `textContent` |
| Impersonation at exam start | Liveness + registered-face gate; in-exam swap checks |
| Leaking unpublished scores | Results, PDFs, leaderboard and a student's own profile all gated on publication |
| Evidence via `/static/./violations` or `js/../violations` | Guard checks the normalised file the static route serves; `/static/violations` closed to everyone (VAPT-1) |
| Locking a student out with wrong passwords | Lockouts per account **and** computer (5), per computer (30), per account everywhere (50) (VAPT-2) |
| Formulas in exported sheets | `csv_cell()` prefixes `= + - @` cells with `'` (VAPT-3) |
| Student SQL touching the server | Runs in worker processes: new in-memory database, 2 s limit, size limits, read-only authorizer, no ATTACH/PRAGMA/extensions, JSON replies |
| Student Python touching the server | bubblewrap sandbox (no network, project invisible, read-only system), rlimits, audit hook against processes/sockets/ctypes, 4 at a time |
| Hidden test cases leaking | The exam page gets `student_view()` only: sample rows, neutral column headers |
| Someone else's ID card | Verified only with PRN **and** card photo matching the face; otherwise a person decides; photos staff-only, deleted with evidence |

The full check (VAPT, 3 Dec 2026: 91 routes × 6 roles, stored XSS on 30 pages, traversal,
socket, uploads, headers, secrets) is in [audit/VAPT_2026-12-03.md](audit/VAPT_2026-12-03.md);
fixed: VAPT-1 to 5 (VAPT-6 improved). Partly fixed: VAPT-8 — identity during the exam is judged on
the server from the frames, but face sign-in on the login page still trusts the browser's
descriptor. Open: VAPT-7 (change the admin password), VAPT-9 (other services listening on the
exam server), VAPT-10 (`chmod 600` the TLS key), VAPT-11 (student passwords may be 6
characters), VAPT-12 (self-registration is open). `scripts/preflight.py` checks VAPT-7, 9 and 10
on the exam machine (§17).

---

## 13. Known gaps

Open items from the [Phase 1 audit](audit/PHASE1_AUDIT.md), the
[security check](audit/VAPT_2026-12-03.md) and longer-term work:

- **No Alembic** (P1-11, partly fixed). Additive schema changes are applied at start-up
  (`ensure_schema_columns`, `ensure_schema_indexes`); anything else needs a migration tool.
- **PostgreSQL is schema-ready but untested.** Its driver is not installed by default.
- **Face sign-in trusts the browser's descriptor** (VAPT-8, partly fixed). Liveness is judged on
  the server from the frames, and identity *during the exam* is now checked on the server
  (§9 *Identity during the exam*), but on the login page the face-api.js descriptor the browser
  sends decides who the person is. Password sign-in stays the strong path.
- **Leaderboard scope** (P2-7, partly fixed). Students see the board only when results are
  published and the teacher turns it on, but it still spans every department and shows PRNs.
- **Department-level sharing.** Faculty in the same course/department see each other's exams and
  results. If per-teacher isolation is wanted, tighten `_faculty_can_access_exam`.
- **Unowned students are visible to all faculty** (VAPT-13, by design for older data). Accounts
  created before `created_by` existed, and self-registered ones, have no owner; admin can assign
  one with the SQL console.
- **Password hints are still readable by PRN**, now throttled (3 per account, 20 per IP per
  10 minutes) and logged.
- **Exam-machine settings** (VAPT-7, 9, 10): the admin account uses a common password, other
  services listen on the network (22, 53, 80, 3000, 5433, 8080, 8600, 11434), and
  `certs/key.pem` is mode 644. These are settings on the machine, not code; `scripts/preflight.py`
  reports each one.
- **Decisions pending** (VAPT-11, 12): students may choose 6-character passwords (the admin's
  faculty form asks for 8); `/register` is open and says whether a username, e-mail or PRN
  exists.
- **Content-Security-Policy does not restrict scripts** (VAPT-6): pages still use inline scripts.
- **Redis is declared but unused** (`docker-compose.yml`), so the web tier is one process;
  camera analysis, SQL marking and Python marking already run in separate processes.
- **Load tests used Engine.IO polling.** `scripts/load_test.py --transport websocket` does not get
  frame replies yet; browsers use WebSocket, which is lighter, so real capacity should be at least
  the polling figures.
- **Voice thresholds are calibrated on synthetic sound.** Phone detection has now been checked on
  real frames (§9 *The detectors*); check talking detection at a rehearsal.
- **Python marking needs bubblewrap** (`bwrap`). Without it Python questions cannot be marked;
  `scripts/preflight.py` checks the sandbox.
- **Not automated:** the camera, liveness, face match, ID card, pause screen and message dialog
  in a real browser.
- **Not started:** roadmap step 6 (public, multi-organisation use, Docker hardening).

Fixed since the Phase 1 audit: persistent lockouts, roll ID no longer a sign-in name, POST
sign-out, throttled hints, evidence kept after publishing, restorable exam deletion, one device
per attempt; all P0/P1 items and P2-1 to 6 and 8 to 14. From the security check: VAPT-1 to 5.

---

## 14. Scaling analysis

The stated target is **300+ concurrent students**.

### Measured before step 5 (historical)

These figures describe the old design, where frames were analysed on the event loop. The
current design and its measurements are under *Stage 2* below.

Benchmarked with 320×240 JPEG q0.6 frames, face detection + head pose enabled:

| Quantity | Value |
|---|---|
| `cv2.imdecode` | **0.6 ms** median |
| `check_frame` (face detection) | **15.0 ms** median, 20 ms p95 |
| head-pose inference | **0.7 ms** median |
| **total per frame** | **≈ 15.6 ms** → **64 frames/s** on one hub |
| Model compile, first instance | 214 ms — then **0 ms**, shared |
| Load at 300 students, 4 s interval | **75 frames/s** |
| Inbound bandwidth | ≈ **0.9 MB/s** |

**Ceiling ≈ 250 concurrent students** on one eventlet hub (4 s ÷ 15.6 ms). 300 needs 75 frames/s
against 64 frames/s of capacity — about 17 % short, with no headroom for HTTP traffic on the same
hub. Re-run the measurement on exam-day hardware; it scales with CPU.

### The concurrency model before step 5

```mermaid
graph TD
    A[frames arrive] --> B[Single eventlet hub<br/>one OS thread]
    B --> C[cv2.imdecode — blocking C]
    C --> D[Face detection — blocking C]
    D --> E[Head pose — blocking C]
    E --> F[db.session.commit — blocking I/O]
    F --> G[Next frame]

    B -.->|BLOCKED for the<br/>entire duration| H[Every HTTP request]
    B -.->|BLOCKED| I[Every other WebSocket]

    style B fill:#7f1d1d,color:#fecaca
    style H fill:#78350f,color:#fed7aa
    style I fill:#78350f,color:#fed7aa
```

Eventlet multiplexes green threads on one OS thread and can only switch at patched I/O points.
OpenVINO inference and OpenCV calls are blocking C, so while a frame is processed the whole
process waits — autosaves, page loads and other students' frames included. The Dockerfile's
`gunicorn -w 1` is correct for Socket.IO without a message queue, but means one hub for everyone.

### Recommended sequence

**Stage 1 — done.** Models resolve from `ai_models/` and announce degradation; throttle before
decode; engines freed on submit and force-end; client cadence driven by `FRAME_INTERVAL_SEC`;
compiled models shared process-wide.

**Quick lever.** `NETRA_FRAME_INTERVAL_SEC=5` raises the ceiling to ~312 students at the cost of
slower detection.

**Stage 2 — inference off the hub. Done (step 5).** `services/vision_pool.py` sends each frame
to a vision worker process (`services/vision_worker.py`) over its stdin/stdout; under eventlet
the wait is cooperative, so the hub keeps serving pages and sockets. A student always goes to
the same worker, which holds their calibration and warning history. Frames are decoded in the
worker. The handler commits its database session before waiting, so waiting frames hold no
connection. Plain process pools were not used: they block or misbehave under eventlet's
monkey-patching.

When there is more work than CPU, the server slows down evenly instead of queueing: one frame
in flight per student; a frame older than `NETRA_MAX_FRAME_AGE` (3 s) in the queue is skipped;
and every reply carries `next_ms`, the measured interval the workers can sustain, which the
exam page uses to schedule its next frame (counted from the reply). A full hall is checked a
little less often (every 6-10 s instead of 4 s), never 25 s late.

Measured on an 8-thread laptop that was also running Chrome and a Docker Airflow stack
(load average 4-6), real 320x240 frames, face checks, Engine.IO polling clients:

| Students | Pages (autosave p95) | Frame result p95 | Each camera checked | Verdict |
|---|---|---|---|---|
| 150 before step 5 | stalled | 10-20 s | - | fail |
| 150 | 0.01 s | 0.06 s | every 4 s | pass |
| 250 | 0.04 s | 0.98 s | every 7.7 s | pass |
| 300 | 0.04 s | 1.42 s | every 7.1 s | pass |
| 400 | 0.06 s | 2.40 s | every 10.3 s | pages fine; camera slower than the 10 s target |

Worker count: one OpenVINO process already uses every core. On this laptop one worker did 69
frames/s and four did 40 (they contend for the same CPU), so `NETRA_VISION_WORKERS=auto` means
one worker per 8 CPU threads. Event-loop stalls with 200 frames in flight: 12-15 ms (before:
the hub stopped for every frame). Phone detection roughly halves frames/s. Since December it is on
by default for new exams and frames are 640×480, while the table above was measured with face
checks only at 320×240; switch it off for exams that do not need it, and re-measure with the
exam's real settings. A dedicated exam server without other load will do better than these
figures; re-run `scripts/load_test.py` on exam-day hardware.

SQLite (WAL) kept up at 400 students (autosave p95 0.06 s), so PostgreSQL is not needed at this
scale. Schema upgrades translate to PostgreSQL types (`portable_ddl` in `app.py`); using it
needs a driver that is not installed by default (`pip install "psycopg[binary]"`,
`DATABASE_URL=postgresql+psycopg://user:pass@host/netra`). Untested so far.

**Stage 3 — horizontal.** Wire Redis as the Socket.IO `message_queue` and run several web
processes behind a sticky load balancer; move to PostgreSQL. Only needed well beyond one
server's camera capacity.

**Stage 4 — rethink.** face-api.js already runs in the browser. Continuous face-count/pose
detection on the client, with server-side spot checks on a random subset of frames, would cut
server load by orders of magnitude at some cost in tamper resistance.

---

## 15. Deployment

### Docker

```bash
docker compose up --build
```

`Dockerfile` — `python:3.12-slim`, `libgl1` + `libglib2.0-0` for OpenCV, then
`gunicorn --worker-class eventlet -w 1 -b 0.0.0.0:8800 wsgi:app`. `-w 1` is mandatory until
Redis is wired. `.dockerignore` keeps certificates, the database, evidence, `data/`, `backup/`,
`archive/`, `docs/` and `tests/` out of the image; `docker-compose.yml` bind-mounts the project
directory, so `instance/` and `ai_models/` come from the host.

### LAN with HTTPS

```bash
bash scripts/generate_lan_cert.sh   # → certs/cert.pem, certs/key.pem (SAN: localhost + LAN IPs)
python app.py --ssl                 # or bash scripts/start_lan_exam.sh
```

`--ssl` sets `SESSION_COOKIE_SECURE`, disables debug and **disables the reloader** — restart
after Python changes (templates still reload). See [LAN_DEPLOYMENT_GUIDE.md](LAN_DEPLOYMENT_GUIDE.md).

### nginx

`deploy/nginx_netra_i.conf` is a template; `bash deploy/deploy_nginx.sh` substitutes this
checkout's path for the certificate locations, installs it as the `netra-i` site, tests and
restarts nginx. nginx terminates TLS and proxies to `127.0.0.1:8800`, forwarding
`X-Forwarded-Proto` so Socket.IO's same-origin check passes. Run the app without `--ssl` and with
`USE_SSL=true` and `TRUST_PROXY=1`. Without `TRUST_PROXY` every request seems to come from
`127.0.0.1`: the per-computer lockouts then count every student as one computer, and `/health`
gives its full detail to anyone, because it trusts requests from the server itself.

### systemd service (restarts itself)

```bash
sh scripts/install_service.sh       # copies deploy/netra.service to ~/.config/systemd/user, enables and starts it
systemctl --user status netra
journalctl --user -u netra -f       # the log
```

`deploy/netra.service` runs `venv/bin/python app.py --ssl` from `~/Project2/Netra-I` (edit the
unit if the project lives elsewhere) with `Restart=always`, `RestartSec=3` and
`LimitNOFILE=65535`. The installer also runs `loginctl enable-linger`, so the service keeps
running when nobody is logged in. A commented `Environment=NETRA_BACKUP_DIR=…` line is there for
a USB stick.

**After a restart** answers, timers, pauses, warnings, the identity face (`face_ref`) and the
calibration (`calibration_state`) come back from the database and are handed to the vision
worker; exam pages reconnect and keep sending frames. At start-up the open-file limit is raised to
the hard limit (`health.raise_file_limit`).

### Database backups

`services/backup.py` starts with the server (`start_backups`): every `NETRA_BACKUP_EVERY`
seconds (300) it makes an SQLite online backup in small steps (writers are not held up) into
`NETRA_BACKUP_DIR` (`instance/backups`), as `.part` then renamed, and keeps the newest
`NETRA_BACKUP_KEEP` (48, four hours). The last backup's time and duration show in `/health`.
Restore: stop the server, copy the newest file over `instance/exam_platform.db`, start.
`scripts/backup_db.py` is still there for a copy by hand.

### Busy guard and /health

A **new** exam start waits ("try again in a minute") when the vision workers cannot keep up even
at the 15 s check interval, free memory is under `NETRA_MIN_MEMORY_MB` (400), free disk under
`NETRA_MIN_DISK_MB` (1000) or open files above 85% of the limit (`health.busy_reason`). Students
already writing are never refused. `GET /health` (§11) shows the same figures.

### Android app

`mobile/android/` is a small WebView app that opens `https://10.212.5.225:8800/` (the exam
server's fixed LAN address, `MainActivity.HOST`), grants camera and microphone to that host only,
accepts any certificate error when the host is that address (trust scoped to the host; the
certificate is not pinned, there is no fingerprint check) and opens any other link in the system
browser. `sh mobile/android/build.sh` builds `Netra-I.apk` with the Android SDK build tools alone
(aapt2, javac, d8, zipalign, apksigner; no Gradle) and makes a debug keystore if there is none.
The APK and keystore are not committed. If the server's address changes, rebuild the app or fix
the router; `scripts/preflight.py` compares the two (`NETRA_APP_IP`).

### Production checklist

- [ ] `SECRET_KEY` set explicitly (or `instance/.secret_key` preserved across redeploys)
- [ ] `DATABASE_URL`: SQLite (WAL) kept up at 400 students (§14); PostgreSQL is schema-ready but untested
- [ ] `instance/` and `frontend/static/violations/` on persistent, backed-up storage
- [ ] Offline rehearsal with the WAN unplugged (all assets are vendored; `tests/test_offline.py`)
- [ ] `venv/bin/python scripts/preflight.py` passes (no FAIL) on the exam machine
- [ ] `NETRA_BACKUP_DIR` on a USB stick or second disk (automatic backups every 5 min); `python scripts/backup_db.py` for an extra copy before the exam
- [ ] Installed as a service (`sh scripts/install_service.sh`) so it restarts itself
- [ ] `FLASK_DEBUG` unset
- [ ] Model files present in `ai_models/` — check the start-up banner for degraded detectors
- [ ] Measure `check_frame` latency on exam-day hardware (§14)
- [ ] Full rehearsal exam with real webcams
- [ ] Alembic before running more than one environment

---

## 16. Development and testing

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt pytest
cp .env.example .env
python scripts/create_admin.py --password '<choose one>'
python app.py                       # http://localhost:8800, reloader on
```

### Tests

```bash
venv/bin/python -m pytest           # 626 tests in 28 modules, about 4.5 minutes
```

`tests/conftest.py` points `DATABASE_URL` and the instance folder at a temporary directory,
disables CSRF for the general suite (the CSRF tests switch it back on), rebuilds the schema for
every test, clears in-memory lockouts, and seeds an admin, two faculty in different departments,
two students and one exam with a submitted attempt. `as_user('<username>')` returns a logged-in
test client; Socket.IO is tested with `socketio.test_client(app, flask_test_client=…)` so the
socket shares the HTTP session.

| Module | Covers |
|---|---|
| `test_pages.py` | pages that render (dashboards, results, PDF, profiles, admin lists, SQL console), visibility properties, escaping on analytics, activity-log writes |
| `test_security.py` | registration role, OTP delivery/expiry/lockout, login lockout, secret key, account-role restrictions, SQL console access, cross-department access, review/invalidate, evidence access and path containment |
| `test_exam_runtime.py` | POST-only start/submit, exam window, import clock, access-key gate and lockout, answer rules, tab count, force-end (exam and student), Socket.IO ownership and room delivery |
| `test_phase1_hardening.py` | one test group per Phase 1 audit finding (`test_p0_1_*` … `test_p2_12_*`): staff-only routes, debug defaults, sessions, temp passwords, deletion, scoping, unique constraints, CSRF, deadlines, timer sync, answer durability, report PDF, upload validation, backups, headers |
| `test_offline.py` | no external hosts in templates/scripts/styles, every vendored file present and served, face models complete |
| `test_phase2.py` | one device per attempt, persistent lockouts, logging and request references, retention and restore, listener settings, marks for review |
| `test_integrity.py` | score arithmetic, saturation, bands, database reads, scoping, dashboard and analytics use |
| `test_calculator.py` | calculator on/off per exam, parser precedence and errors under node |
| `test_question_reports.py` | reporting, fixes and re-marking, force-ended status kept, archive/restore, dashboard item |
| `test_sections.py` | section parsing, ordering, shuffling within sections, result and analytics scores |
| `test_written_answers.py` | matching rules, file types, text saving and limits, auto and hand marking, publish guard |
| `test_live_console.py` | feed, scoping, snapshots, pause/resume clock and saving, extra time, messages, broadcast, end |
| `test_voice.py` | synthetic sound through the browser meter (node) into the judge; socket handling |
| `test_object_detection.py` | YOLOX letterbox and decode, watched classes, model discovery, 2-of-3 confirmation, form notice |
| `test_vision_pool.py` | wire format, real worker processes, routing, crash restart, back-pressure, stale skip, pacing, and the eventlet event loop staying free under 200 frames |
| `test_exam_page_js.py` | every inline script on the rendered exam page parses (node), with and without the new features |
| `test_proctor_rules.py` | rules per case, limits, saved defaults, identity on every frame, live push, full timeline, full face at enrolment |
| `test_notifications.py` | Updates: who gets what, unread counts, marking read, Clear all |
| `test_vapt.py` | the security-check findings (VAPT-1, 2, 3, 5, 6) and every route as every role |
| `test_sql_questions.py` | SQL checker, the teacher's editor, the exam page, marking |
| `test_practical.py` | Practical exams: list, short create form, workspace, shared database and questions |
| `test_python_questions.py` | Python sandbox, marking by output, editor, exam page, practicals (skips without bubblewrap) |
| `test_id_card.py` | ID card reading and matching (PRN with 2 misread digits, name), the student route, the invigilator's decision |
| `test_server_identity.py` | identity on the server: reference at the first calibration, later frames compared, later calibration by someone else |
| `test_clock_start.py` | the clock starts when the questions appear; setup up to 15 min not counted; only once |
| `test_resilience.py` | calibration survives a restart, backups, `/health` short for strangers, busy guard, file limit |
| `test_timezone.py` | exam windows typed in local time, stored and compared in UTC |
| `test_design_system.py` | WCAG AA contrast of every token pairing in both themes, tokens instead of literal colours, the faculty dashboard |

`NETRA_VISION_WORKERS=0` in `conftest.py` keeps analysis in-process for the general suite;
`test_vision_pool.py` starts real workers. Node-based tests skip when node is missing.

Not automated: the camera, liveness, face match, ID card, pause screen and message dialog in a
real browser.

---

## 17. Operational scripts

| Script | Purpose |
|---|---|
| `scripts/create_admin.py` | create (or promote) an admin: `--username --email --password --name`. Gitignored locally because it carries default credentials |
| `scripts/backup_db.py` | online, integrity-checked SQLite backup into `backup/` (or `--dest`), keeps the newest `--keep` (default 20); safe during an exam |
| `scripts/load_test.py` | simulated students (sign in, autosave, poll, camera frames) against a running server: `seed`, `run --students N --frame <jpeg>`, `cleanup`. Follows `next_ms` like the browser and reports how often each camera was checked |
| `scripts/download_models.py` | fetch YOLOX-Nano (or `--tiny`) into `ai_models/`; `--id-card` fetches the ID-card and identity models (text detection + recognition, face re-identification, ~25 MB); SHA-256 checked; `--check` verifies |
| `scripts/preflight.py` | before every exam, on the exam server: 15 checks, each PASS / WARN / FAIL — admin password not a common one, TLS key private, only the exam port open, server IP vs the Android app (`NETRA_APP_IP`), models, offline libraries, Python sandbox, disk, memory, clock synchronised, open-file limit, database integrity, backup place on another disk, session key kept, server listening. Exits 1 on any FAIL; changes nothing |
| `scripts/install_service.sh` | install `deploy/netra.service` as a systemd user service, enable and start it, enable linger (§15) |
| `scripts/repair_proctor_settings.py` | repair exams whose `camera_enabled` was saved `false` by an earlier create-exam bug; dry run by default, `--apply` to write |
| `scripts/generate_lan_cert.sh` | self-signed certificate for LAN HTTPS into `certs/` |
| `scripts/start_lan_exam.sh` | generate certs if missing, then `python app.py --ssl` |
| `deploy/deploy_nginx.sh` | install the nginx reverse proxy |
| `mobile/android/build.sh` | build `Netra-I.apk` with the Android SDK build tools (no Gradle) (§15) |

Older SQLite maintenance scripts (query tool, truncate, rebuild, bulk insert) are retired to
`archive/scripts/sql_tools/`. They target an outdated schema and path and must not be run
against a live database; use the admin SQL console instead.

---

## 18. Recent changes

| Area | What changed | Where |
|---|---|---|
| One device | an attempt is held by one browser; second device refused and flagged | §8 *One attempt, one device* |
| Lockouts, sign-out, hints | persistent lockouts, POST sign-out, throttled hints, no roll-ID sign-in | §11, §12 |
| Logging | `instance/logs/netra.log`, request reference on every response and error page | `backend/logging_setup.py` |
| Retention | evidence kept 30 days after publishing; deleted exams restorable for 30 days | §8 *Deleted exams and retention* |
| Integrity score | High/Medium/Low per attempt with reasons | §9 *Integrity score* |
| Exam tools | marks for review, question filter, jump list, calculator | §8 |
| Question reports | students report, faculty fix, every attempt re-marked | §8 *Question reports* |
| Sections | grouped paper, shuffle within section, scores by section | §8 |
| Written answers | short (auto or hand) and long answers, marking page, publish guard | §8 *Written answers and marking* |
| SQL questions | tables + test cases + correct query; Run in the browser (sql.js), marks on the server by comparing results | §8 *SQL questions* |
| Practical exams | own list, short create form, workspace with Database / Questions / Publish tabs, shared database | §8 *Practical exams* |
| Live console | snapshots, online state, pause, messages, extra time, end | §9 *Live console* |
| Voice | speech features in the browser, judged on the server, no audio | §9 *The detectors* |
| Phone / book | shared YOLOX detector, 2-of-3 confirmation | §9 *The detectors* |
| Multiple faces in a hall | only a face at least half (0.55 / 0.5 / 0.45) as wide as the student's counts; classmates behind measured 9–42% | §9 *The detectors* |
| Faster phone detection | on by default, lower bars, one clear sighting flags, quick re-check after 1 s, zoomed second look, laptops/tablets | §9 *The detectors* |
| Exam page | three columns on wide screens: questions, question, camera with proctoring and a lasting warnings list | §9 *Client capture* |
| Extra time | for everyone: added to each running attempt, the closing time moves too | §8 *Timing* |
| Face scan | instruction and camera at the top middle, under the webcam, while scanning | §6 |
| ID card at the start | OCR of PRN and name, card photo vs face, invigilator approves or rejects | §8 *ID card at the start* |
| Python questions | test inputs + correct program; Run in the browser (Pyodide); marks in a bubblewrap sandbox | §8 *Python questions* |
| Scale | vision worker processes, pacing to capacity, 300 students on a busy laptop | §14 *Stage 2* |
| Phone detection | 640×480 frames (a held phone scored 0.33 at 320×240, below every threshold; 0.55 now); one check every 3 s; a phone put away and shown again is flagged again; per-case cooldowns | §9 *The detectors*, *Rules per case* |
| Identity | checked on every frame, flagged on 2 of 3 (6–9 s instead of 90 s); full face required at enrolment | §9 *Identity during the exam* |
| Live console | pushed over Socket.IO; snapshots every 3 s made in the worker; full timeline per student | §9 *Live console* |
| Exam rules | watch and auto-submit per case, allow screens/devices, limits 1–100 and 1–20 with on/off, saved defaults | §9 *Rules per case* |
| Updates | sidebar *Updates* for every role: exam created, submitted (auto-submits in red), time ran out, results out, exam ended, attempt invalidated; a short popup when one arrives; **Clear all** per user (`services/notifications.py`, `js/ds/updates.js`, `GET /api/notifications`, `POST /api/notifications/seen`, `POST /api/notifications/clear`) | `notification` table, `users.notifications_seen_id` |
| Security check (VAPT) | evidence path bypass closed, lockout per account and computer, safe CSV cells, CSP and redirect hardening | §12, `audit/VAPT_2026-12-03.md` |
| Stuck students | camera Try again with a reason per failure, connection-lost banner, Move to another computer in the live console | §9 |
| UI fixes | Updates panel lives on `<body>` (sticky sidebar clipped it), integrity bands padded, live console spacing | — |
| Pre-exam check | one screen, three steps (camera + microphone, device + connection, identity + monitoring); instruction sheet with a consent checkbox, logged | §9 *Client capture* |
| Login and home | login page in three columns on one screen (rail, form, camera + instructions); animated live exam hall on the home page | `templates/login.html`, `index.html` |
| Identity on the server | face at the first calibration stored (`face_ref`, 256-d re-identification); every 4 s compared; 3 of 4 below 0.3 flags `face_mismatch`; a later calibration by someone else flagged at once | §9 *Identity during the exam* |
| Clock | starts when the questions appear (`POST /api/exam-begin`); setup up to 15 min not counted; a phone's own microphones are not headsets | §8 *Timing* |
| Android app | WebView app for the exam server (`mobile/android/`), built with the SDK build tools alone | §15 *Android app* |
| Operations | calibration survives a restart, SQLite backup every 5 min, `GET /health`, busy guard, open-file limit, systemd user service, `scripts/preflight.py` | §15, §17, *Running an exam safely* |

---

## Running an exam safely (Dec 2026)

| Need | How |
|---|---|
| Ready? | `venv/bin/python scripts/preflight.py` before every exam: admin password, TLS key, open ports, server IP vs the Android app, models, offline libraries, Python sandbox, disk, memory, clock, file limit, database check, backup place, session key, server listening (15 checks). FAIL = fix first. |
| Restarts itself | `sh scripts/install_service.sh` installs `deploy/netra.service` (systemd user service, `Restart=always`, 65535 open files). Log: `journalctl --user -u netra -f`. |
| Survives a restart | Answers, timers, pauses, warnings, the identity face (`face_ref`) and now the calibration (`calibration_state`: head-pose baseline, objects learned as background) are in the database and handed back to the vision worker; pages reconnect and keep sending frames. |
| Backups | `services/backup.py`: SQLite online backup every 5 min (`NETRA_BACKUP_EVERY`), newest 48 kept (`NETRA_BACKUP_KEEP`), in `instance/backups` or `NETRA_BACKUP_DIR` (use a USB stick). Restore: stop the server, copy the newest file over `instance/exam_platform.db`, start. |
| Health | `GET /health`: `{"status": "ok"|"busy"}` for anyone; full detail (workers, waiting frames, check interval, load, memory, disk, open files, active students, last backup) for an admin or from the server itself. |
| Overload | New exam starts wait ("try again in a minute") when the vision workers cannot keep up even at the 15 s interval, memory < 400 MB, disk < 1 GB or open files > 85% of the limit. Students already writing are never refused. The open-file limit is raised to the hard limit at start-up. |
