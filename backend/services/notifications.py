"""Short updates in the sidebar: "Exam created", "You submitted ...",
"Results are out", for students, faculty and admins.

An update goes to one user (user_id) or to everyone with a role (role), so
"a new exam for everyone" is one row, not one per student. Each user keeps
the id of the newest update they have opened (users.notifications_seen_id);
anything newer counts as unread.

Tones: success (green dot), danger (red dot), info (blue dot).

Recording an update never breaks the action that caused it: failures are
logged and ignored. Callers commit (it is added to their session).
"""
import logging

from sqlalchemy import or_

from backend.database import db
from backend.models import Notification

log = logging.getLogger(__name__)

TONES = ('success', 'danger', 'info')
KEEP = 50            # newest updates a user can scroll back through


def notify(text, tone='info', user_id=None, role=None, link=None):
    """Queue one update for a user or a role (added to the session, not committed)."""
    if user_id is None and role is None:
        return None
    try:
        row = Notification(text=' '.join(str(text).split())[:300], tone=tone if tone in TONES else 'info',
                           user_id=user_id, role=role, link=(link or None) and str(link)[:300])
        db.session.add(row)
        return row
    except Exception:
        log.warning('Could not record an update', exc_info=True)
        return None


def _mine(user):
    """This user's updates (personal and for their role), not the ones they cleared."""
    return Notification.query.filter(or_(Notification.user_id == user.id, Notification.role == user.role),
                                     Notification.id > (user.notifications_cleared_id or 0))


def feed(user, limit=12):
    rows = _mine(user).order_by(Notification.id.desc()).limit(min(limit, KEEP)).all()
    seen = user.notifications_seen_id or 0
    unread = _mine(user).filter(Notification.id > seen).count()
    return {
        'items': [{'id': r.id, 'text': r.text, 'tone': r.tone, 'link': r.link,
                   'at': (r.created_at.isoformat() + 'Z') if r.created_at else None,
                   'unread': r.id > seen} for r in rows],
        'unread': min(unread, 99),
        'newest': rows[0].id if rows else 0,
    }


def mark_seen(user, upto):
    newest = _mine(user).with_entities(db.func.max(Notification.id)).scalar() or 0
    user.notifications_seen_id = max(user.notifications_seen_id or 0, min(int(upto or newest), newest))
    db.session.commit()


def clear(user):
    """Clear All: hide everything up to now for this user only (others keep theirs)."""
    newest = _mine(user).with_entities(db.func.max(Notification.id)).scalar() or 0
    user.notifications_cleared_id = max(user.notifications_cleared_id or 0, newest)
    user.notifications_seen_id = max(user.notifications_seen_id or 0, newest)
    db.session.commit()


# ── The events ─────────────────────────────────────────────────────────────

def _who(user):
    return (user.full_name or user.username) if user else 'Someone'


def exam_created(exam, creator):
    title = exam.title
    notify(f'Exam “{title}” created', 'success', user_id=creator.id)
    if creator.role != 'admin':
        notify(f'{_who(creator)} created “{title}”', 'info', role='admin')
    if exam.is_active:
        if exam.allow_all_students:
            notify(f'New exam: “{title}”', 'info', role='student')
        else:
            for sid in (exam.allowed_students or '').split(','):
                if sid.strip().isdigit():
                    notify(f'New exam: “{title}”', 'info', user_id=int(sid))


def attempt_submitted(attempt, how='self'):
    """how: self | auto (warning or tab limit) | time (time ran out) | staff (ended by staff)."""
    exam, student = attempt.exam, attempt.student
    if not exam:
        return
    title = exam.title
    mine = {
        'self': (f'You submitted “{title}”', 'success'),
        'auto': (f'“{title}” was submitted automatically (limit reached)', 'danger'),
        'time': (f'Time ran out: “{title}” was submitted', 'info'),
        'staff': (f'“{title}” was ended by your invigilator', 'danger'),
    }[how]
    notify(*mine, user_id=attempt.student_id)
    if exam.creator_id:
        theirs = {
            'self': (f'{_who(student)} submitted “{title}”', 'success'),
            'auto': (f'{_who(student)} was auto-submitted in “{title}”', 'danger'),
            'time': (f'{_who(student)} ran out of time in “{title}”', 'info'),
            'staff': (f'{_who(student)}’s attempt at “{title}” was ended', 'info'),
        }[how]
        notify(*theirs, user_id=exam.creator_id)


def results_published(exam):
    from backend.models import StudentExam
    for se in StudentExam.query.filter_by(exam_id=exam.id, completed=True).all():
        notify(f'Results for “{exam.title}” are out', 'success', user_id=se.student_id)


def exam_force_ended(exam, attempts):
    for se in attempts:
        notify(f'“{exam.title}” was ended by the instructor', 'danger', user_id=se.student_id)


def attempt_reviewed(attempt, invalidated):
    if invalidated:
        notify(f'Your attempt at “{attempt.exam.title}” was invalidated after review', 'danger',
               user_id=attempt.student_id)
