# Netra-I — Interview and Presentation Notes

Everything about Netra-I in one place, written so I can explain it to an interviewer, a
recruiter, a teacher or a friend. It covers what it does, how it works, the theory behind every
model, why each decision was made, the numbers worth remembering, the problems I solved, and the
questions people usually ask.

Facts and numbers here were checked against the code and measured runs (November–December 2026). For
deeper detail see [README_TECHNICAL.md](README_TECHNICAL.md); for the plain-language version see
[README_OVERVIEW.md](README_OVERVIEW.md).

---

## Contents

1. [The pitch](#1-the-pitch)
2. [The problem and who it is for](#2-the-problem-and-who-it-is-for)
3. [Features, and why each exists](#3-features-and-why-each-exists)
4. [Architecture](#4-architecture)
5. [Tech stack and why I chose it](#5-tech-stack-and-why-i-chose-it)
6. [The AI and signal-processing models, in depth](#6-the-ai-and-signal-processing-models-in-depth)
7. [The integrity score](#7-the-integrity-score)
8. [Scaling: how one machine handles 300 students](#8-scaling-how-one-machine-handles-300-students)
9. [Security and privacy](#9-security-and-privacy)
10. [Data model](#10-data-model)
11. [Testing and quality](#11-testing-and-quality)
12. [Numbers to remember](#12-numbers-to-remember)
13. [Hard problems I solved (stories for interviews)](#13-hard-problems-i-solved-stories-for-interviews)
14. [Netra-I compared with Mercer | Mettl](#14-netra-i-compared-with-mercer--mettl)
15. [Honest limitations and what comes next](#15-honest-limitations-and-what-comes-next)
16. [Questions people ask, with answers](#16-questions-people-ask-with-answers)
17. [Glossary](#17-glossary)

---

## 1. The pitch

**One line.** Netra-I is an AI-proctored exam platform that runs entirely on a college's own
network: no cloud, no per-student fee, no video recording.

**Thirty seconds.** Colleges want online exams but cannot trust them, because nobody is watching.
Commercial proctoring tools are cloud services that record video and charge per candidate.
Netra-I runs on one ordinary machine in the exam hall. Students use a normal browser; the server
checks their webcam every few seconds for an empty seat, a second person, a head turned away or a
phone, and listens for talking without recording any audio. Every attempt gets an integrity
rating, invigilators watch a live console, and a teacher makes the final call on every flag. One
laptop handled 300 simulated students.

**Two minutes** (add to the above):

- It covers the whole exam: question upload from Excel, sections, MCQ and written answers,
  automatic and manual marking, results, PDFs, analytics.
- Identity is checked with face recognition plus a liveness challenge (random head movements),
  so a photo or a phone screen held up to the camera fails; an optional ID card is read on the
  server; and during the exam the server re-identifies the face from the camera frames itself.
- Practical exams: SQL and Python, with hidden test cases. Students Run in the browser; marks come
  from the server, where Python runs in a bubblewrap sandbox.
- It is built for fairness: warnings are gentle, signals must persist before they count, each
  student is measured against their own posture, and the AI only flags; people decide.
- It is built for privacy: no video, snapshots are thrown away unless something was flagged,
  the microphone sends only four numbers every two seconds, evidence is deleted 30 days after
  results.
- Engineering highlights: computer vision with OpenVINO on CPU, vision in separate worker
  processes paced to the hardware, persistent security controls, ops tooling for exam day
  (pre-exam check, backups every 5 min, health page, self-restarting service), an Android app,
  and 626 automated tests.

**My role.** I designed and built it end to end: the Flask backend, the exam runtime in the
browser, the computer-vision pipeline, the live console, the design system, the tests and the
load-testing tool.

---

## 2. The problem and who it is for

| Traditional exam pain | Netra-I |
|---|---|
| Printing, distributing, collecting papers | Everything on screen |
| One invigilator per ~30 students | A camera check for every student, plus a live console |
| Days of marking | MCQ and short answers marked instantly; long answers on a marking page |
| "Did anyone cheat?" is a guess | Every flag is timestamped with a photo, and the attempt gets a rating |
| Cloud proctoring is costly and records video | Runs on campus, no fee, no recording |

**Users.** Three roles: **admin** (runs the installation), **faculty** (create exams, invigilate,
mark, review, publish), **student** (sits the exam). Departments are walled off from each other.

**Why offline-first.** Exam halls often have unreliable internet, and colleges do not want
student video leaving campus. Every library, font and AI model is served by the server itself,
so the hall network can be completely cut off from the internet. A test checks that no page
references an outside host.

---

## 3. Features, and why each exists

### Before the exam

| Feature | Why |
|---|---|
| Questions from CSV / Excel / JSON, batch exam creation | Teachers already keep questions in spreadsheets |
| Question splitter: one bank → several balanced papers | Different sets for neighbouring students |
| Sections (shuffled within each section) | Real papers have parts; shuffling must not mix them |
| Written questions: short (auto-marked) and long (hand-marked) | MCQ alone cannot test understanding |
| Student import with random temporary passwords, one-time credentials sheet | A shared default password lets anyone sign in as a classmate |
| Access key read out in the hall | Nobody starts early or from home; the paper is not even sent before the key |
| Per-exam proctoring switches and three strictness levels | A home exam and a supervised hall need different tolerance |
| Practical exams (SQL and Python): hidden test cases, own workspace; SQL has one database per exam | Practical skills are tested by running code, not by choosing options |

### During the exam (student)

| Feature | Why |
|---|---|
| Equipment check (camera, mic, network, second monitor) | Catch a broken webcam before the exam, not 20 minutes in |
| Face identity + liveness challenge | Stop impersonation, including a photo or a phone screen |
| ID card at the start (OCR of PRN and name, card photo vs face) | Mettl-style ID check, offline; unsure cases go to a person, never auto-rejected |
| Calibration of the student's normal head position | A naturally tilted head is not "looking away" |
| Instruction sheet + consent checkbox before *Begin* (logged) | Students know what is monitored and agree to it, on record |
| Clock starts when the questions appear (setup up to 15 min not counted) | A slow camera or ID card check must not eat into exam time |
| Autosave + local journal + retry with backoff | A Wi-Fi drop or a crash never loses an answer |
| Server-side timer | Refreshing never grants extra time |
| Mark for review, question filter, jump list | Exam-taking comfort expected from commercial platforms |
| Calculator (own parser, no `eval`) | Maths and physics papers; safe by construction |
| Report a question | Broken questions get fixed fairly for everyone |
| One exam, one computer | Stops a friend answering on a second machine; a crashed laptop can still hand over |
| Three-column page: questions, question, camera + lasting warnings list | Students could not see their warnings or their face in the small floating camera |
| Face scan instructions at the top middle, under the webcam | Reading instructions in a corner turned the face away from the camera |
| Camera *Try again* with a reason, connection-lost banner | Most rehearsal problems were cameras and Wi-Fi, not cheating |
| SQL editor with Run in the browser | Students try their query on the sample rows before submitting |
| Python editor with Run in the browser (Pyodide) | Students try their program on the sample input with no server load |
| Android app (WebView) | Students with only a phone can sit the exam; the pre-check fits a phone screen |
| Updates in the sidebar, Clear all | Every role sees what happened (submitted, time up, results out) without asking |

### During the exam (invigilator)

| Feature | Why |
|---|---|
| Live console: a tile per student with snapshot, online state, time left, progress, integrity | One person can watch a whole hall |
| Message one student or everyone | "10 minutes left", "please face the camera" |
| Pause one student or everyone (the clock really stops) | Fire alarm, power cut, identity check |
| Extra time for one student, end one attempt | Accommodations and genuine incidents |
| Extra time for everyone (moves the closing time too); Move a student to another computer | A late start for the hall; a laptop that dies mid-exam |
| Approve / reject an ID card the system was unsure about, with the photo | OCR on a webcam is not reliable enough to turn anyone away by itself |
| "Different person" flag from the server's own face check | A stand-in after the start is caught in ~12–16 s, even if the page was tampered with |

### Exam day (admin)

| Feature | Why |
|---|---|
| `scripts/preflight.py`: 15 checks, PASS / WARN / FAIL | Weak admin password, a world-readable TLS key or a missing model must be found before the hall fills, not during |
| SQLite online backup every 5 min, newest 48 kept, can go to a USB stick | A dead disk mid-exam loses at most 5 minutes |
| systemd user service, `Restart=always`, 65535 open files | A crash comes back in seconds; one socket per student needs more than the usual 1024 files |
| Calibration and identity face stored in the DB, handed back to the vision worker | A restart does not recalibrate or forget who is writing |
| `GET /health`: ok / busy for anyone, detail for admin | One place to see load, memory, disk, last backup |
| Busy guard: new starts wait when the server is full | Students already writing keep their check rate; newcomers retry in a minute |

### After the exam

| Feature | Why |
|---|---|
| Instant marking; MCQ, short-answer matching, marking page for long answers | Speed without losing written questions |
| Integrity rating with reasons, sorted review queue | Review the doubtful attempts first |
| Evidence timeline, accept or invalidate with a written reason | Auditable human decisions |
| Question fixes: change key, give everyone the mark, drop, dismiss | Fix a mistake once, re-mark everyone automatically |
| Publish guard: refuse while written answers are unmarked | Nobody's unmarked answer is published as zero |
| Results and leaderboard switches (leaderboard needs results first) | No accidental leak of marks |
| PDFs, batch report, CSV export, question and section analytics | What departments actually need |
| Evidence kept 30 days after publishing; deleted exams restorable for 30 days | Disputes and accidents happen after results |

---

## 4. Architecture

```mermaid
graph LR
    subgraph Browser["Student browser"]
        UI[Exam page<br/>timer, autosave, journal]
        CAM[Webcam frame<br/>every 4-15 s]
        MIC[Speech meter<br/>4 numbers / 2 s]
        FA[face-api.js<br/>identity descriptors]
        PY[Pyodide / sql.js<br/>Run button]
    end
    subgraph Server["Exam server (one machine)"]
        WEB[Flask + Socket.IO<br/>eventlet web process]
        POOL[vision_pool<br/>routing + pacing]
        W1[Vision worker process<br/>OpenVINO models]
        SB[bubblewrap sandboxes<br/>Python marking]
        DB[(SQLite WAL)]
        EV[Evidence JPEGs]
    end
    STAFF[Faculty browser<br/>live console, marking]

    UI -- HTTPS: answers, polls --> WEB
    CAM -- WebSocket binary --> WEB
    MIC -- WebSocket --> WEB
    FA -- HTTPS --> WEB
    WEB --> POOL -- stdin/stdout pipe --> W1
    W1 --> EV
    WEB --> DB
    WEB --> SB
    STAFF -- HTTPS + Socket.IO push --> WEB
```

**Flow of one camera frame.**

1. The browser draws the webcam into a 640×480 canvas (320×240 until December: a held phone was
   too small to detect) and sends a JPEG as binary over the WebSocket, with the face-api.js
   descriptor of that frame (512 bytes) when exactly one clear face is in it.
2. The web process checks the student owns the attempt on this device, applies pacing, and keeps
   a small snapshot for the live console if one is due.
3. It releases its database connection and hands the frame to the student's vision worker.
4. The worker decodes it and runs phone detection (on by default), face detection and head pose,
   compares against the student's own baseline, and every 4 s re-identifies the face against the
   one from the first calibration. It reports normal or a warning; the web process decides
   auto-submit from the faculty's rules.
5. On a warning the web process writes the violation (with an evidence photo path) and tells the
   student gently; every reply carries `next_ms`, when the server wants the next frame.

**Why three tiers in one box.** The target is a college lab: one machine, no ops team. Everything
(database, files, models) lives with the server; installation is `pip install` plus one script.

---

## 5. Tech stack and why I chose it

| Layer | Choice | Why |
|---|---|---|
| Backend | **Python, Flask** (blueprints + service layer) | Small, explicit, easy to read; the AI stack is Python anyway |
| Realtime | **Flask-SocketIO on eventlet** | Binary frames and server pushes (pause, messages, force-end) to thousands of open connections with green threads |
| AI runtime | **Intel OpenVINO** | Fast CPU inference, no GPU needed, runs fully offline, ships optimised pretrained models |
| Image ops | **OpenCV** | JPEG decode, resize, NMS, drawing evidence boxes |
| Face recognition in browser | **face-api.js** (TensorFlow.js) | Enrolment, face sign-in and a fast in-exam check; computed on the student's machine |
| Face re-id on server | **face-reidentification-retail-0095** (OpenVINO, 256-d) | The server cannot trust a browser-computed descriptor; it re-checks from the frame it already decodes |
| Code Run in browser | **Pyodide 0.26.4** (CPython 3.12 WASM, 14 MB) and **sql.js** (700 KB), vendored, in Web Workers | Instant feedback, no server load, works offline |
| Code marking on server | **bubblewrap** (`bwrap`) + rlimits + Python audit hook | Real isolation without Docker; already on Ubuntu 24.04 |
| Phone app | Android **WebView**, built with SDK build tools only (`mobile/android/build.sh`) | No Gradle, no Android Studio; the exam pages are the app |
| Database | **SQLAlchemy + SQLite (WAL)** | Zero setup for a lab; WAL allows concurrent readers; the URL can point at PostgreSQL |
| PDFs | **ReportLab** | Result and batch reports |
| Frontend | Jinja templates + vanilla JS + my own **design system** | No build step, works offline, fast on old lab PCs |
| Tests | **pytest** (+ node for JS parsing and simulations) | 626 tests, including real worker processes, eventlet behaviour and sandbox attacks |

**Why not React / Node / a cloud stack?** A single offline install for a college lab matters more
than fashion. No bundler, no CDN, no cloud account.

**Why not GPU?** Labs don't have GPUs. OpenVINO on CPU does face detection in ~15 ms per frame.

---

## 6. The AI and signal-processing models, in depth

### 6.1 Face detection — `face-detection-adas-0001` (Intel Open Model Zoo)

- **What:** an SSD-style (Single Shot Detector) face detector with a lightweight MobileNet-style
  backbone using depthwise-separable convolutions, in OpenVINO IR format (`.xml` graph + `.bin`
  weights).
- **Output:** a list of boxes with a confidence each; we keep boxes above the sensitivity's
  threshold.
- **Used for:** no face (seat empty) and multiple faces (second person).
- **Theory — SSD:** one forward pass predicts boxes and class scores at several feature-map
  scales from default "anchor" boxes; no separate region-proposal stage, so it is fast enough for
  real time on CPU. Depthwise-separable convolutions split a normal convolution into a per-channel
  spatial filter and a 1×1 channel mix, cutting computation several-fold.
- **Fallback:** if the model is missing, an OpenCV **Haar cascade** (Viola–Jones: Haar-like
  features, integral image, AdaBoost-selected weak classifiers in a cascade). Weaker, but keeps
  exams running; a startup banner says detection is degraded.
- **Cost:** ~15 ms per frame on the test laptop.

### 6.2 Head pose — `head-pose-estimation-adas-0001`

- **What:** a small CNN that takes a face crop and regresses three angles: **yaw** (left-right),
  **pitch** (up-down), **roll** (tilt).
- **How it's used:** at calibration the student looks at the screen and we record their baseline
  yaw/pitch/roll. Later, the *deviation* from that baseline is compared with the sensitivity
  threshold (low 50°, medium 30°, high 12° yaw), and it must **persist** for a minimum duration
  (8 / 5 / 2 s) before it counts.
- **Adaptive baseline:** while the head is inside tolerance the baseline drifts toward the current
  pose with an exponential moving average (α = 0.05 early, 0.02 later), so a student who settles
  into a new posture is not punished.
- **Cost:** ~0.7 ms.

### 6.3 Phone and book detection — YOLOX-Nano

- **What:** YOLOX (Megvii, 2021), an **anchor-free** member of the YOLO family, Nano variant:
  ~0.91 M parameters, ~1 GFLOP at 416×416, trained on **COCO** (80 classes). Published COCO AP for
  Nano is about 25.8 — modest, which is why I add temporal confirmation (below). Apache-2.0
  licensed; I deliberately avoided AGPL-licensed YOLO versions for a product.
- **Theory — YOLO:** the image is divided into grids (strides 8, 16, 32); every grid cell
  predicts box offsets, an objectness score and class probabilities in one pass. YOLOX is
  *anchor-free* (predicts the box centre offset and size directly instead of adjusting preset
  anchor shapes) and uses a *decoupled head* (separate branches for classification and box
  regression), which trains faster and more accurately.
- **My implementation** (`object_detector.py`):
  - **Pre-processing:** letterbox to 416×416 keeping aspect ratio, pad with grey 114, BGR,
    pixel values 0–255, NCHW layout.
  - **Decoding:** the raw output is `[3549, 85]` (52² + 26² + 13² grid cells; 4 box values +
    objectness + 80 classes). Centre = `(raw_xy + grid) × stride`, size = `exp(raw_wh) × stride`,
    score = objectness × class probability. Boxes are mapped back to the original frame by
    dividing by the letterbox scale.
  - **NMS** (non-maximum suppression, IoU 0.45) removes duplicate boxes for the same object.
  - **Watched classes:** *cell phone* (67), *book* (73) and *laptop* (63, a second device).
    Keyboards, mice and monitors are never watched: in a lab they are on every desk. A laptop
    needs 0.6 and always 2 of 3, because the back of a cubicle panel scored 0.45 as one.
  - **Confirmation:** a clear phone or book (score ≥ 0.5) is flagged on its **first** sighting;
    a weaker one needs 2 of the last 3 checks, and the server then asks the browser for the next
    frame after **1 s instead of 3 s**, so it is confirmed or cleared quickly.
  - **Zoomed second look:** if the whole frame shows nothing, the middle of the frame (hands, a
    held phone) is run again at a larger scale (~7 ms).
  - **Thresholds** by sensitivity: 0.35 / 0.30 / 0.25. In the December rehearsal real phones held
    up scored 0.40–0.65, the old default bar was 0.45, and detection was off by default; it is now
    on by default.
  - **Runs before face detection** on every frame: a phone held up usually hides the face, and
    the most serious problem in a frame is reported (phone before "no face").
  - **Background learning at calibration:** anything phone-like already in view (low bar 0.15)
    is background, e.g. a PC tower with RGB fans that scored 0.31–0.56; **one flag per place**
    after that, so furniture can never pile up flags.
  - **Loaded once** for all students (it used to be loaded per student).
- **Validation (Dec):** on the rehearsal's 86 evidence frames, every visible phone was found and
  nothing else was flagged at any sensitivity.
- **Validation (Nov):** on 211 real exam-hall frames from 42 students, raw single-frame hits occurred,
  but **no flag** at low or medium sensitivity once the 2-of-3 rule applied; a calculator, a
  gamepad and headphones were never called a phone. ~6 ms per frame.
- **Supply chain:** `scripts/download_models.py` fetches it from the official release and checks
  a fixed **SHA-256**, deleting anything that does not match.

### 6.4 Face recognition — face-api.js (FaceRecognitionNet)

- **What:** face-api.js runs in the browser on TensorFlow.js. Three small networks: a **Tiny Face
  Detector** (a Tiny-YOLOv2-style detector), a **68-point landmark** model (tiny), and
  **FaceRecognitionNet**, a ResNet-34-like network (a port of dlib's face recognition model,
  reported at 99.38% on the LFW benchmark) that turns an aligned face into a **128-dimensional
  embedding** (descriptor).
- **Theory — embeddings / metric learning:** the network is trained so that pictures of the same
  person map to nearby points and different people to distant points. Identity becomes a
  distance test instead of a classification over known people, so new students need no
  retraining.
- **Enrolment:** at first login the student records 2–5 samples after a liveness check; they are
  stored as packed float32 vectors (512 bytes each, about 1.5 KB per student). No image is kept,
  and an image cannot be reconstructed from the numbers. Enrolment is locked; only staff can
  reset it, and every reset is audited.
- **Matching:** Euclidean distance ≤ **0.52** for a frontal match; **0.68** for the in-exam swap
  check, where head angle varies. Consistency checks reject enrolments whose samples disagree.
- **Why in the browser:** enrolment and sign-in send numbers, not face images, and the in-exam
  check costs the server nothing. **The catch:** anything computed in the browser can be faked by
  someone who edits the page, so since December the server also re-identifies the face itself
  (§6.12).

### 6.5 Liveness — presentation attack detection (PAD)

Matching alone answers "same face?", not "real person?". A photo of the student on a phone screen
produces a valid descriptor. Three server-side layers:

1. **Active challenge–response:** the server issues a random, single-use, time-limited sequence
   of head movements; the client returns one frame per step; the server measures yaw/pitch with
   the head-pose model itself, never trusting the client. Defeats photos and still screens, and a
   pre-recorded video unless it happens to contain the exact random sequence.
2. **Passive texture/frequency analysis:** re-captured images carry artefacts: **moiré** from a
   display's pixel grid (visible in the frequency spectrum), **specular glare** from an emissive
   panel, flattened **print micro-texture**, a compressed **colour gamut**, and the straight
   high-contrast **border** of a device held in frame.
3. **Temporal consistency:** frames must actually differ, arrive with plausible spacing, and all
   show the same person.

Optional: drop a trained **MiniFASNet** ONNX model into `ai_models/` and it becomes the dominant
signal. Honest bound: no webcam-only PAD is unbeatable (a good video replay performing the right
moves could pass); defeating that needs depth/IR hardware. The goal is to raise the cost from
"hold up a phone" to "make a bespoke video within 20 seconds".

### 6.6 Talking detection — signal processing, not recording

**Design goal:** detect sustained talking without sending audio (privacy, bandwidth) and without
shipping a heavy ML runtime to the browser.

In the browser (`exam_voice.js`), every 100 ms from the Web Audio **AnalyserNode** FFT
(1024 points):

- **level** — total power 80–8000 Hz in dB;
- **band ratio** — share of power in the **speech band 300–3400 Hz** (the telephone band, where
  most speech intelligibility lives);
- **spectral flatness** — geometric mean ÷ arithmetic mean of power in the speech band. Near 0 for
  tonal, harmonic sound (voiced speech has a pitch and harmonics); near 1 for noise-like sound (a
  fan, hiss).

Every 2 s it sends four numbers:

- **voiced** — share of frames that are speech-like (band ratio ≥ 0.55, flatness ≤ 0.4) *and*
  ≥ 8 dB above the **adaptive noise floor** (20th percentile of the last 30 s of levels, so a
  noisy hall raises the bar instead of flagging everyone);
- **mod** — standard deviation of level in dB (**syllabic modulation**: speech rises and falls
  3–8 times a second; a fan or air-conditioner is steady);
- **snr** — mean level above the floor; **peak** — loudest frame above the floor.

On the server (`voice_judge.py`) a window is speech when voiced, mod and snr pass the
sensitivity (low: 0.40 / 5 dB / 12 dB … high: 0.20 / 3 dB / 8 dB). Talking is flagged when
**3 of the last 5 windows** are speech (≈ 6 s in 10 s), then not again for a minute. The flag's
evidence is the current camera snapshot: the teacher sees who was talking but never hears it.

**Validation:** a node simulation (`tests/js/voice_sim.js`) generates speech-like audio (140 Hz
pitch, vowel formants at ~700/1700/2600 Hz, 4 syllables a second with gaps), a loud fan (white
noise), mains hum (100 Hz + harmonics), a clap and a quiet room, runs a real DFT, and feeds the
meter. Speech scores voiced ≈ 0.6 and mod ≈ 18 dB; every noise case scores voiced 0 at every
sensitivity.

**Why not a neural VAD (e.g. Silero)?** It would need either raw audio sent to the server
(privacy, ~32 KB/s per student) or a WebAssembly ML runtime in the browser. Four engineered
features meet the goal with nothing to download.

### 6.7 Calibration, cooldowns and fairness logic (the "rules engine")

- **Persistence before flagging:** no face must last `no_face_timeout`; looking away must last
  `deviation_min_duration`; phones must appear in 2 of 3 checks; talking in 3 of 5 windows.
- **Cooldowns:** a global cooldown between any warnings, and a **per-type** cooldown so a stream
  of one warning cannot hide another.
- **Escalation:** each warning increments a count; at the faculty's limit (default 25) the exam
  auto-submits. Wording is non-accusatory ("Gentle reminder (3/25)").
- **Sensitivity presets** set thresholds and timings together, so faculty choose one word, not
  ten numbers.

---

### 6.8 Multiple faces in a lecture hall — a rule from data

- **Problem:** in a lecture hall, 90–95% of frames with the camera on showed "multiple faces":
  classmates in the rows behind. 71 of the rehearsal's 86 flags were this.
- **Measurement:** across those frames the second face was **9–42%** as wide as the student's own;
  the one real case (someone beside the student) was **92%**.
- **Rule:** a second face counts only if it is at least **half** as wide (0.55 / 0.5 / 0.45 by
  sensitivity). Result: 70 of 71 false alarms gone, the real one still flagged. Someone far back
  passing notes is left to the invigilator and the live console.

### 6.9 SQL practicals — checking a query by its result

- **Idea:** never compare SQL text. Run the student's query and the teacher's correct query on the
  same tables and compare the **result**: any correct query passes (joins vs subqueries, CTEs,
  aliases). Values compare the way SQL people expect: `2 == 2.0`, floats to 6 decimals,
  `NULL == NULL`; row order only when the teacher says so (ORDER BY questions).
- **Hidden test cases:** a sample set of rows the student sees, plus hidden sets with different
  ids, NULLs, ties and empty groups. A query hard-coded to the sample (`WHERE dept_id = 20`,
  `SELECT 'HR', 40000`) fails them. Part marks per test case if the teacher wants.
- **Two kinds:** SELECT questions (result table compared) and change-the-data questions
  (INSERT/UPDATE/DELETE; the tables are compared afterwards).
- **Where it runs:** the student's **Run** button runs in the browser (sql.js, SQLite compiled
  to WebAssembly, 700 KB, in a Web Worker stopped after 3 s): no server load, instant. **Marks**
  are decided on the server at submit, because a browser can be tampered with and hidden cases
  must never leave the server.
- **Sandbox on the server:** worker processes with capped memory; every run is a new in-memory
  database; 2 s per query (SQLite progress handler); size limits; an **authorizer** that allows
  only reading (or only row changes), never ATTACH, PRAGMA, extensions or schema changes; JSON
  (not pickle) between worker and server. A query that times out is not re-run on the other cases.
- **Leak I caught in a test:** the expected table's header was `AVG(salary)`, which gives the
  answer away; headers are now neutral unless column names are part of the task.
- **Practical exams** have their own area: create, set the database once, add questions (each
  checked by running it), publish to batches. Changing the database re-checks every question's
  correct answer first and saves nothing if one breaks.

### 6.10 ID card at the start — OCR and a second face model

- **Flow:** the student holds the ID card next to their face; one frame is read on the server.
- **OCR, two Intel models:** text *detection* (boxes) then text *recognition* (one word at a time,
  CTC decoding). Gotcha found by testing: the recognizer's alphabet is blank, digits **1–9 then 0**,
  then a–z; with the "obvious" order every digit read one too low.
- **Matching a webcam read:** the 12-digit PRN may have up to 2 wrong digits; letters that look like
  digits (s→5, o→0) are mapped inside number-like words; the name may be one letter off.
- **Photo vs face:** face-reidentification-retail-0095 (256-d, cosine) compares the card photo
  with the live face in the same frame. The card photo is the face nearest the card's text, not
  just the second-largest (a classmate behind can be bigger).
- **Policy:** verified only with the PRN *and* the photo; a covered photo goes to a person. Nothing
  is rejected automatically: the invigilator approves or rejects from the live console, and a
  rejection becomes an identity flag with the photo as evidence.

### 6.11 Python practicals — running untrusted code safely

- **Same idea as SQL:** compare **outputs** on test inputs (one sample, up to 10 in all, the rest
  hidden), never code. Output is compared line by line; trailing spaces and blank lines at the end
  never matter; ignore case / extra spaces are options; part marks per test case if wanted. Saving
  a question runs the teacher's correct program on every input and stores the expected outputs.
- **Two places code runs, for two different reasons:**

  | | Browser: **Pyodide** | Server: **bubblewrap** |
  |---|---|---|
  | Used for | the student's **Run** on the sample input | **marks** (every test case) and the teacher's Check |
  | Why there | instant, no server CPU, works offline | the browser can be tampered with, and hidden inputs must never leave the server |
  | Isolation | Web Worker, fresh namespace per run, killed and restarted after 4 s | one sandbox per test case (below) |
  | Cost | ~2.5 s to load, preloaded during the pre-exam check | ~20 ms per run, at most 4 at once (`NETRA_PY_PARALLEL`) |

- **Server sandbox — defence in depth** (`services/py_judge.py`): bubblewrap with every namespace
  unshared (no network at all, own PIDs), `/usr` read-only, the project, `/home` and `/etc`
  invisible, an empty `/work`; rlimits (CPU 3 s, memory 256 MB, file size 1 MB, open files); a
  wall-clock kill of the whole process group; output capped at 64 000 characters; and an **audit
  hook** inside Python that refuses fork/exec/system/spawn, subprocess, sockets and ctypes. A
  program that times out is not run on the other cases.
- **Why the audit hook:** the machine can't cap processes per sandbox (`RLIMIT_NPROC` counts the
  whole user), so a fork bomb must never start. Audit hooks can't be removed from inside.
- **Why bubblewrap and not Docker:** it is already on Ubuntu 24.04, needs no daemon or root, and
  starts in milliseconds; a container per test case would be slower and one more thing to install
  in a lab.
- **Tested:** every attack in `tests/test_python_questions.py` is refused: fork, `os.system`,
  subprocess, ctypes, a socket, reading the project or `/etc/passwd`, writing to `/usr`, a 10 GB
  string, a 100 MB file, endless loops, huge output.
- **Bug I made and caught:** a scripted edit replaced a function body with a placeholder; caught by
  reading the file before running the tests.

### 6.12 Identity during the exam — why the server checks the face itself

- **Before:** the browser computed a face-api.js descriptor for each frame and the server compared
  it with the enrolment (2 of the last 3 mismatching at distance 0.68 → flag). Fast, but the
  descriptor comes from the student's own machine: someone who edits the page can send the
  registered student's numbers forever while a friend sits the exam. (Self-VAPT finding VAPT-8.)
- **Now (server-side):** the vision worker already decodes every frame for face detection. At the
  **first calibration** it turns the face into 256 numbers with
  `face-reidentification-retail-0095` and stores them in `student_exam.face_ref` (1 KB). Every
  4 s, when exactly one face is near the camera and at least 60 px wide, it compares (cosine) the
  frame's face with that reference and up to 5 later clear matches (≥ 0.6, kept so changing light
  still matches).
- **Decision:** below **0.3** against all references is a mismatch; **3 of the last 4** checks →
  `face_mismatch` (high severity, frame as evidence), about 12–16 s after a swap; then quiet for
  30 s (shared with the browser check, so one swap is reported once). A later calibration (reload,
  another device) by someone else is compared with the stored face and flagged at once.
- **Why these numbers:** on rehearsal frames the same student scored 0.46–0.77 and different
  students mostly ~0.2, so 0.3 sits in the gap; 3 of 4 absorbs a single bad frame. Measured on
  pictures of 19 students: no false flag on their own pictures; 290 of 342 simulated swaps caught
  within 6 checks. ~2 ms per check.
- **Why "exactly one face near the camera":** a classmate behind, or a neighbour, is never the one
  compared; a hand or phone over the face gives no face and counts neither way.
- **Survives a restart:** `face_ref` goes back to the worker with the attempt's config.
- **What is still browser-trusted:** face *sign-in* at the login page (password sign-in is the
  strong path). A faked camera feed would also fool the server; virtual cameras are flagged as
  external devices.

## 7. The integrity score

Netra-I's version of Mettl's Credibility Index, but with reasons shown.

**Formula** (per attempt):

```
penalty_i = weight_i × (1 − e^(−count_i / pace_i))
score     = 100 − Σ penalty_i − 20 × [exam ended automatically]      (never below 0)
band      = High ≥ 80, Medium ≥ 50, Low < 50
```

**Why a saturating exponential:** the first occurrences of a signal carry the most information;
repeating the same small thing should not grow without bound. With weight `w` and pace `p`, one
occurrence costs `w(1 − e^(−1/p))`, and infinitely many cost at most `w`. Example: one face
mismatch (w 60, p 1) costs 38 points; one glance away (w 25, p 4) costs 5.5; fifty glances
never cost more than 25.

**Weights** (most it can take off / pace): face mismatch 60/1, another person 45/2, phone or book
45/1.5, second device 35/1, tab switches 35/3, developer tools 30/1, no face 30/3, unexplained flag
30/3, looked away 25/4, talking 25/3, copy-paste/shortcuts 15/3, device handover 10/2.

**Engineering:** computed from data already stored (violations, activity log, counters) in two
grouped SQL queries for any number of attempts, never stored, so it always reflects current
evidence and weights. Flags the attempt counted but has no row for still count as "other".

**Principle:** it is **triage, not a verdict**. It orders the review queue and explains itself;
only a person invalidates.

---

## 8. Scaling: how one machine handles 300 students

### The problem

The web server runs on **eventlet**: thousands of green threads cooperatively share one OS
thread and switch only at I/O. Analysing a frame (OpenCV + OpenVINO, ~15–30 ms of C code) never
yields, so originally **the whole server froze for every frame**: no page loads, no autosaves, no
other frames. At 150 students frames waited 10–20 s.

### The fix (step 5)

- **Vision worker processes.** Frames go to separate Python processes that hold the models and
  each student's proctoring state. A student always maps to the same worker
  (`attempt_id mod workers`), so their calibration and warning history stay in one place.
- **Communication over the worker's stdin/stdout pipes**, length-prefixed pickle messages. Under
  eventlet these pipes are cooperative, so the web process waits without blocking. I first used a
  socket pair passed by file descriptor, but under eventlet's patched `subprocess` the descriptor
  did not reliably survive into the child; standard process pools also block or misbehave under
  monkey-patching. Native libraries printing to stdout could corrupt the stream, so the worker
  moves its replies to a private duplicate of stdout and points fd 1 at stderr.
- **Release the database connection before waiting**, or a few dozen waiting frames would
  exhaust the connection pool.
- **Graceful slowdown instead of queueing:**
  - one frame in flight per student (another arriving meanwhile is skipped);
  - a frame that waited more than 3 s in a worker queue is skipped, not judged late;
  - **adaptive interval:** the pool measures real analysis time (moving average) and stretches
    the per-student interval to what the CPU can sustain with 15% headroom
    (`interval = max(4 s, active_students / (capacity × 0.85))`, at most 15 s);
  - every reply carries **`next_ms`**, and the browser schedules its next frame from the reply,
    so it never uploads frames that would be thrown away.

### Results (busy 8-thread laptop, Chrome and Airflow running, real 320×240 frames)

| Students | Page latency (autosave p95) | Frame result p95 | Each camera checked |
|---|---|---|---|
| 150, before | stalled | 10–20 s | — |
| 150 | 0.01 s | 0.06 s | every 4 s |
| 250 | 0.04 s | 0.98 s | every 7.7 s |
| 300 | 0.04 s | 1.42 s | every 7.1 s |
| 400 | 0.06 s | 2.40 s | every 10.3 s |

Event-loop stalls with 200 frames in flight: **12–15 ms**.

### A counter-intuitive finding

More workers were **slower** on this machine: one worker did 69 frames/s, four did 40. OpenVINO
already parallelises one inference across all cores; several processes just fought over the same
CPU (oversubscription). So `auto` = one worker per 8 CPU threads. The win was moving work off the
event loop, not multiplying processes. *Measure before assuming.*

### Other scale details

- SQLite in **WAL** mode kept up at 400 students (writes p95 0.06 s); PostgreSQL is supported by
  the schema code but not needed at this scale.
- Compiled models are shared within a process (first compile ~214 ms, then free).
- A load-testing tool (`scripts/load_test.py`, standard library only) simulates students signing
  in, autosaving, polling and streaming frames, and reports latency percentiles and how often each
  camera was checked.
- An earlier bug: the server opened its listening socket with `SO_REUSEPORT`, so a second copy
  could start on the same port and silently split students between two servers. Fixed: a second
  copy now refuses to start.
- **Busy guard (Dec):** when the workers cannot keep up even at the 15 s interval
  (`active / (capacity × 0.85) > 15 s`), memory is under 400 MB, disk under 1 GB or open files over
  85% of the limit, a *new* exam start is refused with "try again in a minute". Students already
  writing are never refused. The open-file soft limit is raised to the hard limit at start-up
  (one socket per student).

---

## 9. Security and privacy

### Security controls (threat → control)

| Threat | Control |
|---|---|
| Forged sessions | Random per-installation secret key; no hard-coded secret |
| CSRF | Per-session token on every state-changing request |
| Brute force (password, OTP, access key, face, password hints) | 5 failures → 10-minute lockout, **stored in the database** so a restart doesn't reset it |
| Shared lab PCs | No remember-me; session ends with the browser or after 60 idle minutes |
| Default passwords | Random temporary password per student, one-time download, forced change |
| Impersonation | Liveness + registered face before the paper opens; swap checks during |
| Two machines on one attempt | Device claim; second device refused and flagged |
| Reading the paper early | Questions not sent before the access key |
| Cross-department access | Every exam- and attempt-scoped route checks department access |
| Spoofed socket events | Every Socket.IO handler verifies the user owns the attempt on this device |
| Cross-site WebSocket hijacking | Same-origin Socket.IO |
| Sign-out by a malicious link | Sign-out is POST-only |
| Evidence leakage | Staff-only route with path containment; static URLs blocked |
| Code execution via calculator | Own parser; no `eval`/`Function` |
| Tampered model download | Fixed SHA-256 check |
| Phoning home | OpenVINO telemetry disabled in-process |
| A faked browser face descriptor during the exam | Server re-identifies the face from the frames (face re-id, 3 of 4 below 0.3) |
| Untrusted student code (Python) | bubblewrap sandbox per test case, rlimits, wall-clock kill, audit hook; 4 at a time |
| Untrusted student SQL | Worker processes, new in-memory DB per run, 2 s limit, read-only authorizer |
| Self-signed certificate in the Android app | Accepted for the one server host only (`onReceivedSslError` checks the host); other links open in the phone's browser; camera/mic granted only to that host |
| Weak setup on exam day | `scripts/preflight.py`: common admin password, TLS key readable by others, extra open ports |

### Privacy (good to know India's **DPDP Act 2023** context)

- **No video, ever.** Routine snapshots are analysed in memory and discarded.
- **Photo only at a flagged moment**, staff-only, deleted 30 days after results.
- **Face data is 128 numbers per sample**, not images; enrolment is audited. The server's
  in-exam reference is 256 numbers (1 KB) per attempt, from the first calibration.
- **Consent:** a plain instruction sheet says what is monitored and kept; the student ticks a
  consent box before *Begin*, and the tick is logged.
- **Microphone:** four numbers per two seconds; nothing said can be recovered.
- **Live console snapshots:** newest one per student, in memory, never on disk.
- **No cloud:** data never leaves the campus server.
- **Purpose limitation:** the AI flags, a person decides; reasons are shown to staff.

---

## 10. Data model

Fourteen SQLAlchemy models. The hub is **`student_exam`** (an attempt).

| Model | Role |
|---|---|
| `users` | All three roles; PRN for students; department scoping via `created_by` |
| `exam` | Settings, access key, proctoring JSON, visibility, calculator |
| `question` | MCQ or written (`question_type`, `accepted_answers`), `section`, `scoring` |
| `student_exam` | Attempt: status, score, shuffle order, counters, device, marks, pause, extra time, review; `questions_at` (when the clock really started), `face_ref` (server identity), `calibration_state`, `id_card_path` |
| `student_answer` | Option or text answer, points, manual mark and feedback |
| `exam_violation` | Each flag: type, severity, message, pose numbers, evidence path |
| `activity_log` | Browser events, staff actions (pause, messages) |
| `exam_calibration` | Baseline yaw, pitch, roll |
| `question_report` | Student reports and their resolution |
| `notification` | The *Updates* feed; each user's *Clear all* point is `users.notifications_seen_id` |
| `face_enrollment` / `face_login_attempt` / `face_audit_log` | Biometrics with a full audit trail |
| `login_throttle` | Persistent lockout counters |

**Migrations without Alembic:** `create_all()` makes new tables; a list of late columns is
applied with `ALTER TABLE … ADD COLUMN` at start-up, translated for PostgreSQL. Unique constraints
(`(student_id, exam_id)`, `(attempt, question)`) stop duplicate attempts from a double-click.

---

## 11. Testing and quality

- **626 automated tests** in 28 test files (`venv/bin/python -m pytest`, about 4.5 minutes):
  pages, security, exam runtime, every audit and VAPT finding, each new feature, real worker
  processes, eventlet responsiveness, sandbox attacks, server identity, clock start and restart
  resilience.
- **JavaScript checked by Node:** every inline script on the rendered exam page is parsed; the
  calculator parser and the voice meter are tested under Node.
- **Simulation:** synthetic audio for voice calibration; synthetic YOLOX outputs for the decoder;
  real exam-hall frames for false-positive checks.
- **Load testing** with simulated students against a real server.
- **Flaky-test discipline:** an intermittent failure turned out to be a real bug (see §13).
- **Manual checks in a browser** for layouts (live console, marking page, report dialog,
  calculator).

---

## 12. Numbers to remember

| What | Number |
|---|---|
| Face detection per frame | ~15 ms (CPU, OpenVINO) |
| Head pose per frame | ~0.7 ms |
| Phone detector (YOLOX-Nano) | ~6 ms, 3.7 MB, ~1 GFLOP, 416×416 |
| Frame size sent | 640×480 JPEG (320×240 before December) |
| Default check interval | 4 s (stretches to what the CPU sustains, max 15 s) |
| Capacity (busy 8-thread laptop) | 300 students at ~7 s checks; 400 at ~10 s |
| Event-loop stall with 200 frames in flight | 12–15 ms |
| One vs four workers | 69 vs 40 frames/s |
| Face descriptor | 128 floats, 512 bytes per sample, ~1.5 KB per student |
| Face match thresholds | 0.52 frontal, 0.68 in-exam |
| Lockout | 5 failures → 10 minutes, persistent |
| Default warning limit | 25 |
| Device takeover after silence | 60 s |
| Evidence / deleted-exam retention | 30 days each |
| Integrity bands | High ≥ 80, Medium ≥ 50 |
| Voice decision | 3 of 5 two-second windows; 60 s cooldown |
| Phone decision | clear (≥ 0.5) at once, else 2 of 3 with a 1 s re-check; thresholds 0.35 / 0.30 / 0.25 |
| Second face counts if | ≥ half the student's face width (background faces measured 9–42%) |
| SQL checker | 2 s per query, new in-memory DB per run, browser Run via sql.js (700 KB) |
| Capacity measured with 640×480 frames | 160 students, 0 errors, frames judged in 0.65 s typical (checks stretched to ~6 s) |
| Security check | 91 routes × 6 roles; 1 critical (evidence path) fixed; 25 regression tests |
| ID card | 3 OMZ models (~25 MB), ~90 ms per card; PRN ≤ 2 wrong digits; photo match ≥ 0.6 (0.3–0.6 needs the name) |
| AI models in total | 9: 6 on the server (face, head pose, YOLOX, text detection, text recognition, face re-id), 3 in the browser (face-api.js) |
| Identity flag | browser: 2 of 3 checks; server (face re-id, every 4 s): 3 of 4 below 0.3 cosine |
| Python sandbox | ~20 ms per run; 3 s CPU, 256 MB, no network; 4 at a time |
| Clock start | when the questions appear; setup (camera, calibration, ID card) up to 15 min not counted |
| Backups | every 5 min, newest 48 kept (4 hours) |
| Pre-exam check | 15 checks |
| Busy guard | new starts wait at full vision capacity, < 400 MB memory, < 1 GB disk, > 85% open files |
| Tests | 626 |

---

## 13. Hard problems I solved (stories for interviews)

Use the **STAR** shape: Situation, Task, Action, Result.

**1. The server froze for every camera frame.**
*S:* At 150 simulated students, frame results took 10–20 s and pages stalled. *T:* Reach 300
students on one machine. *A:* Profiled it: eventlet runs everything on one OS thread, and CPU-bound
vision never yields. Moved analysis into worker processes over pipes, released DB connections
before waiting, added back-pressure, stale-frame skipping and adaptive pacing with `next_ms`.
*R:* 300 students pass with pages at 0.04 s p95; event-loop stalls 12–15 ms.

**2. "Invalid session" right after server start.**
*S:* Students connecting in the first seconds lost their proctoring session. *A:* Traced it to
OpenVINO's model-conversion telemetry, which **forked** a process at import; the child inherited the
listening socket and accepted connections it could not serve (and phoned home to Google Analytics).
I disabled the telemetry package in-process. Also found `SO_REUSEPORT` let two servers share a port
and split students. *R:* Clean startups; a second copy refuses to start.

**3. A flaky test that was a real bug.**
*S:* One test failed about 1 run in 30. *A:* Repeated it 25 times to capture the failure: the
one-time credentials sheet sometimes could not be downloaded. The token came from
`token_urlsafe`, and `secure_filename()` strips a leading or trailing `_`, so the file was
written under one name and looked for under another. *R:* Switched to hex tokens; 40/40 passes.
Teachers had been silently losing temporary passwords on ~1 import in 32.

**4. Pacing that wasted half the uploads.**
*S:* After adaptive pacing, ~42% of frames were rejected as "too early". *A:* The browser
scheduled the next frame at *send* time using the *previous* reply's `next_ms`; after a short
"too early" reply it fired too soon again, alternating. Fixed by scheduling from the *reply*
(with a fallback timer) and a 15% tolerance. *R:* Skips fell to 7%, judged frames +24%.

**5b. Phone detection that missed a real phone (rehearsal).**
*S:* In a rehearsal, holding a phone up to the webcam raised nothing, even on strict. *A:* Ran the
real model on the screenshot: it saw the phone (0.47), so the model was fine. Found two logic bugs:
the frame check returned early on "no face" before the phone check, and when both were due "no
face" won. Also, real phones (0.32–0.47) and a lit PC tower in a hall photo (0.31–0.56) overlapped
in score, so no threshold separates them. *R:* Phone check moved first with severity priority,
thresholds lowered, background learned at calibration, one flag per place; the same phone frame
is now caught at all three sensitivities and the hall photos stay clean at low.

**5c. "Slow" was three separate bottlenecks (second rehearsal).**
*S:* On one laptop the live console lagged, a stand-in took long to catch, and the phone was
"slow or never". *A:* Measured each part instead of guessing. The feed was fast (80 ms for 300
students), so the lag was cadence: snapshots every 10 s and a 5 s poll; now the vision worker makes
the snapshot from the frame it already decodes, and changes are **pushed** over Socket.IO (snapshot
every 3.3 s, measured). Identity was a 45 s poll needing two misses (90 s); now the browser attaches
the face fingerprint to every camera frame and the server judges 2 of the last 3 (6–9 s), with no
extra request. For the phone, the frames were 320×240 at JPEG 60: the phone scored **0.33**, below
every threshold, against **0.55** at 640×480 for the same CPU (the models resize anyway). A single
global 30 s cooldown also let a "no face" warning hide a phone; cooldowns became per case. *R:* In
an end-to-end run with the real model and workers the phone is flagged on the second check;
rules (watch and auto-submit per case, limits 1–100 and 1–20) are now decided on the server.

**5. Phone detection that would have flagged everyone.**
*S:* The detector's watch list included keyboards and mice. *A:* On a computer-based exam those are
always in view; reduced the list to phone and book, added 2-of-3 confirmation, and validated on
211 real hall frames. *R:* No flags at low/medium sensitivity on real frames.

**6. Restoring a deleted exam without breaking references.**
*S:* Deleted exams needed to be restorable, but restored rows get new IDs, and attempts store
question IDs inside JSON (shuffle order, option mapping, marked questions). *A:* Archive everything
to JSON before deleting; on restore remap IDs including inside the JSON, skip students who no longer
exist, and refuse the delete if the archive cannot be written. *R:* Full round-trip tested.

**7. A small honesty bug students would notice.**
*S:* Questions a student skipped showed as "Incorrect". *A:* Scoring stores a `"0"` placeholder for
skipped questions; the result page treated it as an answer. *R:* Shows "Not answered" now.

**8. Calibrating voice detection without a microphone.**
*A:* Built a Node simulation producing speech-like and noise signals and ran the real meter on
them; found and fixed a bug in my own test signal (a pitch formula that drifted over time) before
trusting the thresholds. *R:* Speech 0.6 voiced vs 0 for every noise; thresholds set with margin.

**9. Evidence photos leaked through a path trick (security check).**
*S:* Evidence photos were "protected" by checking the URL starts with `/static/violations`.
*A:* During a self-run VAPT I tried `/static/./violations/...` and `/static/js/../violations/...`:
both served the photo to anyone, signed in or not. The check looked at the raw path, the static
route at the normalised one. *R:* Check the file the static route will actually serve; close the
folder to everyone (staff use a scoped route); a regression test tries six spellings for every role.

**10. A stranger could lock a student out of their exam.**
*S:* Five wrong passwords for a PRN locked the account for 10 minutes, from any computer.
*A:* Count failures per account **and** computer, per computer, and per account overall.
*R:* The guessing machine is locked; the real student still signs in.

**11. 95% of "multiple faces" alarms were the lecture hall.** See §6.8: measured face sizes on
real frames, found a clean gap (≤ 42% vs 92%), made the rule from the data. 70 of 71 gone.

**12. Phones "too slow and weak".** Measured real frames from the rehearsal: phones scored
0.40–0.65, the bar was 0.45, detection was off by default, and every phone waited for a second
sighting 3 s later. Fixed all four (see §6.3).

**13. A panel hidden by CSS stacking.** The Updates panel was `position: fixed` but still
appeared under the main column: its parent sidebar is `position: sticky`, which creates a
stacking context. Moved the panel to `<body>` when it opens.

**14. A browser API that frees things early.** In sql.js, a statement from `iterateStatements()`
is no longer usable once the loop ends, so a valid SELECT was rejected. Found it by running the
worker directly in the browser; now the loop only counts statements and the one statement is
prepared again.

**15. The clock that charged students for setup.**
*S:* The timer started when the student pressed *Start*, but then came the camera check, the
microphone, calibration and, on some exams, the ID card. A slow webcam could cost several minutes
of exam time. *T:* Count only time with the questions on screen, without letting anyone stall with
the paper loaded. *A:* The page calls `POST /api/exam-begin/<id>` when the questions appear;
`begin_questions()` moves `started_at` forward by the setup time, capped at 15 minutes, and stores
`questions_at`. Only the first call counts, so a reload never resets the clock. The deadline
formula did not change, so pause, extra time and the overdue sweeper kept working. *R:* Setup is
free up to 15 min; tested in `tests/test_clock_start.py`.

**16. A check the attacker controls is not a check (VAPT-8).**
*S:* My own security test noted that in-exam identity trusted a face descriptor computed in the
browser. *T:* Judge identity where the student cannot reach. *A:* The vision worker already decoded
every frame, so I added a 256-d face re-id model there: reference at the first calibration, a
check every 4 s, 3 of 4 below 0.3 → flag. Picked 0.3 from measured rehearsal scores (same person
0.46–0.77, others ~0.2) and compare only when exactly one face is near the camera. *R:* No false
flags on 19 students' own pictures, 290 of 342 simulated swaps caught within 6 checks, ~2 ms a
check. Face *sign-in* still trusts the browser; I record that as partly fixed, not fixed.

**17. Making exam day survivable (ops).**
*S:* Before a tech fest run, the question was "what happens if the laptop reboots mid-exam?".
Answers and timers were already in the database, but each student's calibration lived only in the
vision worker. *A:* Stored the calibration (head-pose baseline, background objects) and the identity
face with the attempt and handed them back to the worker after a restart; added an online SQLite
backup every 5 minutes (newest 48), a systemd user service with `Restart=always`, `GET /health`, a
busy guard for new starts, and `scripts/preflight.py` with 15 checks. *R:* A restart costs seconds,
not recalibration; preflight caught real problems on the exam machine (extra open ports, a TLS key
readable by everyone).

---

## 14. Netra-I compared with Mercer | Mettl

Mettl (Mercer) is a leading commercial assessment and proctoring platform (claims ~200 K exams a
day). My notes on it are in `~/Downloads/Mettl_Platform_Technical_Analysis.md`.

| Capability | Mettl | Netra-I |
|---|---|---|
| Runs offline on campus, no per-candidate fee | ✗ cloud | **✓** |
| Continuous video recording | ✓ | ✗ by design (privacy) |
| Face presence, multiple faces, looking away | ✓ | ✓ with personal baseline |
| Phone detection | ✓ | ✓ (clear sighting at once, else 2-of-3 with 1 s re-check) |
| Coding / SQL practicals | ✓ (many languages) | ✓ SQL and Python with hidden test cases, Run in browser, sandboxed marking |
| Audio ("Speech Sense") | ✓ records audio | ✓ **no audio leaves the machine** |
| Identity: selfie + ID + human authoriser | ✓ | ✓ Face + liveness, ID card read on the server (PRN, name, photo), invigilator approves |
| Liveness / anti-spoof | partial | **✓ random challenge + texture checks** |
| Credibility Index | ✓ score only | **✓ score + explained reasons** |
| Live proctoring | ✓ video, chat | ✓ snapshots, messages, pause, extra time |
| One session per candidate | ✓ (7–8 min resume lock) | ✓ (60 s takeover) |
| Sections, mark for review, calculator | ✓ | ✓ |
| Subjective answers | ✓ file upload | ✓ typed short/long + marking page |
| Report a question | ✓ | **✓ plus one-click fix and re-mark** |
| Lockdown browser | ✓ MSB | ✗ (browser-level guards only) |
| LMS integrations, multi-tenant SaaS | ✓ | ✗ (step 6 planned) |
| Scale | ~200 K/day (cloud fleet) | ~300 per server measured |

**Where Netra-I is ahead:** privacy, offline operation, cost, explainable integrity scoring,
fairness controls, question-fix workflow, liveness challenge.
**Where Mettl is ahead:** lockdown browser, human proctor workforce, many coding languages,
multi-tenant scale and integrations. (Netra-I's ID card check is new and not yet tried with real
cards.)

---

## 15. Honest limitations and what comes next

- Browser-based: it **detects** tab switches, it cannot **prevent** them (needs a kiosk app).
- A second physical device out of camera view is beyond any webcam tool.
- No webcam-only liveness is unbeatable; depth/IR would be needed against high-quality replays.
- Phone detection tuned on real rehearsal frames, but the faster timing is not yet tried live;
  voice tuned on synthetic sound.
- Face identity: the server now checks the face in the frames itself (face re-id against the
  first calibration), so a faked browser descriptor is not enough; a faked camera feed still is
  (virtual cameras are flagged as external devices).
- SQL practicals run on SQLite (MySQL-only functions do not work); Python practicals use only
  Python's own library, and only printed output is checked.
- Face *sign-in* at the login page still trusts the browser's descriptor (VAPT-8 partly fixed).
- The Android app is built for one server address (`10.212.5.225`); a new address means a rebuild.
  It accepts any certificate presented for that address, which is host-scoped trust, not true
  certificate pinning.
- Still open from the self-VAPT: extra ports open on the exam machine, the TLS key file readable
  by others, a 6-character minimum for student passwords, open self-registration. Preflight flags
  the first two.
- Load tests used Engine.IO polling; browsers use WebSocket, which is lighter.
- PostgreSQL path untested; single web process (Redis message queue not wired).

**Roadmap step 6:** open it to the public — multiple organisations, self sign-up, Docker install.
Beyond: an optional kiosk client (Electron/Tauri), LMS integration, client-side detection with
server spot-checks to cut server load, Alembic migrations, a tested PostgreSQL path, and pinning
the Android app to the server certificate's fingerprint.

---

## 16. Questions people ask, with answers

**Product**

1. *Why build this instead of using Mettl/ProctorU?* Cost per candidate, cloud dependency, video
   recording, and colleges' wish to keep data on campus. Netra-I runs on one lab machine offline.
2. *Can't students just cheat with a second phone out of frame?* Out-of-frame devices are beyond
   any webcam tool; phone detection covers the in-frame case and talking detection catches spoken
   help. The integrity rating and live console help a human focus where it matters.
3. *Does the AI fail students?* No. It flags, rates and explains; a teacher decides. Auto-submit
   only happens at a generous, faculty-set warning limit.
4. *What about false positives?* Persistence rules (timeouts, 2-of-3, 3-of-5), personal
   baselines, per-type cooldowns, three sensitivity levels, and validation on real hall frames.
5. *How do you handle a student whose laptop crashes?* Answers are journalled locally and saved
   continuously; they can resume on the same or another computer after 60 s, with the time left
   computed by the server.

**AI / ML**

6. *Which models do you use and why?* OpenVINO face detection (SSD, MobileNet-style) and head pose
   (CNN regressing yaw/pitch/roll), YOLOX-Nano for phones/books/laptops, face-api.js
   FaceRecognitionNet for 128-d face embeddings in the browser, and for the ID card and in-exam
   identity three more Intel models on the server: text detection, text recognition and
   face-reidentification-retail-0095 (256-d). Six model sets on the server in all. Chosen for CPU
   speed, offline use and permissive licences.
7. *How does face recognition work?* A CNN maps an aligned face to a 128-d embedding where the
   same person is close; we compare Euclidean distance to the student's enrolment (≤ 0.52).
8. *How do you stop a photo being used?* Liveness: a random head-movement challenge measured on
   the server, texture/moiré/glare checks, and temporal consistency.
9. *Why anchor-free YOLOX rather than YOLOv8?* Licence (Apache-2.0 vs AGPL) and size; Nano is
   ~1 GFLOP. Accuracy is lower, so I added 2-of-3 temporal confirmation.
10. *Explain NMS.* Sort boxes by score, keep the best, drop others overlapping it above an IoU
    threshold (0.45), repeat. Removes duplicate detections of one object.
11. *Explain IoU.* Intersection area ÷ union area of two boxes; 1 = identical, 0 = disjoint.
12. *What's letterboxing and why?* Resizing to the network's square input while keeping the aspect
    ratio, padding the rest; avoids distorting objects. Boxes are mapped back by the scale.
13. *How does voice detection work without recording?* FFT features in the browser (speech-band
    energy, spectral flatness, syllabic modulation vs an adaptive noise floor), four numbers every
    two seconds; the server decides with persistence rules.
14. *What is spectral flatness?* Geometric mean ÷ arithmetic mean of the power spectrum: near 0 for
    tonal sound (voice harmonics), near 1 for noise (a fan).
15. *How did you validate models without labelled data?* Real exam-hall frames for false
    positives, synthetic signals for voice, synthetic network outputs for the decoder, and planned
    live rehearsal for true positives.
16. *Why not run detection in the browser?* It could be tampered with; the server is the source of
    truth. The trade-off is server CPU, which the pacing design handles. Client-side detection with
    server spot-checks is a future option.

**Backend / systems**

17. *Why eventlet, and what went wrong?* Many idle connections are cheap with green threads, but
    CPU-bound work blocks the single OS thread; fixed with worker processes.
18. *Why not threads?* CPU-bound Python holds the GIL; OpenVINO releases it, but OpenCV/numpy glue
    does not fully, and eventlet's monkey-patching makes native threads awkward. Processes isolate
    cleanly and can restart if one crashes.
19. *How do workers keep per-student state?* Sticky routing: `attempt_id mod workers`.
20. *What happens when the server is overloaded?* It checks each student less often (adaptive
    interval up to 15 s), skips stale frames, and tells the browser when to send next. Pages stay
    fast.
21. *How do you guarantee answers aren't lost?* Local journal, autosave with exponential backoff,
    final answer map in the submit request, idempotent writes, unique constraints.
22. *How is time enforced?* Server-side deadline: start + duration + extra time + paused time; the
    client countdown is display only; overdue attempts are closed by a background sweeper.
23. *SQLite for 300 users?* WAL mode lets readers proceed during writes; measured fine at 400
    students. PostgreSQL is supported when needed.
24. *How do you migrate the schema without Alembic?* Additive late-column list applied at start-up,
    dialect-aware; acceptable for a single-install product, Alembic before multi-environment.

**Security**

25. *How do you prevent brute force?* Persistent per-identifier and per-IP lockouts.
26. *CSRF?* Per-session tokens on every state-changing request, injected into fetch and forms.
27. *How is evidence protected?* Staff-only route with exam-access checks and path containment;
    direct static URLs blocked.
28. *How do you know the downloaded model isn't tampered with?* Fixed SHA-256 checked before use.

**New in December**

32. *How do you run a student's Python safely?* Twice, for different reasons. Run in the browser
    with Pyodide (CPython in WebAssembly) in a Web Worker, stopped after 4 s: instant and free for
    the server. Marks on the server, in a bubblewrap sandbox per test case: no network, project and
    `/etc` invisible, read-only system, rlimits, wall-clock kill, and an audit hook refusing
    processes, sockets and ctypes. The browser result never counts.
33. *Why not just Docker?* bubblewrap is already on Ubuntu, needs no daemon, and a run costs
    ~20 ms; a container per test case would be slower and one more install in a lab.
34. *Why the audit hook if you have namespaces?* `RLIMIT_NPROC` counts all of the user's
    processes, so I can't cap processes per sandbox; a fork bomb must never start.
35. *Why can't you trust the face descriptor from the browser?* The student controls the browser.
    Someone who edits the page can send the real student's numbers while a friend sits the exam.
    So the server re-identifies the face from the frame it already decodes.
36. *Why 3 of 4 below 0.3?* Measured: same person 0.46–0.77, different people ~0.2. 0.3 sits in
    the gap; 3 of 4 tolerates one bad frame (blur, light) and still flags in ~12–16 s.
37. *What if a classmate walks behind?* The check runs only when exactly one face is near the
    camera, so a background face is never the one compared.
38. *When does the exam clock start?* When the questions appear. Setup (camera, calibration, ID
    card) is not counted, up to 15 minutes; a reload never restarts it.
39. *How does the Android app handle the self-signed certificate?* `onReceivedSslError` proceeds
    only when the URL's host is the exam server's address; anything else is cancelled, other links
    open in the phone's browser, and camera/mic are granted only to that host. It is host-scoped,
    not fingerprint pinning; pinning the certificate's hash is the next step.
40. *What happens if the server crashes mid-exam?* systemd restarts it in about 3 s. Answers,
    timers, pauses, warnings, calibration and the identity face are in the database and go back to
    the vision worker; pages reconnect. Worst case for data: the last 5-minute backup.
41. *What do you check before an exam?* `scripts/preflight.py`: admin password, TLS key
    permissions, open ports, server IP vs the app, models, offline libraries, Python sandbox, disk,
    memory, clock, file limit, database, backup place, session key, server running.
42. *What if too many students start at once?* The busy guard asks new starters to retry in a
    minute when vision capacity, memory, disk or open files run out; students already writing are
    never refused, and the adaptive interval keeps their checks going.

**Process**

29. *How did you test?* 626 pytest tests, Node checks for JS, load tests, simulations, browser
    checks.
30. *What would you do differently?* Start with worker-process vision and a migration tool from
    day one; build the load-test tool earlier.
31. *What are you proudest of?* Turning a 150-student ceiling into graceful 300+ handling, and the
    privacy design (no video, no audio leaves the machine).

---

## 17. Glossary

| Term | Meaning |
|---|---|
| **Proctoring** | Invigilating an exam |
| **OpenVINO** | Intel's toolkit for fast neural-network inference on CPUs |
| **IR** | OpenVINO's model format (`.xml` graph + `.bin` weights) |
| **ONNX** | Open format for neural networks, readable by OpenVINO |
| **SSD** | Single Shot (multibox) Detector: one-pass object detection at several scales |
| **YOLO / YOLOX** | "You Only Look Once" grid-based one-pass detectors; YOLOX is anchor-free |
| **Anchor-free** | Predicting box centre and size directly, without preset anchor shapes |
| **NMS** | Non-maximum suppression: removing duplicate boxes |
| **IoU** | Intersection over union, overlap measure for boxes |
| **COCO** | Common Objects in Context, an 80-class detection dataset |
| **Embedding / descriptor** | A vector representing a face; similar faces have nearby vectors |
| **Euclidean distance** | Straight-line distance between two vectors |
| **PAD / liveness** | Presentation attack detection: telling a real person from a photo or replay |
| **Moiré** | Interference pattern when photographing a screen's pixel grid |
| **Yaw / pitch / roll** | Head turning left-right / up-down / tilting |
| **EMA** | Exponential moving average, used to adapt the posture baseline |
| **FFT** | Fast Fourier transform: turns sound into frequencies |
| **Spectral flatness** | How noise-like (1) or tonal (0) a sound is |
| **Noise floor** | The room's background loudness (here the 20th percentile) |
| **VAD** | Voice activity detection |
| **Eventlet / green threads** | Cooperative lightweight threads on one OS thread |
| **WAL** | SQLite's write-ahead log mode, allowing concurrent reads during writes |
| **Back-pressure** | Limiting work in flight so a system degrades gracefully |
| **p95** | 95th percentile latency: 95% of requests were faster |
| **CSRF** | Cross-site request forgery |
| **DPDP Act 2023** | India's Digital Personal Data Protection Act |
| **Integrity score** | Netra-I's 0–100 rating of how much an attempt's flags call it into question |
| **Face re-identification** | Turning a face into a vector (here 256-d) to tell whether two pictures show the same person; cosine similarity |
| **Cosine similarity** | Angle-based similarity of two vectors: 1 = same direction, 0 = unrelated |
| **Pyodide** | CPython compiled to WebAssembly, so Python runs in the browser |
| **WebAssembly (WASM)** | A compact binary format browsers run at near-native speed |
| **bubblewrap (bwrap)** | A small Linux tool that runs a program in its own namespaces (no network, private filesystem view) without root |
| **Namespaces** | Linux feature giving a process its own view of PIDs, network, mounts, users |
| **rlimit** | Per-process resource limit (CPU seconds, memory, file size, open files) |
| **Audit hook** | A Python hook (`sys.addaudithook`) called before sensitive operations; it can refuse them and cannot be removed |
| **WebView** | An Android component that shows web pages inside an app |
| **systemd user service** | A background service run by Linux's service manager for one user, restarted if it stops |
| **Preflight** | Checks run before an exam to catch setup problems |



![alt text](image.png)