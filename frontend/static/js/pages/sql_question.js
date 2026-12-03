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
  (spec.cases && spec.cases.length ? spec.cases : [{ name: 'Sample', data: '' }])
    .forEach(function (c, i) { cases.appendChild(caseItem(c, i)); });
  renumber();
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
  var del = $('sqDelete');
  if (del) del.addEventListener('click', function () {
    if (window.nx && nx.confirmPress && !nx.confirmPress(del)) return;
    post(root.getAttribute('data-delete-url'), {}).then(function (d) {
      if (!d.success) { showErrors(d.errors); return; }
      location.href = d.redirect;
    });
  });
})();
