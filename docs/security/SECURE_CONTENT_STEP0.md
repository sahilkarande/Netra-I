# Secure examination content — Step 0: current-state assessment

Answers the "First task for Claude" in `NETRA_I_Secure_Examination_Encryption_Plan.md`
(project meeting, Dec 2026). **No code was changed.** Inspected at commit `626308f`, branch
`fix/phase2-hardening`, 15 Dec 2026.

Short version: today **nothing is encrypted**. Questions, answer keys and student answers
are plain text in the database, and copies of them also sit in automatic backups, deleted-exam
archives, split-paper downloads, PDFs and the `data/` folder. Anyone with the admin SQL console
or a copy of the database file can read all of it. The feasible design for an **offline, single
machine** setup is different from the plan's cloud KMS assumption; see §6 and the decisions in §7.

---

## 1. Architecture and relevant file map

One Flask + Socket.IO process (eventlet) on one machine on the campus LAN, SQLite
(`instance/exam_platform.db`, WAL mode), OpenVINO vision workers in separate processes, no
internet at the venue. Three roles in one column `users.role` (`admin`, `faculty`, `student`);
faculty scoped by `users.department`.

| Area | Files |
|---|---|
| Models | `backend/models.py`: `Exam` (`practical_spec`), `Question` (`question_text`, `option_a..d`, `correct_answer`, `accepted_answers`, `sql_spec`), `StudentExam` (`question_order`, `option_mapping`, `total_points`), `StudentAnswer` (`selected_answer`, `answer_text`, `is_correct`, `points_earned`, `auto_detail`) |
| Question upload / editing | `routes/faculty.py` (`/faculty/exam/<id>/upload`, `preview_questions`, `question/<qid>/fix`, split-questions), `routes/sql_questions.py`, `routes/python_questions.py`, `routes/practical.py`, `services/exam_builder.py`, `services/question_splitter.py` |
| Delivery to students | `routes/exam.py` `take_exam` → `templates/student/take_exam.html` (the whole paper is rendered into one page after the access key) |
| Answers | `routes/exam.py` `/api/save-answer`, `/submit_exam/<id>` |
| Scoring and marking | `services/exam_service.py` (`calculate_student_score`, `_mark_written`, `_mark_sql`, `_mark_python`, `rescore_exam`), `services/sql_judge.py` + `sql_pool.py`, `services/py_judge.py`, `routes/faculty.py` `/marking` |
| Results | `routes/faculty.py` (`publish-results`, `analytics`, `review-exam`, `student_report`), `routes/student.py`, `services/pdf_generator.py`, `templates/student/result.html` |
| Copies at rest | `services/backup.py` (SQLite copy every 5 min, 48 kept), `services/retention.py` (`instance/deleted_exams/*.json`), `data/` (faculty question banks, gitignored), split-paper ZIP downloads |
| Admin SQL console | `routes/admin.py` `/admin/sql_console/run` (any SQL; writes behind an "Allow changes" switch) |
| Role checks | `staff_required` in `routes/faculty.py`, `_is_admin()` in `routes/admin.py`, department scoping helpers in `routes/faculty.py` / `services/account_service.py` |

Reach of a change: `correct_answer` is read in 13 files, `sql_spec` in 11, `question_text` in
14, student answers in 8. Encrypting these columns touches upload, delivery, scoring, marking,
analytics, PDFs, the splitter and the load test.

## 2. Data flow today (what is plain text where)

| Data | Created | Stored | Read by |
|---|---|---|---|
| **Question paper** (text, options, SQL/Python statement, sample tables) | Faculty uploads CSV/Excel/JSON (read in memory, not saved to disk) or types it in an editor | `question` table, plain text; also `data/` on the server, faculty laptops, split ZIPs, backups, deleted-exam archives | Faculty (exam page, analytics, marking, fix), admin (SQL console, all exams), students (whole paper at once after the access key) |
| **Answer key** (`correct_answer`, `accepted_answers`, `sql_spec`: hidden test cases and correct query/program; `exam.practical_spec`) | Same upload, same row as the question | Same table and row as the question, plain text; same copies | Scoring (at every save/submit), faculty pages, PDFs, admin; **students after publish** (result page shows accepted answers; PDF shows the correct option) |
| **Student responses** | Browser autosave `/api/save-answer` | `student_answer`, plain text; backups; archives | Scoring, live console (progress counts only), marking page, analytics, PDFs, admin |
| **Results** | `calculate_student_score` on submit (instant), re-marking, faculty marks | `student_exam.total_points`, `student_answer.points_earned` | Faculty, admin, students once published |

