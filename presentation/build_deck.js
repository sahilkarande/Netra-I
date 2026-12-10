const pptxgen = require('pptxgenjs');
const { applyTheme } = require(process.argv[2] + '/scripts/apply_theme.js');
const OUT = '/home/user1/Project2/Netra-I/presentation/Netra-I_Presentation.pptx';
const THEME = { name: 'Netra', headFontFace: 'Cambria', bodyFontFace: 'Calibri',
  colors: { dk1: '0F172A', lt1: 'FFFFFF', dk2: '334155', lt2: 'F1F5F9', accent1: '0D9488', accent2: 'F59E0B',
    accent3: '6366F1', accent4: 'E11D48', accent5: '0EA5E9', accent6: '64748B', hlink: '0D9488', folHlink: '6366F1' } };
const H = THEME.colors;
const pres = new pptxgen();
pres.layout = 'LAYOUT_WIDE';
pres.theme = { headFontFace: 'Cambria', bodyFontFace: 'Calibri' };
pres.title = 'Netra-I';
const C = pres.SchemeColor;
pres.defineSlideMaster({ title: 'DARK', background: { color: H.dk1 },
  objects: [{ placeholder: { options: { name: 'title', type: 'title', x: 0.7, y: 2.2, w: 8.4, h: 1.6, fontSize: 54, bold: true, color: C.background1, valign: 'bottom' }, text: '' } },
            { placeholder: { options: { name: 'body', type: 'body', x: 0.7, y: 3.9, w: 8.4, h: 1.4, fontSize: 20, color: 'CBD5E1', valign: 'top' }, text: '' } }] });
pres.defineSlideMaster({ title: 'CONTENT', background: { color: H.lt1 },
  objects: [{ placeholder: { options: { name: 'title', type: 'title', x: 0.6, y: 0.35, w: 12.1, h: 0.85, fontSize: 36, bold: true, color: C.text1, valign: 'middle' }, text: '' } },
            { text: { text: 'Netra-I  |  AI-proctored exams, offline', options: { x: 0.6, y: 7.0, w: 6, h: 0.3, fontSize: 10, color: H.accent6 } } }],
  slideNumber: { x: 12.3, y: 7.0, w: 0.5, h: 0.3, fontSize: 10, color: H.accent6 } });

let sec = '';
const slide = (title, section, master = 'CONTENT') => {
  if (section !== sec) { pres.addSection({ title: section }); sec = section; }
  const s = pres.addSlide({ masterName: master, sectionTitle: section });
  s.addText(title, { placeholder: 'title' });
  return s;
};
const T = (s, text, o) => s.addText(text, Object.assign({ isTextBox: true, fontSize: 14, color: C.text2, valign: 'top', margin: 0 }, o));
const card = (s, x, y, w, h, fill = C.background2) => s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.12, fill: { color: fill }, line: { color: fill } });
const dot = (s, x, y, label, fill = C.accent1, d = 0.6) => {
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { color: fill } });
  T(s, label, { x, y, w: d, h: d, align: 'center', valign: 'middle', bold: true, color: C.background1, fontSize: d > 0.5 ? 16 : 12 });
};
const shot = (s, x, y, w, h, label) => {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.1, fill: { color: C.background2 }, line: { color: H.accent6, width: 1.25, dashType: 'dash' } });
  T(s, `<add the ${label} image>`, { x, y, w, h, align: 'center', valign: 'middle', fontSize: 16, italic: true, color: C.accent6 });
};
const box = (s, x, y, w, h, head, sub, fill) => {
  card(s, x, y, w, h, fill);
  T(s, [{ text: head, options: { bold: true, fontSize: 15, color: C.background1, breakLine: true } },
        { text: sub, options: { fontSize: 12, color: C.background1 } }], { x: x + 0.15, y: y + 0.12, w: w - 0.3, h: h - 0.24, valign: 'middle' });
};
const arrow = (s, x1, y1, x2, y2) => s.addShape(pres.shapes.LINE, { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1) || 0.001, h: Math.abs(y2 - y1) || 0.001, flipH: x2 < x1, flipV: y2 < y1, line: { color: H.accent6, width: 1.75, endArrowType: 'triangle' } });

// 1 Title
let s = slide('Netra-I', 'Opening', 'DARK');
s.addText('AI-proctored exams that run on one laptop, with no internet', { placeholder: 'body' });
dot(s, 10.0, 2.0, '', C.accent1, 2.6); dot(s, 10.75, 2.75, '', C.text1, 1.1); dot(s, 11.05, 3.05, '', C.accent2, 0.5);
T(s, 'C-DAC  |  Tech Fest 2026', { x: 0.7, y: 6.4, w: 6, h: 0.4, color: '94A3B8', fontSize: 14 });

