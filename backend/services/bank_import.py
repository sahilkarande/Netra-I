"""Images and bulk import for question contributors (docs/security/STEP8_PLAN.md).

Images are re-drawn here (D16) and become data URIs that are sealed with the question text
(D15). Bulk files (Excel, XML, JSON) are read into the same dicts the "Add a question" form
gives secure_exams.clean_contribution, with images taken from an optional ZIP (D17). A checked
import waits in memory only (D18) until the contributor seals it.
"""
import base64
import io
import json
import secrets
import threading
import time
import zipfile
from pathlib import PurePosixPath

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_SIDE = 1600
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ZIP_BYTES = 15 * 1024 * 1024
MAX_ZIP_IMAGES = 1000
MAX_ROWS = 500
PENDING_TTL = 15 * 60

COLUMNS = ('kind', 'section', 'difficulty', 'question', 'option_a', 'option_b', 'option_c', 'option_d',
           'correct', 'accepted', 'question_image', 'image_a', 'image_b', 'image_c', 'image_d')
IMAGE_COLUMNS = {'question_image': 'q', 'image_a': 'a', 'image_b': 'b', 'image_c': 'c', 'image_d': 'd'}
FORMATS = ('xlsx', 'xml', 'json')
KIND_WORDS = {'mcq': 'mcq', 'multiple choice': 'mcq', 'multiple-choice': 'mcq', 'short': 'short',
              'short answer': 'short', 'long': 'long', 'long answer': 'long'}


class ImportError_(ValueError):
    """A file that cannot be read at all (not one bad row)."""


# ── Images (D16) ─────────────────────────────────────────────────────────────────────────

def normalise_image(raw):
    """Re-draw an uploaded image and return it as a data URI. Raises ValueError."""
    from PIL import Image, ImageOps
    if not raw:
        raise ValueError('The image is empty.')
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError('An image is larger than 5 MB.')
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ('PNG', 'JPEG', 'WEBP', 'GIF'):
                raise ValueError('Use a PNG, JPEG, WebP or GIF image.')
            if im.width * im.height > MAX_IMAGE_PIXELS:
                raise ValueError('An image has too many pixels.')
            im.seek(0)
            im = ImageOps.exif_transpose(im)
            im.thumbnail((MAX_SIDE, MAX_SIDE))
            alpha = im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info)
            out = io.BytesIO()
            if alpha:
                im.convert('RGBA').save(out, 'PNG', optimize=True)
                mime = 'image/png'
            else:
                im.convert('RGB').save(out, 'JPEG', quality=85, optimize=True)
                mime = 'image/jpeg'
    except ValueError:
        raise
    except Exception:                           # Pillow raises many kinds for broken files
        raise ValueError('An image could not be read.') from None
    return f'data:{mime};base64,' + base64.b64encode(out.getvalue()).decode('ascii')


# ── Reading files ────────────────────────────────────────────────────────────────────────

def _cell(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _header(name):
    return _cell(name).lower().replace(' ', '_').replace('-', '_')


def _read_xlsx(raw):
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise ImportError_('This is not an Excel (.xlsx) file that can be read.') from None
    try:
        rows = wb.worksheets[0].iter_rows(values_only=True)
        header = [_header(h) for h in next(rows, ())]
        if 'kind' not in header:
            raise ImportError_('The first row of the first sheet must be the column names (kind, section, ...).')
        out = []
        for row in rows:
            if len(out) > MAX_ROWS:
                break
            item = {h: _cell(v) for h, v in zip(header, row) if h}
            if any(item.values()):
                out.append(item)
        return out
    finally:
        wb.close()


def _read_json(raw):
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError):
        raise ImportError_('This is not a JSON file that can be read.') from None
    if isinstance(data, dict):
        data = data.get('questions')
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ImportError_('The JSON must be a list of questions, or {"questions": [...]}.')
    out = []
    for item in data[:MAX_ROWS + 1]:
        row = {}
        for k, v in item.items():
            k = _header(k)
            if k == 'accepted' and isinstance(v, list):
                row[k] = '|'.join(_cell(a) for a in v)
            elif not isinstance(v, (dict, list)):
                row[k] = _cell(v)
        out.append(row)
    return out