Good already: hidden SQL/Python test cases and correct queries are never sent to the browser
(`sql_judge.student_view`, `py_judge.student_view`); the paper is not rendered until the access
key is accepted; uploaded question files are not kept on disk; no log line writes question or
answer text (checked: the only answer-related log line writes counts and ids).

## 3. Role and permission enforcement today

- Server-side on every route: `staff_required` (faculty or admin) for every faculty route;
  admin-only checks in `admin.py`; students limited to their own attempt in every route and
  Socket.IO event (verified by the 612-request sweep in the VAPT, `tests/test_vapt.py`).
- Faculty limited to their department's exams and students (Phase 1 P0-1, P1-9).
- **Admin sees everything**, by design: all exams, all students, and the SQL console.
- No permission system beyond the role string. An ESO would be a fourth role value or a flag
  on a user; there is no permissions table.

## 4. SQL console, files, backups: what they expose

| Path | Exposure today |
|---|---|
| Admin SQL console | `SELECT * FROM question` returns every paper and key; `student_answer` returns every response. Runs on the live database connection |
| `instance/exam_platform.db` (+ `-wal`) | Everything, readable by the OS user that runs Netra-I (and by root) |
| `instance/backups/` (or `NETRA_BACKUP_DIR`, often a USB stick) | 48 full copies of the database: whoever holds the stick holds every paper and key |
| `instance/deleted_exams/*.json` | Full questions, keys and answers of deleted exams for 30 days |
| `data/` | Faculty question banks as CSV/Excel/JSON on the server |
| Split-paper ZIP / CSV / JSON downloads | Questions **with** correct answers, saved on the faculty machine |
| PDFs (result, batch report) | Questions and correct options |
| `py_judge` temp dirs | Student program for ~20 ms in a sandbox; deleted after |

## 5. Trust boundaries (today)

```
 Faculty laptop                       Exam server (one machine, offline LAN)                     Student browser
 ─────────────                        ──────────────────────────────────────                     ───────────────
 question file ──upload (TLS)──▶ Flask process (plaintext in memory)
 (plaintext;                         │
  split ZIPs)                        ├─▶ SQLite: question, answer key, responses  ◀── SQL console (admin)
                                     │      (PLAINTEXT)
                                     ├─▶ backups/ every 5 min (PLAINTEXT) ──▶ USB stick
                                     ├─▶ deleted_exams/*.json (PLAINTEXT)
                                     ├─▶ data/ question banks (PLAINTEXT)
                                     │
                                     ├── whole paper after access key ──(TLS)──────────────▶ paper (plaintext,
                                     │                                                         by necessity)
                                     ◀── answers autosave ───────────────(TLS)─────────────── answers
                                     │
                                     └─▶ scoring with answer key (in process) ─▶ marks ─▶ faculty / PDFs / students
```

The only encryption today is TLS on the wire. Everything at rest is plain text, and the
server process and its OS user see everything.

## 6. Minimal-change proposal

### 6.1 What the venue setup allows

The plan assumes a managed KMS/HSM. The exam hall has **no internet**, and the admin and the
server operator are usually **the same person on the same machine**. Two consequences:

1. A cloud KMS cannot be used during the exam. Key custody must be local: a passphrase held by
   the ESO, or a key file on a USB stick the ESO keeps, or a smart card/YubiKey (needs hardware).
