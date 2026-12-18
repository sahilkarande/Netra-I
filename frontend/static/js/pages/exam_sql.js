/*
 * SQL questions on the exam paper.
 *   - shows the sample tables
 *   - Run (or Ctrl+Enter) runs the answer in this browser on the sample rows
 *     and says whether it matches the sample's expected result
 *   - Tab in the editor indents
 * The answer itself is saved like any written answer (autosave, journal).
 * Marks are decided on the server at submit, on every test case.
 */
(function () {
  'use strict';

  var me = document.currentScript;
  var BASE = me.getAttribute('data-sqljs');
  var RUNNER = me.getAttribute('data-runner');
  var TIME_LIMIT_MS = 3000;
  var S = window.NetraSql, el = S.el;
  var worker = null, ready = false, seq = 0, waiting = {};

  function startWorker() {
    try {
      worker = new Worker(RUNNER);
    } catch (e) { worker = null; return; }
    worker.onmessage = function (ev) {
      var d = ev.data || {}, cb = waiting[d.id];
      delete waiting[d.id];
      if (cb) cb(d);
    };
    worker.onerror = function () { worker = null; };
  }
  /* A query that runs too long: stop this worker and start a fresh one */
  function run(req, cb) {
    if (!worker) startWorker();
    if (!worker) { cb({ ok: false, error: 'Running queries is not supported in this browser. Your answer is still saved and marked.' }); return; }
    var id = ++seq;
    req.id = id; req.base = BASE;
    var timer = setTimeout(function () {
      if (!waiting[id]) return;
      delete waiting[id];
      worker.terminate(); worker = null; startWorker();
      cb({ ok: false, error: 'The query took longer than ' + TIME_LIMIT_MS / 1000 + ' s and was stopped. Check for a missing join condition.' });
    }, TIME_LIMIT_MS + 2000 * (ready ? 0 : 1));       /* the first run also loads the engine */
    waiting[id] = function (d) { clearTimeout(timer); ready = true; cb(d); };
    worker.postMessage(req);
  }

  function view(idx) {
    try { return JSON.parse(document.getElementById('sqlView' + idx).textContent || '{}'); }
    catch (e) { return {}; }
  }

  function render(idx, v, res) {
    var out = document.getElementById('sqlOut' + idx);
    out.textContent = '';
    var verdict = null;
    if (v.expected && res.ok) verdict = S.compare(v.expected, res, v);
    var line = el('p', 'sql-verdict ' + (!res.ok ? 'is-error' : verdict ? (verdict.ok ? 'is-ok' : 'is-bad') : 'is-info'));
    var icon = el('i', 'bi ' + (!res.ok ? 'bi-x-octagon' : verdict ? (verdict.ok ? 'bi-check-circle' : 'bi-exclamation-circle') : 'bi-info-circle'));
    icon.setAttribute('aria-hidden', 'true');
    line.appendChild(icon);
    line.appendChild(document.createTextNode(' ' + (!res.ok ? res.error : verdict ? verdict.message + (verdict.ok ? ' (sample rows)' : '') : 'Your query ran.')));
    out.appendChild(line);
    if (!res.ok) return;
    var grid = el('div', 'sql-out__grid');
    if (v.mode === 'modify') {
      Object.keys(res.tables || {}).forEach(function (name) {
        var t = res.tables[name];
        grid.appendChild(S.table(t.columns, t.rows, { caption: name + ' after your statements', truncated: t.truncated }));
        var want = v.expected && v.expected.tables && v.expected.tables[name];
        if (want) grid.appendChild(S.table(want.columns, want.rows, { caption: name + ' expected' }));
      });
    } else {
      grid.appendChild(S.table(res.columns, res.rows, { caption: 'Your result', truncated: res.truncated }));
      if (v.expected) grid.appendChild(S.table(v.expected.columns, v.expected.rows, { caption: 'Expected result' }));
    }
    out.appendChild(grid);
  }

  document.querySelectorAll('[data-sql]').forEach(function (box) {
    var idx = box.getAttribute('data-sql');
    var v = view(idx);
    var tables = document.getElementById('sqlTables' + idx);
    if (tables) tables.appendChild(S.tables(v.tables));
    var editor = document.getElementById('wa' + idx);
    var btn = box.querySelector('[data-sql-run]');
    btn.disabled = false;

    function go() {
      if (btn.disabled) return;
      btn.disabled = true;
      var out = document.getElementById('sqlOut' + idx);
      out.textContent = '';
      out.appendChild(el('p', 'sql-verdict is-info', ready ? 'Running…' : 'Starting the SQL engine…'));
      run({ setup: [v.schema, v.sample], sql: editor.value, mode: v.mode, check_tables: v.check_tables }, function (res) {
        btn.disabled = false;
        render(idx, v, res);
      });
    }
    btn.addEventListener('click', go);
    editor.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go(); return; }
      if (e.key === 'Tab' && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        var s = editor.selectionStart;
        editor.setRangeText('  ', s, editor.selectionEnd, 'end');
        editor.dispatchEvent(new Event('input', { bubbles: true }));
      }
    });
  });

  /* Load the engine now (700 KB), so the first Run is instant */
  startWorker();
  if (worker) run({ setup: [], sql: 'SELECT 1', mode: 'select' }, function () {});
})();