// 2 Problem
s = slide('Why we built it', 'Opening');
const probs = [['Online exams need the internet', 'Labs and lecture halls often have weak or no internet. Cloud proctoring fails there.'],
  ['Proctoring is costly and heavy', 'Paid platforms charge per student and need strong machines or GPUs.'],
  ['Lecture halls confuse AI', 'Classmates behind the student show up on every camera. Most tools raise false alarms.'],
  ['Practical exams are marked by hand', 'SQL and Python answers are checked one by one by faculty.']];
probs.forEach(([h, b], i) => { const y = 1.45 + i * 1.35; dot(s, 0.7, y + 0.1, String(i + 1), i % 2 ? C.accent2 : C.accent1);
  T(s, [{ text: h, options: { bold: true, fontSize: 18, color: C.text1, breakLine: true } }, { text: b, options: { fontSize: 14 } }], { x: 1.55, y, w: 5.6, h: 1.1 }); });
card(s, 7.7, 1.45, 5.0, 5.2, C.text1);
T(s, [{ text: 'Our answer', options: { fontSize: 16, color: '94A3B8', breakLine: true } },
  { text: 'One laptop. A Wi-Fi router. Up to 160+ students, fully proctored, auto-marked, offline.', options: { fontSize: 26, bold: true, color: C.background1, fontFace: 'Cambria' } }], { x: 8.1, y: 1.85, w: 4.2, h: 4.4 });

// 3 Numbers
s = slide('Netra-I in numbers', 'Opening');
[['160', 'students tested at once\non one laptop, 0 errors'], ['9', 'AI models\n6 server, 3 browser'], ['0', 'internet needed\nruns on local Wi-Fi'], ['616', 'automated tests\n+ a full VAPT check']]
  .forEach(([n, l], i) => { const x = 0.6 + i * 3.1; card(s, x, 1.7, 2.85, 3.6);
    T(s, n, { x, y: 2.0, w: 2.85, h: 1.4, fontSize: 66, bold: true, color: i % 2 ? C.accent2 : C.accent1, align: 'center', fontFace: 'Cambria' });
    T(s, l, { x: x + 0.2, y: 3.55, w: 2.45, h: 1.4, align: 'center', fontSize: 15 }); });
T(s, 'Measured in Dec 2026 on the development laptop (load test with 640×480 camera frames).', { x: 0.6, y: 5.8, w: 12, h: 0.4, fontSize: 12, italic: true, color: C.accent6 });

// 4 Features grid
s = slide('What it does', 'Features');
const feats = [['Exams', 'MCQ, short, long, SQL and Python questions. Sections, shuffling, timers, extra time.'],
  ['AI proctoring', 'Face, head pose, phone / book / laptop, voice, tab switch, second screen, devtools.'],
  ['Identity', 'Face login with liveness, ID-card OCR (PRN, name, photo), face re-checked on the server.'],
  ['Practical exams', 'SQL and Python run in the browser; the server marks them in a sandbox with test cases.'],
  ['Live console', 'Invigilators see every student live: pause, add time, move device, approve ID.'],
  ['Results & integrity', 'Auto-marking, evidence photos, integrity rating, CSV exports.']];
feats.forEach(([h, b], i) => { const x = 0.6 + (i % 3) * 4.1, y = 1.5 + Math.floor(i / 3) * 2.75; card(s, x, y, 3.85, 2.45);
  dot(s, x + 0.3, y + 0.3, String(i + 1), [C.accent1, C.accent2, C.accent3][i % 3], 0.55);
  T(s, h, { x: x + 1.0, y: y + 0.3, w: 2.7, h: 0.55, fontSize: 19, bold: true, color: C.text1, valign: 'middle' });
  T(s, b, { x: x + 0.3, y: y + 1.05, w: 3.3, h: 1.25 }); });

// 5 Snapshots home/login
s = slide('First look', 'Features');
shot(s, 0.6, 1.4, 6.0, 4.9, 'homepage'); shot(s, 6.8, 1.4, 5.9, 4.9, 'login face scan');
T(s, 'Home page', { x: 0.6, y: 6.4, w: 6, h: 0.4, bold: true }); T(s, 'Face login with liveness check', { x: 6.8, y: 6.4, w: 6, h: 0.4, bold: true });

