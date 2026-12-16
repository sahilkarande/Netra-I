"""
Secure Proctored Exam Platform
Main Application File - Enhanced Version with Socket.IO Binary Proctoring
Now with: HTTPS/LAN support, camera permission headers, scalability for ~300 users
"""

import eventlet
eventlet.monkey_patch()


from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session, g
from flask_login import login_required, current_user, logout_user
import errno
import os
import posixpath
import re
import sys
import socket
import time
from dotenv import load_dotenv
from sqlalchemy import text
from backend.database import db, login_manager
import traceback
from datetime import timedelta
from urllib.parse import unquote
from backend.models import User, Exam, Question, StudentExam, StudentAnswer, ActivityLog

# Load environment variables
load_dotenv()


def get_lan_ip():
    """Detect the machine's LAN IP address."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "0.0.0.0"


# Columns added after a table's first creation. db.create_all() creates missing
# TABLES but never adds columns to a table that already exists, so anything
# introduced later has to be ALTERed in here.
LATE_COLUMNS = {
    'exam': {
        'times_utc': 'BOOLEAN DEFAULT 0',
        'allow_calculator': 'BOOLEAN DEFAULT 0',
        'kind': "VARCHAR(20) DEFAULT 'mcq'",
        'practical_spec': 'TEXT',
        'is_protected': 'BOOLEAN DEFAULT 0',
        'protected_at': 'DATETIME',
        'protected_by': 'INTEGER',
        'marked_at': 'DATETIME',
        'marked_by': 'INTEGER',
        'bank_mode': 'VARCHAR(12)',
        'bank_rules': 'TEXT',
        'bank_draw': 'TEXT',
    },
    'student_exam': {
        'device_token': 'VARCHAR(64)',
        'device_switches': 'INTEGER DEFAULT 0',
        'marked_questions': 'TEXT',
        'extra_seconds': 'INTEGER DEFAULT 0',
        'paused_at': 'DATETIME',
        'paused_seconds': 'INTEGER DEFAULT 0',
        'pause_reason': 'VARCHAR(200)',
        'id_card_status': 'VARCHAR(20)',
        'id_card_detail': 'TEXT',
        'id_card_path': 'VARCHAR(300)',
        'id_card_at': 'DATETIME',
        'id_card_tries': 'INTEGER DEFAULT 0',
        'face_ref': 'BLOB',
        'questions_at': 'DATETIME',
        'calibration_state': 'TEXT',
        'drawn_questions': 'TEXT',
    },
    'question': {
        'scoring': "VARCHAR(10) DEFAULT 'normal'",
        'section': 'VARCHAR(80)',
        'question_type': "VARCHAR(10) DEFAULT 'mcq'",
        'accepted_answers': 'TEXT',
        'sql_spec': 'TEXT',
        'paper_env': 'TEXT',
        'key_env': 'TEXT',
        'key_auto': 'BOOLEAN',
        'difficulty': 'VARCHAR(10)',
        'contributed_by': 'INTEGER',
    },
    'student_answer': {
        'answer_text': 'TEXT',
        'marked_by': 'INTEGER',
        'marked_at': 'DATETIME',
        'feedback': 'VARCHAR(1000)',
        'auto_detail': 'TEXT',
        'answer_env': 'TEXT',
    },
    'users': {
        'password_changed': 'BOOLEAN DEFAULT 0',
        'password_changed_at': 'DATETIME',
        'password_hint': 'VARCHAR(255)',
        'default_results_published': 'BOOLEAN DEFAULT 0',
        'default_show_leaderboard': 'BOOLEAN DEFAULT 1',
        'created_by': 'INTEGER',
        'proctor_defaults': 'TEXT',
        'notifications_seen_id': 'INTEGER DEFAULT 0',
        'notifications_cleared_id': 'INTEGER DEFAULT 0',
    },
    'face_enrollment': {
        'is_locked': 'BOOLEAN DEFAULT 1',
        'enrolled_by': 'INTEGER',
        'reset_by': 'INTEGER',
        'reset_at': 'DATETIME',
        'liveness_score': 'FLOAT',
        'liveness_method': 'VARCHAR(40)',
    },
    'face_login_attempt': {
        'liveness_passed': 'BOOLEAN',
        'spoof_score': 'FLOAT',
        'liveness_detail': 'TEXT',
        'stage': 'VARCHAR(20)',
    },
}


def portable_ddl(ddl, dialect):
    """LATE_COLUMNS are written for SQLite. PostgreSQL wants TIMESTAMP, not
    DATETIME, and true/false, not 1/0, as boolean defaults."""
    if dialect == 'sqlite':
        return ddl
    out = re.sub(r'\bDATETIME\b', 'TIMESTAMP', ddl)
    if out.upper().startswith('BOOLEAN'):
        out = re.sub(r'DEFAULT\s+1\b', 'DEFAULT true', out)
        out = re.sub(r'DEFAULT\s+0\b', 'DEFAULT false', out)
    return out


def ensure_schema_columns():
    """Lightweight additive migration for columns added after first deploy."""
    from sqlalchemy import inspect

    dialect = db.engine.dialect.name
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())

    for table, additions in LATE_COLUMNS.items():
        if table not in tables:
            continue        # create_all() will have made it with every column

        existing = {col['name'] for col in inspector.get_columns(table)}
        for name, ddl in additions.items():
            if name in existing:
                continue
            try:
                db.session.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {portable_ddl(ddl, dialect)}'))
                db.session.commit()
                print(f"✅ Added {table}.{name}")
            except Exception as e:
                db.session.rollback()
                print(f"⚠️  Could not add {table}.{name}: {e}")


# Indexes and uniqueness added after tables already existed in the field.
# (name, table, columns, unique). Unique ones stop duplicate attempts/answers.
LATE_INDEXES = [
    ('uq_student_exam_student_exam', 'student_exam', ('student_id', 'exam_id'), True),
    ('uq_student_answer_attempt_question', 'student_answer', ('student_exam_id', 'question_id'), True),
    ('ix_student_exam_student_id', 'student_exam', ('student_id',), False),
    ('ix_student_exam_exam_id', 'student_exam', ('exam_id',), False),
    ('ix_question_exam_id', 'question', ('exam_id',), False),
    ('ix_exam_violation_student_exam_id', 'exam_violation', ('student_exam_id',), False),
    ('ix_activity_log_student_exam_id', 'activity_log', ('student_exam_id',), False),
    ('ix_users_created_by', 'users', ('created_by',), False),
]


def ensure_schema_indexes():
    """Add missing indexes/unique constraints to existing tables.

    A unique index cannot be created while duplicates exist; that is reported
    rather than fixed automatically, because merging attempts is a decision for
    a person, not a start-up script.
    """
    from sqlalchemy import inspect

    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    for name, table, cols, unique in LATE_INDEXES:
        if table not in tables:
            continue
        covered = [i for i in inspector.get_indexes(table)
                   if tuple(i['column_names']) == cols and (bool(i.get('unique')) or not unique)]
        if unique:
            covered += [u for u in inspector.get_unique_constraints(table)
                        if tuple(u['column_names']) == cols]
        if covered:
            continue
        kind = 'UNIQUE INDEX' if unique else 'INDEX'
        try:
            db.session.execute(text(
                f'CREATE {kind} IF NOT EXISTS {name} ON {table} ({", ".join(cols)})'))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            print(f"⚠️  Could not create {name} on {table}: {e}")


def convert_exam_times_to_utc():
    """One-off data fix: exam windows used to be stored in the hall's local
    time and compared with UTC, so exams opened and closed hours late. Rows
    saved before the fix carry times_utc = 0; convert them once."""
    from backend.models import Exam
    from backend.services.time_service import local_to_utc

    pending = Exam.query.filter(db.or_(Exam.times_utc == False, Exam.times_utc.is_(None))).all()  # noqa: E712
    for exam in pending:
        exam.start_time = local_to_utc(exam.start_time)
        exam.end_time = local_to_utc(exam.end_time)
        exam.times_utc = True
    if pending:
        db.session.commit()
        print(f"✅ Converted the open/close times of {len(pending)} exam(s) to UTC")


# Kept as an alias so older call sites keep working.
ensure_user_columns = ensure_schema_columns


def load_secret_key(instance_path):
    """SECRET_KEY from the environment, else a random key persisted on disk.

    A hard-coded fallback would let anyone who has read this repository forge
    session cookies, so the fallback is generated once per installation.
    """
    key = os.getenv('SECRET_KEY')
    if key:
        return key

    import secrets
    os.makedirs(instance_path, exist_ok=True)
    key_file = os.path.join(instance_path, '.secret_key')
    try:
        with open(key_file) as f:
            key = f.read().strip()
        if key:
            return key
    except FileNotFoundError:
        pass

    key = secrets.token_hex(32)
    with open(key_file, 'w') as f:
        f.write(key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    print(f"🔑 Generated a new SECRET_KEY in {key_file}")
    return key


STAFF_ROLES = ('faculty', 'admin')


def create_app():
    """Application factory"""
    app = Flask(
        __name__,
        template_folder='frontend/templates',
        static_folder='frontend/static'
    )
    # First, so every later before_request runs with a request reference set
    from backend import logging_setup
    logging_setup.configure(app)
    
    # Configuration
    app.config['SECRET_KEY'] = load_secret_key(app.instance_path)

    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', 'sqlite:///exam_platform.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
    app.config['TEMPLATES_AUTO_RELOAD'] = True  # Always reload templates (even with SSL/no-debug)
    
    # ──────────────────────────────────────────────────────────────
    # Session configuration
    # ──────────────────────────────────────────────────────────────
    use_ssl = '--ssl' in sys.argv or os.getenv('USE_SSL', 'false').lower() == 'true'
    
    app.config['SESSION_COOKIE_SECURE'] = use_ssl        # True when HTTPS is enabled
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['PERMANENT_SESSION_LIFETIME'] = 3600       # 1 hour
    app.config['SESSION_REFRESH_EACH_REQUEST'] = True

    # Lab PCs are shared between exam batches, so a login must never outlive
    # the browser session. No long-lived "remember me" cookie is issued; these
    # settings harden it anyway in case anything ever sets one.
    app.config['REMEMBER_COOKIE_DURATION'] = timedelta(hours=1)
    app.config['REMEMBER_COOKIE_HTTPONLY'] = True
    app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
    app.config['REMEMBER_COOKIE_SECURE'] = use_ssl

    # ──────────────────────────────────────────────────────────────
    # INITIALIZE EXTENSIONS
    # ──────────────────────────────────────────────────────────────
    # Behind a reverse proxy (nginx etc.) the client address arrives in
    # X-Forwarded-For. Trust that header only when told to: on a LAN with no
    # proxy any browser could set it and pose as another machine.
    if os.getenv('TRUST_PROXY', '').lower() in ('1', 'true', 'yes'):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'
    login_manager.login_message_category = 'info'
    login_manager.session_protection = 'strong'

    # ──────────────────────────────────────────────────────────────
    # INITIALIZE SOCKET.IO ⚠️ CRITICAL FOR BINARY PROCTORING
    # ──────────────────────────────────────────────────────────────
    from backend.socket_io import socketio
    socketio.init_app(app)

    # CSRF tokens on every state-changing request (see backend/security.py)
    from backend.security import init_csrf
    init_csrf(app)
    print("✅ Socket.IO initialized for binary proctoring")

    # ──────────────────────────────────────────────────────────────
    # SECURITY & CAMERA PERMISSION HEADERS
    # ──────────────────────────────────────────────────────────────
    @app.after_request
    def add_security_headers(response):
        """
        Add headers that:
        1. Allow camera/microphone access (Permissions-Policy)
        2. Prevent caching of auth pages
        3. Support cross-origin for LAN access
        """
        endpoint = request.endpoint or ""

        # ── Camera & Feature Permissions ──
        # This tells the browser that camera and microphone are allowed
        # for the current origin (self). CRITICAL for getUserMedia() to work.
        response.headers['Permissions-Policy'] = (
            'camera=(self), microphone=(self), fullscreen=(self), '
            'display-capture=(self)'
        )
        
        # ── Hardening ──
        # No framing by other sites (clickjacking on the exam page), no MIME
        # sniffing, and no full URLs leaked to other origins.
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        # No plugins, no <base> rewriting, forms post only to this server
        # (audit VAPT-6). Scripts stay unrestricted for now: the pages still
        # carry inline scripts.
        response.headers.setdefault(
            'Content-Security-Policy',
            "frame-ancestors 'self'; object-src 'none'; base-uri 'self'; form-action 'self'")
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'same-origin')

        # ── Feature-Policy (legacy browsers) ──
        response.headers['Feature-Policy'] = (
            "camera 'self'; microphone 'self'; fullscreen 'self'"
        )

        # ── Cache Control ──
        # Never cache authentication or dashboard routes
        if endpoint in [
            'auth.login', 'auth.logout', 'auth.register', 'auth.verify_otp',
            'student.student_dashboard', 'faculty.faculty_dashboard', 'admin.admin_dashboard'
        ]:
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
            return response

        # Public pages
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        return response

    # ──────────────────────────────────────────────────────────────
    # ERRORS — never show internals to the user
    # ──────────────────────────────────────────────────────────────
    @app.errorhandler(500)
    def internal_error(err):
        db.session.rollback()
        app.logger.exception('Unhandled error on %s %s', request.method, request.path)
        ref = g.get('request_id') or '-'
        if request.path.startswith('/api/') or request.accept_mimetypes.best == 'application/json':
            return jsonify({'success': False, 'ref': ref,
                            'error': f'Something went wrong (reference {ref}). Please try again.'}), 500
        return ('<!doctype html><title>Something went wrong</title>'
                '<div style="font-family:sans-serif;max-width:480px;margin:15vh auto;text-align:center">'
                '<h2>Something went wrong</h2><p>The error has been logged. '
                f'If it keeps happening, give your administrator this reference: <b>{ref}</b>.</p>'
                '<p><a href="/">Return to your dashboard</a>.</p></div>'), 500

    # ──────────────────────────────────────────────────────────────
    # LOGIN MANAGER HELPERS
    # ──────────────────────────────────────────────────────────────
    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    @login_manager.unauthorized_handler
    def unauthorized():
        flash('Please log in to access this page.', 'warning')
        return redirect(url_for('auth.login'))

    # ──────────────────────────────────────────────────────────────
    # ROUTE REGISTRATION
    # ──────────────────────────────────────────────────────────────
    # Template filters: times in the exam hall's zone, safe question text.
    # Registered after the config above: touching app.jinja_env earlier would
    # create it before TEMPLATES_AUTO_RELOAD is set.
    from backend.services import time_service, text_format, retention
    time_service.init_app(app)
    text_format.init_app(app)
    app.jinja_env.globals.update(evidence_retention_days=retention.evidence_days,
                                 evidence_delete_after=retention.evidence_delete_after)
    from backend.services.proctor_vision import object_detector
    app.jinja_env.globals.update(object_detection_status=object_detector.status)

    with app.app_context():
        from backend.routes import register_blueprints
        register_blueprints(app)
        from backend.services import secure_exams
        secure_exams.init_app(app)      # protected-exam audit rows (docs/security/STEP2_PLAN.md)
        app.jinja_env.globals.update(secure_exams_enabled=secure_exams.enabled)
        db.create_all()
        ensure_schema_columns()
        ensure_schema_indexes()
        convert_exam_times_to_utc()
        from backend.services import throttle
        throttle.purge_expired()        # sign-in counters whose window ended a day ago
        print("✅ Database initialized!")

    # ──────────────────────────────────────────────────────────────
    # FIRST-LOGIN PASSWORD CHANGE ENFORCEMENT
    # ──────────────────────────────────────────────────────────────
    idle_limit = timedelta(minutes=int(os.getenv('SESSION_IDLE_MINUTES', '60')))

    @app.before_request
    def enforce_idle_timeout():
        """Sign out a session that has been idle too long.

        Covers a lab browser left open after someone walks away. The exam page
        polls the server, so an active exam never looks idle.
        """
        if request.path.startswith(('/static', '/socket.io')) or not current_user.is_authenticated:
            return None
        now = time.time()
        last = session.get('_last_seen')
        if last is not None and now - last > idle_limit.total_seconds():
            logout_user()
            session.clear()
            flash('You were signed out after a period of inactivity.', 'info')
            return redirect(url_for('auth.login'))
        session['_last_seen'] = now
        return None

    @app.before_request
    def protect_violation_evidence():
        """Evidence photos are served from /static but must not be public.

        They are filed under guessable paths (exam title + PRN), so without this
        anyone on the network could fetch another student's webcam frames.
        Staff view them through faculty.violation_evidence, which also checks
        exam ownership.

        Checked on the file the static route will actually serve, after
        normalising: '/static/./violations/..' and '/static/js/../violations/..'
        reach the same file and must be refused too. Nobody gets them from
        /static, staff included: the evidence route also checks which exams a
        teacher may see.
        """
        if request.endpoint != 'static':
            return None
        name = posixpath.normpath(unquote((request.view_args or {}).get('filename', '')).replace('\\', '/'))
        if name.lstrip('/').lower().split('/', 1)[0] == 'violations':
            return 'Forbidden', 403
        return None

    @app.before_request
    def force_password_change():
        """Students logging in for the first time must set their own password."""
        if request.path.startswith('/socket.io') or request.path.startswith('/static'):
            return None

        if not current_user.is_authenticated:
            return None

        if not getattr(current_user, 'must_change_password', False):
            return None

        allowed = {
            'static',
            'auth.change_password',
            'auth.check_password_status',
            'auth.logout',
            'auth.login',
            'auth.password_hint',
            # Face enrolment lives on the change-password page itself
            'auth.face_enroll',
            'auth.face_status',
            'auth.face_delete',
            'auth.face_challenge',
        }
        if (request.endpoint or 'static') in allowed:
            return None

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or \
                request.accept_mimetypes.best == 'application/json':
            return jsonify({
                'success': False,
                'must_change_password': True,
                'redirect': url_for('auth.change_password')
            }), 403

        flash('Please set your own password before continuing.', 'warning')
        return redirect(url_for('auth.change_password'))



    # ──────────────────────────────────────────────────────────────
    # ROUTE LIST DEBUG INFO
    # ──────────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("REGISTERED ROUTES")
    print("=" * 70)
    for rule in app.url_map.iter_rules():
        if rule.endpoint != 'static':
            methods = ','.join(sorted(rule.methods - {'HEAD', 'OPTIONS'}))
            print(f"{rule.endpoint:40s} {methods:10s} {rule.rule}")
    print("=" * 70 + "\n")

    return app


def configure_listener(env=os.environ):
    """Make the eventlet listening socket safe for an exam hall.

    Flask-SocketIO opens it with eventlet's defaults, which are wrong here:

    - SO_REUSEPORT is on, so a second copy of the server (started twice by
      mistake, or a restart while the old process is still exiting) binds the
      same port without error and the kernel splits students between the two.
      A Socket.IO session made on one is then unknown to the other, and the
      student's proctoring connection fails with "Invalid session".
    - The accept backlog is 50, too small when a whole hall connects at once.

    Returns the backlog in use. Takes effect for sockets opened afterwards.
    """
    import eventlet
    original = getattr(eventlet.listen, '__wrapped__', eventlet.listen)
    backlog = int(env.get('LISTEN_BACKLOG', '1024'))

    def listen(addr, family=socket.AF_INET, backlog=backlog, reuse_addr=True, reuse_port=False):
        return original(addr, family, backlog=backlog, reuse_addr=reuse_addr, reuse_port=reuse_port)

    listen.__wrapped__ = original
    eventlet.listen = listen
    return backlog


def resolve_run_options(argv, env):
    """How `python app.py` should serve.

    Debug mode wraps the app in Werkzeug's interactive debugger, which shows
    source on every error and offers a Python console. It is therefore off
    unless asked for, never combined with --ssl, and when on it only listens on
    the loopback interface so nobody else on the LAN can reach it.
    """
    use_ssl = '--ssl' in argv or str(env.get('USE_SSL', 'false')).lower() == 'true'
    debug = (not use_ssl) and str(env.get('FLASK_DEBUG', 'false')).lower() in ('1', 'true', 'yes')
    host = '127.0.0.1' if debug else env.get('HOST', '0.0.0.0')
    return {
        'use_ssl': use_ssl,
        'debug': debug,
        'host': host,
        'port': int(env.get('PORT', 8800)),
        'use_reloader': debug,
    }


# ──────────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ──────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    app = create_app()

    opts = resolve_run_options(sys.argv, os.environ)
    use_ssl = opts['use_ssl']
    port = opts['port']
    debug = opts['debug']
    lan_ip = get_lan_ip()

    if debug:
        print("⚠️  DEBUG MODE: interactive debugger enabled, listening on 127.0.0.1 only.")
        print("    Never use FLASK_DEBUG for an exam — other machines cannot connect.")
    
    # SSL context
    ssl_context = None
    protocol = "http"
    if use_ssl:
        cert_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'certs')
        cert_file = os.path.join(cert_dir, 'cert.pem')
        key_file = os.path.join(cert_dir, 'key.pem')
        
        if os.path.exists(cert_file) and os.path.exists(key_file):
            ssl_context = (cert_file, key_file)
            protocol = "https"
            print("✅ SSL enabled with certs/cert.pem + certs/key.pem")
        else:
            print("⚠️  SSL flag set but certs/cert.pem / certs/key.pem not found!")
            print("    Run: bash scripts/generate_lan_cert.sh")
            print("    Falling back to HTTP (camera may not work over LAN)")
            print("")

    print("\n" + "=" * 70)
    print("  PROCTORED EXAM PLATFORM - PRODUCTION READY")
    print("=" * 70)
    print(f"  Local URL:   {protocol}://localhost:{port}")
    print(f"  Network URL: {protocol}://{lan_ip}:{port}")
    print(f"  Protocol:    {protocol.upper()}")
    if use_ssl:
        print(f"")
    else:
        print(f"")

    if use_ssl:
        print("")
    print("")
    if not use_ssl:
        print("  ⚠️  To enable camera over LAN, start with:")
    else:
        print(f"    2. Navigate to: {protocol}://{lan_ip}:{port}")

        print("")
    print("=" * 70 + "\n")

    # ──────────────────────────────────────────────────────────────
    # ⚠️ CRITICAL: USE SOCKETIO.RUN() NOT APP.RUN()
    # ──────────────────────────────────────────────────────────────
    from backend.socket_io import socketio
    from backend.services.exam_service import start_attempt_sweeper
    start_attempt_sweeper(app, socketio)
    from backend.services.retention import start_sweeper as start_retention_sweeper
    start_retention_sweeper(app, socketio)
    from backend.services.backup import start_backups
    start_backups(app, socketio)
    from backend.services.health import raise_file_limit
    raise_file_limit()

    run_kwargs = {
        "debug": debug,
        "host": opts['host'],
        "port": port,
        "use_reloader": opts['use_reloader'],
        # Each connected student holds a connection open; eventlet's default
        # cap of 1024 would make a large hall queue behind itself.
        "max_size": int(os.getenv('MAX_CONNECTIONS', '4000')),
    }

    if use_ssl and ssl_context:
        run_kwargs["certfile"] = cert_file
        run_kwargs["keyfile"] = key_file

    # Camera frames are analysed in separate processes (services/vision_pool.py);
    # start them now so the first student does not wait for models to load.
    import atexit
    from backend.services.vision_pool import get_pool, reset_pool
    pool = get_pool()
    if pool.n:
        pool.start()
        print(f"📷 Vision workers: {pool.n} process(es), {pool.workers[0].threads} OpenVINO threads each")
    else:
        print("📷 Vision: analysed in the web process (NETRA_VISION_WORKERS=0)")
    atexit.register(reset_pool)

    configure_listener()
    try:
        socketio.run(app, **run_kwargs)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            print(f"\n❌ Port {port} is already in use. Is Netra-I already running?")
            print("   Stop the other copy first (two servers on one port split the students).")
            sys.exit(1)
        raise
