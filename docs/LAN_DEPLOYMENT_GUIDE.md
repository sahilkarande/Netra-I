# Netra-I LAN Deployment Guide
## Camera Access, ~300 Concurrent Students, and Exam-Day Checks

---

## Problem: "Camera access is denied" Error

### Root Cause
Browsers **block `navigator.mediaDevices.getUserMedia()`** (camera access) on pages loaded from non-secure origins. Specifically:

| Origin | Camera Works? | Why |
|--------|--------------|-----|
| `http://localhost:8800` | ✅ Yes | `localhost` is a "secure context" |
| `http://127.0.0.1:8800` | ✅ Yes | Loopback is a "secure context" |
| `http://192.168.1.100:8800` | ❌ **NO** | HTTP over LAN is NOT a secure context |
| `https://192.168.1.100:8800` | ✅ Yes | HTTPS is always a secure context |

**When students connect via the LAN IP over HTTP, the browser silently blocks camera access entirely.**

---

## Solution: Quick Start

### Step 1: Generate SSL Certificate (One-time)
```bash
cd /path/to/Netra-I
bash scripts/generate_lan_cert.sh
```
This creates `certs/cert.pem` and `certs/key.pem` with SAN entries for localhost AND your LAN IP.

Keep the private key private (`scripts/preflight.py` fails while others can read it):
```bash
chmod 600 certs/key.pem
```