// 6 Architecture
s = slide('Architecture', 'Technical');
card(s, 0.5, 1.4, 3.6, 5.3, C.background2);
T(s, 'Student / faculty browser', { x: 0.7, y: 1.5, w: 3.2, h: 0.4, bold: true, color: C.text1 });
box(s, 0.7, 2.0, 3.2, 1.0, 'face-api.js', '3 models: face, landmarks, descriptor', C.accent3);
box(s, 0.7, 3.15, 3.2, 1.0, 'sql.js + Pyodide', 'Run SQL / Python locally (Web Workers)', C.accent3);
box(s, 0.7, 4.3, 3.2, 1.0, 'Camera + mic', 'Frames every few s, voice features only', C.accent3);
box(s, 0.7, 5.45, 3.2, 1.0, 'Exam & live pages', 'HTML, CSS, JS, Socket.IO', C.accent3);
box(s, 5.0, 2.6, 3.4, 2.4, 'Flask + Socket.IO', 'eventlet, blueprints\nauth, CSRF, CSP, lockout\nproctor rules, marking', C.text1);
box(s, 9.3, 1.4, 3.5, 1.5, 'Vision worker pool', 'OpenVINO, 6 models\nface, pose, YOLOX, OCR, re-id', C.accent1);
box(s, 9.3, 3.1, 3.5, 1.5, 'Code judges', 'SQL: in-memory SQLite\nPython: bubblewrap sandbox', C.accent2);
box(s, 9.3, 4.8, 3.5, 1.5, 'SQLite (WAL)', 'exams, answers, violations\n+ evidence photos on disk', C.dk2);
arrow(s, 4.1, 3.8, 5.0, 3.8); arrow(s, 8.4, 3.2, 9.3, 2.2); arrow(s, 8.4, 3.8, 9.3, 3.85); arrow(s, 8.4, 4.4, 9.3, 5.5);
T(s, 'HTTPS + WebSocket over local Wi-Fi', { x: 4.6, y: 5.3, w: 4.2, h: 0.4, fontSize: 12, italic: true, color: C.accent6, align: 'center' });

// 7 Workflow
s = slide('A student\'s exam, step by step', 'Technical');
const steps = [['Login', 'Password + face\nwith liveness'], ['ID card', 'OCR reads PRN,\nname and photo'], ['Calibrate', 'Face saved as the\nidentity reference'],
  ['Write exam', '3-column page,\ncamera checks'], ['Live watch', 'Invigilator sees\nflags and photos'], ['Submit', 'Auto-marked,\nintegrity rating']];
steps.forEach(([h, b], i) => { const x = 0.6 + i * 2.1; dot(s, x + 0.55, 2.0, String(i + 1), i % 2 ? C.accent2 : C.accent1, 0.8);
  if (i < 5) arrow(s, x + 1.45, 2.4, x + 2.55, 2.4);
  T(s, h, { x, y: 3.0, w: 1.9, h: 0.45, align: 'center', bold: true, fontSize: 17, color: C.text1 });
  T(s, b, { x, y: 3.5, w: 1.9, h: 0.9, align: 'center', fontSize: 13 }); });
card(s, 0.6, 4.9, 12.1, 1.6, C.background2);
T(s, [{ text: 'Behind the scenes:  ', options: { bold: true, color: C.text1 } },
  { text: 'every camera frame goes to a vision worker. A phone, another person or a different face becomes a flag with a photo as evidence. The server, not the page, decides when the warning limit auto-submits the exam.' }],
  { x: 0.9, y: 5.1, w: 11.5, h: 1.2, fontSize: 15, valign: 'middle' });

// 8 AI models table
s = slide('The 9 AI models', 'Technical');
const hdr = { bold: true, color: C.background1, fill: { color: C.text1 } };
const rows = [[{ text: 'Model', options: hdr }, { text: 'Where', options: hdr }, { text: 'Job', options: hdr }],
  ['face-detection-adas-0001', 'Server', 'Find faces; count people near the camera'],
  ['head-pose-estimation-adas-0001', 'Server', 'Is the student looking away?'],
  ['YOLOX-Nano', 'Server', 'Phone, book, laptop in view'],
  ['horizontal-text-detection-0001', 'Server', 'Find text on the ID card'],
  ['text-recognition-0014', 'Server', 'Read PRN and name'],
  ['face-reidentification-retail-0095', 'Server', 'Card photo vs face; same student all exam'],
  ['Tiny Face Detector', 'Browser', 'Fast face check on the student\'s machine'],
  ['68-point landmarks', 'Browser', 'Liveness: follow head movements'],
  ['FaceRecognitionNet', 'Browser', 'Face login descriptor']];
