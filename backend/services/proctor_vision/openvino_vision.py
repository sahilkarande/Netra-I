# proctor_vision/openvino_vision.py
# AI Proctoring Engine v4.0 — Faculty-Controlled Detection Strength
# CHANGES FROM v3: Always calibrates, per-type cooldowns, evidence capture,
# sensitivity-based thresholds, proper error logging, no silent failures.
PROCTOR_ENGINE_VERSION = "4.0"

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional, Tuple, List, Dict, Any
from enum import Enum

import cv2
import numpy as np
import logging

log = logging.getLogger(__name__)

try:
    from openvino.runtime import Core
except ImportError:
    Core = None
    log.warning("OpenVINO not available — running in fallback mode")


# ═══════════════════════════════════════════════════════════════════════
# ENUMS & CONSTANTS
# ═══════════════════════════════════════════════════════════════════════

# Model files live in <repo>/ai_models. Resolve from this file so the engine
# works regardless of the process working directory; override with NETRA_MODEL_DIR.
DEFAULT_MODEL_DIR = os.getenv(
    'NETRA_MODEL_DIR',
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))), 'ai_models')
)


# Compiling an OpenVINO model costs ~hundreds of ms and a few MB. The compiled
# handle is stateless for inference, so one set is shared by every attempt
# instead of one set per student. Only ProctorState stays per-student.
_MODEL_CACHE: Dict[str, Any] = {}
_MODEL_CACHE_LOCK = threading.Lock()
_OV_CORE = None


def _get_core():
    global _OV_CORE
    if _OV_CORE is None and Core is not None:
        _OV_CORE = Core()
        # Vision worker processes share the CPU; each is told its slice.
        threads = os.getenv('NETRA_OV_THREADS')
        if threads:
            try:
                _OV_CORE.set_property('CPU', {'INFERENCE_NUM_THREADS': int(threads)})
            except Exception:
                log.warning('Could not limit OpenVINO to %s threads', threads)
    return _OV_CORE


def _cached(key, builder):
    """Build once under a lock, then hand the same object to every caller."""
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]
    with _MODEL_CACHE_LOCK:
        if key not in _MODEL_CACHE:
            _MODEL_CACHE[key] = builder()
    return _MODEL_CACHE[key]


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


def _iou(a, b):
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


# When one frame shows several problems, the first of these that is off
# cooldown is reported.
VIOLATION_PRIORITY = {
    'face_mismatch': 0,
    'multiple_faces': 0,
    'mobile_phone': 1,
    'book': 1,
    'laptop': 1,
    'no_face': 2,
    'looking_away': 3,
}

# Simple weights — only used for logging, NOT for rapid termination
CHEATING_WEIGHTS: Dict[str, float] = {
    "no_face": 0.3,
    "multiple_faces": 0.5,
    "looking_away": 0.2,
    "mobile_phone": 0.5,
    "book": 0.3,
    "voice_detected": 0.2,
}


# Identity on the server (face-reidentification-retail-0095, cosine).
# Measured on rehearsal pictures with one face (Dec 2026): the same student
# mostly 0.5-0.95, different students mostly below 0.3. A single low value
# happens (a turned head, a hand on the face), so one check never flags.
REID_MODEL = 'face-reidentification-retail-0095'
REID_DIM = 256
IDENTITY_EVERY = 4.0         # seconds between checks
IDENTITY_MIN_FACE = 60       # face width in pixels to judge at all
IDENTITY_MISMATCH = 0.3      # below this against every reference = not the same
IDENTITY_LEARN = 0.6         # at or above: a clear match, kept as a reference
IDENTITY_REFS = 6            # the calibration face + 5 recent clear matches
IDENTITY_WINDOW = 4
IDENTITY_NEEDED = 3          # 3 of the last 4 checks: flagged in about 12-16 s
IDENTITY_FLAG_EVERY = 30.0


# ═══════════════════════════════════════════════════════════════════════
# PROCTOR STATE — Simplified
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class ProctorState:
    session_id: str
    max_warnings: int = 25  # Very generous — students shouldn't feel scared
    # Evidence capture
    evidence_dir: str = "frontend/static/violations"
    evidence_path: Optional[str] = None

    # baseline head pose
    baseline_yaw: Optional[float] = None
    baseline_pitch: Optional[float] = None
    baseline_roll: Optional[float] = None

    # for center tracking
    baseline_cx: Optional[float] = None
    baseline_cy: Optional[float] = None
    baseline_w: Optional[float] = None
    baseline_h: Optional[float] = None

    warning_count: int = 0
    object_history: list = field(default_factory=list)   # kinds seen in recent checks
    start_objects: list = field(default_factory=list)    # phone/book-like things already in view at calibration
    flagged_places: list = field(default_factory=list)   # [kind, box, last check seen, time flagged]
    object_checks: int = 0                               # phone/book checks so far
    object_suspect: bool = False                         # seen in the last check, not yet confirmed
    # Identity on the server: the face at calibration (face_refs[0], kept
    # for the whole attempt) plus a few later clear matches, for lighting.
    face_refs: list = field(default_factory=list)
    identity_history: list = field(default_factory=list)  # True = did not match, newest last
    identity_last_check: float = 0.0
    identity_last_flag: float = 0.0
    identity_last_sim: Optional[float] = None
    last_face_time: float = field(default_factory=time.time)
    terminated: bool = False

    # ── LONG cooldowns to prevent spam ──
    last_warning_time: float = field(default_factory=lambda: 0.0)
    deviation_start_time: Optional[float] = None

    # Frame counter
    frame_count: int = 0


