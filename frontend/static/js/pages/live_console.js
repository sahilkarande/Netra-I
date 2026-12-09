/*
 * Live console (faculty/live.html)
 *   - pushed over Socket.IO: a new snapshot updates its tile at once; a flag,
 *     tab switch or message refreshes the feed at once
 *   - also polls the feed every few seconds for clocks and presence
 *     (paused while the tab is hidden)
 *   - per student: every flag so far (Flags), with evidence images
 *   - one tile per student writing: snapshot, time left, progress, integrity,
 *     flags, last flag, online state
 *   - per student: message, pause / resume, +5 min, end
 *   - everyone: message, pause, resume
 * Values from the server are set with textContent or attributes only.
 */
(function () {
  'use strict';

  var root = document.getElementById('live');
  if (!root) return;

  var POLL_MS = 5000;
  var toast = function (msg, tone) { if (window.nx && window.nx.toast) window.nx.toast(msg, tone); };
  var confirmPress = function (btn) { return window.nx && window.nx.confirmPress ? window.nx.confirmPress(btn) : true; };
  var urlFor = function (attr, id) { return root.getAttribute(attr).replace(/0(\/[^/]*)?$/, String(id) + '$1'); };

  var grid = document.getElementById('liveGrid');
  var statusEl = document.getElementById('liveStatus');
  var search = document.getElementById('liveSearch');
  var filter = 'all';
  var students = [];
  var tiles = {};            // id -> {li, parts}
  var timer = null;
  var failures = 0;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function icon(name) { var i = el('i', 'bi bi-' + name); i.setAttribute('aria-hidden', 'true'); return i; }

  function send(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || d.success === false) throw new Error(d.error || 'Something went wrong');
        return d;
      });
    });
  }

  function clock(sec) {
    if (sec === null || sec === undefined) return '—';
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    var mm = (h ? String(m).padStart(2, '0') : String(m)) + ':' + String(s).padStart(2, '0');
    return h ? h + ':' + mm : mm;
  }
  function ago(iso) {
    if (!iso) return '';
    var s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    if (s < 60) return s + ' s ago';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    return Math.round(s / 3600) + ' h ago';
  }
  function label(type) { return String(type || 'flag').replace(/_/g, ' '); }

  /* ── Tiles ─────────────────────────────────────────────────── */
  function makeTile(st) {
    var li = el('li', 'nx-live-tile');
    li.setAttribute('data-id', st.id);

    var shot = el('div', 'nx-live-tile__shot');
    var img = el('img');
    img.alt = 'Latest camera snapshot of ' + st.name;
    img.hidden = true;
    var none = el('span', 'nx-live-tile__noshot');
    none.appendChild(icon('camera-video-off'));
    none.appendChild(el('span', null, 'No snapshot yet'));
    var pausedTag = el('span', 'nx-live-tile__paused', 'Paused');
    pausedTag.prepend(icon('pause-fill'));
    shot.appendChild(img); shot.appendChild(none); shot.appendChild(pausedTag);

    var head = el('div', 'nx-live-tile__head');
    var dot = el('span', 'nx-live-dot');
    var name = el('b', 'nx-live-tile__name', st.name);
    var prn = el('span', 'nx-help nx-num', st.prn);
    head.appendChild(dot); head.appendChild(name);
    var who = el('div', 'nx-live-tile__who');
    who.appendChild(head); who.appendChild(prn);

    var facts = el('dl', 'nx-live-tile__facts');
    function fact(term, full) {
      var d = el('div'); d.title = full;
      d.appendChild(el('dt', null, term)); var dd = el('dd', 'nx-num'); d.appendChild(dd);
      facts.appendChild(d); return dd;
    }
    var left = fact('Left', 'Time left'), done = fact('Done', 'Questions answered'),
        flags = fact('Flags', 'Proctoring flags'), tabs = fact('Tabs', 'Tab switches');

    var bar = el('span', 'nx-trend__track nx-live-tile__bar');
    var fill = el('span', 'nx-trend__fill nx-trend__fill--pass');
    bar.appendChild(fill);

    var integ = el('div', 'nx-live-tile__integrity');
    var badge = el('span', 'nx-badge');
    var last = el('span', 'nx-help nx-live-tile__last');
    integ.appendChild(badge); integ.appendChild(last);

    var actions = el('div', 'nx-live-tile__actions');
    function action(name, iconName, text, extra) {
      var b = el('button', 'nx-btn nx-btn--ghost nx-btn--sm');
      b.type = 'button';
      b.setAttribute('data-act', name);
      b.appendChild(icon(iconName));
      b.appendChild(el('span', null, text));
      if (extra) Object.keys(extra).forEach(function (k) { b.setAttribute(k, extra[k]); });
      actions.appendChild(b);
      return b;
    }
    action('events', 'list-ul', 'Flags');
    action('message', 'chat-left-text', 'Message');
    var pauseBtn = action('pause', 'pause-circle', 'Pause');
    action('time', 'plus-circle', '5 min', { 'data-nx-confirm': 'Add 5 min?', 'aria-label': 'Add 5 minutes' });
    action('release', 'laptop', 'Move', { 'data-nx-confirm': 'Let them move to another computer?',
      'aria-label': 'Let this student continue on another computer', title: 'Let this student continue on another computer now' });
    action('end', 'stop-circle', 'End', { 'data-nx-confirm': 'End this attempt?' });
    var idBtn = action('idcard', 'person-vcard', 'ID', { 'aria-label': 'ID card' });
    idBtn.hidden = true;

    li.appendChild(shot); li.appendChild(who); li.appendChild(facts); li.appendChild(bar);
    li.appendChild(integ); li.appendChild(actions);

    actions.addEventListener('click', function (e) {
      var b = e.target.closest('[data-act]');
      if (b) onAction(st.id, b.getAttribute('data-act'), b);
    });

    return { li: li, img: img, none: none, pausedTag: pausedTag, dot: dot, name: name, prn: prn,
             left: left, done: done, flags: flags, tabs: tabs, fill: fill, badge: badge, last: last,
             pauseBtn: pauseBtn, idBtn: idBtn, thumbAt: null };
  }

  function updateTile(t, st) {
    t.current = st;
    t.name.textContent = st.name;
    t.img.alt = 'Latest camera snapshot of ' + st.name;
    t.prn.textContent = st.prn;
    t.li.classList.toggle('is-offline', !st.online);
    t.li.classList.toggle('is-paused', st.paused);
    t.li.classList.toggle('is-low', st.integrity.band === 'low');
    t.li.classList.toggle('is-medium', st.integrity.band === 'medium');
    t.dot.className = 'nx-live-dot ' + (st.online ? 'is-on' : 'is-off');
    t.dot.title = st.online ? 'Online' : ('Offline' + (st.seen_ago !== null ? ' for ' + st.seen_ago + ' s' : ''));
    t.left.textContent = clock(st.remaining_seconds) + (st.extra_minutes ? ' (+' + st.extra_minutes + ')' : '');
    t.left.classList.toggle('nx-text-danger', st.remaining_seconds !== null && st.remaining_seconds <= 300);
    t.done.textContent = st.answered + ' / ' + st.total;
    t.fill.style.setProperty('--w', (st.total ? Math.round(st.answered / st.total * 100) : 0) + '%');
    t.flags.textContent = String(st.flags);
    t.flags.classList.toggle('nx-text-warning', st.flags > 0);
    t.tabs.textContent = String(st.tab_switches);

    var ig = st.integrity;
    t.badge.className = 'nx-badge nx-badge--' + (ig.tone || 'neutral');
    t.badge.textContent = ig.score === null ? 'Integrity N/A' : ig.label + ' ' + ig.score;
    t.badge.title = ig.summary || 'No flags';
    t.last.textContent = st.last_flag
      ? label(st.last_flag.type) + ' · ' + ago(st.last_flag.at)
      : (st.paused && st.pause_reason ? 'Paused: ' + st.pause_reason : 'No flags');

    var ID_LABEL = { verified: 'ID \u2713', approved: 'ID \u2713', review: 'ID ?', rejected: 'ID \u2717' };
    t.idBtn.hidden = !st.id_card;
    if (st.id_card) {
      t.idBtn.querySelector('span').textContent = ID_LABEL[st.id_card] || 'ID';
      t.idBtn.classList.toggle('nx-text-warning', st.id_card === 'review');
      t.idBtn.classList.toggle('nx-text-danger', st.id_card === 'rejected');
      t.idBtn.title = { verified: 'ID card read and matched', approved: 'ID card approved',
                        review: 'ID card needs a look', rejected: 'ID card rejected' }[st.id_card] || 'ID card';
    }

    t.pausedTag.hidden = !st.paused;
    var pb = t.pauseBtn;
    pb.setAttribute('data-act', st.paused ? 'resume' : 'pause');
    pb.querySelector('i').className = 'bi bi-' + (st.paused ? 'play-circle' : 'pause-circle');
    pb.querySelector('span').textContent = st.paused ? 'Resume' : 'Pause';

    if (st.thumb_at && (!t.thumbAt || st.thumb_at > t.thumbAt)) {
      showThumb(t, st.id, st.thumb_at);
    } else if (!st.thumb_at) {
      t.img.hidden = true;
      t.none.hidden = false;
    }
  }

  function matches(st) {
    var q = search ? search.value.trim().toLowerCase() : '';
    if (q && (st.name + ' ' + st.prn).toLowerCase().indexOf(q) === -1) return false;
    if (filter === 'attention') return st.integrity.band === 'low' || st.integrity.band === 'medium' || !st.online;
    if (filter === 'offline') return !st.online;
    if (filter === 'paused') return st.paused;
    return true;
  }

  function render() {
    var seen = {};
    var shown = 0;
    students.forEach(function (st) {
      seen[st.id] = true;
      var t = tiles[st.id] || (tiles[st.id] = makeTile(st));
      updateTile(t, st);
      grid.appendChild(t.li);            // keeps the server's attention order
      var ok = matches(st);
      t.li.hidden = !ok;
      if (ok) shown++;
    });
    Object.keys(tiles).forEach(function (id) {
      if (!seen[id]) { tiles[id].li.remove(); delete tiles[id]; }
    });
    document.getElementById('liveEmpty').hidden = students.length > 0;
    document.getElementById('liveNoMatch').hidden = !students.length || shown > 0;
  }

  function showThumb(t, id, at) {
    if (!at || at === t.thumbAt) return;
    t.thumbAt = at;
    t.img.src = urlFor('data-snapshot', id) + '?t=' + at;
    t.img.hidden = false;
    t.none.hidden = true;
  }

  /* ── Push (Socket.IO) ──────────────────────────────────────── */
  var soonT = null, lastPoll = 0;
  function pollSoon() {
    /* Many changes at once (a whole hall) still mean one refresh a second at most */
    if (soonT) return;
    var wait = Math.max(250, 1000 - (Date.now() - lastPoll));
    soonT = setTimeout(function () { soonT = null; if (!document.hidden) poll(); }, wait);
  }
  if (window.io) {
    var socket = window.io({ transports: ['websocket', 'polling'] });
    var join = function () { socket.emit('join_live', { exam_id: Number(root.getAttribute('data-exam-id')) }); };
    socket.on('connect', join);
    socket.on('live_thumb', function (d) {
      var t = tiles[d.id];
      if (t && !document.hidden) showThumb(t, d.id, d.at);
    });
    socket.on('live_changed', function (d) {
      pollSoon();
      if (eventsFor && d.id === eventsFor.id) loadEvents();
    });
  }

  /* ── Feed ──────────────────────────────────────────────────── */
  var statValues = document.querySelectorAll('.nx-grid-stats .nx-stat__value');
  function setStat(i, v) { if (statValues[i]) statValues[i].textContent = String(v); }

  function poll() {
    clearTimeout(timer);
    lastPoll = Date.now();
    fetch(root.getAttribute('data-feed'), { headers: { 'X-Requested-With': 'XMLHttpRequest' }, cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (d) {
        failures = 0;
        students = d.students || [];
        setStat(0, d.writing + (d.paused ? ' (' + d.paused + ' paused)' : ''));
        setStat(1, d.attention);
        setStat(2, d.offline);
        setStat(3, d.submitted);
        statusEl.textContent = (d.exam_closed ? 'Exam closed · ' : '') + 'Updated ' +
          new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        statusEl.classList.remove('nx-text-danger');
        render();
      })
      .catch(function () {
        failures++;
        statusEl.textContent = 'Cannot reach the server; retrying…';
        statusEl.classList.add('nx-text-danger');
      })
      .then(function () {
        if (!document.hidden) timer = setTimeout(poll, failures ? Math.min(30000, POLL_MS * failures) : POLL_MS);
      });
  }
  document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); else clearTimeout(timer); });

  /* ── Filters ───────────────────────────────────────────────── */
  if (search) search.addEventListener('input', render);
  document.querySelectorAll('[data-live-filter]').forEach(function (b) {
    b.addEventListener('click', function () {
      filter = b.getAttribute('data-live-filter');
      document.querySelectorAll('[data-live-filter]').forEach(function (x) {
        x.setAttribute('aria-pressed', String(x === b));
      });
      render();
    });
  });

  /* ── Dialog: message or pause reason ───────────────────────── */
  var dialog = document.getElementById('liveDialog');
  var dText = document.getElementById('liveDialogText');
  var dErr = document.getElementById('liveDialogError');
  var dQuick = document.getElementById('liveQuick');
  var pending = null;     // {kind: 'message'|'pause', id|null}

  var QUICK = {
    message: ['Please face the camera.', 'Please stay in the exam window.', 'Please keep your phone away.',
              'Please raise your hand if you need help.', '10 minutes left.'],
    pause: ['Technical issue in the hall', 'Fire alarm', 'Checking your identity', 'Power cut']
  };

  function openDialog(kind, st) {
    pending = { kind: kind, id: st ? st.id : null };
    var who = st ? st.name : 'everyone writing';
    document.getElementById('liveDialogTitle').textContent = (kind === 'message' ? 'Message ' : 'Pause ') + who;
    document.getElementById('liveDialogLabel').textContent = kind === 'message' ? 'Message' : 'Reason (optional, the student sees it)';
    document.getElementById('liveDialogHelp').textContent = kind === 'message'
      ? 'Shown on the student\'s screen straight away; they press OK to carry on.'
      : 'The clock stops and the exam is covered until you resume. Answers are kept.';
    document.getElementById('liveDialogSend').textContent = kind === 'message' ? 'Send' : 'Pause';
    dText.value = '';
    dErr.textContent = '';
    dQuick.textContent = '';
    QUICK[kind].forEach(function (q) {
      var c = el('button', 'nx-chip', q);
      c.type = 'button';
      c.addEventListener('click', function () { dText.value = q; dText.focus(); });
      dQuick.appendChild(c);
    });
    if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open', '');
    dText.focus();
  }
  function closeDialog() { if (dialog.close) dialog.close(); else dialog.removeAttribute('open'); pending = null; }
  document.querySelectorAll('[data-live-close]').forEach(function (b) { b.addEventListener('click', closeDialog); });

  document.getElementById('liveDialogForm').addEventListener('submit', function (e) {
    e.preventDefault();
    if (!pending) return;
    var text = dText.value.trim();
    if (pending.kind === 'message' && !text) { dErr.textContent = 'Write a message first.'; return; }
    var body = pending.kind === 'message' ? { action: 'message', text: text } : { action: 'pause', reason: text };
    var url = pending.id ? urlFor('data-action', pending.id) : root.getAttribute('data-broadcast');
    var everyone = !pending.id;
    send(url, body).then(function (d) {
      closeDialog();
      toast(everyone ? (body.action === 'message' ? 'Sent to ' : 'Paused ') + d.count + ' student(s)'
                     : (body.action === 'message' ? 'Message sent' : 'Paused'), 'success');
      poll();
    }).catch(function (err) { dErr.textContent = err.message; });
  });

  document.querySelectorAll('[data-broadcast-open]').forEach(function (b) {
    b.addEventListener('click', function () { openDialog(b.getAttribute('data-broadcast-open'), null); });
  });
  document.querySelectorAll('[data-broadcast]').forEach(function (b) {
    b.addEventListener('click', function () {
      if (!confirmPress(b)) return;
      send(root.getAttribute('data-broadcast'), { action: b.getAttribute('data-broadcast') })
        .then(function (d) { toast('Resumed ' + d.count + ' student(s)', 'success'); poll(); })
        .catch(function (err) { toast(err.message, 'danger'); });
    });
  });

  /* ── Every flag of one student ─────────────────────────────── */
  var evDialog = document.getElementById('eventsDialog');
  var eventsFor = null;
  function loadEvents() {
    if (!eventsFor) return;
    var id = eventsFor.id;
    fetch(urlFor('data-events', id), { headers: { 'X-Requested-With': 'XMLHttpRequest' }, cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('Could not load the flags.'); return r.json(); })
      .then(function (d) {
        if (!eventsFor || eventsFor.id !== id) return;
        document.getElementById('eventsLoading').hidden = true;
        document.getElementById('eventsSub').textContent =
          (d.flag_total || 0) + ' flag(s) · ' + (d.tab_switches || 0) + ' tab switch(es)';
        window.NetraEvents.render(document.getElementById('eventsBody'), d);
      })
      .catch(function (e) { document.getElementById('eventsLoading').textContent = e.message; });
  }
  function openEvents(st) {
    eventsFor = st;
    document.getElementById('eventsTitle').textContent = 'Flags · ' + st.name;
    document.getElementById('eventsSub').textContent = st.prn;
    document.getElementById('eventsLoading').hidden = false;
    document.getElementById('eventsLoading').textContent = 'Loading…';
    document.getElementById('eventsBody').textContent = '';
    if (evDialog.showModal) evDialog.showModal(); else evDialog.setAttribute('open', '');
    loadEvents();
  }
  function closeEvents() { eventsFor = null; if (evDialog.close) evDialog.close(); else evDialog.removeAttribute('open'); }
  document.querySelectorAll('[data-events-close]').forEach(function (b) { b.addEventListener('click', closeEvents); });
  evDialog.addEventListener('close', function () { eventsFor = null; });
  evDialog.addEventListener('click', function (e) { if (e.target === evDialog) closeEvents(); });

  /* ── Per-student actions ───────────────────────────────────── */
  function onAction(id, act, btn) {
    var st = tiles[id] && tiles[id].current;
    if (!st) return;
    if (act === 'message' || act === 'pause') { openDialog(act, st); return; }
    if (act === 'events') { openEvents(st); return; }
    if (act === 'idcard') { openIdCard(st); return; }
    if ((act === 'time' || act === 'end' || act === 'release') && !confirmPress(btn)) return;
    var body = { action: act };
    if (act === 'time') body.minutes = 5;
    btn.disabled = true;
    send(urlFor('data-action', id), body)
      .then(function () {
        toast({ resume: 'Resumed ', time: '5 minutes added for ', end: 'Ended the attempt of ',
                 release: 'Another computer may now open the exam for ' }[act] + st.name, 'success');
        poll();
      })
      .catch(function (err) { toast(err.message, 'danger'); })
      .then(function () { btn.disabled = false; });
  }

  /* ── ID card: photo, why it needs a look, approve or reject ── */
  var idDialog = null;
  function openIdCard(st) {
    if (!idDialog) {
      idDialog = document.createElement('dialog');
      idDialog.className = 'nx-dialog nx-idcard-dialog';
      idDialog.innerHTML = '<div class="nx-dialog__head"><h2 class="nx-dialog__title"></h2>' +
        '<button type="button" class="nx-btn nx-btn--ghost nx-btn--sm nx-btn--icon" data-close aria-label="Close"><i class="bi bi-x-lg" aria-hidden="true"></i></button></div>' +
        '<div class="nx-dialog__body"><img class="nx-idcard-dialog__img" alt="">' +
        '<p class="nx-idcard-dialog__state"></p><ul class="nx-idcard-dialog__why"></ul></div>' +
        '<div class="nx-dialog__foot"><button type="button" class="nx-btn nx-btn--ghost" data-id="id_reject">Reject</button>' +
        '<button type="button" class="nx-btn nx-btn--primary" data-id="id_approve">Approve</button></div>';
      document.body.appendChild(idDialog);
      idDialog.addEventListener('click', function (e) {
        if (e.target === idDialog || e.target.closest('[data-close]')) { idDialog.close(); return; }
        var b = e.target.closest('[data-id]');
        if (!b) return;
        b.disabled = true;
        send(urlFor('data-action', idDialog._id), { action: b.getAttribute('data-id') })
          .then(function () {
            toast(b.getAttribute('data-id') === 'id_approve' ? 'ID card approved' : 'ID card rejected and flagged', 'success');
            idDialog.close(); poll();
          })
          .catch(function (err) { toast(err.message, 'danger'); })
          .then(function () { b.disabled = false; });
      });
    }
    idDialog._id = st.id;
    idDialog.querySelector('.nx-dialog__title').textContent = 'ID card · ' + st.name + (st.prn ? ' · ' + st.prn : '');
    var img = idDialog.querySelector('img');
    img.src = urlFor('data-idcard', st.id) + '?t=' + Date.now();
    img.alt = 'ID card shown by ' + st.name;
    idDialog.querySelector('.nx-idcard-dialog__state').textContent = {
      verified: 'Read and matched automatically: PRN and name or photo.',
      approved: 'Approved by staff.', rejected: 'Rejected by staff (flagged as an identity problem).',
      review: 'Needs a look. Compare the card with the student and the account.'
    }[st.id_card] || '';
    var why = idDialog.querySelector('.nx-idcard-dialog__why');
    why.textContent = '';
    (st.id_card_reasons || []).forEach(function (r) { var li = document.createElement('li'); li.textContent = r; why.appendChild(li); });
    idDialog.showModal();
  }

  poll();
})();