### Step 2: Start Server with HTTPS
```bash
python app.py --ssl
```
Or use the convenience launcher (it generates the certificate first if it is missing):
```bash
bash scripts/start_lan_exam.sh
```
For an exam, run it as a service instead, so it restarts by itself (see
[Run it as a service](#run-it-as-a-service) below).

### Step 3: Student Browser Setup
Since the certificate is self-signed, students need to accept it **once**:

1. Open Chrome/Edge browser
2. Navigate to `https://<SERVER_IP>:8800`
3. Click **"Advanced" → "Proceed to site (unsafe)"**
4. Camera permissions will now work normally

> **Tip**: For Chrome, students can also enable `chrome://flags/#allow-insecure-localhost` to bypass certificate warnings.

Students on Android phones or tablets can use the app instead (see [Android app](#android-app));
it needs no certificate step.

### Step 4: Check the server before every exam
Run `venv/bin/python scripts/preflight.py` and fix every FAIL. See
[Before the exam: preflight](#before-the-exam-preflight), and also
[Backups during an exam](#backups-during-an-exam) and [Health page](#health-page).

---

## What Was Changed (October 2026, kept for history)

These were the fixes that made the camera work over the LAN. Several files named here have
since been renamed or rewritten (`exam.js` and `routes.py` no longer exist; camera handling is
in `frontend/templates/student/take_exam.html`, the exam routes in `backend/routes/exam.py`),
and camera checks now run in separate vision worker processes. See the
[technical reference](README_TECHNICAL.md) for the current design.

### 1. Frontend (`exam.js`) — Camera Permission Handling
- **Secure context detection**: Checks `window.isSecureContext` before calling `getUserMedia()` and shows a clear error message if HTTPS is needed
- **Permissions API pre-check**: Uses `navigator.permissions.query({ name: 'camera' })` to detect if camera is already denied
- **Detailed error messages**: Each `getUserMedia()` error type (`NotAllowedError`, `NotFoundError`, `NotReadableError`, `OverconstrainedError`, `SecurityError`) gets a specific, student-friendly message with steps to fix
- **Auto-retry with exponential backoff**: Camera access retries 3 times (1s, 2s, 4s delays) before asking for manual intervention
- **Fallback constraints**: If the camera doesn't support the requested resolution, automatically retries with `{ video: true }` minimal constraints

### 2. Frontend (`take_exam.html`) — Template Fixes
- **Removed duplicate `initExam()` call**: The old template called `initExam()` twice (once in DOMContentLoaded and once in a separate script tag), wasting resources
- **Early HTTPS warning**: Students see an immediate warning if the page isn't loaded over HTTPS on a non-localhost origin
- **Added `examId` to config**: The exam ID was missing from the `initExam()` config, preventing Socket.IO room joining

### 3. Backend (`app.py`) — HTTPS & Headers
- **`--ssl` CLI flag**: `python app.py --ssl` enables HTTPS using `certs/cert.pem` / `certs/key.pem`
- **`Permissions-Policy` header**: Tells the browser that camera and microphone are allowed for this origin
- **`Feature-Policy` header**: Legacy version of Permissions-Policy for older browsers
- **Auto LAN IP detection**: Server startup shows the correct HTTPS URL students should use
- **Secure session cookies**: `SESSION_COOKIE_SECURE` is automatically set when SSL is enabled

### 4. Backend (`routes.py`) — Scalability Fixes
- **Shared face cascade classifier**: Previously, `cv2.CascadeClassifier()` was loaded from disk on **every single frame** for every student. With 300 students × 1 frame/3 seconds = 100 disk I/O operations per second! 🔥 Now loaded **once** at module startup and shared across all threads
- **Thread-safe proctor instances**: Added `threading.Lock()` to `PROCTOR_INSTANCES` dict access
- **Proctor cleanup function**: `cleanup_proctor_instance()` frees memory when exams end

### 5. New Scripts
- **`scripts/generate_lan_cert.sh`**: Generates self-signed SSL cert with SAN entries for all detected LAN IPs
- **`scripts/start_lan_exam.sh`**: One-command launcher that generates certs if needed and starts the server

---

## Architecture for ~300 Concurrent Students

### Current architecture
```
Students (300)  →  HTTPS  →  Flask + Socket.IO (eventlet, one process)
   ↕                              ↕
getUserMedia()              vision worker processes (OpenVINO)
 (browser or Android app)   one per 8 CPU threads
   ↓                              ↕
 640×480 JPEG frame         flags + evidence → DB (SQLite, WAL)
 every 3 s (stretched
 when the server is busy)
```

The web process never analyses frames itself, so pages, autosaves and the live console stay
fast however busy the cameras are. When there is more work than CPU, each student is checked a
little less often instead of falling behind.

### Measured
On a busy 8-thread laptop: **300 students** with each camera checked about every 7 s, **400**
with pages still instant and checks about every 10 s. SQLite kept up at 400 students, so
PostgreSQL is not needed at this scale (it is also untested). A dedicated exam server will do
better; re-measure on exam-day hardware with `scripts/load_test.py`. Details: technical
reference, section 14.

### If you need more scale
Run the app behind nginx (see [Ready-made nginx setup](#ready-made-nginx-setup)). Several web
processes would need Redis for Socket.IO, which is not wired yet; keep gunicorn at one worker
(`-w 1`).

---

## Troubleshooting

### Camera still not working after HTTPS?
1. **Check the certificate covers the IP**: Run `openssl x509 -in certs/cert.pem -text -noout | grep -A1 "Subject Alternative Name"` — your LAN IP should be listed
2. **Regenerate certificate**: If IP changed, run `bash scripts/generate_lan_cert.sh` again
3. **Chrome flag**: Navigate to `chrome://flags/#unsafely-treat-insecure-origin-as-secure` and add `http://YOUR_LAN_IP:8800`

### Students can't connect at all?
1. **Firewall**: Ensure port 8800 is open: `sudo ufw allow 8800`
2. **Same network**: Students must be on the same LAN/WiFi network
3. **IP changed**: The server's IP may have changed — check with `hostname -I`

### Server slow or refusing new starts under load?
1. **Look at `/health`** on the server: `curl -k https://localhost:8800/health` shows workers,
   frames waiting, check interval, memory, disk, open files and active students
2. **Open files**: every student is an open socket. The server raises its own limit to the hard
   limit at start-up, and the service sets 65535; preflight warns if the hard limit is low
3. **Memory and disk**: new starts wait when memory is under 400 MB or disk under 1 GB; close
   other programs or free space

### Android app shows an error page?
The server's address does not match the one built into the app (`10.212.5.225`). Give the
server that fixed address on the router, or rebuild the app (see [Android app](#android-app)).

---

## Ready-made nginx setup

`deploy/nginx_netra_i.conf` is a template for terminating TLS at nginx in front of the app.
Install it with:

```bash
bash deploy/deploy_nginx.sh
```

The script fills in this checkout's path for the certificates, installs the site, tests the
config and restarts nginx. Behind nginx, start the app **without** `--ssl` (nginx proxies plain
HTTP to `127.0.0.1:8800`), with `USE_SSL=true` (secure cookies) and `TRUST_PROXY=1`. Without
`TRUST_PROXY` every request looks like it comes from the server itself, so lockouts per computer
stop working and anyone gets the full `/health` detail. Without nginx, leave `TRUST_PROXY` off.

## Offline operation

Netra-I needs no internet access. Every library, font and face-recognition model is served from
`frontend/static/vendor/` (see the README there for versions and sources), and
`tests/test_offline.py` fails if a page starts loading anything from outside again.

Before an exam, rehearse with the WAN cable unplugged: log in as a student, pass the system
check and identity check, answer a question, and submit.

## Backups during an exam

The server copies the database by itself every 5 minutes while it runs (SQLite online backup, so
the copy is consistent even while students are writing) and keeps the newest 48 (4 hours). By
default they go to `instance/backups`, on the same disk. Point them at a USB stick or a second
disk, so a dead disk does not take the answers with it:

```bash
NETRA_BACKUP_DIR=/media/usb/netra-backups      # in .env
# or, in deploy/netra.service:  Environment=NETRA_BACKUP_DIR=/media/usb/netra-backups
```

`NETRA_BACKUP_EVERY` (seconds, default 300) and `NETRA_BACKUP_KEEP` (default 48) change the
interval and the number kept. `/health` shows the last backup; preflight warns when backups go
to the same disk.

To restore: stop the server, copy the newest backup over `instance/exam_platform.db`, start the
server again.

An extra copy by hand is still possible, also safe during an exam and integrity-checked:

```bash
python scripts/backup_db.py --dest /media/usb/netra-backups
```

---

## Before the exam: preflight

Run this on the exam server before every exam. It changes nothing:

```bash
venv/bin/python scripts/preflight.py
```

Each line is PASS, WARN (works, but fix it if you can) or FAIL (fix before the exam); it exits
with 1 when anything fails. The 15 checks:

| Check | What it looks at |
|---|---|
| Admin password | FAIL if an admin account uses a common password |
| HTTPS certificate | `certs/cert.pem` and `key.pem` present; FAIL if others can read the key (`chmod 600 certs/key.pem`) |
| Open ports | WARN for every port other than 8800 open to the network |
| Server running | something listening on port 8800 |
| Network address | this machine's address vs the one built into the Android app (`NETRA_APP_IP`, default `10.212.5.225`) |
| AI models | all six model sets in `ai_models/` |
| Offline libraries | face-api, Pyodide, sql.js, Socket.IO, Bootstrap served locally |
| Python sandbox | bubblewrap can run a test program |
| Disk space | 5 GB free or more (FAIL under 1 GB) |
| Memory | 4 GB available or more |
| Clock | the system clock is synchronised |
| Open-file limit | the hard limit allows a full hall |
| Database | SQLite integrity check |
| Backups | the backup folder is writable, and on another disk |
| Session key | kept across restarts, so nobody is logged out |

### Close other open ports
Students on the exam network can reach every service this machine listens on. Stop what the
exam does not need, or allow only the exam port through the firewall, for example:

```bash
sudo ss -ltnp                 # what is listening, and which program
sudo ufw default deny incoming
sudo ufw allow 8800/tcp
sudo ufw enable
```

Allow SSH (`sudo ufw allow 22/tcp`) too if you manage the server remotely.

### Check the clock
Exam start and end times use the server's clock. Check it is synchronised:

```bash
timedatectl                   # "System clock synchronized: yes"
```

With no internet in the hall, NTP cannot reach a time server: set the time by hand before the
exam (`sudo timedatectl set-ntp false`, then `sudo timedatectl set-time 'YYYY-MM-DD HH:MM:SS'`)
and check it against a phone. Preflight
then still warns that the clock is not synchronised; that is expected offline once you have
checked the time yourself.

---

## Run it as a service

```bash
sh scripts/install_service.sh
```

This installs `deploy/netra.service` as a systemd **user** service that runs
`venv/bin/python app.py --ssl`, starts at login, restarts within 3 s if it ever stops, allows
65535 open files, and keeps running when nobody is logged in (`loginctl enable-linger`). The
service file expects the project at `~/Project2/Netra-I`; edit `WorkingDirectory` and
`ExecStart` otherwise. To send backups to a USB stick, uncomment the `NETRA_BACKUP_DIR` line in
it and run the install again.

```bash
systemctl --user status netra      # is it running?
journalctl --user -u netra -f      # its log
systemctl --user stop netra        # stop it (e.g. to run by hand)
```

After a restart students carry on: answers, timers, pauses, warnings, the stored face and the
calibration are in the database and handed back to the vision worker, and the pages reconnect.

---

## Health page

```bash
curl -k https://localhost:8800/health
```

Anyone gets `{"status": "ok"}` or `{"status": "busy"}`. An admin, or a request from the server
itself, also gets the detail: vision workers, frames waiting, check interval, load, memory, disk,
open files, students active in the last minute and the last backup.

**Busy** means new exam starts are asked to try again in a minute: the vision workers cannot keep
up even at the longest check interval, memory is under 400 MB (`NETRA_MIN_MEMORY_MB`), disk under
1 GB (`NETRA_MIN_DISK_MB`), or open files are over 85% of the limit. Students already writing are
never refused.

---

## Android app

`mobile/android/` holds a small Android app (Android 7.0 / API 24 and newer) that opens the exam
server in a WebView with camera and microphone, keeps the screen on, and opens links to other
sites in the normal browser.

The server address is **built into the app**: `https://10.212.5.225:8800/`, set in
`mobile/android/src/in/cdac/netra/MainActivity.java`:

```java
static final String HOST = "10.212.5.225";
```

The app accepts any certificate error from that address (trust by address, no certificate
pinning), so the self-signed certificate needs no student step; other addresses are refused.
Camera and microphone are granted only to that address.

So the exam server must have that address. Reserve it for the server on the router (a fixed IP,
or a DHCP reservation). Preflight's *Network address* check warns when the machine has another
address.

If the server's address has to change, edit `HOST` in `MainActivity.java`, rebuild and
reinstall the app, and set `NETRA_APP_IP` to the new address so preflight checks it:

```bash
sh mobile/android/build.sh         # → mobile/android/Netra-I.apk
```

The build uses only the Android SDK build tools (no Gradle): it expects the SDK in
`$ANDROID_HOME` (default `~/Android/Sdk`) with build-tools 35.0.0 and platform android-34, plus
`javac`, `keytool` and `zip`. It signs with `mobile/android/netra-debug.keystore`, creating it on
the first build. The APK and the keystore are not in git. Copy the APK to each device by USB and
install it (allow installing from unknown sources).
