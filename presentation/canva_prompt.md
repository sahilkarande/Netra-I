Create a 12-slide presentation titled "Netra-I: AI-Proctored Exams That Run Offline" for a college tech fest (C-DAC, 2026). Audience: students, faculty and judges. Tone: confident, modern, half technical, half product. Style: dark navy (#0F172A) for slides 1 and 12, white content slides, teal (#0D9488) main accent, amber (#F59E0B) second accent. Clean sans-serif, big numbers, icons in coloured circles, diagrams with boxes and arrows. Short lines, no paragraphs. Where it says [IMAGE: ...] leave a clearly marked image box for my screenshot.

Slide 1 – Title (dark)
Title: Netra-I
Subtitle: AI-proctored exams that run on one laptop, with no internet
Line: "Netra" = eye. Watches fairly, marks automatically, works anywhere.
Footer: C-DAC | Tech Fest 2026
[IMAGE: logo or eye illustration]

Slide 2 – The problem and our answer
Left, four problem cards with icons:
1. Internet – exam tools need the cloud; labs and halls often have weak or no internet.
2. Cost – commercial proctoring charges per student and needs strong machines.
3. Lecture halls – classmates behind are on every webcam, so normal AI raises false alarms.
4. Practicals – SQL and Python answers are still checked by hand.
Right, dark highlight box: "One laptop. One Wi-Fi router. 160+ students. Fully proctored, auto-marked, offline."
Bottom stat row: 160 students on one laptop, 0 errors · 9 AI models · 0 internet needed · 616 automated tests

Slide 3 – Features at a glance (3×3 grid with icons, one line each)
Exams: MCQ, short, long, SQL, Python; sections, shuffling, timers, JSON/CSV upload
AI proctoring: face, extra person, phone/book/laptop, looking away, talking
Browser checks: tab switch, second screen, headset/virtual camera, devtools, copy-paste
Identity: face login with liveness, ID-card reading, stand-in check all exam
Practical exams: code runs in the browser, marked on the server in a sandbox
Live console: watch every student, pause, add time, move device, approve ID
Marking: automatic for MCQ/SQL/Python, faculty marks long answers
Integrity rating: every flag with photo evidence and a timeline
Offline & secure: no cloud, no CDN, security-tested (VAPT)
[IMAGE: Home page, small, in a corner]

Slide 4 – The student's journey (6-step timeline) + exam page
1 Login – password + face with random head movements (liveness)
2 ID card – server reads PRN, name and photo
3 Calibrate – face saved as the identity reference
4 Write exam – 3-column page: question list | question | camera and warnings
5 Live watch – invigilator sees flags and photos instantly
6 Submit – auto-marked, integrity rating, results
[IMAGE: Exam page (3 columns), wide]

Slide 5 – Architecture (diagram)
Browser (left): face-api.js (3 models) · sql.js + Pyodide (run code locally) · camera & mic features · exam and live pages
↓ HTTPS + WebSocket over local Wi-Fi
Server (centre): Flask + Flask-SocketIO (eventlet) · login & security · proctoring rules · marking
Connected on the right:
- Vision worker pool – Intel OpenVINO, 6 models, separate processes
- Code judges – SQL in a fresh in-memory database, Python in a bubblewrap sandbox
- SQLite (WAL) + evidence photos on disk
Note: models and libraries all served from the laptop. No GPU, no cloud AI.
Small table below or beside: 9 models – Server: face detection, head pose, YOLOX-Nano (objects), text detection, text recognition, face re-identification · Browser: Tiny Face Detector, 68-point landmarks, FaceRecognitionNet

Slide 6 – AI proctoring built for real lecture halls
Three big stat callouts:
"70 of 71" – false "multiple faces" alarms removed: only a face at least ~50% of the student's own face size counts (background faces measured 9–42%, a real neighbour 92%)
"~1 s" – quick re-check when something phone-like is seen; clear sightings flag at once; zoomed pass for small phones
"Smart" – things already in view at the start are learned as background; a still phone isn't reported again and again
Flow strip: frame every few seconds → vision worker → flag with photo → student warning → invigilator console → server decides auto-submit
[IMAGE: Evidence photo with a phone boxed in red]

Slide 7 – Identity in three layers (stacked diagram)
1 Face login – registered once; liveness with random head movements, so a photo or phone screen fails
2 ID card – text detection + recognition read the card; PRN matched (2 misread digits allowed, O→0 fixed), name matched, card photo vs live face; unsure cases go to the invigilator to approve
3 During the exam – the server compares the face every 4 s with the start face; 3 of 4 mismatches flag a "different person" (~12–16 s after a swap)
Result: 0 false flags on 19 rehearsal students, 85% of simulated swaps caught
[IMAGE: ID card check screen]

Slide 8 – Practical exams: SQL and Python
Two columns:
SQL – faculty adds tables, question, model answer, test cases · student runs queries in the browser · server marks by comparing results, not text, so any correct query scores
Python – real Python 3.12 in the browser (Pyodide) · server runs test cases in a sandbox · part marks per test case, faculty can override
Sandbox box: no network, project files invisible, 3 s CPU, 256 MB, dangerous calls blocked, ~20 ms per run
[IMAGE: Practical workspace]  [IMAGE: Student writing SQL/Python]

Slide 9 – For invigilators and faculty
Live console: every student as a live tile · pause/resume one or all (clock stops) · add time mid-exam · move a student to another device · approve/reject ID cards · notifications
Results: auto-marking · integrity rating from weighted flags · attempt timeline with evidence photos · safe CSV export
Setup: guided exam creation with Standard / Strict / Light presets · choose which checks can auto-submit · warning and tab-switch limits
[IMAGE: Live console]  [IMAGE: Result / integrity page]

Slide 10 – Performance and security
Left, stat tiles:
160 students on one laptop, 0 errors · 0.65 s per frame · ~20 ms Python run · ~2 ms identity check · ~90 ms ID card
Right, security (VAPT):
91 routes × 6 roles tested · 25 security tests · 1 critical bug found and fixed
Login lockout · CSRF + Content-Security-Policy · evidence photos staff-only · every live message ownership-checked · sandboxed code · no audio recorded, face data not stored

Slide 11 – How Netra-I is different (comparison table, Netra-I column highlighted)
Columns: Feature | Netra-I | Mercer Mettl | Google Forms / Moodle | Typical student project
Works fully offline | ✓ | ✗ | ✗ | Partly
AI proctoring (face, phone, voice) | ✓ | ✓ | Plug-ins | Face only
Lecture-hall aware | ✓ | ✗ | ✗ | ✗
ID card read automatically | ✓ | Manual | ✗ | ✗
SQL + Python auto-marked | ✓ | ✓ | Limited | ✗
Live invigilator console | ✓ | ✓ | ✗ | ✗
Cost | Free | Paid per student | Free | Free
Hardware | 1 laptop, no GPU | Cloud | Server | Varies

Slide 12 – Thank you (dark)
Title: Thank you
Subtitle: Netra-I – fair exams, anywhere.
Next: 300-student hall test → multi-organisation hosting → Docker deployment
Questions?
[IMAGE: QR code or team photo]

SCREENSHOTS I WILL ADD (10)
Logo · Home page · Exam page (3 columns) · Phone evidence photo · ID card check · Practical workspace · Student SQL/Python answer · Live console · Result/integrity page · QR or team photo