# ═══════════════════════════════════════════════════════════════════════
# MAIN PROCTOR CLASS — SIMPLIFIED
# ═══════════════════════════════════════════════════════════════════════

class OpenVINOProctor:
    """
    Simplified AI Proctoring Engine v3.0 — Faculty Driven

    Only runs checks that the faculty has enabled.
    Generous cooldowns between warnings (15 seconds minimum).
    No cheating score system — just simple warning count.
    """

    def __init__(
        self,
        state: ProctorState,
        model_dir: str = None,
        device: str = "CPU",
        feature_flags: Optional[Dict[str, Any]] = None,
    ):
        self.state = state
        model_dir = model_dir or DEFAULT_MODEL_DIR
        self.model_dir = model_dir
        self.device = device

        # ── Feature flags (from faculty's exam settings) ──
        defaults = {
            'camera_enabled': True,       # Master switch for camera
            'face_detection': True,       # Detect if face is present
            'head_pose': False,           # Track head orientation (OFF by default)
            'object_detection': False,    # Detect phone/book (OFF by default)
            'voice_detection': False,     # Audio monitoring (OFF by default)
            'tab_switch': True,           # Tab switch monitoring
            'max_warnings': 25,            # Very generous — students are human
            'no_face_timeout_sec': 30,     # 30 seconds before no-face warning
            'warning_cooldown_sec': 30,    # 30 seconds between ANY warnings
            'deviation_min_duration': 7,   # Must look away 7 seconds continuously
            'sensitivity': 'medium',      # Default to balanced detection
        }
        self.feature_flags = {**defaults, **(feature_flags or {})}
        log.debug(f"[OpenVINO Proctor v{PROCTOR_ENGINE_VERSION}] Initialized")
        log.debug(f"[OpenVINO] Feature flags: camera={self.feature_flags.get('camera_enabled')}, "
              f"head_pose={self.feature_flags.get('head_pose')}, "
              f"object_det={self.feature_flags.get('object_detection')}, "
              f"voice={self.feature_flags.get('voice_detection')}")

        # ── Load OpenVINO Core ──
        self.core = _get_core()

        # ── Only load models that are needed ──
        self._face_cascade = None
        self.fd_compiled = None
        self.hp_compiled = None
        self.obj_net = None
        self.obj_detector = None
        self.reid_compiled = None
        self.degraded = []          # features requested but unavailable

        if self.feature_flags.get('camera_enabled') and self.feature_flags.get('face_detection'):
            self._load_face_detection_model(model_dir, device)

        if self.feature_flags.get('camera_enabled') and self.feature_flags.get('head_pose'):
            self._load_head_pose_model(model_dir, device)

        if self.feature_flags.get('camera_enabled') and self.feature_flags.get('object_detection'):
            self._load_object_detection_model(model_dir, device)

        if self.feature_flags.get('camera_enabled') and self.feature_flags.get('face_detection') \
                and self.feature_flags.get('identity_check', True):
            self._load_reid_model(model_dir, device)

        self._report_degraded_features(model_dir)

        # ── Thresholds — controlled by faculty via 'sensitivity' setting ──
        # 'high' = STRICT — catches everything fast, minimal tolerance
        # 'medium' = BALANCED — reasonable for most exams
        # 'low' = RELAXED — very forgiving, only obvious violations
        sensitivity = self.feature_flags.get('sensitivity', 'medium')

        if sensitivity == 'high':
            # STRICT MODE — catches even small movements quickly
            self.yaw_threshold = 12.0       # ~20° head turn triggers
            self.pitch_threshold = 12.0     # ~15° look up/down triggers
            self.face_conf = 0.1           # Detect faces at low confidence
            self.object_conf_threshold = 0.1  # Catch objects at low confidence
        elif sensitivity == 'low':
            # EASY MODE — very forgiving, students can move naturally
            self.yaw_threshold = 50.0       # Must turn head ~50° to trigger
            self.pitch_threshold = 45.0
            self.face_conf = 0.5            # Only clear faces
            self.object_conf_threshold = 0.7   # Only clear objects
        else:
            # MEDIUM — balanced defaults
            self.yaw_threshold = 30.0       # ~30° head turn
            self.pitch_threshold = 25.0
            self.face_conf = 0.35
            self.object_conf_threshold = 0.55

        # Timing thresholds — from faculty settings (set by sensitivity in form JS)
        self.no_face_timeout = float(self.feature_flags.get('no_face_timeout_sec', 15))
        self.warning_cooldown = float(self.feature_flags.get('warning_cooldown_sec', 15))
        self.deviation_min_duration = float(self.feature_flags.get('deviation_min_duration', 5))

        # Apply max warnings from faculty setting
        self.state.max_warnings = int(self.feature_flags.get('max_warnings', 25))

        log.debug(f"[Proctor] Sensitivity={sensitivity}")
        log.debug(f"   yaw={self.yaw_threshold}° pitch={self.pitch_threshold}° face_conf={self.face_conf}")
        log.debug(f"   no_face_timeout={self.no_face_timeout}s cooldown={self.warning_cooldown}s deviation_min={self.deviation_min_duration}s")
        log.debug(f"   max_warnings={self.state.max_warnings} obj_conf={self.object_conf_threshold}")

        # Evidence capture directory
        os.makedirs(self.state.evidence_dir, exist_ok=True)

    # ═══════════════════════════════════════════════════════════════════
    # MODEL LOADING (with graceful fallbacks)
    # ═══════════════════════════════════════════════════════════════════

    def _report_degraded_features(self, model_dir: str):
        """Say plainly which requested detectors are not actually running.

        Silent degradation is the dangerous case: faculty tick 'head pose', the
        model is missing, and the dashboard still reports proctoring as active.
        """
        if not self.feature_flags.get('camera_enabled'):
            return

        if self.feature_flags.get('face_detection') and self.fd_compiled is None:
            self.degraded.append(
                'face detection running on Haar cascade (OpenVINO model not loaded)'
            )

        if self.feature_flags.get('head_pose') and self.hp_compiled is None:
            self.degraded.append(
                'HEAD POSE IS OFF — no model and no fallback; "looking away" will never trigger'
            )

        if self.feature_flags.get('object_detection') and self.obj_detector is None:
            self.degraded.append(
                'PHONE DETECTION IS OFF — no model in ai_models (yolox_nano.onnx, yolox_tiny.onnx or yolov4-tiny)'
            )

        if self.degraded:
            log.warning("PROCTORING DEGRADED (model_dir: %s): %s", model_dir, '; '.join(self.degraded))

    def _load_face_detection_model(self, model_dir: str, device: str):
        self.fd_compiled = None
        self.fd_input = None
        self.fd_output = None
        self.fd_h = self.fd_w = 0

        try:
            fd_model_path = f"{model_dir}/face-detection-adas-0001.xml"
            if self.core and os.path.exists(fd_model_path):
                def _build():
                    compiled = self.core.compile_model(
                        self.core.read_model(fd_model_path), device)
                    log.info("Face detection model compiled (shared)")
                    return compiled

                self.fd_compiled = _cached(f"fd::{fd_model_path}::{device}", _build)
                self.fd_input = self.fd_compiled.input(0)
                self.fd_output = self.fd_compiled.output(0)
                _, _, self.fd_h, self.fd_w = self.fd_input.shape
            else:
                log.warning("Face detection model not found — using Haar cascade fallback")
        except Exception as e:
            log.warning(f"Face detection model load failed: {e}")

        # Haar cascade fallback
        self._face_cascade = None
        if self.fd_compiled is None:
            try:
                self._face_cascade = _cached('haar::frontalface', lambda: cv2.CascadeClassifier(
                    cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
                ))
                if self._face_cascade.empty():
                    self._face_cascade = None
                else:
                    log.info("Haar cascade fallback loaded")
            except Exception:
                pass

    def _load_reid_model(self, model_dir: str, device: str):
        path = f"{model_dir}/{REID_MODEL}.xml"
        if not (self.core and os.path.exists(path)):
            log.warning("Face re-identification model not found: identity is checked in the browser only")
            return
        try:
            self.reid_compiled = _cached(f"reid::{path}::{device}",
                                         lambda: self.core.compile_model(self.core.read_model(path), device))
        except Exception as e:
            log.warning(f"Face re-identification model load failed: {e}")

    def face_embedding(self, frame_bgr, box):
        """256 numbers for one face, length 1 (cosine = dot product), or None."""
        if self.reid_compiled is None:
            return None
        x1, y1, x2, y2 = box
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        img = cv2.resize(crop, (128, 128)).transpose(2, 0, 1)[np.newaxis].astype(np.float32)
        v = self.reid_compiled([img])[self.reid_compiled.output(0)].reshape(-1).astype(np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n else None

    def set_face_ref(self, ref):
        """The face from the first calibration (bytes of 256 float32)."""
        try:
            v = np.frombuffer(ref, dtype=np.float32)
        except (TypeError, ValueError):
            return
        if v.size == REID_DIM and np.all(np.isfinite(v)):
            self.state.face_refs = [v.copy()]

    def _identity_check(self, frame, box, now):
        """One identity check on the student's face. Returns a violation or None.

        Only called with exactly one face near the camera, so a neighbour or
        a classmate behind is never compared. Mismatch = cosine below
        IDENTITY_MISMATCH against every reference; flagged when IDENTITY_NEEDED
        of the last IDENTITY_WINDOW checks mismatch, then not again for
        IDENTITY_FLAG_EVERY seconds."""
        st = self.state
        if not st.face_refs or now - st.identity_last_check < IDENTITY_EVERY:
            return None
        if box[2] - box[0] < IDENTITY_MIN_FACE:
            return None                     # too small or too far to judge
        emb = self.face_embedding(frame, box)
        if emb is None:
            return None
        st.identity_last_check = now
        sim = float(max(float(r @ emb) for r in st.face_refs))
        st.identity_last_sim = sim
        if sim >= IDENTITY_LEARN:
            # A clear match: keep it, so a change of light later still matches
            st.face_refs = st.face_refs[:1] + (st.face_refs[1:] + [emb])[-(IDENTITY_REFS - 1):]
        st.identity_history = (st.identity_history + [sim < IDENTITY_MISMATCH])[-IDENTITY_WINDOW:]
        if (sum(st.identity_history) >= IDENTITY_NEEDED
                and now - st.identity_last_flag >= IDENTITY_FLAG_EVERY):
            st.identity_last_flag = now
            st.identity_history = []
            return {
                "reason": "The person at the camera does not look like the student who started the exam",
                "type": "face_mismatch",
            }
        return None

    def _load_head_pose_model(self, model_dir: str, device: str):
        self.hp_compiled = None
        self.hp_input = None
        self.hp_h = self.hp_w = 0

        try:
            hp_model_path = f"{model_dir}/head-pose-estimation-adas-0001.xml"
            if self.core and os.path.exists(hp_model_path):
                def _build():
                    compiled = self.core.compile_model(
                        self.core.read_model(hp_model_path), device)
                    log.info("Head pose model compiled (shared)")
                    return compiled

                self.hp_compiled = _cached(f"hp::{hp_model_path}::{device}", _build)
                self.hp_input = self.hp_compiled.input(0)
                _, _, self.hp_h, self.hp_w = self.hp_input.shape
        except Exception as e:
            log.warning(f"Head pose model load failed: {e}")

    def _load_object_detection_model(self, model_dir: str, device: str):
        """Phone/book detector: one shared model for every student
        (object_detector.py), so this costs nothing after the first exam."""
        from backend.services.proctor_vision import object_detector
        self.obj_detector = object_detector.get_detector(device)
        self.obj_net = self.obj_detector            # kept for older checks of "is it loaded"

    # ═══════════════════════════════════════════════════════════════════
    # DETECTION HELPERS
    # ═══════════════════════════════════════════════════════════════════

    def _detect_faces(self, frame_bgr, conf_thresh=None):
        """Detect all faces in frame. Returns list of (x1,y1,x2,y2) boxes."""
        if conf_thresh is None:
            # Faculty-controlled strength: low=0.5, medium=0.4, high=0.3
            strength = self.feature_flags.get('sensitivity', 'low')
            conf_thresh = {'high': 0.3, 'medium': 0.4, 'low': 0.5}.get(strength, 0.5)

        h, w, _ = frame_bgr.shape

        if self.fd_compiled is not None:
            try:
                img = cv2.resize(frame_bgr, (self.fd_w, self.fd_h))
                img = img.transpose(2, 0, 1)[np.newaxis].astype(np.float32)
                result = self.fd_compiled([img])[self.fd_output]
                boxes = []
                for det in result[0, 0]:
                    conf = float(det[2])
                    if conf < conf_thresh:
                        continue
                    xmin = max(0, int(det[3] * w))
                    ymin = max(0, int(det[4] * h))
                    xmax = min(w - 1, int(det[5] * w))
                    ymax = min(h - 1, int(det[6] * h))
                    bw, bh = xmax - xmin, ymax - ymin
                    if bw < 20 or bh < 20:  # Minimum face size
                        continue
                    boxes.append((xmin, ymin, xmax, ymax))
                if self.state.frame_count % 20 == 0:
                    log.debug(f"[FaceDet] {len(boxes)} face(s) found (conf>={conf_thresh})")
                return boxes
            except Exception as e:
                log.warning(f"OpenVINO face detection error: {e}")

        # Haar cascade fallback — tuned for multiple faces
        if self._face_cascade is not None:
            try:
                gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                gray = cv2.equalizeHist(gray)  # Improve contrast
                # minNeighbors=3 catches more faces (was 5, too strict)
                faces = self._face_cascade.detectMultiScale(
                    gray, scaleFactor=1.1, minNeighbors=3, minSize=(30, 30)
                )
                boxes = [(x, y, x + fw, y + fh) for (x, y, fw, fh) in faces]
                if self.state.frame_count % 20 == 0:
                    log.debug(f"[Haar] {len(boxes)} face(s) found")
                return boxes
            except Exception as e:
                log.warning(f"Haar cascade error: {e}")

        return []

    def _detect_face(self, frame_bgr):
        boxes = self._detect_faces(frame_bgr)
        if not boxes:
            return None
        return max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))

    def _estimate_head_pose(self, face_bgr):
        """Estimate yaw, pitch, roll from face crop. Raises on failure."""
        if self.hp_compiled is None:
            raise RuntimeError("Head pose model not loaded")

        if face_bgr.size == 0 or face_bgr.shape[0] < 10 or face_bgr.shape[1] < 10:
            raise ValueError(f"Face crop too small: {face_bgr.shape}")

        img = cv2.resize(face_bgr, (self.hp_w, self.hp_h))
        img = img.transpose(2, 0, 1)[np.newaxis].astype(np.float32)
        outputs = self.hp_compiled([img])

        yaw = pitch = roll = None
        for out in self.hp_compiled.outputs:
            name = out.get_any_name()
            val = float(outputs[out].flatten()[0])
            if "angle_y" in name:
                yaw = val
            elif "angle_p" in name:
                pitch = val
            elif "angle_r" in name:
                roll = val

        if yaw is None or pitch is None or roll is None:
            vals = [float(outputs[o].flatten()[0]) for o in self.hp_compiled.outputs]
            if len(vals) >= 3:
                yaw, pitch, roll = vals[:3]
            else:
                raise ValueError(f"Head pose model returned {len(vals)} outputs, need 3")

        if self.state.frame_count % 10 == 0:
            # baseline is None until calibration or check_frame's default kicks in
            by, bp = self.state.baseline_yaw, self.state.baseline_pitch
            base = (f"y={by:.1f} p={bp:.1f}" if by is not None and bp is not None
                    else "uncalibrated")
            log.debug(f"[HeadPose] yaw={yaw:.1f}° pitch={pitch:.1f}° roll={roll:.1f}° "
                  f"(baseline: {base})")

        return yaw, pitch, roll

    def _detect_objects(self, frame_bgr):
        """Phones and books in this frame: [{label, kind, score, box}]."""
        if self.obj_detector is None:
            return []
        return self.obj_detector.detect(frame_bgr, self.feature_flags.get('sensitivity', 'medium'))

    def learn_start_objects(self, frame_bgr):
        """At calibration (student looking at the screen, desk clear) remember
        anything phone- or book-like already in view: usually background, such as
        a PC tower with lit fans, which the detector can mistake for a phone.
        Later detections in the same place are ignored; anything that appears
        or moves is still caught. Returns the kinds noted, for the teacher."""
        if self.obj_detector is None or not self.feature_flags.get('object_detection'):
            return []
        from backend.services.proctor_vision.object_detector import LEARN_THRESHOLD
        try:
            found = self.obj_detector.detect(frame_bgr, threshold=LEARN_THRESHOLD)
        except TypeError:                                   # a detector without the threshold argument
            found = self._detect_objects(frame_bgr)
        self.state.start_objects = [(d['kind'], d['box']) for d in found]
        return [d['kind'] for d in found]

    # A flagged place is forgotten once nothing is seen there for this many
    # checks in a row, so a phone put away and shown again in the same spot
    # is flagged again; furniture that is always there is flagged only once.
    PLACE_MEMORY_CHECKS = 2
    # Something that stays in view is flagged again after this long
    PLACE_REFLAG_SEC = 60.0

    # One sighting this clear is enough: a phone held up scored 0.55-0.65 in
    # a real hall. Weaker ones still need 2 of the last 3 checks.
    CLEAR_SCORE = 0.5
    CLEAR_KINDS = ('mobile_phone', 'book')      # a laptop always needs 2 of 3

    def _confirmed_objects(self, frame_bgr):
        """Objects seen clearly once, or in at least 2 of the last 3 checks,
        so one misread frame (a dark wallet, a calculator) never raises
        anything. Things that were already in the same place at calibration
        are background. Sets state.object_suspect when something was seen but
        not yet confirmed, so the next check comes sooner."""
        self.state.object_checks += 1
        check = self.state.object_checks
        found = [d for d in self._detect_objects(frame_bgr)
                 if not any(kind == d['kind'] and _iou(box, d['box']) >= 0.3
                            for kind, box in self.state.start_objects)]
        history = self.state.object_history
        history.append({d['kind'] for d in found})
        del history[:-3]

        # places: [kind, box, last check it was seen, time flagged]
        now = time.time()
        places = self.state.flagged_places
        for d in found:
            for place in places:
                if place[0] == d['kind'] and _iou(place[1], d['box']) >= 0.5:
                    place[2] = check
        places[:] = [p for p in places if check - p[2] < self.PLACE_MEMORY_CHECKS]

        confirmed = []
        for d in sorted(found, key=lambda d: -d['score']):
            seen_enough = (sum(1 for seen in history if d['kind'] in seen) >= 2
                           or (d['score'] >= self.CLEAR_SCORE and d['kind'] in self.CLEAR_KINDS))
            if seen_enough and d['kind'] not in {c['kind'] for c in confirmed}:
                if not self._can_warn(d['kind']):
                    continue
                # One flag per place while it stays there (see PLACE_MEMORY_CHECKS)
                same = [p for p in places if p[0] == d['kind'] and _iou(p[1], d['box']) >= 0.5]
                if same and now - max(p[3] for p in same) < self.PLACE_REFLAG_SEC:
                    continue
                place = [d['kind'], d['box'], check, now]
                places.append(place)
                confirmed.append(dict(d, place=place))
        self.state.object_suspect = bool(found) and not confirmed and not any(
            any(p[0] == d['kind'] and _iou(p[1], d['box']) >= 0.5 for p in places) for d in found)
        return confirmed

    def _capture_evidence(self, frame: np.ndarray, violation_type: str) -> Optional[str]:
        """Save frame as evidence for a violation. Returns file path."""
        try:
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            uid = uuid.uuid4().hex[:6]
            filename = f"{self.state.session_id}_{violation_type}_{timestamp}_{uid}.jpg"
            filepath = os.path.join(self.state.evidence_dir, filename)

            # Draw violation label and timestamp on copy of frame
            annotated = frame.copy()
            cv2.putText(
                annotated, f"VIOLATION: {violation_type}",
                (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2,
            )
            cv2.putText(
                annotated, time.strftime("%Y-%m-%d %H:%M:%S"),
                (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1,
            )

            cv2.imwrite(filepath, annotated)
            log.info(f"Evidence saved: {filepath}")
            return filepath
        except Exception as e:
            log.warning(f"Evidence capture failed: {e}")
            return None

    # ═══════════════════════════════════════════════════════════════════
    # CORE: Per-type cooldowns — different violations don't block each other
    # ═══════════════════════════════════════════════════════════════════

    # Serious cases are never held back long: a phone or another person
    # shown again after a warning must be caught again quickly.
    SERIOUS = ('face_mismatch', 'multiple_faces', 'mobile_phone', 'book', 'laptop')
    # A second face counts only if at least this share of the student's own
    # face width: background faces in a hall are much smaller (see check_frame)
    SECOND_FACE_RATIO = {'low': 0.55, 'medium': 0.5, 'high': 0.45}
    SERIOUS_COOLDOWN = 8.0

    def _cooldown_for(self, violation_type):
        if violation_type in self.SERIOUS:
            return min(self.warning_cooldown, self.SERIOUS_COOLDOWN)
        return self.warning_cooldown

    def _can_warn(self, violation_type="general"):
        """Per-type cooldown only: a 'no face' warning must never hide a phone
        or another person seen a moment later."""
        if not hasattr(self.state, '_type_cooldowns'):
            self.state._type_cooldowns = {}
        last_time = self.state._type_cooldowns.get(violation_type, 0)
        return time.time() - last_time >= self._cooldown_for(violation_type)

    def _can_warn_type(self, violation_type):
        return self._can_warn(violation_type)

    def _issue_warning(self, reason, violation_type="general", frame=None):
        """Issue a single warning. Respects per-type cooldown. Captures evidence image."""
        if not self._can_warn(violation_type):
            return "NORMAL", {"message": "Cooldown active", "faces_detected": 1}

        now = time.time()
        self.state.last_warning_time = now
        # Record per-type cooldown
        if not hasattr(self.state, '_type_cooldowns'):
            self.state._type_cooldowns = {}
        self.state._type_cooldowns[violation_type] = now
        self.state.warning_count += 1

        # Capture evidence screenshot if frame is available
        evidence_path = None
        if frame is not None:
            evidence_path = self._capture_evidence(frame, violation_type)

        details = {
            "message": reason,
            "reason": reason,
            "severity": "low",  # Keep severity low — don't scare students
            "violation_type": violation_type,
            "warning_count": self.state.warning_count,
            "max_warnings": self.state.max_warnings,
            "faces_detected": 1,
            "evidence_path": evidence_path,
        }

        # Check if we hit the limit
        if self.state.warning_count >= self.state.max_warnings:
            self.state.terminated = True
            details["severity"] = "medium"
            details["message"] = f"Your exam has been auto-submitted. Please contact your instructor if you have any concerns."
            return "TERMINATE", details

        details["message"] = f"Gentle reminder ({self.state.warning_count}/{self.state.max_warnings}): {reason}"
        return "WARNING", details

    # ═══════════════════════════════════════════════════════════════════
    # PUBLIC API: CALIBRATE
    # ═══════════════════════════════════════════════════════════════════

    def calibrate(self, frames):
        """Calibrate baseline from frames. ALWAYS succeeds — uses defaults if needed."""
        yaw_list, pitch_list, roll_list = [], [], []
        centers_x, centers_y, widths, heights = [], [], [], []
        face_found = False

        for frame in frames:
            try:
                box = self._detect_face(frame)
                if box is None:
                    continue
                face_found = True
                x1, y1, x2, y2 = box
                face = frame[y1:y2, x1:x2]
                if face.size == 0:
                    continue

                centers_x.append((x1 + x2) / 2.0)
                centers_y.append((y1 + y2) / 2.0)
                widths.append(x2 - x1)
                heights.append(y2 - y1)

                try:
                    yaw, pitch, roll = self._estimate_head_pose(face)
                    yaw_list.append(yaw)
                    pitch_list.append(pitch)
                    roll_list.append(roll)
                except Exception as e:
                    log.warning(f"[Calibration] Head pose failed on frame: {e}")
                    # Still count as good frame for face detection
            except Exception as e:
                log.warning(f"[Calibration] Frame processing error: {e}")
                continue

        # Set head pose baseline (use measured values or defaults)
        if yaw_list:
            self.state.baseline_yaw = float(np.mean(yaw_list))
            self.state.baseline_pitch = float(np.mean(pitch_list))
            self.state.baseline_roll = float(np.mean(roll_list))
            log.info(f"[Calibration] Head pose baseline: yaw={self.state.baseline_yaw:.1f} pitch={self.state.baseline_pitch:.1f}")
        else:
            # Default baseline — assume looking straight at camera
            self.state.baseline_yaw = 0.0
            self.state.baseline_pitch = 0.0
            self.state.baseline_roll = 0.0
            log.warning(f"[Calibration] Using default head pose baseline (0,0,0)")

        # Set face position baseline
        if centers_x:
            self.state.baseline_cx = float(np.mean(centers_x))
            self.state.baseline_cy = float(np.mean(centers_y))
            self.state.baseline_w = float(np.mean(widths))
            self.state.baseline_h = float(np.mean(heights))
        else:
            self.state.baseline_cx = 160.0
            self.state.baseline_cy = 120.0
            self.state.baseline_w = 100.0
            self.state.baseline_h = 100.0

        # Reset state
        self.state.warning_count = 0
        self.state.terminated = False
        self.state.last_face_time = time.time()
        self.state.deviation_start_time = None
        self.state.last_warning_time = 0.0
        self.state.frame_count = 0

        msg = f"Calibration successful (faces={len(centers_x)}, headpose={'yes' if yaw_list else 'default'})"
        log.info(f"[Calibration] {msg}")
        return True, msg

    # ═══════════════════════════════════════════════════════════════════
    # PUBLIC API: CHECK FRAME — SIMPLIFIED
    # ═══════════════════════════════════════════════════════════════════

    def check_frame(self, frame):
        """
        Check a single frame. Runs ALL enabled checks (not just the first one).
        Uses per-violation-type cooldowns so one type doesn't block others.
        Returns (status, details) where status is:
          NORMAL / WARNING / TERMINATE / NO_FACE / ERROR
        """
        now = time.time()
        self.state.frame_count += 1

        if self.state.terminated:
            return "TERMINATE", {"message": "Exam already terminated."}

        # If not calibrated, set defaults so face/object detection still works
        if self.state.baseline_yaw is None:
            self.state.baseline_yaw = 0.0
            self.state.baseline_pitch = 0.0
            self.state.baseline_roll = 0.0
            log.warning("[check_frame] No calibration — using default baseline (0,0,0)")

        # Collect all violations found in this frame
        violations_found = []
        faces_detected = 0
        face_crop = None

        try:
            if not self.feature_flags.get('face_detection', True):
                return "NORMAL", {"message": "Camera monitoring disabled", "faces_detected": 0}

            # ── Phone / book first, on every frame ──
            # A phone held up to the camera usually hides the face, so this
            # must not depend on a face being found. Confirmed over 2 of 3 checks.
            if self.feature_flags.get('object_detection', False):
                for obj in self._confirmed_objects(frame):
                    marked = frame.copy()
                    x1, y1, x2, y2 = obj['box']
                    cv2.rectangle(marked, (x1, y1), (x2, y2), (0, 0, 255), 2)
                    cv2.putText(marked, f"{obj['label']} {obj['score']:.2f}", (x1, max(15, y1 - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
                    violations_found.append({
                        "reason": f"{obj['label']} in view — please put it away",
                        "type": obj['kind'],
                        "frame": marked,
                        "place": obj.get('place'),
                    })
                    break  # One object warning per frame is enough

            # ── Face Detection ──
            boxes = self._detect_faces(frame)

            if not boxes:
                # Only warn after timeout
                if now - self.state.last_face_time > self.no_face_timeout:
                    violations_found.append({
                        "reason": "No face detected — please face the camera",
                        "type": "no_face",
                    })
                elif not violations_found:
                    # Brief no-face and nothing else: don't run other checks
                    return "NO_FACE", {
                        "message": "Face temporarily not visible",
                        "faces_detected": 0,
                    }
            else:
                self.state.last_face_time = now
                faces_detected = len(boxes)

                # Multiple faces: only someone close to the camera counts.
                # In a lecture hall classmates in the rows behind are always
                # in view; their faces measured 9-42% of the student's own
                # width, someone at the student's side 92% (Dec 2026).
                main_w = max(b[2] - b[0] for b in boxes)
                ratio = self.SECOND_FACE_RATIO.get(self.feature_flags.get('sensitivity', 'low'), 0.5)
                near = [b for b in boxes if (b[2] - b[0]) >= ratio * main_w]
                if len(near) > 1:
                    violations_found.append({
                        "reason": f"Another person close to the camera ({len(near)} faces)",
                        "type": "multiple_faces",
                    })

                # Get largest face for further analysis
                box = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))

                # Still the same student? (only with one face near the camera)
                if len(near) == 1 and self.reid_compiled is not None:
                    try:
                        found = self._identity_check(frame, box, now)
                        if found:
                            violations_found.append(found)
                    except Exception as e:
                        log.warning(f"Identity check error: {e}")
                x1, y1, x2, y2 = box
                face_crop = frame[y1:y2, x1:x2]
                if face_crop.size == 0:
                    face_crop = None

            # ── Head Pose (if enabled and we have a face) ──
            if self.feature_flags.get('head_pose', False) and face_crop is not None:
                try:
                    yaw, pitch, roll = self._estimate_head_pose(face_crop)
                    dyaw = abs(yaw - self.state.baseline_yaw)
                    dpitch = abs(pitch - self.state.baseline_pitch)

                    # Grace period in first 2 minutes
                    grace = 1.3 if self.state.frame_count < 25 else 1.0
                    eff_yaw = self.yaw_threshold * grace
                    eff_pitch = self.pitch_threshold * grace

                    deviated = dyaw > eff_yaw or dpitch > eff_pitch

                    if deviated:
                        if self.state.deviation_start_time is None:
                            self.state.deviation_start_time = now
                        elif now - self.state.deviation_start_time >= self.deviation_min_duration:
                            self.state.deviation_start_time = None
                            violations_found.append({
                                "reason": "Please face the screen",
                                "type": "looking_away",
                            })
                    else:
                        self.state.deviation_start_time = None
                        # Adapt baseline
                        alpha = 0.05 if self.state.frame_count < 25 else 0.02
                        self.state.baseline_yaw = (1 - alpha) * self.state.baseline_yaw + alpha * yaw
                        self.state.baseline_pitch = (1 - alpha) * self.state.baseline_pitch + alpha * pitch
                        self.state.baseline_roll = (1 - alpha) * self.state.baseline_roll + alpha * roll
                except Exception as e:
                    log.warning(f"Head pose estimation error: {e}")

            # ── Process violations: issue the FIRST one that passes its per-type cooldown ──
            if violations_found:
                # Most serious first: another person or a phone must never be
                # hidden behind a 'no face' that the phone itself caused.
                violations_found.sort(key=lambda v: VIOLATION_PRIORITY.get(v["type"], 5))
                for v in violations_found:
                    if self._can_warn_type(v["type"]):
                        # An object not reported this time must not count as
                        # flagged: forget its place so the next check can.
                        for other in violations_found:
                            if other is not v and other.get("place") in self.state.flagged_places:
                                self.state.flagged_places.remove(other["place"])
                        return self._issue_warning(
                            v["reason"],
                            violation_type=v["type"],
                            frame=v.get("frame", frame)
                        )
                # All violations are on cooldown — return normal
                return "NORMAL", {"message": "Cooldown active", "faces_detected": faces_detected}

            # ── ALL GOOD ──
            return "NORMAL", {
                "message": "OK",
                "faces_detected": faces_detected or 1,
            }

        except Exception as e:
            log.warning(f"check_frame error: {e}")
            return "ERROR", {"message": f"Processing error: {str(e)}"}

    # ═══════════════════════════════════════════════════════════════════
    # PUBLIC API: GET STATUS
    # ═══════════════════════════════════════════════════════════════════

    def get_status(self):
        return {
            "session_id": self.state.session_id,
            "terminated": self.state.terminated,
            "warning_count": self.state.warning_count,
            "max_warnings": self.state.max_warnings,
            "total_violations": self.state.warning_count,
            "frame_count": self.state.frame_count,
            "features": {
                "camera": self.feature_flags.get('camera_enabled', True),
                "face_detection": self.feature_flags.get('face_detection', True),
                "head_pose": self.feature_flags.get('head_pose', False),
                "object_detection": self.feature_flags.get('object_detection', False),
                "voice_detection": self.feature_flags.get('voice_detection', False),
            }
        }

    def get_violation_log(self):
        return {
            "warning_count": self.state.warning_count,
            "max_warnings": self.state.max_warnings,
            "terminated": self.state.terminated,
            "features": {
                "camera": self.feature_flags.get('camera_enabled', True),
                "face_detection": self.feature_flags.get('face_detection', True),
                "head_pose": self.feature_flags.get('head_pose', False),
                "object_detection": self.feature_flags.get('object_detection', False),
                "voice_detection": self.feature_flags.get('voice_detection', False),
            }
        }