def _read_xml(raw):
    from defusedxml import ElementTree
    from defusedxml.common import DefusedXmlException
    try:
        root = ElementTree.fromstring(raw)
    except (ElementTree.ParseError, DefusedXmlException, ValueError):
        raise ImportError_('This is not an XML file that can be read.') from None
    out = []
    for q in (child for child in root if child.tag == 'question'):   # the inner <question> is the text
        if len(out) > MAX_ROWS:
            break
        row = {}
        for child in q:
            k = _header(child.tag)
            v = _cell(''.join(child.itertext()))
            row[k] = f"{row[k]}|{v}" if k == 'accepted' and row.get(k) else v
        out.append(row)
    if not out:
        raise ImportError_('The XML has no <question> elements.')
    return out


def read_rows(filename, raw):
    """The rows of a question file, as dicts of column -> text."""
    if len(raw) > MAX_FILE_BYTES:
        raise ImportError_('The question file is larger than 5 MB.')
    ext = PurePosixPath((filename or '').lower()).suffix.lstrip('.')
    reader = {'xlsx': _read_xlsx, 'json': _read_json, 'xml': _read_xml}.get(ext)
    if reader is None:
        raise ImportError_('Choose an Excel (.xlsx), XML or JSON file.')
    rows = reader(raw)
    if not rows:
        raise ImportError_('The file has no questions.')
    if len(rows) > MAX_ROWS:
        raise ImportError_(f'A file can hold at most {MAX_ROWS} questions; split it into several.')
    return rows


class ImageZip:
    """Images from the optional ZIP, found by file name (folders and case ignored)."""

    def __init__(self, raw=None):
        self._names = {}
        self._zip = None
        if not raw:
            return
        if len(raw) > MAX_ZIP_BYTES:
            raise ImportError_('The ZIP of images is larger than 15 MB.')
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(raw))
            infos = [i for i in self._zip.infolist() if not i.is_dir()]
        except (zipfile.BadZipFile, ValueError):
            raise ImportError_('The images file is not a ZIP that can be read.') from None
        if len(infos) > MAX_ZIP_IMAGES:
            raise ImportError_(f'The ZIP holds more than {MAX_ZIP_IMAGES} files.')
        for info in infos:
            name = PurePosixPath(info.filename.replace('\\', '/')).name.lower()
            if name and not name.startswith('.'):
                self._names.setdefault(name, info)

    def __bool__(self):
        return bool(self._names)

    def get(self, name):
        info = self._names.get(PurePosixPath(name.replace('\\', '/')).name.lower())
        if info is None:
            return None
        if info.file_size > MAX_IMAGE_BYTES:
            raise ValueError(f'Image "{name}" is larger than 5 MB.')
        with self._zip.open(info) as fh:
            return fh.read(MAX_IMAGE_BYTES + 1)


def to_contributions(rows, images):
    """Turn file rows into contribution dicts. Returns (items, errors); errors are
    (question number in the file, message)."""
    from backend.services.secure_exams import clean_contribution
    items, errors, cache = [], [], {}
    for n, row in enumerate(rows, 1):
        try:
            imgs = {}
            for col, slot in IMAGE_COLUMNS.items():
                name = row.get(col, '')
                if not name:
                    continue
                if name not in cache:
                    if not images:
                        raise ValueError(f'It names image "{name}" but no ZIP of images was chosen.')
                    raw = images.get(name)
                    if raw is None:
                        raise ValueError(f'Image "{name}" is not in the ZIP.')
                    cache[name] = normalise_image(raw)
                imgs[slot] = cache[name]
            kind = row.get('kind', '').lower()
            data = {'kind': KIND_WORDS.get(kind, kind), 'text': row.get('question', ''),
                    'section': row.get('section', ''), 'difficulty': row.get('difficulty', ''),
                    'correct': row.get('correct', ''), 'images': imgs,
                    'accepted': row.get('accepted', '').split('|'),
                    **{k: row.get(f'option_{k}', '') for k in 'abcd'}}
            clean_contribution(data)
            items.append(data)
        except ValueError as exc:
            errors.append((n, str(exc)))
    return items, errors


