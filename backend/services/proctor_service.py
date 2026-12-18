import os
import time
import threading
import json
import re
import cv2
import numpy as np
import base64
import traceback
from datetime import datetime
from typing import Dict

from backend.database import db
from backend.models import (
    User, Exam, StudentExam, ExamViolation, ActivityLog
)
from backend.services.proctor_vision.openvino_vision import (
    ProctorState,
    OpenVINOProctor
)
import logging

log = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════════
# SHARED RESOURCES FOR SCALABILITY
# ═══════════════════════════════════════════════════════════════════════

# Global proctoring instances (one per student_exam_id)
PROCTOR_INSTANCES = {}
_proctor_lock = threading.Lock()

# Heartbeat tracking
_heartbeat_registry: Dict = {}  # student_exam_id -> last_heartbeat_time
_last_frame_processed: Dict = {} # student_exam_id -> last frame time
HEARTBEAT_TIMEOUT = 30

# How often a student's camera frame is actually inspected. The client is told
# this same number, so it never uploads frames the server will only discard.
FRAME_INTERVAL_SEC = float(os.getenv('NETRA_FRAME_INTERVAL_SEC', '3.0'))

# Shared face detector
_FACE_CASCADE = None
try:
    _FACE_CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    if _FACE_CASCADE.empty():
        log.warning("Face cascade classifier failed to load")
        _FACE_CASCADE = None
except Exception as e:
    log.warning(f"Could not load face cascade: {e}")
    _FACE_CASCADE = None


def detect_faces(frame):
    """Thread-safe face detection using the shared cascade classifier."""
    if _FACE_CASCADE is None:
        return []
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = _FACE_CASCADE.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(30, 30)
        )
        return faces
    except Exception as e:
        log.warning(f"Face detection error: {e}")
        return []


def decode_base64_image(data_url: str):
    """Convert base64 image to OpenCV format"""
    try:
        if "," in data_url:
            _, encoded = data_url.split(",", 1)
        else:
            encoded = data_url
        img_bytes = base64.b64decode(encoded)
        img_array = np.frombuffer(img_bytes, dtype=np.uint8)
        img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        return img
    except Exception as e:
        log.warning(f"Error decoding image: {e}")
        return None


def safe_get_proctor_settings(exam):
    """Safely extract proctor settings from an Exam object."""
    DEFAULTS = {
        'camera_enabled': True,
        'face_detection': True,
        'head_pose': True,
        'object_detection': True,
        'voice_detection': True,
        'tab_switch': True,
        'max_warnings': 25,
        'max_tab_switches': 5,
        'sensitivity': 'medium',
        'no_face_timeout_sec': 30,
        'warning_cooldown_sec': 30,
        'deviation_min_duration': 7,
    }
    
    settings = {}
    if hasattr(exam, 'get_proctor_settings') and callable(getattr(exam, 'get_proctor_settings', None)):
        try:
            settings = exam.get_proctor_settings() or {}
        except Exception:
            pass
    
    if not settings and hasattr(exam, 'proctor_settings'):
        raw = getattr(exam, 'proctor_settings', None)
        if raw and isinstance(raw, str) and raw.strip() and raw.strip() != '{}':
            try:
                settings = json.loads(raw)
            except:
                pass
    
    return {**DEFAULTS, **settings}


_vision_configs = {}          # attempt id -> config sent with each frame


def evidence_dir_for(student_exam, exam):
    """frontend/static/violations/<exam>_<start>/<prn>/, relative to the project."""
    student = student_exam.student
    exam_title_safe = re.sub(r'[^a-zA-Z0-9_\- ]', '', exam.title or 'exam').strip().replace(' ', '_')
    exam_date = (student_exam.started_at or datetime.utcnow()).strftime('%Y-%m-%d_%H-%M')
    student_prn = (student.prn_number if student and student.prn_number else
                   (student.username if student else f'student_{student_exam.id}'))
    return os.path.join('frontend', 'static', 'violations', f'{exam_title_safe}_{exam_date}', str(student_prn))


