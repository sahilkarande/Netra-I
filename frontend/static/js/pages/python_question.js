/*
 * Teacher's Python question editor, in four steps: question, test inputs,
 * correct program, check & save. Check and "Mark this answer" run in the
 * server's sandbox, the same way answers are marked.
 */
(function () {
  'use strict';

  var root = document.getElementById('pyq');
  if (!root) return;
  var $ = function (id) { return document.getElementById(id); };
  var data = JSON.parse($('pyqData').textContent || '{}');
  var spec = data.spec || {};
  var maxCases = parseInt(root.getAttribute('data-max-cases'), 10) || 10;
  var OPTS = ['ignore_case', 'ignore_spaces', 'partial', 'show_expected'];
  var DEFAULTS = { ignore_case: false, ignore_spaces: false, partial: true, show_expected: true };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  $('pyText').value = data.text || '';
  $('pyPoints').value = data.points || 1;
  $('pySection').value = data.section || '';
  $('pySolution').value = spec.solution || '';
  $('pyStarter').value = spec.starter || '';
  OPTS.forEach(function (k) { $('opt_' + k).checked = k in spec ? !!spec[k] : DEFAULTS[k]; });

  /* ── Test inputs ── */
  var cases = $('pyCases');
  function caseItem(c, index) {
    var li = el('li', 'nx-sqlq__case');
    var head = el('div', 'nx-sqlq__case-head');
    var name = el('input', 'nx-input nx-sqlq__case-name');
    name.value = c.name || (index === 0 ? 'Sample' : 'Hidden ' + index);
    name.maxLength = 60;
    name.setAttribute('aria-label', 'Test case name');
    head.appendChild(name);
    head.appendChild(el('span', 'nx-badge ' + (index === 0 ? 'nx-badge--accent' : 'nx-badge--neutral'),
                        index === 0 ? 'Sample · students see it' : 'Hidden'));
    if (index > 0) {
      var rm = el('button', 'nx-btn nx-btn--ghost nx-btn--sm nx-btn--icon');
      rm.type = 'button'; rm.setAttribute('aria-label', 'Remove this test case');
      rm.appendChild(el('i', 'bi bi-trash3'));
      rm.addEventListener('click', function () { li.remove(); $('pyAddCase').disabled = false; summary(); });
      head.appendChild(rm);
    }
    var ta = el('textarea', 'nx-input nx-textarea nx-code-input');
    ta.rows = 3; ta.spellcheck = false;
    ta.setAttribute('aria-label', 'Input for this test case');
    ta.placeholder = index === 0 ? '5' : 'Another input: 0, a large number, a tricky case';
    ta.value = c.input || '';
    li.appendChild(head); li.appendChild(ta);
    return li;
  }
  (spec.cases && spec.cases.length ? spec.cases : [{ name: 'Sample', input: '' }])
    .forEach(function (c, i) { cases.appendChild(caseItem(c, i)); });
  $('pyAddCase').disabled = cases.children.length >= maxCases;
  $('pyAddCase').addEventListener('click', function () {
    var n = cases.children.length;
    if (n >= maxCases) return;
    var li = caseItem({ name: 'Hidden ' + n, input: '' }, n);
    cases.appendChild(li);
    $('pyAddCase').disabled = cases.children.length >= maxCases;
    li.querySelector('textarea').focus();
    summary();
  });

  /* Tab indents (4 spaces for Python) */
  root.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab' || e.shiftKey || !e.target.classList.contains('nx-code-input')) return;
    e.preventDefault();
    e.target.setRangeText('    ', e.target.selectionStart, e.target.selectionEnd, 'end');
  });

  function collect() {
    var out = {
      solution: $('pySolution').value, starter: $('pyStarter').value,
      cases: Array.prototype.map.call(cases.children, function (li) {
        return { name: li.querySelector('.nx-sqlq__case-name').value, input: li.querySelector('textarea').value };
      })
    };
    OPTS.forEach(function (k) { out[k] = $('opt_' + k).checked; });
    return out;
  }
  function post(url, body) {
    return fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return { success: false, errors: ['The server did not answer properly.'] }; });
    }).catch(function () { return { success: false, errors: ['No connection to the server.'] }; });
  }
  function showErrors(list) {
    var box = $('pyErrors');
    box.textContent = '';
    (list || []).forEach(function (m) { box.appendChild(el('li', null, m)); });
    box.hidden = !(list && list.length);
  }
  function busy(btn, on) { btn.disabled = on; btn.classList.toggle('is-busy', on); }

  /* ── Check / trial ── */
  var out = $('pyOut');
  function pre(text, cls) { var p = el('pre', 'nx-qlist__sql' + (cls ? ' ' + cls : '')); p.appendChild(el('code', null, text)); return p; }
  function renderCheck(d) {
    out.textContent = '';
    if (!d.success) {
      var ul = el('ul', 'nx-sqlq__errors');
      (d.errors || ['The check failed.']).forEach(function (m) { ul.appendChild(el('li', null, m)); });
      out.appendChild(ul);
      return;
    }
    var trialCases = d.trial ? d.trial.cases || [] : [];
    if (d.trial_error) out.appendChild(el('p', 'nx-sqlq__verdict is-bad', d.trial_error));
    if (d.trial && !d.trial.error) {
      var all = d.trial.passed === d.trial.total;
      out.appendChild(el('p', 'nx-sqlq__verdict ' + (all ? 'is-ok' : 'is-bad'),
        'This answer passes ' + d.trial.passed + ' of ' + d.trial.total + ' test cases and would get ' +
        Math.round((d.trial.fraction || 0) * 100) + '% of the points.'));
    }
    d.cases.forEach(function (c, i) {
      var box = el('details', 'nx-sqlq__res');
      box.open = i === 0;
      var sum = el('summary');
      sum.appendChild(el('b', null, c.name));
      var r = c.result || {};
      var tag = r.ok ? (r.ms + ' ms') : 'error';
      var bad = !r.ok || (trialCases[i] && !trialCases[i].ok);
      if (trialCases[i]) tag = trialCases[i].ok ? 'answer passes' : 'answer fails';
      sum.appendChild(el('span', 'nx-badge ' + (bad ? 'nx-badge--danger' : 'nx-badge--success'), tag));
      box.appendChild(sum);
      if (trialCases[i] && !trialCases[i].ok) box.appendChild(el('p', 'nx-sqlq__verdict is-bad', trialCases[i].message));
      box.appendChild(el('div', 'nx-sqlt__cap', 'Input'));
      box.appendChild(pre(c.input || '(nothing)'));
      box.appendChild(el('div', 'nx-sqlt__cap', r.ok ? 'Expected output' : 'Error'));
      box.appendChild(pre(r.ok ? (r.stdout || '(prints nothing)') : r.error));
      out.appendChild(box);
    });
  }
  function check(withTrial) {
    var btn = withTrial ? $('pyTry') : $('pyRun');
    var body = { spec: collect() };
    if (withTrial) {
      body.trial = $('pyTrial').value;
      if (!body.trial.trim()) { $('pyTrial').focus(); return; }
    }
    busy(btn, true);
    out.textContent = '';
    out.appendChild(el('p', 'nx-help', 'Running in the sandbox…'));
    post(root.getAttribute('data-check-url'), body).then(renderCheck).then(function () { busy(btn, false); });
  }
  $('pyRun').addEventListener('click', function () { check(false); });
  $('pyTry').addEventListener('click', function () { check(true); });

  /* ── Steps ── */
  var step = 1;
  var TIPS = {
    1: 'Say exactly what is read and what is printed (one value per line? spaces between?). Students are marked on the output.',
    2: 'Make the hidden inputs different: the smallest case (0, 1, empty), a large one, a tricky one. They catch programs that only work for the sample.',
    3: 'Write the plainest correct program. Any program that prints the same output passes.',
    4: 'Check each expected output. Paste a wrong or tricky program under "Try a student’s answer" to see how it would be marked.'
  };
  var NEEDS = {
    1: function () { return $('pyText').value.trim() ? null : 'Write the question first.'; },
    2: function () { return cases.children.length ? null : 'Add at least the sample test case.'; },
    3: function () { return $('pySolution').value.trim() ? null : 'Write the correct program.'; }
  };
  var steps = root.querySelectorAll('.nx-sqlq__step');
  var stepBtns = root.querySelectorAll('[data-go]');
  function go(n, opts) {
    opts = opts || {};
    if (n > step && !opts.force) {
      for (var i = step; i < n; i++) {
        var problem = NEEDS[i] && NEEDS[i]();
        if (problem) { showErrors([problem]); if (i !== step) go(i, { force: true }); return; }
      }
    }
    showErrors([]);
    step = n;
    steps.forEach(function (sec) { sec.hidden = parseInt(sec.getAttribute('data-step'), 10) !== n; });
    stepBtns.forEach(function (b) {
      var k = parseInt(b.getAttribute('data-go'), 10);
      if (k === n) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current');
      b.classList.toggle('is-done', k < n || (k !== n && !(NEEDS[k] && NEEDS[k]())));
    });
    $('pyBack').hidden = n === 1;
    $('pyNext').hidden = n === 4;
    $('pySave').hidden = n !== 4;
    $('pyTip').textContent = TIPS[n];
    if (n === 4 && !opts.noRun) check(false);
    if (opts.scroll !== false) root.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  stepBtns.forEach(function (b) { b.addEventListener('click', function () { go(parseInt(b.getAttribute('data-go'), 10)); }); });
  $('pyNext').addEventListener('click', function () { go(step + 1); });
  $('pyBack').addEventListener('click', function () { go(step - 1); });

  /* ── Summary ── */
  function sum(key, text, muted) {
    var dd = root.querySelector('[data-sum="' + key + '"]');
    dd.textContent = text;
    dd.classList.toggle('is-muted', !!muted);
  }
  function summary() {
    var t = $('pyText').value.trim();
    sum('text', t ? (t.length > 90 ? t.slice(0, 90) + '…' : t) : 'Not written yet', !t);
    var n = cases.children.length;
    sum('cases', n ? '1 sample' + (n > 1 ? ' + ' + (n - 1) + ' hidden' : ' (add a hidden one)') : 'None', n < 2);
    var pts = parseFloat($('pyPoints').value) || 1;
    sum('points', pts + ($('opt_partial').checked && n > 1 ? ' · part marks per case' : ' · all or nothing'));
    var sol = $('pySolution').value.trim();
    sum('solution', sol ? (sol.length > 140 ? sol.slice(0, 140) + '…' : sol) : 'Not written yet', !sol);
    root.querySelector('[data-sum="solution"]').classList.add('nx-mono');
  }
  root.addEventListener('input', summary);
  root.addEventListener('change', summary);
  summary();
  go(1, { noRun: true, scroll: false });

  /* ── Save / delete ── */
  $('pySave').addEventListener('click', function () {
    var btn = $('pySave');
    busy(btn, true);
    showErrors([]);
    post(root.getAttribute('data-save-url'), {
      text: $('pyText').value, points: $('pyPoints').value, section: $('pySection').value, spec: collect()
    }).then(function (d) {
      busy(btn, false);
      if (!d.success) { showErrors(d.errors); return; }
      if (window.nx && nx.toast) nx.toast(d.remarked ? 'Saved. ' + d.remarked + ' attempt(s) re-marked.' : 'Question saved', 'success');
      setTimeout(function () { location.href = d.redirect; }, 600);
    });
  });
  var del = $('pyDelete');
  if (del) del.addEventListener('click', function () {
    if (window.nx && nx.confirmPress && !nx.confirmPress(del)) return;
    post(root.getAttribute('data-delete-url'), {}).then(function (d) {
      if (!d.success) { showErrors(d.errors); return; }
      location.href = d.redirect;
    });
  });
})();
