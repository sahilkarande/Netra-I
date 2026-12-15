# 🛡️ **Netra-I**

### **“A Secured Proctored Examination Platform”**

or

### **“Proctored exams that run on your campus network.”**

*(Earlier working name: ProctoGuard. The project, the code and every page are now called Netra-I.)*

---

# 🎯 **Project Description**

**Netra-I** is an offline-first proctored examination platform for colleges. One machine on the exam hall's local network serves the exam pages, checks every student's camera on the server, marks the answers and keeps the results; nothing needs the internet. A camera-based "digital invigilator" flags the moments worth a second look, and every decision stays with the faculty.

Faculty set multiple-choice, written, SQL and Python questions, watch the hall on a live console, mark written answers, review flagged attempts and decide when results are published. Students pass a short pre-exam check, take the exam on a three-column page with their camera and warnings in view, and see their result and PDF once it is published.

---

# ⭐ **Full Description (for submission / GitHub / resume)**

**Netra-I is a full-stack proctored examination system built with Flask, SQLAlchemy, Flask-SocketIO and OpenVINO. It runs entirely on a local network, analyses webcams on the server in separate worker processes, and was measured at 300 students on one 8-thread laptop with each camera checked about every 7 seconds.**

### 🔐 Proctoring & Anti-Cheating

* Pre-exam check in three steps (camera and microphone, device and connection, identity and monitoring) and a consent checkbox before Begin
* Camera checked on the server: no face, another person close to the camera, looking away, phone, book, laptop or tablet
* Identity: the face at the start is stored and later frames are compared with it on the server
* Optional ID-card check at the start: PRN, name and card photo read on the server; unclear cases go to the invigilator
* Talking detection from speech features; no sound is recorded
* Tab switches, second screens, external devices, copy and paste
* Rules per case (watch it, count it toward an automatic submit), saved as the teacher's default
* One attempt on one computer; shuffled questions and options per student
* An integrity rating (High / Medium / Low) per attempt, with the reasons

### 👨‍🏫 Faculty Features

* Create exams and separate Practical exams (SQL or Python) with a workspace and three proctoring presets
* SQL and Python questions with sample and hidden test cases, marked on the server (SQL in worker processes, Python in a bubblewrap sandbox)
* Import students and questions from CSV, Excel or JSON
* Live console: snapshots every 3 s, pause, messages, extra time, move a student to another computer, approve or reject an ID card
* Mark written answers, fix reported questions (every attempt re-marked), review one timeline of everything flagged
* Publish results, control the leaderboard, export batch reports as PDF
* Updates in the sidebar for exams created, submitted, auto-submitted, ended and results out

### 🎓 Student Features

* Sign in with PRN and password; optional face sign-in after a one-shot enrolment
* A clock that starts when the questions appear, not during the setup
* Autosave, marks for review, calculator, "report this question"
* Run SQL and Python answers on the sample data in the browser
* Result page, PDF and profile once results are published
* An Android app that opens the exam server

### 🧾 Reporting, Analytics & Operations

* Exam analytics: score bands, question accuracy, section scores, reported questions
* Batch report across several exams, as PDF
* Leaderboard shown only when results are published and the teacher turns it on
* Restarts without losing answers or timers; database backup every 5 minutes
* A health page, a busy guard for new starts, and a 15-point pre-exam check of the server
* 626 automated tests; a security check (VAPT) of 91 routes as 6 roles

---

# 🪪 **Compact Taglines (choose one)**

* **“Proctored exams that run on your campus network.”** (used on the landing page)
* **“An invigilator for every desk.”**
* **“Offline, on the LAN, on every camera.”**
* **“The camera flags it. The faculty decides.”**

---

# 🖥️ **Homepage Header Text (as on the landing page)**

**Proctored exams that run on your campus network.**
Set the paper, open the hall, and let an AI invigilator flag the moments worth a second look. Every decision stays with the faculty, and nothing needs the internet.

---

# 🎓 **Academic Abstract**

Online examinations remove printing and manual marking but leave a gap: nobody watches each candidate, and most proctoring products depend on a reliable internet connection and a cloud service. This project, **Netra-I**, is a proctored examination platform that runs entirely on a college's local network. A single server delivers the exam pages, receives each student's webcam frames over WebSocket and analyses them in separate worker processes with OpenVINO models for face detection, head pose, face re-identification, text recognition (for an optional ID-card check) and object detection (YOLOX-Nano, for phones, books and second devices). Detections are confirmed over several frames, judged against rules the teacher sets per exam, and stored with evidence images so that a person, not the software, makes the final decision. Identity during the exam is checked on the server by comparing later frames with the face seen at the start.

Besides multiple-choice and written questions, the platform supports SQL and Python practical questions: students run their answers on sample data in the browser (sql.js and Pyodide), and the server marks them against hidden test cases in isolated workers and a bubblewrap sandbox. Invigilators follow the hall on a live console with snapshots, pause, messages and extra time. The system keeps working across a server restart, backs up its database every five minutes, and was measured at 300 concurrent students on one 8-thread laptop with each camera checked about every 7 seconds. It is covered by 626 automated tests and was reviewed in a security check (VAPT) of 91 routes across 6 roles. Open items include face sign-in that still trusts a browser-computed descriptor, the lack of database migrations, and untested PostgreSQL support.

**Keywords:** online examination, proctoring, computer vision, OpenVINO, offline-first, Flask, WebSocket, code assessment, sandboxing
