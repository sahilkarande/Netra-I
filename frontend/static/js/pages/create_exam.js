/*
 * New exam (faculty/create_exam.html)
 *   One exam: a normal form POST.
 *   Batch: rows of titles (+ optional question file each) sent to the batch
 *          endpoint with the shared settings; results shown in a dialog.
 *   Split: one question file split into sets and downloaded; nothing created.
 * Shared settings (timing, mode, proctoring, delivery) apply to one and batch.
 */
(function () {
  'use strict';

  var form = document.getElementById('cx-form');
  if (!form) return;
  var $ = function (id) { return document.getElementById(id); };
  var toast = function (msg, tone) { if (window.nx && window.nx.toast) window.nx.toast(msg, tone); };
  var URLS = {
    batch: form.getAttribute('data-batch-url'),
    preview: form.getAttribute('data-split-preview-url'),
    download: form.getAttribute('data-split-download-url'),
    exam: form.getAttribute('data-exam-url')
  };
  var BANK_ONLY = form.hasAttribute('data-bank-only');   // questions come from contributors
  var mode = 'single';
  var busy = false;
  var touched = false;

  /* ── Mode ────────────────────────────────────────────────── */
  var PANELS = { single: 'panel-single', batch: 'panel-batch', split: 'panel-split' };
  var LABELS = { single: ['Create exam', 'bi-plus-lg'], batch: ['Create all exams', 'bi-check2-all'], split: ['Split and download', 'bi-download'] };

  function setMode(next) {
    if (BANK_ONLY && next === 'split') return;
    if (!PANELS[next]) return;
    mode = next;
    document.querySelectorAll('[data-mode]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === next));
    });
    Object.keys(PANELS).forEach(function (k) { $(PANELS[k]).hidden = k !== next; });
    var splitting = next === 'split';
    document.querySelectorAll('.cx-shared').forEach(function (el) { el.hidden = splitting; });
    document.querySelectorAll('[data-exam-only]').forEach(function (el) { el.hidden = splitting; });
    document.querySelectorAll('[data-split-only]').forEach(function (el) { el.hidden = !splitting; });
    $('cx-submit-text').textContent = LABELS[next][0];
    $('cx-submit-icon').className = 'bi ' + LABELS[next][1];
    try { history.replaceState(null, '', '?mode=' + next); } catch (e) {}
    if (next === 'batch' && !rows().length) addRow();
    updateSummary();
  }
  document.querySelectorAll('[data-mode]').forEach(function (b) {
    b.addEventListener('click', function () { setMode(b.getAttribute('data-mode')); });
  });

  /* ── Proctoring ──────────────────────────────────────────── */
  var proctorBox = $('cx-proctor');
  var CAMERA_FLAGS = ['identity_check', 'head_pose', 'object_detection'];
  function parseData(attr) {
    try { return JSON.parse(proctorBox.getAttribute(attr) || '{}'); } catch (e) { return {}; }
  }
  var STANDARD = parseData('data-standard');
  var LIMITS = {
    warn: [Number($('ps_max_warnings').min), Number($('ps_max_warnings').max)],
    tabs: [Number($('max_tab_switches').min), Number($('max_tab_switches').max)]
  };

  function syncFeatures() {
    var camera = $('ps_camera').checked;
    $('ps_id_card').disabled = !camera;
    if (!camera) $('ps_id_card').checked = false;
    document.querySelectorAll('.cx-cases tr[data-needs-camera]').forEach(function (row) {
      var sw = row.querySelector('[data-watch]');
      if (sw && !sw.hasAttribute('data-unavailable')) {
        sw.disabled = !camera;
        if (!camera) sw.checked = false;
      }
    });
    document.querySelectorAll('.cx-cases tr[data-case]').forEach(function (row) {
      var key = row.getAttribute('data-case');
      var sw = row.querySelector('[data-watch]');
      var on;
      if (key === 'second_screen') on = !$('ps_allow_screens').checked;
      else if (key === 'external_device') on = !$('ps_allow_devices').checked;
      else if (sw) on = sw.checked;
      else on = camera;                                   /* face missing, another person */
      row.classList.toggle('is-off', !on);
      row.querySelector('[data-auto]').disabled = !on;
      var state = row.querySelector('[data-allow-state]');
      if (state) state.textContent = on ? 'Watched' : 'Allowed';
      var fixed = row.querySelector('[data-fixed-watch]');
      if (fixed) fixed.textContent = camera ? 'With camera' : 'Off';
    });
    $('ps_max_warnings').disabled = !$('ps_warn_limit_on').checked;
    var tabsOn = $('ps_tabswitch').checked;
    $('ps_tab_limit_on').disabled = !tabsOn;
    $('max_tab_switches').disabled = !tabsOn || !$('ps_tab_limit_on').checked;
  }

  function applyProctor(p) {
    p = p || {};
    var camera = p.camera_enabled !== false;
    $('ps_camera').checked = camera;
    $('ps_id_card').checked = camera && !!p.id_card_check;
    document.querySelectorAll('[data-watch]').forEach(function (sw) {
      if (sw.hasAttribute('data-unavailable')) { sw.checked = false; return; }
      var flag = sw.getAttribute('data-watch');
      var on = p[flag] !== undefined ? !!p[flag] : true;
      sw.checked = on && (CAMERA_FLAGS.indexOf(flag) === -1 || camera);
    });
    var auto = p.auto_submit || {};
    document.querySelectorAll('[data-auto]').forEach(function (c) {
      c.checked = auto[c.getAttribute('data-auto')] !== false;
    });
    $('ps_allow_screens').checked = !!p.allow_multi_screen;
    $('ps_allow_devices').checked = !!p.allow_external_devices;
    $('ps_warn_limit_on').checked = p.warning_limit_on !== false;
    $('ps_max_warnings').value = p.max_warnings || 25;
    $('ps_tabswitch').checked = p.tab_switch !== false;
    $('ps_tab_limit_on').checked = p.tab_limit_on !== false;
    $('max_tab_switches').value = p.max_tab_switches || 5;
    var sens = form.querySelector('[name=ps_sensitivity][value="' + (p.sensitivity || 'medium') + '"]');
    if (sens) sens.checked = true;
    syncFeatures();
  }

  function collectProctor() {
    var camera = $('ps_camera').checked;
    var sens = form.querySelector('[name=ps_sensitivity]:checked');
    var settings = {
      camera_enabled: camera,
      face_detection: camera,
      id_card_check: camera && $('ps_id_card').checked,
      tab_switch: $('ps_tabswitch').checked,
      allow_multi_screen: $('ps_allow_screens').checked,
      allow_external_devices: $('ps_allow_devices').checked,
      warning_limit_on: $('ps_warn_limit_on').checked,
      max_warnings: parseInt($('ps_max_warnings').value, 10),
      tab_limit_on: $('ps_tab_limit_on').checked,
      max_tab_switches: parseInt($('max_tab_switches').value, 10),
      sensitivity: sens ? sens.value : 'medium',
      auto_submit: {}
    };
    document.querySelectorAll('[data-watch]').forEach(function (sw) {
      settings[sw.getAttribute('data-watch')] = sw.checked && (CAMERA_FLAGS.indexOf(sw.getAttribute('data-watch')) === -1 || camera);
    });
    document.querySelectorAll('[data-auto]').forEach(function (c) {
      settings.auto_submit[c.getAttribute('data-auto')] = c.checked;
    });
    $('proctor_json').value = JSON.stringify(settings);
    return settings;
  }

  /* Whole numbers inside the range only; anything else is an error, not silently changed */
  function limitError(input, range, what) {
    if (input.disabled) return '';
    var raw = String(input.value).trim();
    var ok = /^\d+$/.test(raw) && Number(raw) >= range[0] && Number(raw) <= range[1];
    return ok ? '' : what + ' must be a whole number from ' + range[0] + ' to ' + range[1] + '.';
  }
  function markLimit(fieldId, helpId, message) {
    var help = $(helpId);
    if (!help.hasAttribute('data-default')) help.setAttribute('data-default', help.textContent);
    $(fieldId).classList.toggle('is-invalid', !!message);
    help.textContent = message || help.getAttribute('data-default');
    help.classList.toggle('nx-text-danger', !!message);
    return !message;
  }
  function validateLimits() {
    var a = markLimit('field-warn', 'hint-warn', limitError($('ps_max_warnings'), LIMITS.warn, 'Warnings'));
    var b = markLimit('field-tabs', 'hint-tabs', limitError($('max_tab_switches'), LIMITS.tabs, 'Tab switches'));
    return a && b;
  }

  function sendDefaults(method, body) {
    return fetch(proctorBox.getAttribute('data-defaults-url'), {
      method: method,
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || !d.success) throw new Error(d.error || 'Could not save.');
        return d;
      });
    });
  }
  $('ps_save_default').addEventListener('click', function () {
    if (!validateLimits()) { toast('Fix the limits first.', 'warning'); return; }
    var btn = this;
    btn.disabled = true;
    sendDefaults('POST', collectProctor())
      .then(function () {
        $('ps_default_note').textContent = 'Saved. New exams start with these settings.';
        toast('Saved as your default proctoring settings', 'success');
      })
      .catch(function (e) { toast(e.message, 'danger'); })
      .then(function () { btn.disabled = false; });
  });
  $('ps_reset_default').addEventListener('click', function () {
    var btn = this;
    btn.disabled = true;
    sendDefaults('DELETE')
      .then(function (d) {
        applyProctor(d.settings || STANDARD);
        validateLimits();
        updateSummary();
        $('ps_default_note').textContent = 'Back to the standard settings; your saved default was cleared.';
        toast('Reset to the standard settings', 'success');
      })
      .catch(function (e) { toast(e.message, 'danger'); })
      .then(function () { btn.disabled = false; });
  });

  /* ── Quick-pick chips ────────────────────────────────────── */
  function wireChips(attr, target) {
    var chips = document.querySelectorAll('.nx-chip[data-' + attr + ']');
    function sync() {
      chips.forEach(function (c) { c.setAttribute('aria-pressed', String(c.getAttribute('data-' + attr) === String(target.value))); });
    }
    chips.forEach(function (chip) {
      chip.addEventListener('click', function () {
        target.value = chip.getAttribute('data-' + attr);
        target.dispatchEvent(new Event('input', { bubbles: true }));
        sync();
      });
    });
    target.addEventListener('input', sync);
    sync();
  }

  /* ── Summary ─────────────────────────────────────────────── */
  function updateSummary() {
    var label = $('sum-what-label'), what = $('sum-what');
    if (mode === 'batch') {
      label.textContent = 'Exams';
      var n = rows().filter(function (r) { return r.querySelector('.nx-brow__title').value.trim(); }).length;
      what.textContent = n ? n + ' to create' : '—';
    } else if (mode === 'split') {
      label.textContent = 'File';
      what.textContent = splitFile ? splitFile.name : '—';
    } else {
      label.textContent = 'Title';
      what.textContent = $('cx-title').value.trim() || '—';
    }
    $('sum-dur').textContent = ($('cx-dur').value || 60) + ' min';
    $('sum-pass').textContent = ($('cx-pass').value || 40) + '%';
    var m = form.querySelector('[name=exam_mode]:checked');
    $('sum-mode').textContent = m && m.value === 'home' ? 'Home' : 'Classroom';
    var p = collectProctor();
    var on = [];
    if (p.camera_enabled) on.push('camera');
    if (p.identity_check) on.push('identity');
    if (p.head_pose) on.push('head movement');
    if (p.object_detection) on.push('phones');
    if (p.voice_detection) on.push('voice');
    if (p.tab_switch) on.push('tab switches');
    var text = on.join(', ');
    $('sum-proctor').textContent = text ? text.charAt(0).toUpperCase() + text.slice(1) : 'Off';
    $('sum-shuffle').textContent = $('opt-shuffle').checked ? 'Shuffled' : 'Fixed order';
    $('sum-status').textContent = $('opt-active').checked ? 'Active on create' : 'Inactive draft';
    $('sum-sets').textContent = $('split-sets').value || '—';
    $('sum-overlap').textContent = $('split-unique').checked ? 'None' : 'Allowed';
  }

  /* ── Validation ──────────────────────────────────────────── */
  function mark(fieldId, helpId, message) {
    var field = $(fieldId), help = $(helpId);
    if (field) field.classList.toggle('is-invalid', !!message);
    if (help && (message || help.getAttribute('data-error'))) {
      help.textContent = message || '';
      if (message) help.setAttribute('data-error', ''); else help.removeAttribute('data-error');
    }
    return !message;
  }
  function validate(show) {
    if (mode === 'split') return true;
    var s = show || touched;
    var ok = true;
    var dur = parseInt($('cx-dur').value || '', 10);
    ok = mark('field-dur', 'hint-dur', s && !(dur >= 1 && dur <= 600) ? 'Between 1 and 600 minutes.' : '') && ok;
    var pass = parseFloat($('cx-pass').value);
    ok = mark('field-pass', 'hint-pass', s && !(pass >= 0 && pass <= 100) ? 'Between 0 and 100.' : '') && ok;
    var start = $('cx-start').value, end = $('cx-end').value, hint = $('hint-window');
    var badDate = !$('cx-start').validity.valid || !$('cx-end').validity.valid;   // e.g. a 6-digit year
    var badWindow = badDate || (start && end && new Date(end) <= new Date(start));
    $('field-window').classList.toggle('is-invalid', !!badWindow);
    hint.textContent = badDate ? 'Check the date: the year must have 4 digits (2000 to 2099).'
      : badWindow ? 'The window must close after it opens.'
      : (start || end) ? 'Students can only begin inside this window.'
      : 'Leave both blank to open as soon as the exam is active.';
    if (badWindow) ok = false;
    if (s) ok = validateLimits() && ok;
    if (mode === 'single') {
      ok = mark('field-title', 'hint-title', s && !$('cx-title').value.trim() ? 'Give the exam a title.' : '') && ok;
    } else if (mode === 'batch') {
      ok = rows().some(function (r) { return r.querySelector('.nx-brow__title').value.trim(); }) && ok;
    }
    return ok;
  }

  /* ── Batch rows ──────────────────────────────────────────── */
  var seq = 0;
  function rows() { return Array.prototype.slice.call(document.querySelectorAll('#batch-list .nx-brow')); }
  function renumber() {
    rows().forEach(function (row, i) { row.querySelector('.nx-brow__num').textContent = i + 1; });
    $('batch-count').textContent = rows().length;
    $('batch-empty').hidden = rows().length > 0;
    updateSummary();
  }
  function addRow(title) {
    var id = ++seq;
    var row = document.createElement('li');
    row.className = 'nx-brow';
    row.innerHTML =
      '<span class="nx-brow__num nx-num"></span>' +
      '<input type="text" class="nx-input nx-brow__title" maxlength="200" placeholder="Exam title" aria-label="Exam title">' +
      (BANK_ONLY ? '<span></span>' :
      '<label class="nx-btn nx-btn--ghost nx-btn--sm nx-brow__file"><i class="bi bi-paperclip" aria-hidden="true"></i><span>Questions</span>' +
      '<input type="file" class="nx-visually-hidden" accept=".csv,.json,.xlsx,.xls"></label>') +
      '<button type="button" class="nx-btn nx-btn--ghost nx-btn--sm nx-btn--icon" aria-label="Remove this exam"><i class="bi bi-trash3" aria-hidden="true"></i></button>';
    var input = row.querySelector('.nx-brow__title');
    input.value = title || '';
    input.id = 'brow-title-' + id;
    var file = row.querySelector('input[type=file]');
    if (file) file.addEventListener('change', function () {
      var f = file.files[0];
      row.querySelector('.nx-brow__file span').textContent = f ? f.name : 'Questions';
      row.querySelector('.nx-brow__file').classList.toggle('has-file', !!f);
    });
    row.querySelector('button').addEventListener('click', function () { row.remove(); renumber(); });
    input.addEventListener('input', updateSummary);
    $('batch-list').appendChild(row);
    renumber();
    return row;
  }
  $('batch-add').addEventListener('click', function () { addRow().querySelector('.nx-brow__title').focus(); });

  var pasteBox = $('batch-paste-box');
  $('batch-paste-toggle').addEventListener('click', function () { pasteBox.hidden = false; $('batch-paste-text').focus(); });
  $('batch-paste-cancel').addEventListener('click', function () { pasteBox.hidden = true; });
  $('batch-paste-add').addEventListener('click', function () {
    var titles = $('batch-paste-text').value.split('\n').map(function (t) { return t.trim(); }).filter(Boolean);
    if (!titles.length) { toast('Paste at least one title.', 'warning'); return; }
    rows().forEach(function (r) { if (!r.querySelector('.nx-brow__title').value.trim()) r.remove(); });
    titles.forEach(function (t) { addRow(t); });
    $('batch-paste-text').value = '';
    pasteBox.hidden = true;
    toast('Added ' + titles.length + ' exam' + (titles.length === 1 ? '' : 's') + '.', 'success');
  });

  /* ── Split ───────────────────────────────────────────────── */
  var splitFile = null;
  var drop = $('split-drop'), splitInput = $('split-file'), msg = $('split-msg');
  function say(text, tone) {
    msg.hidden = !text;
    msg.className = 'nx-alert nx-tone-' + (tone || 'accent');
    msg.textContent = text || '';
  }
  function setSplitFile(f) {
    splitFile = f || null;
    drop.classList.toggle('has-file', !!splitFile);
    $('split-drop-main').textContent = splitFile ? splitFile.name : 'Choose a question file';
    $('split-drop-sub').textContent = splitFile
      ? Math.max(1, Math.round(splitFile.size / 1024)) + ' KB · click to choose another'
      : 'CSV, JSON or Excel · click or drop it here';
    updateSummary();
    previewSplit();
  }
  splitInput.addEventListener('change', function () { setSplitFile(splitInput.files[0]); });
  ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('is-over'); }); });
  ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('is-over'); }); });
  drop.addEventListener('drop', function (e) {
    var f = e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) { try { splitInput.files = e.dataTransfer.files; } catch (_) {} setSplitFile(f); }
  });
  function payload() {
    var fd = new FormData();
    fd.append('file', splitFile);
    fd.append('num_sets', $('split-sets').value || '');
    fd.append('per_set', $('split-per').value || '');
    fd.append('strategy', $('split-unique').checked ? 'unique' : 'shared');
    fd.append('balance_marks', $('split-balance').checked ? 'true' : 'false');
    fd.append('format', $('split-format').value);
    return fd;
  }
  function previewSplit() {
    if (!splitFile) return;
    fetch(URLS.preview, { method: 'POST', body: payload() })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.success) { say(data.message || 'Could not read the file.', 'danger'); return; }
        var p = data.plan;
        var lines = [p.bank_total + ' questions into ' + p.num_sets + ' sets of ' + p.per_set +
                     (p.leftover ? ' (' + p.leftover + ' left over)' : '')];
        p.sets.forEach(function (s) { lines.push('Set ' + s.label + ': ' + s.count + ' questions, ' + s.total_marks + ' marks'); });
        say(lines.join('\n'), 'accent');
      })
      .catch(function () {});
  }
  ['split-sets', 'split-per', 'split-unique', 'split-balance'].forEach(function (id) { $(id).addEventListener('change', previewSplit); });

  function runSplit() {
    if (!splitFile) { say('Choose a question file first.', 'danger'); return; }
    say('Splitting…', 'accent');
    fetch(URLS.download, { method: 'POST', body: payload() })
      .then(function (r) {
        if (!r.ok) return r.json().catch(function () { return {}; }).then(function (d) { throw new Error(d.message || 'Could not split the file.'); });
        return r.blob();
      })
      .then(function (blob) {
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = splitFile.name.replace(/\.[^.]+$/, '') + '_sets.zip';
        document.body.appendChild(a); a.click(); a.remove();
        URL.revokeObjectURL(url);
        say('Downloaded. Upload each set to an exam from its Add questions page.', 'success');
      })
      .catch(function (e) { say(e.message || 'Could not reach the server.', 'danger'); });
  }

  /* ── Batch submit ────────────────────────────────────────── */
  var dialog = $('batch-result');
  function resultItem(title, detail, href, failed) {
    var li = document.createElement('li');
    li.className = 'nx-results__item' + (failed ? ' is-failed' : '');
    var text = document.createElement('div');
    var b = document.createElement('b'); b.textContent = title;
    var s = document.createElement('span'); s.textContent = detail;
    text.appendChild(b); text.appendChild(s); li.appendChild(text);
    if (href) {
      var a = document.createElement('a');
      a.className = 'nx-btn nx-btn--ghost nx-btn--sm'; a.href = href; a.textContent = 'Open';
      li.appendChild(a);
    }
    return li;
  }
  function runBatch() {
    var items = [], files = [];
    rows().forEach(function (row) {
      var title = row.querySelector('.nx-brow__title').value.trim();
      if (!title) return;
      items.push({ title: title });
      var picked = row.querySelector('input[type=file]');
      files.push(picked && picked.files[0] || null);
    });
    if (!items.length) { toast('Add at least one exam with a title.', 'warning'); return; }

    var fd = new FormData();
    fd.append('exams_json', JSON.stringify(items));
    ['duration_minutes', 'passing_score', 'start_time', 'end_time', 'max_tab_switches', 'proctor_settings_json'].forEach(function (name) {
      var el = form.querySelector('[name="' + name + '"]');
      if (el) fd.append(name, el.value);
    });
    var m = form.querySelector('[name=exam_mode]:checked');
    fd.append('exam_mode', m ? m.value : 'classroom');
    var r = form.querySelector('[name=post_exam_redirect]:checked');
    fd.append('post_exam_redirect', r ? r.value : 'dashboard');
    ['require_access_key', 'randomize_questions', 'show_leaderboard', 'is_active'].forEach(function (name) {
      var el = form.querySelector('input[type=checkbox][name="' + name + '"]');
      fd.append(name, el && el.checked ? 'true' : 'false');
    });
    files.forEach(function (f, i) { if (f) fd.append('file_' + i, f); });
    if (BANK_ONLY) {
      ['rule_section', 'rule_difficulty', 'rule_count', 'rule_points', 'contributor_id'].forEach(function (name) {
        form.querySelectorAll('[name="' + name + '"]').forEach(function (el) {
          if (el.type !== 'checkbox' || el.checked) fd.append(name, el.value);
        });
      });
      var bm = form.querySelector('[name=bank_mode]:checked');
      fd.append('bank_mode', bm ? bm.value : 'per_student');
    }

    var list = $('ov-list');
    list.textContent = '';
    $('ov-title').textContent = 'Creating ' + items.length + ' exam' + (items.length === 1 ? '' : 's') + '…';
    $('ov-sub').textContent = 'This only takes a moment';
    $('ov-foot').hidden = true;
    if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open', '');
    busy = true;

    fetch(URLS.batch, { method: 'POST', body: fd })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        $('ov-title').textContent = data.success ? 'Done' : 'Nothing was created';
        $('ov-sub').textContent = data.success ? (data.message || '') : (data.error || 'Check the rows and try again.');
        (data.created_exams || []).forEach(function (e) {
          list.appendChild(resultItem(e.title, e.questions_count + ' questions · key ' + (e.access_key || 'none'),
                                      URLS.exam.replace(/0$/, String(Number(e.id))), false));
        });
        (data.failed || []).forEach(function (f) {
          list.appendChild(resultItem(f.title, (f.errors || []).join(' '), null, true));
        });
      })
      .catch(function () {
        $('ov-title').textContent = 'Could not reach the server';
        $('ov-sub').textContent = 'Nothing was created. Try again.';
      })
      .then(function () { $('ov-foot').hidden = false; busy = false; });
  }
  $('ov-more').addEventListener('click', function () {
    dialog.close ? dialog.close() : dialog.removeAttribute('open');
    rows().forEach(function (r) { r.remove(); });
    addRow();
  });
  dialog.addEventListener('cancel', function (e) { if (busy) e.preventDefault(); });

  /* ── Submit ──────────────────────────────────────────────── */
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (busy) return;
    touched = true;
    collectProctor();
    if (mode === 'split') { runSplit(); return; }
    if (!validate(true)) {
      var bad = form.querySelector('.is-invalid input, .is-invalid textarea');
      if (bad) { bad.focus(); bad.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
      else if (mode === 'batch') toast('Add at least one exam with a title.', 'warning');
      return;
    }
    if (mode === 'batch') { runBatch(); return; }
    busy = true;
    $('cx-submit').disabled = true;
    $('cx-submit-text').textContent = 'Creating…';
    form.submit();
  });

  /* ── Keyboard ────────────────────────────────────────────── */
  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : form.submit(); return; }
    if (e.altKey && ['1', '2', '3'].indexOf(e.key) !== -1) { e.preventDefault(); setMode({ 1: 'single', 2: 'batch', 3: 'split' }[e.key]); return; }
    var a = document.activeElement;
    if (e.key === 'Enter' && a && a.classList && a.classList.contains('nx-brow__title')) {
      e.preventDefault();
      addRow().querySelector('.nx-brow__title').focus();
    }
  });

  /* ── Wire up ─────────────────────────────────────────────── */
  document.querySelectorAll('#cx-proctor input').forEach(function (i) {
    i.addEventListener('change', function () { syncFeatures(); updateSummary(); });
  });
  ['ps_max_warnings', 'max_tab_switches'].forEach(function (id) {
    $(id).addEventListener('input', validateLimits);
  });
  form.addEventListener('input', function () { validate(false); updateSummary(); });
  form.addEventListener('change', function () { validate(false); updateSummary(); });
  ['cx-title', 'cx-dur', 'cx-pass'].forEach(function (id) {
    $(id).addEventListener('blur', function () { touched = true; validate(false); });
  });
  wireChips('dur', $('cx-dur'));
  wireChips('pass', $('cx-pass'));

  var start = new URLSearchParams(location.search).get('mode');
  applyProctor(parseData('data-start'));
  setMode(PANELS[start] ? start : 'single');
  syncFeatures();
  updateSummary();

  /* ── Question bank rules (bank-only servers) ─────────────── */
  (function () {
    var body = $('cx-rules');
    if (!body) return;
    function total() {
      var n = 0, pts = 0;
      body.querySelectorAll('[data-rule]').forEach(function (row) {
        var c = parseInt(row.querySelector('[name=rule_count]').value, 10) || 0;
        var p = parseFloat(row.querySelector('[name=rule_points]').value) || 0;
        n += c; pts += c * p;
      });
      $('cx-bank-total').textContent = n ? 'Each paper: ' + n + ' question' + (n === 1 ? '' : 's') + ', ' + (Math.round(pts * 10) / 10) + ' points' : '';
    }
    function wire(row) {
      row.querySelector('[data-rule-remove]').addEventListener('click', function () {
        if (body.querySelectorAll('[data-rule]').length > 1) row.remove();
        else row.querySelectorAll('input').forEach(function (i) { i.value = i.name === 'rule_points' ? '1' : ''; });
        total();
      });
      row.querySelectorAll('input').forEach(function (i) { i.addEventListener('input', total); });
    }
    body.querySelectorAll('[data-rule]').forEach(wire);
    $('cx-rule-add').addEventListener('click', function () {
      var rows = body.querySelectorAll('[data-rule]');
      var last = rows[rows.length - 1];
      var row = last.cloneNode(true);
      row.querySelectorAll('input').forEach(function (i) { i.value = i.name === 'rule_points' ? '1' : ''; });
      row.querySelector('[name=rule_section]').value = last.querySelector('[name=rule_section]').value;
      body.appendChild(row);
      wire(row);
      row.querySelector('[name=rule_count]').focus();
      total();
    });
    total();
  })();
})();