2. Whatever decrypts on that machine can be read by root on that machine **while it is
   unlocked**. Encryption can protect against: other faculty, the SQL console, database copies,
   backups, stolen disks or USB sticks, and the admin *before and after* the exam window. It
   cannot protect against someone with root on the live server during the exam. This should be
   written into the threat model (decision D1), not hidden.

### 6.2 Proposed design (one new module, one new role)

**Library:** `cryptography` (AES-256-GCM, X25519/HKDF, scrypt) — established, maintained. It is
**not installed** today; it needs one online `pip install` (wheel copied to the offline machine).
No custom algorithms.

**Keys (envelope encryption):**

| Key | Purpose | Where it lives |
|---|---|---|
| **Paper DEK** (one per exam, random 256-bit) | Encrypts `question_text`, options, SQL/Python statement and sample tables | Wrapped by the Release KEK; plaintext only in server memory between *ESO unlock* and exam close |
| **Key DEK** (one per exam, separate) | Encrypts `correct_answer`, `accepted_answers`, hidden tests / correct query, `practical_spec` | Wrapped by the Processing key; plaintext only in memory during an authorised scoring run |
| **Release KEK** | Wraps paper DEKs | Derived from the ESO passphrase (scrypt) or read from the ESO's USB key file; never stored |
| **Processing key pair** (X25519) | Public half on the server: wraps key DEKs and encrypts responses, so the server can lock but not unlock. Private half: result processing only | Private key only on the ESO's USB / passphrase-protected file, brought in for result processing |

**Module:** `backend/services/secure_content.py` (encrypt/decrypt, key wrapping, in-memory key
cache with expiry, audit) + one table `exam_key` (exam id, wrapped DEKs, algorithm, key version,
status, unlocked_by/at) + `protected` flag on `Exam` + an audit table (`secure_audit`, no
plaintext, no keys).

**Flow mapped to the plan's phases:**

| Phase | Change in Netra-I |
|---|---|
| A — Faculty prepares | Upload and editors unchanged until faculty presses **Protect**. Then the server encrypts the paper and key columns and blanks the plain columns. After that, faculty pages show metadata (counts, marks, sections) and "protected" instead of text. Faculty still sees it before protecting (they wrote it) |
| B — ESO releases | New ESO page: list of protected exams (metadata only) → **Unlock for exam window** with passphrase / USB key. Paper DEK is held in memory until the window closes (or server stops). Unlock is refused outside the scheduled window |
| C — Student sits | `take_exam` decrypts the paper in memory for the eligible student only (existing checks unchanged). Nothing else changes for students |
| D — Close / package | Responses encrypted on save with the processing public key (per-answer or per-attempt record, AES-GCM + X25519). An export button produces a signed, versioned package (per-attempt records with their own tags) |
| E — Faculty submits | Recommended: **internal hand-off** (package never leaves the server). Upload page only if the meeting confirms a real multi-centre transport need |
| F — Processing | Authorised processor brings the private key → server decrypts key DEK + responses in memory → existing `calculate_student_score` / judges run → marks stored → existing publish flow. Written answers: only assigned evaluators get decrypted text on the marking page |

**What it closes:** SQL console, database copies, backups, USB backup sticks, deleted-exam
archives and other faculty all see ciphertext. The split ZIPs, PDFs and the student result page
need policy changes (§7 D6).

### 6.3 Behaviour that changes (must be accepted, not silent)

- **Instant scoring on submit stops** for protected exams: marks come from the processing run.
  The live console's progress counts still work (answer present yes/no is not secret).
- **Question reports / "fix the key"**, analytics per question, and re-marking need the
  processing key, so they move into the processing step.
- **SQL/Python "Run"** in the browser keeps working (sample only). Server-side judging moves to
  processing.
- **Results page and PDF** currently show students the correct option and accepted answers;
  keep, hide, or show only after processing (D6).
- **Key loss = exam loss.** No recovery without a second key holder or an escrow copy (D7).

### 6.4 Suggested build order (each its own reviewed change, behind `protected` per exam)