def _json_or_none(text):
    import json
    try:
        return json.loads(text) if text else None
    except (TypeError, ValueError):
        return None


def vision_config(student_exam, exam):
    """What a vision worker needs to set up this attempt's proctoring
    (services/vision_worker.py). Built once per attempt and cached."""
    cfg = _vision_configs.get(student_exam.id)
    if cfg is None:
        from backend.services import proctor_rules
        rules = proctor_rules.normalise(safe_get_proctor_settings(exam))
        # The worker only reports what it sees; whether the exam ends is
        # decided here (proctor_rules.after_flag), so its own limit is off.
        flags = dict(rules, max_warnings=10 ** 6)
        cfg = {
            'attempt_id': student_exam.id,
            'exam_id': exam.id,
            'student_id': student_exam.student_id,
            'rules': rules,
            'flags': flags,
            'evidence_dir': evidence_dir_for(student_exam, exam),
            # Engine state lives in memory; after a restart, carry on from the
            # warnings already recorded rather than starting at zero.
            'warnings': int(student_exam.total_violations or 0),
            # The face from the first calibration (identity on the server)
            'face_ref': student_exam.face_ref,
            'calibration': _json_or_none(student_exam.calibration_state),
        }
        _vision_configs[student_exam.id] = cfg
    return cfg


def save_evidence(student_exam, exam, jpeg_bytes, violation_type):
    """Write a labelled evidence image (used where no worker is involved,
    e.g. a voice flag with the latest snapshot). Returns its relative path."""
    try:
        frame = cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return None
        folder = evidence_dir_for(student_exam, exam)
        from backend.services.retention import PROJECT_ROOT
        os.makedirs(os.path.join(PROJECT_ROOT, folder), exist_ok=True)
        stamp = time.strftime('%Y%m%d_%H%M%S')
        name = f'exam-{student_exam.id}_{violation_type}_{stamp}_{os.urandom(3).hex()}.jpg'
        cv2.putText(frame, f'VIOLATION: {violation_type}', (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 255), 1)
        cv2.imwrite(os.path.join(PROJECT_ROOT, folder, name), frame)
        return os.path.join(folder, name)
    except Exception:
        log.warning('Could not save %s evidence for attempt %s', violation_type, student_exam.id, exc_info=True)
        return None


def cleanup_proctor_instance(student_exam_id: int):
    """Forget an attempt's proctoring state (its worker drops it too)."""
    with _proctor_lock:
        PROCTOR_INSTANCES.pop(student_exam_id, None)
    _vision_configs.pop(student_exam_id, None)
    from backend.services.vision_pool import get_pool
    get_pool().forget(student_exam_id)
    _heartbeat_registry.pop(student_exam_id, None)
    _last_frame_processed.pop(student_exam_id, None)
    from backend.services.live_console import drop_thumb
    from backend.services.voice_judge import forget
    from backend.services import identity_watch
    drop_thumb(student_exam_id)
    forget(student_exam_id)
    identity_watch.forget(student_exam_id)


def log_proctor_event(student_exam_id: int, event_type: str, severity: str,
                      message: str, cheating_score: float = 0.0,
                      evidence_path: str = None):
    """Centralized event logging for proctoring violations."""
    try:
        violation = ExamViolation(
            student_exam_id=student_exam_id,
            violation_type=event_type,
            message=message,
            severity=severity,
            evidence_path=evidence_path,
            timestamp=datetime.utcnow()
        )
        db.session.add(violation)

        try:
            activity = ActivityLog(
                student_exam_id=student_exam_id,
                activity_type=f"proctor_{event_type}",
                description=(
                    f"[{severity.upper()}] {message} | "
                    f"Score: {cheating_score:.2f}"
                    f"{f' | Evidence: {evidence_path}' if evidence_path else ''}"
                ),
                severity=severity,
                created_at=datetime.utcnow()
            )
            db.session.add(activity)
        except Exception:
            pass

        db.session.commit()
    except Exception as e:
        log.exception('Proctor event logging failed')
        try:
            db.session.rollback()
        except Exception:
            pass
