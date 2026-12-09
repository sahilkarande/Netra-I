"""What each proctoring case does, per exam: watch it or not, and whether it
counts toward the automatic submit.

The teacher sets this when creating an exam (create_exam.html), and can save
the whole block as their own default for new exams.

    Case             Raised by                      Stored as
    no_face          camera, server                 ExamViolation no_face
    multiple_faces   camera, server                 ExamViolation multiple_faces
    identity         camera + registered face       ExamViolation face_mismatch*
    looking_away     head pose, server              ExamViolation looking_away
    phone            phone/book detector, server    ExamViolation mobile_phone / book
    voice            microphone features, server    ExamViolation voice_detected
    devtools         browser                        ActivityLog devtools_*
    copy_paste       browser                        ActivityLog clipboard_attempt / keyboard_shortcut
    second_screen    browser (screen.isExtended)    ActivityLog second_screen
    external_device  browser (headset, virtual cam) ActivityLog external_device
    tab_switch       browser                        its own counter and its own limit

Limits
    Warning limit    1-100 (default 25), can be switched off. When on, the
                     exam is submitted once the cases ticked "auto-submit"
                     have been flagged that many times in total.
    Tab-switch limit 1-20 (default 5), can be switched off.
    A case that is watched but not ticked for auto-submit is still flagged,
    shown to the student and to staff, and lowers the integrity rating; it
    just never ends the exam.

The decision to submit is made here, on the server, from what is stored; the
page only carries it out.
"""
from sqlalchemy import func

from backend.database import db
from backend.models import ActivityLog, ExamViolation

WARNINGS_MIN, WARNINGS_MAX, WARNINGS_DEFAULT = 1, 100, 25
TABS_MIN, TABS_MAX, TABS_DEFAULT = 1, 20, 5

# key, label, help text, setting that turns it on (None = always watched)
CASES = (
    ('no_face',         'Face not visible',     'No face in front of the camera for a while', 'face_detection'),
    ('multiple_faces',  'Another person',       'More than one face in view', 'face_detection'),
    ('identity',        'Different person',     'The face does not match the registered student', 'identity_check'),
    ('looking_away',    'Looking away',         'Head turned away from the screen for too long', 'head_pose'),
    ('phone',           'Phone, book or laptop', 'Seen clearly once, or in 2 of 3 checks', 'object_detection'),
    ('voice',           'Talking',              'Sustained talking; no audio is recorded', 'voice_detection'),
    ('devtools',        'Developer tools',      'Browser developer tools opened', 'devtools_check'),
    ('copy_paste',      'Copy, paste, shortcuts', 'Copy, paste or blocked keyboard shortcuts', 'copy_paste_check'),
    ('second_screen',   'Second screen',        'An extra monitor connected during the exam', None),
    ('external_device', 'External device',      'Headset, external or virtual camera connected', None),
)
CASE_KEYS = tuple(c[0] for c in CASES)

VIOLATION_CASE = {
    'no_face': 'no_face',
    'multiple_faces': 'multiple_faces',
    'face_mismatch': 'identity',
    'face_mismatch_at_start': 'identity',
    'id_card_rejected': 'identity',
    'looking_away': 'looking_away',
    'mobile_phone': 'phone', 'cell_phone': 'phone', 'phone': 'phone', 'book': 'phone', 'laptop': 'phone',
    'voice_detected': 'voice',
}
ACTIVITY_CASE = {
    'devtools_detected': 'devtools',
    'devtools_console': 'devtools',
    'clipboard_attempt': 'copy_paste',
    'keyboard_shortcut': 'copy_paste',
    'second_screen': 'second_screen',
    'external_device': 'external_device',
}

# Settings added with this module, and their defaults (merged into
# Exam.PROCTOR_DEFAULTS, so older exams read them too)
DEFAULTS = {
    'identity_check': True,
    'id_card_check': False,
    'devtools_check': True,
    'copy_paste_check': True,
    'allow_multi_screen': False,
    'allow_external_devices': False,
    'warning_limit_on': True,
    'max_warnings': WARNINGS_DEFAULT,
    'tab_limit_on': True,
    'max_tab_switches': TABS_DEFAULT,
    'auto_submit': {k: True for k in CASE_KEYS},
}


