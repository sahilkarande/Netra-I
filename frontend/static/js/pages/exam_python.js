/*
 * Python questions on the exam paper.
 *   - Python (Pyodide, 14 MB) starts loading as soon as the page opens, during
 *     the pre-exam check, so Run is instant when the student gets there;
 *   - Run (or Ctrl+Enter) runs the program in this browser on the sample
 *     input and compares with the sample's expected output;
 *   - Tab indents four spaces.
 * The program is saved like any written answer; marks come from the server.
 */
(function () {
  'use strict';

  var me = document.currentScript;
  var BASE = me.getAttribute('data-pyodide');
  var RUNNER = me.getAttribute('data-runner');
  var TIME_LIMIT_MS = 4000;
  var worker = null, ready = false, seq = 0, waiting = {};
  var boxes = document.querySelectorAll('[data-py]');
  if (!boxes.length) return;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function hint(text) {
    boxes.forEach(function (b) { var h = document.getElementById('pyHint' + b.getAttribute('data-py')); if (h) h.textContent = text; });
  }

  function start() {
    try { worker = new Worker(RUNNER); } catch (e) { worker = null; return; }
    worker.onmessage = function (ev) {
      var d = ev.data || {}, cb = waiting[d.id];
      delete waiting[d.id];
      if (cb) cb(d);
    };
    worker.onerror = function () { worker = null; };
  }
  function send(req, cb, limit) {
    if (!worker) start();
    if (!worker) { cb({ ok: false, error: 'Running programs is not supported in this browser. Your answer is still saved and marked.' }); return; }
    var id = ++seq;
    req.id = id; req.base = BASE;
    var timer = setTimeout(function () {
      if (!waiting[id]) return;
      delete waiting[id];
      worker.terminate(); worker = null; ready = false;
      cb({ ok: false, timedOut: true, error: 'The program took longer than ' + TIME_LIMIT_MS / 1000 + ' s and was stopped. Check for a loop that never ends.' });
      warm();                                   /* get a fresh Python ready again */
    }, limit);
    waiting[id] = function (d) { clearTimeout(timer); cb(d); };
    worker.postMessage(req);
  }
  function warm() {
    hint('Loading Python…');
    send({ warm: true }, function (d) {
      ready = !!d.ok;
      hint(ready ? 'Ctrl + Enter · runs on the sample input' : (d.error || 'Python could not be loaded.'));
      boxes.forEach(function (b) { b.querySelector('[data-py-run]').disabled = !ready; });
    }, 120000);
  }

  /* same rules as the server (py_judge._norm) */
  function norm(text, v) {
    var lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    lines = lines.map(function (l) { return v.ignore_spaces ? l.trim().split(/\s+/).join(' ') : l.replace(/\s+$/, ''); });
    while (lines.length && !lines[lines.length - 1]) lines.pop();
    var out = lines.join('\n');
    return v.ignore_case ? out.toLowerCase() : out;
  }
  function verdict(v, res) {
    if (!res.ok) return null;
    if (typeof v.expected !== 'string') return null;
    var want = norm(v.expected, v), have = norm(res.stdout, v);
    if (want === have) return { ok: true, message: 'Your output matches the expected output (sample input).' };
    var w = want.split('\n'), h = have.split('\n');
    for (var i = 0; i < Math.min(w.length, h.length); i++) {
      if (w[i] !== h[i]) return { ok: false, message: 'Line ' + (i + 1) + ' differs: expected "' + w[i].slice(0, 80) + '", you printed "' + h[i].slice(0, 80) + '".' };
    }
    return { ok: false, message: h.length < w.length ? 'Your output is too short.' : 'Your output is too long.' };
  }

  function render(idx, v, res) {
    var out = document.getElementById('pyOut' + idx);
    out.textContent = '';
    var vd = verdict(v, res);
    var line = el('p', 'sql-verdict ' + (!res.ok ? 'is-error' : vd ? (vd.ok ? 'is-ok' : 'is-bad') : 'is-info'));
    line.appendChild(el('i', 'bi ' + (!res.ok ? 'bi-x-octagon' : vd ? (vd.ok ? 'bi-check-circle' : 'bi-exclamation-circle') : 'bi-info-circle')));
    line.appendChild(document.createTextNode(' ' + (!res.ok ? (res.timedOut ? res.error : 'Your program stopped with an error.') :
      vd ? vd.message : 'Your program ran.')));
    out.appendChild(line);
    var grid = el('div', 'py-io');
    var mine = el('div', 'py-io__box');
    mine.appendChild(el('div', 'py-io__cap', 'Your output'));
    mine.appendChild(el('pre', 'py-pre', res.stdout || '(nothing printed)'));
    grid.appendChild(mine);
    if (!res.ok && !res.timedOut && res.error) {
      var err = el('div', 'py-io__box');
      err.appendChild(el('div', 'py-io__cap', 'Error'));
      err.appendChild(el('pre', 'py-pre py-pre--error', res.error));
      grid.appendChild(err);
    }
    out.appendChild(grid);
  }

  boxes.forEach(function (box) {
    var idx = box.getAttribute('data-py');
    var v = {};
    try { v = JSON.parse(document.getElementById('pyView' + idx).textContent || '{}'); } catch (e) { v = {}; }
    var editor = document.getElementById('wa' + idx);
    var btn = box.querySelector('[data-py-run]');
    function go() {
      if (btn.disabled) return;
      btn.disabled = true;
      var out = document.getElementById('pyOut' + idx);
      out.textContent = '';
      out.appendChild(el('p', 'sql-verdict is-info', 'Running…'));
      send({ code: editor.value, input: v.sample_input || '' }, function (res) {
        btn.disabled = !ready && !res.ok && !res.timedOut ? true : false;
        render(idx, v, res);
      }, TIME_LIMIT_MS);
    }
    btn.addEventListener('click', go);
    editor.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go(); return; }
      if (e.key === 'Tab' && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        editor.setRangeText('    ', editor.selectionStart, editor.selectionEnd, 'end');
        editor.dispatchEvent(new Event('input', { bubbles: true }));
      }
    });
  });

  warm();
})();
