from flask import Flask
from .auth import auth_bp
from .admin import admin_bp
from .faculty import faculty_bp
from .student import student_bp
from .exam import exam_bp
from .sql_questions import sql_bp
from .practical import practical_bp
from .python_questions import py_bp
from .eso import eso_bp
from .contributor import contributor_bp
import logging

log = logging.getLogger(__name__)

def register_blueprints(app: Flask):
    """Register all blueprints with the Flask application"""
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(faculty_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(exam_bp)
    app.register_blueprint(sql_bp)
    app.register_blueprint(practical_bp)
    app.register_blueprint(py_bp)
    app.register_blueprint(eso_bp)
    app.register_blueprint(contributor_bp)

    @app.route('/health')
    def health():
        from flask import jsonify, request
        from flask_login import current_user
        from backend.services import health as h
        snap = h.snapshot(app)
        busy = h.busy_reason(app, snap)
        out = {'status': 'busy' if busy else 'ok'}
        local = request.remote_addr in ('127.0.0.1', '::1')
        if local or (current_user.is_authenticated and current_user.role == 'admin'):
            out.update(snap, busy=busy)
        return jsonify(out), 200
    
    log.info("All blueprints registered successfully!")
