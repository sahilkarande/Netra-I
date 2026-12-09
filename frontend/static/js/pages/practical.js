/*
 * Practical exam workspace: three tabs.
 *   Database   tables + test cases, Check (build and preview), Save
 *   Questions  server-rendered cards (editing happens on the question page)
 *   Publish    timing, proctoring preset, who can sit it, open/closed, key
 */
(function () {
  'use strict';

  var root = document.getElementById('prx');
  if (!root) return;
  var S = window.NetraSql, el = S.el;
  var $ = function (id) { return document.getElementById(id); };
  var data = JSON.parse($('prxData').textContent || '{}');
  var maxCases = parseInt(root.getAttribute('data-max-cases'), 10) || 8;

  /* ── Tabs ── */
  var tabs = root.querySelectorAll('[role="tab"]');
  function show(name, push) {
    tabs.forEach(function (t) {
      var on = t.getAttribute('data-tab') === name;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      $('pane-' + t.getAttribute('data-tab')).hidden = !on;
    });
    if (push) {
      var url = new URL(location.href);
      url.searchParams.set('tab', name);
      history.replaceState(null, '', url);
    }
  }
  tabs.forEach(function (t) { t.addEventListener('click', function () { show(t.getAttribute('data-tab'), true); }); });
  root.addEventListener('keydown', function (e) {
    if (!e.target.matches('[role="tab"]') || (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft')) return;
    var list = Array.prototype.slice.call(tabs), i = list.indexOf(e.target);
    var next = list[(i + (e.key === 'ArrowRight' ? 1 : list.length - 1)) % list.length];
    next.focus(); show(next.getAttribute('data-tab'), true);
  });
  root.querySelectorAll('[data-goto]').forEach(function (a) {
    a.addEventListener('click', function (e) { e.preventDefault(); show(a.getAttribute('data-goto'), true); });
  });
  show(root.getAttribute('data-tab'), false);

  function post(url, body) {
    return fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return { success: false, errors: ['The server did not answer properly.'] }; });
    }).catch(function () { return { success: false, errors: ['No connection to the server.'] }; });
  }
  function errors(box, list) {
    box.textContent = '';
    (list || []).forEach(function (m) { box.appendChild(el('li', null, m)); });
    box.hidden = !(list && list.length);
  }
  function busy(btn, on) { btn.disabled = on; btn.classList.toggle('is-busy', on); }
  function toast(m, tone) { if (window.nx && nx.toast) nx.toast(m, tone || 'success'); }

  /* Tab key indents in code boxes */
  root.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab' || e.shiftKey || !e.target.classList.contains('nx-code-input')) return;
    e.preventDefault();
    e.target.setRangeText('  ', e.target.selectionStart, e.target.selectionEnd, 'end');
  });

  /* ══ Database (SQL exams only) ══ */
  var cases = $('dbCases');
  if (cases) {
  $('dbTables').value = data.tables || '';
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
      rm.addEventListener('click', function () { li.remove(); $('dbAddCase').disabled = false; });
      head.appendChild(rm);
    }
    var ta = el('textarea', 'nx-input nx-textarea nx-code-input');
    ta.rows = index === 0 ? 8 : 6; ta.spellcheck = false;
    ta.setAttribute('aria-label', 'Rows (INSERT statements)');
    ta.placeholder = "INSERT INTO emp VALUES\n  (1, 'Asha', 'IT', 50000),\n  (2, 'Ravi', 'HR', 40000);";
    ta.value = c.data || '';
    li.appendChild(head); li.appendChild(ta);
    return li;
  }
  (data.test_cases && data.test_cases.length ? data.test_cases : [{ name: 'Sample', data: '' }])
    .forEach(function (c, i) { cases.appendChild(caseItem(c, i)); });
  $('dbAddCase').disabled = cases.children.length >= maxCases;
  $('dbAddCase').addEventListener('click', function () {
    var n = cases.children.length;
    if (n >= maxCases) return;
    var li = caseItem({ name: 'Hidden ' + n, data: cases.children[0].querySelector('textarea').value }, n);
    cases.appendChild(li);
    $('dbAddCase').disabled = cases.children.length >= maxCases;
    li.querySelector('textarea').focus();
  });

  function collectDb() {
    return {
      tables: $('dbTables').value,
      test_cases: Array.prototype.map.call(cases.children, function (li) {
        return { name: li.querySelector('.nx-sqlq__case-name').value, data: li.querySelector('textarea').value };
      })
    };
  }
  function renderPreview(list) {
    var box = $('dbPreview');
    box.textContent = '';
    (list || []).forEach(function (c, i) {
      var d = el('details', 'nx-sqlq__res');
      d.open = i === 0;
      var sum = el('summary');
      sum.appendChild(el('b', null, c.name));
      sum.appendChild(el('span', 'nx-badge ' + (c.error ? 'nx-badge--danger' : 'nx-badge--success'),
        c.error ? 'error' : (c.tables || []).map(function (t) { return t.count; }).reduce(function (a, b) { return a + b; }, 0) + ' rows'));
      d.appendChild(sum);
      if (c.error) d.appendChild(el('p', 'nx-sqlq__verdict is-bad', c.error));
      else d.appendChild(S.tables(c.tables));
      box.appendChild(d);
    });
  }
  function dbRequest(save) {
    var btn = save ? $('dbSave') : $('dbCheck');
    busy(btn, true);
    errors($('dbErrors'), []);
    var body = collectDb();
    body.save = save;
    post(root.getAttribute('data-db-url'), body).then(function (d) {
      busy(btn, false);
      if (d.cases) renderPreview(d.cases);
      if (!d.success) { errors($('dbErrors'), d.errors); return; }
      if (save) {
        toast('Database saved' + (d.questions_updated ? '. ' + d.questions_updated + ' question(s) moved onto it' : '') +
              (d.remarked ? ', ' + d.remarked + ' attempt(s) re-marked.' : '.'));
        setTimeout(function () {
          var url = new URL(location.href);
          url.searchParams.set('tab', 'questions');
          location.href = url.toString();
        }, 700);
      }
    });
  }
  $('dbCheck').addEventListener('click', function () { dbRequest(false); });
  $('dbSave').addEventListener('click', function () { dbRequest(true); });
  if ((data.tables || '').trim() && root.getAttribute('data-tab') === 'database') dbRequest(false);
  }

  /* ══ Publish ══ */
  function access() { var r = root.querySelector('input[name="sAccess"]:checked'); return r ? r.value : 'all'; }
  function syncBatches() { $('sBatches').hidden = access() !== 'batches'; }
  root.querySelectorAll('input[name="sAccess"]').forEach(function (r) { r.addEventListener('change', syncBatches); });
  syncBatches();
  $('sOpen').addEventListener('change', function () {
    $('sOpenHelp').textContent = $('sOpen').checked
      ? 'Students can start it once you save (within its window).'
      : 'Closed: students cannot start it.';
  });

  $('sSave').addEventListener('click', function () {
    var btn = $('sSave');
    busy(btn, true);
    errors($('sErrors'), []);
    var preset = root.querySelector('input[name="sPreset"]:checked');
    post(root.getAttribute('data-settings-url'), {
      title: $('sTitle').value, description: $('sDesc').value,
      duration_minutes: $('sDur').value, passing_score: $('sPass').value,
      start_time: $('sStart').value, end_time: $('sEnd').value,
      preset: preset ? preset.value : 'standard',
      access: access(),
      batches: Array.prototype.filter.call($('sBatches').querySelectorAll('input'), function (c) { return c.checked; })
                 .map(function (c) { return c.value; }),
      open: $('sOpen').checked
    }).then(function (d) {
      busy(btn, false);
      if (!d.success) { errors($('sErrors'), d.errors); return; }
      toast(d.open ? 'Saved. The exam is open to students.' : 'Saved. The exam is closed to students.');
      setTimeout(function () { location.reload(); }, 700);
    });
  });

  $('sAddTime').addEventListener('click', function () {
    var btn = $('sAddTime');
    if (window.nx && nx.confirmPress && !nx.confirmPress(btn)) return;
    busy(btn, true);
    post(root.getAttribute('data-time-url'), { minutes: $('sAddMin').value }).then(function (d) {
      busy(btn, false);
      if (d.success) toast($('sAddMin').value + ' min added for ' + d.extended + ' student(s) writing now.');
      else toast(d.error || 'Could not add time.', 'danger');
    });
  });

  $('sNewKey').addEventListener('click', function () {
    var btn = $('sNewKey');
    busy(btn, true);
    post(root.getAttribute('data-key-url'), {}).then(function (d) {
      busy(btn, false);
      if (d.success && d.key) { $('sKey').textContent = d.key; toast('New access key: ' + d.key); }
      else toast(d.error || 'Could not make a new key.', 'danger');
    });
  });
})();