1. Proof of concept on synthetic data (plan Step 2): module + `exam_key` + tests showing a DB
   dump, backups and the SQL console contain no plaintext, tag failure on tampering, wrong
   passphrase/expired window refused, keys never in logs or rows.
2. Paper protection + ESO unlock (phases A–C).
3. Answer-key separation + processing run (phase F) for MCQ and short answers.
4. Encrypted responses + package (D–E).
5. SQL/Python judges and written marking in processing; PDFs and result page.
6. Security tests (plan Step 6) and a rehearsal; existing 626 tests stay green throughout.

Schema changes follow the current pattern (`ensure_schema_columns` at start-up, additive,
reversible by ignoring new columns). Alembic is still not in place (audit P1-11).

## 7. Decisions needed from the project owner

| # | Decision | Recommendation |
|---|---|---|
| D1 | **Threat model:** protect against faculty only, or also admin / database / backup holders? Accept that root on the live server during the exam is out of scope? | **Decided 15 Dec 2026:** protect against faculty, admin, and anyone holding database or backup copies. Root on the live server while an exam is unlocked is out of scope |
| D2 | **Key custody offline:** ESO passphrase, USB key file, or hardware token? | **Decided 15 Dec 2026:** passphrase **and** a key file on a USB stick, both needed to unlock; no extra hardware |
| D3 | **Who is the ESO?** New role value `eso`, or a flag on an admin/faculty account? Can the ESO also be the admin? | **Decided 15 Dec 2026:** new role `eso`, a separate account that is never the admin's. Still open: how the ESO account is created so the admin never learns its password (for example, created from the server console by the ESO themself) |
| D4 | **Where decryption happens:** on the exam server (feasible now) or in the browser (much harder, weak on endpoints)? | **Decided 15 Dec 2026:** on the exam server, in memory only, during the unlocked exam window |
| D5 | **Instant scoring:** acceptable to lose it for protected exams (marks after the processing run)? | **Decided 15 Dec 2026:** accepted, per exam: the teacher marks an exam *Protected*; only those exams lose instant marks, ordinary exams keep them |
| D6 | **After results:** may students still see the correct option / accepted answers? May faculty export split papers with keys? | **Decided 16 Dec 2026:** for protected exams, students see the correct option and accepted answers only after the marking run and publication of results. (Split export with keys: still open, recommended to require the ESO) |
| D7 | **Key loss and recovery:** second key holder or sealed escrow copy? | **Decided 16 Dec 2026:** (a) the ESO keeps a second USB stick with a copy of the key file, stored apart from the first; it is useless without the passphrase. (b) One sealed escrow copy of the kit, wrapped with the HoD's own passphrase, opened only in an emergency and logged. (c) Keys are never e-mailed and never stored on the server or in any login |
| D8 | **Written answers:** may the setting faculty read and mark them? | **Decided 16 Dec 2026:** the ESO's marking run opens the sealed answers and writes a readable copy for hand marking and results; the sealed copy stays as the tamper-proof original and every re-run reads it. Answers are protected from the exam until marking. (Assigned evaluators: still open) |
| D9 | **Package transport:** internal hand-off, or real download/upload between centres? | **Decided 16 Dec 2026:** internal hand-off for processing. In addition, **encrypted** copies only: the response package (and, if wanted, the encrypted paper) can be e-mailed to the ESO's registered address after the exam, from a connected machine, as an off-site backup, and downloaded from the ESO's own login. Notification e-mails ("exam unlocked", "package ready") carry no secrets. Decryption keys and key files are never e-mailed |
| D10 | **Dependency:** approve adding `cryptography` (one online install, wheel copied offline)? | **Done 15 Dec 2026:** `cryptography` 51.0.1 + `cffi` 2.1.1 pinned in `requirements.txt` |
| D11 | **Existing exams:** protect old exams retroactively, or new exams only? | New exams only; old ones stay as they are |

D1–D5 were settled on 15 Dec 2026, so step 1 (proof of concept) can start without touching
any existing page. D6–D11 can be decided while it is built; D10 (the `cryptography` library)
is needed before the first line of code.