def _int(value, default):
    """A whole number, or `default` (also for 2.5, '', None)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return int(f) if f == f and f == int(f) else default


def _bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def range_errors(settings):
    """Plain-language errors for limits outside their range (shown on the form)."""
    errors = []
    w = _int(settings.get('max_warnings'), None)
    if _bool(settings.get('warning_limit_on'), True) and (w is None or not WARNINGS_MIN <= w <= WARNINGS_MAX):
        errors.append(f'Warnings before auto-submit must be a whole number from {WARNINGS_MIN} to {WARNINGS_MAX}.')
    t = _int(settings.get('max_tab_switches'), None)
    tabs_on = _bool(settings.get('tab_limit_on'), True) and _bool(settings.get('tab_switch'), True)
    if tabs_on and (t is None or not TABS_MIN <= t <= TABS_MAX):
        errors.append(f'Tab switches before auto-submit must be a whole number from {TABS_MIN} to {TABS_MAX}.')
    return errors


def normalise(settings):
    """Fill in and clamp the rule settings in place; returns the dict."""
    for key in ('identity_check', 'id_card_check', 'devtools_check', 'copy_paste_check', 'allow_multi_screen',
                'allow_external_devices', 'warning_limit_on', 'tab_limit_on'):
        settings[key] = _bool(settings.get(key), DEFAULTS[key])
    settings['max_warnings'] = min(WARNINGS_MAX, max(WARNINGS_MIN, _int(settings.get('max_warnings'), WARNINGS_DEFAULT)))
    settings['max_tab_switches'] = min(TABS_MAX, max(TABS_MIN, _int(settings.get('max_tab_switches'), TABS_DEFAULT)))
    given = settings.get('auto_submit')
    given = given if isinstance(given, dict) else {}
    settings['auto_submit'] = {k: _bool(given.get(k), True) for k in CASE_KEYS}
    if not settings.get('camera_enabled', True):
        settings['identity_check'] = False
        settings['id_card_check'] = False
    return settings


def settings_for(exam):
    return normalise(dict(exam.get_proctor_settings()))


def watched(settings, case):
    """Is this case being watched in this exam?"""
    flag = dict((c[0], c[3]) for c in CASES)[case]
    if case == 'second_screen':
        return not settings.get('allow_multi_screen')
    if case == 'external_device':
        return not settings.get('allow_external_devices')
    if flag in ('face_detection', 'head_pose', 'object_detection', 'identity_check') and \
            not settings.get('camera_enabled', True):
        return False
    return bool(settings.get(flag, True))


def counted_cases(settings):
    return [k for k in CASE_KEYS if settings['auto_submit'].get(k, True) and watched(settings, k)]


def counted_flags(attempt_id, settings):
    """How many flags of this attempt count toward the warning limit."""
    cases = set(counted_cases(settings))
    vtypes = [t for t, c in VIOLATION_CASE.items() if c in cases]
    atypes = [t for t, c in ACTIVITY_CASE.items() if c in cases]
    n = 0
    if vtypes:
        n += db.session.query(func.count(ExamViolation.id)).filter(
            ExamViolation.student_exam_id == attempt_id,
            ExamViolation.violation_type.in_(vtypes)).scalar() or 0
    if atypes:
        n += db.session.query(func.count(ActivityLog.id)).filter(
            ActivityLog.student_exam_id == attempt_id,
            ActivityLog.activity_type.in_(atypes)).scalar() or 0
    return n


def after_flag(attempt, exam, case):
    """Call after a flag of `case` was stored. Returns (counted, limit,
    reached): reached means the exam must now be submitted. Marks the
    attempt (not committed)."""
    settings = settings_for(exam)
    limit = settings['max_warnings'] if settings['warning_limit_on'] else None
    counted = counted_flags(attempt.id, settings)
    reached = limit is not None and case in counted_cases(settings) and counted >= limit
    if reached:
        attempt.proctoring_status = 'terminated'
    return counted, limit, reached


def tab_limit(settings):
    """The tab-switch limit, or None when switched off."""
    return settings['max_tab_switches'] if settings['tab_limit_on'] and settings.get('tab_switch', True) else None