s.addTable(rows, { x: 0.6, y: 1.45, w: 12.1, colW: [4.3, 1.6, 6.2], fontSize: 13, color: H.dk2, rowH: 0.45, border: { type: 'solid', color: 'E2E8F0', pt: 0.75 }, fill: { color: 'FFFFFF' } });
T(s, 'All on CPU with Intel OpenVINO: no GPU, no cloud API.', { x: 0.6, y: 6.25, w: 12, h: 0.4, italic: true, color: C.accent6, fontSize: 13 });

// 9 Smart proctoring
s = slide('Proctoring that understands a lecture hall', 'Technical');
[['70 of 71', 'false "multiple faces" alarms removed: only faces near the student count'],
 ['~1 s', 'quick re-check when something phone-like is seen'],
 ['12–16 s', 'to catch a stand-in, face checked on the server every 4 s']].forEach(([n, l], i) => {
  const y = 1.5 + i * 1.75; T(s, n, { x: 0.6, y, w: 3.4, h: 1.2, fontSize: 44, bold: true, color: [C.accent1, C.accent2, C.accent3][i], fontFace: 'Cambria', valign: 'middle' });
  T(s, l, { x: 4.0, y: y + 0.15, w: 3.4, h: 1.0, fontSize: 15, valign: 'middle' }); });
shot(s, 7.8, 1.5, 4.9, 4.9, 'flag with evidence photo');

// 10 exam page + live console
s = slide('During the exam', 'Features');
shot(s, 0.6, 1.4, 6.0, 4.9, 'exam page (3 columns)'); shot(s, 6.8, 1.4, 5.9, 4.9, 'live console');
T(s, 'Questions | question | camera and warnings', { x: 0.6, y: 6.4, w: 6, h: 0.4, bold: true }); T(s, 'Invigilator view of every student', { x: 6.8, y: 6.4, w: 6, h: 0.4, bold: true });

// 11 Practical
s = slide('Practical exams: SQL and Python', 'Features');
const pf = [['Faculty adds', 'tables, question, model answer, test cases'], ['Student runs', 'in the browser: sql.js / Pyodide, no server load'], ['Server marks', 'in a sandbox, comparing results, not text'], ['Part marks', 'per test case; faculty can override']];
pf.forEach(([h, b], i) => { const y = 1.5 + i * 1.25; dot(s, 0.6, y, String(i + 1), i % 2 ? C.accent2 : C.accent1);
  T(s, [{ text: h + '  ', options: { bold: true, color: C.text1 } }, { text: b }], { x: 1.4, y: y + 0.05, w: 5.4, h: 0.6, fontSize: 16, valign: 'middle' }); });
T(s, 'Python sandbox: no network, 3 s CPU, 256 MB, ~20 ms a run.', { x: 0.6, y: 6.1, w: 6.2, h: 0.4, italic: true, fontSize: 13, color: C.accent6 });
shot(s, 7.2, 1.4, 5.5, 2.4, 'practical workspace'); shot(s, 7.2, 4.0, 5.5, 2.4, 'student SQL / Python answer');

// 12 Faculty tools
s = slide('Tools for faculty and invigilators', 'Features');
const tools = ['Create exams in a few steps, presets: standard / strict / light', 'Upload questions from JSON or CSV', 'Add time for one student or everyone, mid-exam',
  'Pause and resume (the clock really stops)', 'Move a student to another device', 'Approve or reject ID cards by hand when unsure',
  'Mark long answers; override code marks', 'Integrity rating with a timeline of every flag', 'Export results to CSV safely'];
tools.forEach((t, i) => { const x = 0.6 + (i % 3) * 4.1, y = 1.5 + Math.floor(i / 3) * 1.65; card(s, x, y, 3.85, 1.4);
  T(s, t, { x: x + 0.25, y: y + 0.15, w: 3.35, h: 1.1, fontSize: 15, valign: 'middle', color: C.text1 }); });