def preview(items):
    """What the check page shows of each question: tags and the start of the text only."""
    out = []
    for n, d in enumerate(items, 1):
        text = ' '.join((d['text'] or '').split())
        out.append({'n': n, 'kind': d['kind'], 'section': d['section'].strip(),
                    'difficulty': d['difficulty'].strip().lower(),
                    'text': (text[:90] + '…') if len(text) > 90 else text,
                    'options': sum(1 for k in 'abcd' if d[k].strip() or k in d['images']) if d['kind'] == 'mcq' else 0,
                    'images': len(d['images'])})
    return out


# ── Checked imports waiting to be sealed (D18): memory only ───────────────────────────────

_pending = {}
_lock = threading.Lock()


def _sweep(now):
    for key in [k for k, v in _pending.items() if v['until'] < now]:
        del _pending[key]


def hold(user_id, exam_id, items, filename):
    """Keep a checked import for this contributor and exam; replaces an earlier one."""
    now = time.monotonic()
    token = secrets.token_urlsafe(16)
    with _lock:
        _sweep(now)
        _pending[(user_id, exam_id)] = {'token': token, 'items': items, 'filename': filename,
                                        'until': now + PENDING_TTL}
    return token


def held(user_id, exam_id, token=None):
    with _lock:
        _sweep(time.monotonic())
        entry = _pending.get((user_id, exam_id))
    if entry is None or (token is not None and not secrets.compare_digest(entry['token'], token)):
        return None
    return entry


def drop(user_id, exam_id):
    with _lock:
        _pending.pop((user_id, exam_id), None)


# ── Sample files ─────────────────────────────────────────────────────────────────────────

SAMPLE = [
    {'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'easy', 'question': 'Which SQL command removes a table?',
     'option_a': 'DELETE', 'option_b': 'DROP', 'option_c': 'REMOVE', 'option_d': 'TRUNCATE', 'correct': 'B'},
    {'kind': 'mcq', 'section': 'DBMS', 'difficulty': 'medium', 'question': 'Which diagram shows a one-to-many relationship?',
     'option_a': '', 'option_b': '', 'option_c': '', 'option_d': '', 'correct': 'A',
     'image_a': 'er-one-to-many.png', 'image_b': 'er-many-to-many.png', 'image_c': 'er-one-to-one.png'},
    {'kind': 'short', 'section': 'DBMS', 'difficulty': 'easy', 'question': 'What does DBMS stand for?',
     'accepted': 'Database Management System|Database Management Systems'},
    {'kind': 'long', 'section': 'DBMS', 'difficulty': 'hard', 'question': 'Explain the table shown in the image and normalise it to 3NF.',
     'question_image': 'unnormalised-table.jpg'},
]


def sample_file(fmt):
    """(bytes, mimetype, filename) of a sample question file."""
    rows = [{c: r.get(c, '') for c in COLUMNS} for r in SAMPLE]
    if fmt == 'json':
        data = [{k: (v.split('|') if k == 'accepted' and v else v) for k, v in r.items() if v} for r in rows]
        return (json.dumps({'questions': data}, indent=2).encode(), 'application/json',
                'netra-questions-sample.json')
    if fmt == 'xml':
        from xml.sax.saxutils import escape
        parts = ['<?xml version="1.0" encoding="UTF-8"?>', '<questions>']
        for r in rows:
            parts.append('  <question>')
            for k, v in r.items():
                for part in (v.split('|') if k == 'accepted' else [v]):
                    if part:
                        parts.append(f'    <{k}>{escape(part)}</{k}>')
            parts.append('  </question>')
        parts.append('</questions>')
        return ('\n'.join(parts) + '\n').encode(), 'application/xml', 'netra-questions-sample.xml'
    if fmt == 'xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = 'Questions'
        ws.append(list(COLUMNS))
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append([r[c] for c in COLUMNS])
        for col, width in zip('ABCDEFGHIJKLMNO', (8, 12, 11, 50, 18, 18, 18, 18, 8, 30, 22, 22, 22, 22, 22)):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = 'A2'
        out = io.BytesIO()
        wb.save(out)
        return (out.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                'netra-questions-sample.xlsx')
    raise ValueError(fmt)
