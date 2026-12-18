"""Integrity score: one rating per attempt, built from the flags already stored.

Netra-I's answer to Mettl's Credibility Index. It does not decide anything on
its own: it sorts attempts so a teacher reviews the doubtful ones first, and
says *why* each one scored as it did.

How it is worked out
    Every signal (no face, extra person, tab switches, ...) has a weight, the
    most points it can ever take off, and a "pace", how many occurrences it
    takes to use up most of that weight. A signal's penalty saturates:

        penalty = weight * (1 - exp(-count / pace))

    so the first few occurrences count most and a long run of the same flag
    cannot swamp everything else. A face mismatch costs a lot after one
    occurrence; looking away needs several before it matters. An attempt
    ended automatically (warning or tab limit reached) costs a fixed amount.

        score = 100 - sum(penalties), never below 0

    High   score >= 80   nothing worth a second look
    Medium score >= 50   worth a look
    Low    score <  50   review before trusting the result

Not applicable
    An attempt that has not started, or an exam with proctoring off and no
    signals at all, has no score.

Cost
    Two grouped queries for any number of attempts; nothing is stored, so the
    score always reflects the current weights and evidence.
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func

from backend.database import db
from backend.models import ActivityLog, ExamViolation

HIGH_AT = 80
MEDIUM_AT = 50
AUTO_END_PENALTY = 20


@dataclass(frozen=True)
class Signal:
    key: str
    label: str      # plain words for the breakdown, "3 × <label>"
    weight: float   # the most points this signal can take off
    pace: float     # occurrences that use up ~63% of the weight


SIGNALS: Dict[str, Signal] = {s.key: s for s in (
    Signal('identity',      'face did not match the registered student', 60, 1),
    Signal('extra_person',  'another person in view',                    45, 2),
    Signal('device',        'phone or book in view',                     45, 1.5),
    Signal('second_device', 'opened on a second device',                 35, 1),
    Signal('devtools',      'developer tools opened',                    30, 1),
    Signal('tab_switch',    'left the exam window',                      35, 3),
    Signal('no_face',       'no face in view',                           30, 3),
    Signal('looking_away',  'looked away from the screen',               25, 4),
    Signal('voice',         'talking picked up by the microphone',       25, 3),
    Signal('copy_keys',     'copy, paste or blocked shortcut',           15, 3),
    Signal('device_switch', 'moved to another device',                   10, 2),
    Signal('other',         'other proctoring flag',                     30, 3),
)}

# Stored violation_type -> signal. Object-detector labels arrive as
# e.g. "cell_phone", "mobile_phone", "book".
_VIOLATION_SIGNAL = {
    'face_mismatch': 'identity',
    'id_card_rejected': 'identity',
    'face_mismatch_at_start': 'identity',
    'multiple_faces': 'extra_person',
    'no_face': 'no_face',
    'looking_away': 'looking_away',
    'voice_detected': 'voice',
    'second_device': 'second_device',
    'device_switch': 'device_switch',
    'mobile_phone': 'device',
    'cell_phone': 'device',
    'phone': 'device',
    'book': 'device',
    'laptop': 'device',
}

# Browser activity -> signal. tab_switch is taken from the attempt's own
# counter instead (it can only go up), so it is not counted twice here.
_ACTIVITY_SIGNAL = {
    'devtools_detected': 'devtools',
    'devtools_console': 'devtools',
    'clipboard_attempt': 'copy_keys',
    'keyboard_shortcut': 'copy_keys',
}

_ACTIVITY_ONLY = set(_ACTIVITY_SIGNAL.values())

BANDS = {
    'high':   {'label': 'High',   'tone': 'success'},
    'medium': {'label': 'Medium', 'tone': 'warning'},
    'low':    {'label': 'Low',    'tone': 'danger'},
    'na':     {'label': 'N/A',    'tone': 'neutral'},
}


@dataclass
class Integrity:
    score: Optional[int]                 # None when not applicable
    band: str                            # high | medium | low | na
    reasons: List[dict] = field(default_factory=list)   # biggest penalty first
    auto_ended: bool = False

    @property
    def label(self):
        return BANDS[self.band]['label']

    @property
    def tone(self):
        return BANDS[self.band]['tone']

    @property
    def needs_review(self):
        return self.band in ('medium', 'low')

    @property
    def summary(self):
        """Top reasons in one line, e.g. '2 × another person in view · 4 × left the exam window'."""
        return ' · '.join(f"{r['count']} × {r['label']}" for r in self.reasons[:3])

    def as_dict(self):
        return {'score': self.score, 'band': self.band, 'label': self.label, 'tone': self.tone,
                'auto_ended': self.auto_ended, 'reasons': self.reasons}


def band_for(score: Optional[int]) -> str:
    if score is None:
        return 'na'
    if score >= HIGH_AT:
        return 'high'
    if score >= MEDIUM_AT:
        return 'medium'
    return 'low'


def _penalty(signal: Signal, count: int) -> float:
    if count <= 0:
        return 0.0
    return signal.weight * (1 - math.exp(-count / signal.pace))


def _was_auto_ended(attempt, exam) -> bool:
    if (attempt.proctoring_status or '') == 'terminated':
        return True
    limit = exam.max_tab_switches if exam else None
    return bool(limit) and (attempt.tab_switch_count or 0) >= limit


def score_counts(counts: Dict[str, int], auto_ended: bool = False) -> Integrity:
    """Score from signal counts. Pure; the unit tests drive this directly."""
    reasons = []
    total = 0.0
    for key, count in counts.items():
        signal = SIGNALS.get(key) or SIGNALS['other']
        pts = _penalty(signal, count)
        if pts <= 0:
            continue
        total += pts
        reasons.append({'key': signal.key, 'label': signal.label, 'count': int(count),
                        'points': round(pts)})
    if auto_ended:
        total += AUTO_END_PENALTY
        reasons.append({'key': 'auto_ended', 'label': 'exam ended automatically', 'count': 1,
                        'points': AUTO_END_PENALTY})
    reasons.sort(key=lambda r: -r['points'])
    score = max(0, round(100 - total))
    return Integrity(score=score, band=band_for(score), reasons=reasons, auto_ended=auto_ended)


def _signal_counts(attempt_ids: List[int]) -> Dict[int, Dict[str, int]]:
    counts: Dict[int, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    if not attempt_ids:
        return counts
    # Chunked so a very large exam stays under SQLite's bound-parameter limit
    for i in range(0, len(attempt_ids), 500):
        chunk = attempt_ids[i:i + 500]
        for se_id, vtype, n in (db.session.query(ExamViolation.student_exam_id,
                                                 ExamViolation.violation_type,
                                                 func.count(ExamViolation.id))
                                .filter(ExamViolation.student_exam_id.in_(chunk))
                                .group_by(ExamViolation.student_exam_id,
                                          ExamViolation.violation_type)):
            key = _VIOLATION_SIGNAL.get((vtype or '').lower(), 'other')
            counts[se_id][key] += n
        for se_id, atype, n in (db.session.query(ActivityLog.student_exam_id,
                                                 ActivityLog.activity_type,
                                                 func.count(ActivityLog.id))
                                .filter(ActivityLog.student_exam_id.in_(chunk),
                                        ActivityLog.activity_type.in_(list(_ACTIVITY_SIGNAL)))
                                .group_by(ActivityLog.student_exam_id,
                                          ActivityLog.activity_type)):
            counts[se_id][_ACTIVITY_SIGNAL[atype]] += n
    return counts


def assess_many(attempts: Iterable, exam=None) -> Dict[int, Integrity]:
    """{attempt id: Integrity} for every attempt, in two queries.

    `exam` may be given when all attempts belong to it; otherwise each
    attempt's own exam is used.
    """
    attempts = list(attempts)
    counts = _signal_counts([a.id for a in attempts])
    out = {}
    for a in attempts:
        ex = exam or a.exam
        if not a.started_at and (a.status or '') in ('', 'not_started'):
            out[a.id] = Integrity(score=None, band='na')
            continue
        c = dict(counts.get(a.id, {}))
        # The attempt's own counter can be ahead of the stored rows (a row
        # that failed to write, or data from before rows were kept); the
        # difference still counts, as unexplained flags.
        stored = sum(v for k, v in c.items() if k not in _ACTIVITY_ONLY)
        missing = (a.total_violations or 0) - stored
        if missing > 0:
            c['other'] = c.get('other', 0) + missing
        if a.tab_switch_count:
            c['tab_switch'] = a.tab_switch_count
        auto_ended = _was_auto_ended(a, ex)
        if not c and not auto_ended and ex is not None and not ex.enable_proctoring:
            out[a.id] = Integrity(score=None, band='na')
            continue
        out[a.id] = score_counts(c, auto_ended)
    return out


def assess(attempt, exam=None) -> Integrity:
    return assess_many([attempt], exam)[attempt.id]