// 13 Security
s = slide('Security: tested like an attacker would', 'Technical');
[['91', 'routes tested'], ['6', 'roles each'], ['25', 'security tests']].forEach(([n, l], i) => { const x = 0.6 + i * 2.1; card(s, x, 1.5, 1.9, 1.9, C.text1);
  T(s, n, { x, y: 1.65, w: 1.9, h: 1.0, fontSize: 40, bold: true, color: C.background1, align: 'center', fontFace: 'Cambria' });
  T(s, l, { x, y: 2.7, w: 1.9, h: 0.5, color: 'CBD5E1', align: 'center' }); });
T(s, [{ text: 'Login lockout per account and per IP', options: { bullet: true, breakLine: true } },
  { text: 'CSRF tokens, Content-Security-Policy, same-site redirects', options: { bullet: true, breakLine: true } },
  { text: 'Evidence photos only for staff; path tricks blocked', options: { bullet: true, breakLine: true } },
  { text: 'Every socket message checks the attempt belongs to the user', options: { bullet: true, breakLine: true } },
  { text: 'Student code runs in a sandbox with no network or files', options: { bullet: true, breakLine: true } },
  { text: 'Safe CSV exports (no formula injection)', options: { bullet: true } }], { x: 0.6, y: 3.8, w: 6.2, h: 2.8, fontSize: 15, paraSpaceAfter: 6 });
shot(s, 7.2, 1.5, 5.5, 4.9, 'VAPT report');

// 14 Comparison
s = slide('How Netra-I is different', 'Comparison');
const Y = '✓', N = '✗';
const ch = { bold: true, color: C.background1, fill: { color: C.text1 }, align: 'center' };
const cmp = [[{ text: '', options: ch }, { text: 'Netra-I', options: Object.assign({}, ch, { fill: { color: H.accent1 } }) }, { text: 'Mercer | Mettl', options: ch }, { text: 'Google Forms / Moodle', options: ch }, { text: 'Typical student project', options: ch }],
  ['Works fully offline', Y, N, N, 'Partly'], ['AI proctoring (face, phone, voice)', Y, Y, 'Plug-ins', 'Face only'],
  ['Lecture-hall aware (people behind)', Y, N, N, N], ['ID card read automatically', Y, 'Manual check', N, N],
  ['SQL + Python practicals, auto-marked', Y, Y, 'Limited', N], ['Live invigilator console', Y, Y, N, N],
  ['Cost per student', 'Free', 'Paid', 'Free', 'Free'], ['Hardware', '1 laptop, no GPU', 'Cloud', 'Server', 'Varies']];
s.addTable(cmp.map((r, i) => i ? r.map((c, j) => typeof c === 'string' ? { text: c, options: { align: j ? 'center' : 'left', bold: j === 1, color: j === 1 ? H.accent1 : H.dk2 } } : c) : r),
  { x: 0.6, y: 1.45, w: 12.1, colW: [3.7, 2.1, 2.1, 2.1, 2.1], fontSize: 14, rowH: 0.52, border: { type: 'solid', color: 'E2E8F0', pt: 0.75 }, fill: { color: 'FFFFFF' } });

// 15 Tech stack
s = slide('Built with', 'Comparison');
[['Backend', 'Python, Flask, Flask-SocketIO, eventlet, SQLAlchemy, SQLite (WAL)'], ['AI', 'Intel OpenVINO, YOLOX-Nano, Open Model Zoo, face-api.js'],
 ['Code judging', 'sql.js, Pyodide (CPython 3.12), bubblewrap sandbox'], ['Frontend', 'HTML, CSS, JavaScript, Web Workers, Socket.IO'],
 ['Quality', '616 pytest tests, load test with 160 students, VAPT']].forEach(([h, b], i) => { const y = 1.5 + i * 1.0;
  dot(s, 0.6, y + 0.05, '', [C.accent1, C.accent2, C.accent3, C.accent5, C.accent4][i], 0.45);
  T(s, [{ text: h + '   ', options: { bold: true, color: C.text1 } }, { text: b }], { x: 1.3, y, w: 6.0, h: 0.6, fontSize: 16, valign: 'middle' }); });
shot(s, 7.8, 1.5, 4.9, 4.9, 'results / integrity page');

// 16 Thank you
s = slide('Thank you', 'Closing', 'DARK');
s.addText('Next: 300-student hall test, then multi-organisation hosting.\nQuestions?', { placeholder: 'body' });
dot(s, 10.0, 2.0, '', C.accent1, 2.6); dot(s, 10.75, 2.75, '', C.text1, 1.1); dot(s, 11.05, 3.05, '', C.accent2, 0.5);

pres.writeFile({ fileName: OUT }).then(() => applyTheme(OUT, THEME)).then(() => console.log('ok'));
