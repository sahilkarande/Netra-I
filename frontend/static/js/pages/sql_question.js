/*
 * Teacher's SQL question editor: question, tables, test cases, correct query.
 * "Run" and "Mark this answer" ask the server (the same checker that marks);
 * "Save" stores the question with the expected results.
 */
(function () {
  'use strict';

  var root = document.getElementById('sqlq');
  if (!root) return;
  var S = window.NetraSql, el = S.el;
  var data = JSON.parse(document.getElementById('sqlqData').textContent || '{}');
  var spec = data.spec || {};
  var maxCases = parseInt(root.getAttribute('data-max-cases'), 10) || 8;
  var $ = function (id) { return document.getElementById(id); };
  var OPTS = ['order_matters', 'names_matter', 'ignore_case', 'partial', 'show_expected'];
  var DEFAULTS = { order_matters: false, names_matter: false, ignore_case: false, partial: true, show_expected: true };
  var mode = spec.mode === 'modify' ? 'modify' : 'select';

  /* ── fill the form ── */
  $('sqText').value = data.text || '';
  $('sqPoints').value = data.points || 1;
  $('sqSection').value = data.section || '';
  $('sqSchema').value = spec.schema || '';
  $('sqSolution').value = spec.solution || '';
  $('sqCheckTables').value = (spec.check_tables || []).join(', ');
  OPTS.forEach(function (k) { $('opt_' + k).checked = k in spec ? !!spec[k] : DEFAULTS[k]; });

  var cases = $('sqCases');
  function caseItem(c, index) {
    var li = el('li', 'nx-sqlq__case');
    var head = el('div', 'nx-sqlq__case-head');
    var badge = el('span', 'nx-badge ' + (index === 0 ? 'nx-badge--accent' : 'nx-badge--neutral'),
                   index === 0 ? 'Sample · students see it' : 'Hidden');
    var name = el('input', 'nx-input nx-sqlq__case-name');
    name.value = c.name || (index === 0 ? 'Sample' : 'Hidden ' + index);
    name.maxLength = 60;
    name.setAttribute('aria-label', 'Test case name');
    head.appendChild(name); head.appendChild(badge);
    if (index > 0) {
      var rm = el('button', 'nx-btn nx-btn--ghost nx-btn--sm nx-btn--icon');
      rm.type = 'button'; rm.setAttribute('aria-label', 'Remove this test case');
      rm.appendChild(el('i', 'bi bi-trash3'));
      rm.addEventListener('click', function () { li.remove(); renumber(); });
      head.appendChild(rm);
    }
    var ta = el('textarea', 'nx-input nx-textarea nx-code-input');
    ta.rows = 5; ta.spellcheck = false;
    ta.setAttribute('aria-label', 'Rows for this test case (INSERT statements)');
    ta.placeholder = "INSERT INTO emp VALUES\n  (1, 'Asha', 'IT', 50000),\n  (2, 'Ravi', 'HR', 40000);";
    ta.value = c.data || '';
    li.appendChild(head); li.appendChild(ta);
    if (index > 0) {
      var hint = el('p', 'nx-help', 'Tip: change the rows so a query that only fits the sample fails here (other values, NULLs, ties, an empty group).');
      li.appendChild(hint);
    }
    return li;
  }
  function renumber() {
    Array.prototype.forEach.call(cases.children, function (li, i) {
      var b = li.querySelector('.nx-badge');
      if (i === 0) { b.textContent = 'Sample · students see it'; b.className = 'nx-badge nx-badge--accent'; }
    });
    $('sqAddCase').disabled = cases.children.length >= maxCases;
  }
  function renderCases(list) {
    cases.textContent = '';
    (list && list.length ? list : [{ name: 'Sample', data: '' }])
      .forEach(function (c, i) { cases.appendChild(caseItem(c, i)); });
    renumber();
  }
  renderCases(spec.cases);

  /* ── Practical exams: the exam's shared database ── */
  var sharedDb = data.shared_db || null;
  var shared = !!(sharedDb && spec.shared);
  function setShared(on) {
    if (!sharedDb) return;
    shared = on;
    if (on) {
      $('sqSchema').value = sharedDb.tables || '';
      renderCases(sharedDb.test_cases);
    }
    $('sqOwn').hidden = on;
    $('sqSharedOn').hidden = !on;
    $('sqSharedOff').hidden = on;
    var names = [], re = /create\s+table\s+(?:if\s+not\s+exists\s+)?["`\[]?([\w$]+)/gi, m;
    while ((m = re.exec(sharedDb.tables || ''))) names.push(m[1]);
    var n = (sharedDb.test_cases || []).length;
    $('sqSharedInfo').textContent = names.length
      ? 'Tables: ' + names.join(', ') + ' \u00b7 ' + n + ' test case' + (n === 1 ? '' : 's') + ' (1 sample' + (n > 1 ? ', ' + (n - 1) + ' hidden' : '') + ')'
      : 'The database is not set up yet. Set it up on the Database tab first.';
  }
  if (sharedDb) {
    $('sqUnshare').addEventListener('click', function () { setShared(false); summary(); });
    $('sqShare').addEventListener('click', function () { setShared(true); summary(); });
    setShared(shared);
  }
  $('sqAddCase').addEventListener('click', function () {
    var n = cases.children.length;
    if (n >= maxCases) return;
    /* start from the sample's rows: easier to change a few than to write all again */
    var sample = cases.children[0] && cases.children[0].querySelector('textarea').value;
    var li = caseItem({ name: 'Hidden ' + n, data: sample || '' }, n);
    cases.appendChild(li); renumber();
    li.querySelector('textarea').focus();
  });

  /* ── mode ── */
  var help = {
    select: 'The student writes one SELECT. Their result is compared with the correct query’s result.',
    modify: 'The student writes INSERT, UPDATE or DELETE statements. The tables are compared afterwards.'
  };
  function setMode(m) {
    mode = m;
    root.querySelectorAll('[data-mode]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === m)); });
    $('sqModeHelp').textContent = help[m];
    $('sqCheckField').hidden = m !== 'modify';
    root.querySelectorAll('[data-select-only]').forEach(function (n) { n.hidden = m !== 'select'; });
    $('sqSolution').placeholder = m === 'select' ? 'SELECT dept, AVG(salary) FROM emp GROUP BY dept;'
                                                 : "UPDATE emp SET salary = salary * 1.1 WHERE dept = 'IT';";
  }
  root.querySelectorAll('[data-mode]').forEach(function (b) { b.addEventListener('click', function () { setMode(b.getAttribute('data-mode')); }); });
  setMode(mode);

  /* An ORDER BY in the correct query almost always means order matters */
  $('sqSolution').addEventListener('change', function () {
    if (mode === 'select' && /\border\s+by\b/i.test($('sqSolution').value) && !spec.solution) $('opt_order_matters').checked = true;
  });

  /* Tab inserts two spaces in the code boxes */
  root.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab' || !e.target.classList.contains('nx-code-input') || e.shiftKey) return;
    e.preventDefault();
    var t = e.target, s = t.selectionStart;
    t.value = t.value.slice(0, s) + '  ' + t.value.slice(t.selectionEnd);
    t.selectionStart = t.selectionEnd = s + 2;
  });

  function collect() {
    var out = {
      mode: mode,
      schema: $('sqSchema').value,
      solution: $('sqSolution').value,
      check_tables: $('sqCheckTables').value.split(',').map(function (s) { return s.trim(); }).filter(Boolean),
      cases: Array.prototype.map.call(cases.children, function (li) {
        return { name: li.querySelector('.nx-sqlq__case-name').value, data: li.querySelector('textarea').value };
      }),
      shared: shared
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
    var box = $('sqErrors');
    box.textContent = '';
    (list || []).forEach(function (m) { box.appendChild(el('li', null, m)); });
    box.hidden = !(list && list.length);
  }

  function busy(btn, on) {
    btn.disabled = on;
    btn.classList.toggle('is-busy', on);
  }

  /* ── Run / try ── */
  var out = $('sqOut');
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
        'This answer passes ' + d.trial.passed + ' of ' + d.trial.total + ' test cases' +
        ' and would get ' + Math.round((d.trial.fraction || 0) * 100) + '% of the points.'));
    }
    d.cases.forEach(function (c, i) {
      var box = el('details', 'nx-sqlq__res');
      box.open = i === 0;
      var sum = el('summary');
      sum.appendChild(el('b', null, c.name));
      var r = c.result || {};
      var tag = r.ok ? (r.rows ? r.rows.length + ' rows' : 'ran') : 'error';
      if (trialCases[i]) tag = trialCases[i].ok ? 'answer passes' : 'answer fails';
      sum.appendChild(el('span', 'nx-badge ' + (!r.ok || (trialCases[i] && !trialCases[i].ok) ? 'nx-badge--danger' : 'nx-badge--success'), tag));
      box.appendChild(sum);
      if (trialCases[i] && !trialCases[i].ok) box.appendChild(el('p', 'nx-sqlq__verdict is-bad', trialCases[i].message));
      if (!r.ok) { box.appendChild(el('p', 'nx-sqlq__verdict is-bad', r.error)); }
      else if (mode === 'select') box.appendChild(S.table(r.columns, r.rows, { caption: 'Correct result', truncated: r.truncated }));
      else Object.keys(r.tables || {}).forEach(function (name) {
        var t = r.tables[name];
        box.appendChild(S.table(t.columns, t.rows, { caption: name + ' afterwards', truncated: t.truncated }));
      });
      var src = el('details', 'nx-sqlq__src');
      src.appendChild(el('summary', null, 'Tables in this case'));
      src.appendChild(S.tables(c.tables));
      box.appendChild(src);
      out.appendChild(box);
    });
  }
  function check(withTrial) {
    var btn = withTrial ? $('sqTry') : $('sqRun');
    var body = { spec: collect() };
    if (withTrial) {
      body.trial = $('sqTrial').value;
      if (!body.trial.trim()) { $('sqTrial').focus(); return; }
    }
    busy(btn, true);
    out.textContent = '';
    out.appendChild(el('p', 'nx-help', 'Running…'));
    post(root.getAttribute('data-check-url'), body).then(renderCheck).then(function () { busy(btn, false); });
  }
  $('sqRun').addEventListener('click', function () { check(false); });
  $('sqTry').addEventListener('click', function () { check(true); });

  /* ── Steps ── */
  var step = 1;
  var TIPS = {
    1: 'Say exactly what the result should contain (which columns, in what order if it matters). Students see this text, the tables and the sample rows.',
    2: 'Keep the sample small (3–10 rows). Make each hidden case different: other values, NULLs, ties, a group with no rows. That is what catches answers that only fit the sample.',
    3: 'Any correct way of writing it passes, so write the plainest query. Tick "Row order matters" only when the question asks for an order.',
    4: 'Look at each test case\u2019s result. Paste a wrong or tricky answer under "Try a student\u2019s answer" to see how it would be marked.'
  };
  var NEEDS = {
    1: function () { return $('sqText').value.trim() ? null : 'Write the question first.'; },
    2: function () {
      if (shared && !(sharedDb.tables || '').trim()) return 'Set up the exam\u2019s database first (Database tab of the workspace).';
      if (!$('sqSchema').value.trim()) return 'Write the CREATE TABLE statements.';
      var first = cases.children[0] && cases.children[0].querySelector('textarea').value.trim();
      return first ? null : 'Add the sample rows (INSERT statements) for the first test case.';
    },
    3: function () { return $('sqSolution').value.trim() ? null : 'Write the correct query.'; }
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
    $('sqBack').hidden = n === 1;
    $('sqNext').hidden = n === 4;
    $('sqSave').hidden = n !== 4;
    $('sqTip').textContent = TIPS[n];
    if (n === 4 && !opts.noRun) check(false);
    var first = root.querySelector('.nx-sqlq__step[data-step="' + n + '"] textarea, .nx-sqlq__step[data-step="' + n + '"] input');
    if (first && opts.focus !== false && n !== 4) first.focus({ preventScroll: true });
    if (opts.scroll !== false) root.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  stepBtns.forEach(function (b) { b.addEventListener('click', function () { go(parseInt(b.getAttribute('data-go'), 10)); }); });
  $('sqNext').addEventListener('click', function () { go(step + 1); });
  $('sqBack').addEventListener('click', function () { go(step - 1); });

  /* ── Summary ── */
  function sum(key, text, muted) {
    var dd = root.querySelector('[data-sum="' + key + '"]');
    dd.textContent = text;
    dd.classList.toggle('is-muted', !!muted);
  }
  function summary() {
    var t = $('sqText').value.trim();
    sum('text', t ? (t.length > 90 ? t.slice(0, 90) + '\u2026' : t) : 'Not written yet', !t);
    sum('mode', mode === 'select' ? 'A SELECT query' : 'Changes to the data');
    var names = [], re = /create\s+table\s+(?:if\s+not\s+exists\s+)?["`\[]?([\w$]+)/gi, m;
    while ((m = re.exec($('sqSchema').value))) names.push(m[1]);
    sum('tables', names.length ? names.join(', ') : 'None yet', !names.length);
    var n = cases.children.length;
    sum('cases', n ? '1 sample' + (n > 1 ? ' + ' + (n - 1) + ' hidden' : ' (add a hidden one)') : 'None', n < 2);
    var pts = parseFloat($('sqPoints').value) || 1;
    var partial = $('opt_partial').checked;
    sum('points', pts + (partial && n > 1 ? ' \u00b7 part marks per case' : ' \u00b7 all or nothing'));
    var sol = $('sqSolution').value.trim();
    sum('solution', sol ? (sol.length > 120 ? sol.slice(0, 120) + '\u2026' : sol) : 'Not written yet', !sol);
    root.querySelector('[data-sum="solution"]').classList.add('nx-mono');
  }
  root.addEventListener('input', summary);
  root.addEventListener('change', summary);
  root.addEventListener('click', function (e) { if (e.target.closest('[data-mode], #sqAddCase, .nx-sqlq__case-head button')) setTimeout(summary, 0); });

  /* ── Save / delete ── */
  $('sqSave').addEventListener('click', function () {
    var btn = $('sqSave');
    busy(btn, true);
    showErrors([]);
    post(root.getAttribute('data-save-url'), {
      text: $('sqText').value, points: $('sqPoints').value, section: $('sqSection').value, spec: collect()
    }).then(function (d) {
      busy(btn, false);
      if (!d.success) { showErrors(d.errors); return; }
      if (window.nx && nx.toast) nx.toast(d.remarked ? 'Saved. ' + d.remarked + ' attempt(s) re-marked.' : 'Question saved', 'success');
      setTimeout(function () { location.href = d.redirect; }, 600);
    });
  });
  summary();
  go(1, { focus: false, noRun: true, scroll: false });

  var del = $('sqDelete');
  if (del) del.addEventListener('click', function () {
    if (window.nx && nx.confirmPress && !nx.confirmPress(del)) return;
    post(root.getAttribute('data-delete-url'), {}).then(function (d) {
      if (!d.success) { showErrors(d.errors); return; }
      location.href = d.redirect;
    });
  });
})();
