"""Everything that happened in one attempt, as one timeline for staff.

Camera and identity flags are stored as ExamViolation rows (with evidence
images); things the browser reports (tab switches, developer tools, copy and
paste, a second screen, an external device) and staff actions are
ActivityLog rows. Staff asked to see all of it in one place, newest first,
with a count per kind; this joins the two.

The ActivityLog copy that log_proctor_event writes for every violation
(activity_type 'proctor_<type>') is left out, so nothing appears twice.
"""
from collections import Counter

from backend.models import ActivityLog, ExamViolation

# type -> (label, group). Groups order the summary and colour the timeline.
KINDS = {
    # camera and identity (ExamViolation)
    'face_mismatch':          ('Different person at the camera', 'identity'),
    'face_mismatch_at_start': ('Identity check failed before the exam', 'identity'),
    'multiple_faces':         ('Another person in view', 'camera'),
    'mobile_phone':           ('Phone in view', 'camera'),
    'cell_phone':             ('Phone in view', 'camera'),
    'book':                   ('Book in view', 'camera'),
    'laptop':                 ('Laptop or tablet in view', 'camera'),
    'no_face':                ('Face not visible', 'camera'),
    'looking_away':           ('Looked away from the screen', 'camera'),
    'voice_detected':         ('Talking', 'audio'),
    'second_device':          ('Opened on a second device', 'device'),
    'device_switch':          ('Moved to another device', 'device'),
    # browser (ActivityLog)
    'tab_switch':             ('Left the exam window', 'browser'),
    'devtools_detected':      ('Developer tools opened', 'browser'),
    'devtools_console':       ('Developer tools opened', 'browser'),
    'clipboard_attempt':      ('Copy or paste', 'browser'),
    'keyboard_shortcut':      ('Blocked keyboard shortcut', 'browser'),
    'second_screen':          ('Second screen connected', 'device'),
    'external_device':        ('External device connected', 'device'),
    # notes, not flags
    'object_at_start':        ('Object already in view at calibration (treated as background)', 'note'),
    'consent':                ('Accepted the exam rules', 'note'),
    'staff_message':          ('Message from staff', 'staff'),
    'staff_pause':            ('Paused by staff', 'staff'),
    'staff_resume':           ('Resumed by staff', 'staff'),
    'staff_extra_time':       ('Extra time given', 'staff'),
    'staff_release_device':   ('Allowed to move to another device', 'staff'),
    'staff_id_card':          ('ID card decided by staff', 'staff'),
    'id_card':                ('ID card shown', 'note'),
    'id_card_rejected':       ('ID card rejected by the invigilator', 'identity'),
}
FLAG_GROUPS = ('identity', 'camera', 'audio', 'device', 'browser')
GROUP_LABELS = {'identity': 'Identity', 'camera': 'Camera', 'audio': 'Microphone',
                'device': 'Devices', 'browser': 'Browser', 'note': 'Note', 'staff': 'Staff', 'other': 'Other'}


def kind_of(event_type):
    label, group = KINDS.get(event_type, (str(event_type or 'event').replace('_', ' ').capitalize(), 'other'))
    return label, group


def _iso(ts):
    return (ts.isoformat() + 'Z') if ts else None


def timeline(attempt_id, evidence_url=None, limit=500):
    """{'events': [...newest first], 'counts': [{type, label, group, count}]}.
    evidence_url(violation) -> URL or None."""
    events = []
    for v in (ExamViolation.query.filter_by(student_exam_id=attempt_id)
              .order_by(ExamViolation.timestamp.desc()).limit(limit)):
        label, group = kind_of(v.violation_type)
        events.append({
            'id': v.id, 'source': 'flag', 'type': v.violation_type, 'label': label, 'group': group,
            'severity': v.severity or 'medium', 'message': v.message, 'at': _iso(v.timestamp),
            'evidence_url': evidence_url(v) if evidence_url else None,
        })
    for a in (ActivityLog.query.filter(ActivityLog.student_exam_id == attempt_id,
                                       ~ActivityLog.activity_type.like('proctor\\_%', escape='\\'))
              .order_by(ActivityLog.created_at.desc()).limit(limit)):
        label, group = kind_of(a.activity_type)
        events.append({
            'id': a.id, 'source': 'activity', 'type': a.activity_type, 'label': label, 'group': group,
            'severity': a.severity or 'low', 'message': a.description, 'at': _iso(a.created_at),
            'evidence_url': None,
        })
    events.sort(key=lambda e: e['at'] or '', reverse=True)
    events = events[:limit]

    tally = Counter((e['type'], e['label'], e['group']) for e in events if e['group'] in FLAG_GROUPS)
    order = {g: i for i, g in enumerate(FLAG_GROUPS)}
    counts = [{'type': t, 'label': l, 'group': g, 'count': n}
              for (t, l, g), n in sorted(tally.items(), key=lambda kv: (order[kv[0][2]], -kv[1]))]
    return {'events': events, 'counts': counts, 'flags': sum(c['count'] for c in counts)}
