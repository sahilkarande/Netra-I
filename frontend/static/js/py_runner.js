/*
 * Runs a student's Python in the browser (Web Worker + Pyodide, CPython
 * compiled to WebAssembly), on the sample input only. Each run gets a fresh
 * namespace; input() reads the sample input line by line. The page stops
 * this worker if a program runs too long. Marks are decided on the server.
 *
 * In:  {id, base, code, input}       ({id, base, warm: true} just loads Python)
 * Out: {id, ok, stdout, error}
 */
/* global loadPyodide */
'use strict';

var py = null;
var MAX_OUT = 64000;

function load(base) {
  if (py) return Promise.resolve(py);
  importScripts(base + 'pyodide.js');
  return loadPyodide({ indexURL: base, fullStdLib: false }).then(function (p) { py = p; return p; });
}

function lastLines(text, n) {
  var lines = String(text || '').trim().split('\n');
  /* drop Pyodide's own frames: keep from the student's file on */
  var start = -1;
  for (var i = 0; i < lines.length; i++) if (lines[i].indexOf('File "<exec>"') >= 0 || lines[i].indexOf('File "main.py"') >= 0) { start = i; break; }
  if (start >= 0) lines = ['Traceback (most recent call last):'].concat(lines.slice(start));
  return lines.slice(-n).join('\n').replace(/<exec>/g, 'main.py');
}

function run(req) {
  var out = [], size = 0;
  var lines = String(req.input || '').replace(/\r\n/g, '\n').split('\n');
  if (lines.length && lines[lines.length - 1] === '') lines.pop();
  py.setStdin({ stdin: function () { return lines.length ? lines.shift() : undefined; } });
  py.setStdout({ batched: function (s) { if (size < MAX_OUT) { out.push(s + '\n'); size += s.length + 1; } } });
  py.setStderr({ batched: function () {} });
  var ns = py.globals.get('dict')();
  ns.set('__name__', '__main__');
  try {
    py.runPython(String(req.code || ''), { globals: ns, filename: 'main.py' });
    return { ok: true, stdout: out.join('').slice(0, MAX_OUT) };
  } catch (e) {
    return { ok: false, stdout: out.join('').slice(0, MAX_OUT), error: lastLines(e && e.message, 6) };
  } finally {
    ns.destroy();
  }
}

self.onmessage = function (ev) {
  var req = ev.data || {};
  load(req.base).then(function () {
    if (req.warm) { self.postMessage({ id: req.id, ok: true, warm: true }); return; }
    var res = run(req);
    res.id = req.id;
    self.postMessage(res);
  }).catch(function (e) {
    self.postMessage({ id: req.id, ok: false, unavailable: true,
                       error: 'Python could not be loaded in this browser (' + (e && e.message || e) + ').' });
  });
};
