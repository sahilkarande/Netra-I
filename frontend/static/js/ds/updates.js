/*
 * Updates (sidebar footer): short notices such as "Exam created",
 * "You submitted ...", "Results are out", with a green, red or blue dot.
 *   - checks every 30 s while the tab is visible (one small query)
 *   - something new shows a small popup for a few seconds
 *   - opening the list marks everything shown as read
 * Text from the server is set with textContent only.
 */
(function () {
  'use strict';

  var box = document.getElementById('nxUpdates');
  if (!box) return;
  var btn = document.getElementById('nxUpdatesBtn');
  var panel = document.getElementById('nxUpdatesPanel');
  var list = document.getElementById('nxUpdatesList');
  var count = document.getElementById('nxUpdatesCount');
  var empty = document.getElementById('nxUpdatesEmpty');
  var clearBtn = document.getElementById('nxUpdatesClear');
  var POLL_MS = 30000;
  /* The sidebar is position: sticky, which keeps everything in it (even a
     fixed panel) under the page's main column. The panel lives on <body>. */
  document.body.appendChild(panel);
  var newest = null;          // newest id seen by this page; null until the first load
  var data = { items: [], unread: 0, newest: 0 };
  var timer = null;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function ago(iso) {
    if (!iso) return '';
    var s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    if (s < 60) return 'just now';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    if (s < 86400) return Math.round(s / 3600) + ' h ago';
    return new Date(iso).toLocaleDateString([], { day: 'numeric', month: 'short' });
  }
  function dot(tone) {
    var d = el('span', 'nx-dot nx-dot--' + (tone || 'info'));
    d.setAttribute('aria-hidden', 'true');
    return d;
  }

  function render() {
    list.textContent = '';
    data.items.forEach(function (it) {
      var li = el('li');
      /* Only links inside this site ("/..."), never "javascript:" or another host */
      var link = typeof it.link === 'string' && /^\/(?![\/\\])/.test(it.link) ? it.link : null;
      var row = el(link ? 'a' : 'div', 'nx-updates__item' + (it.unread ? ' is-unread' : ''));
      if (link) row.href = link;
      row.appendChild(dot(it.tone));
      var body = el('span', null, it.text);
      body.appendChild(el('small', null, ago(it.at)));
      row.appendChild(body);
      li.appendChild(row);
      list.appendChild(li);
    });
    empty.hidden = data.items.length > 0;
    clearBtn.hidden = !data.items.length;
    count.hidden = !data.unread;
    count.textContent = data.unread > 9 ? '9+' : String(data.unread);
    btn.setAttribute('aria-label', 'Updates' + (data.unread ? ', ' + data.unread + ' unread' : ''));
  }

  /* A small popup in the corner for something new */
  function pop(it) {
    var p = el('div', 'nx-pop');
    p.setAttribute('role', 'status');
    p.appendChild(dot(it.tone));
    p.appendChild(el('span', null, it.text));
    /* Beside the Updates button, as if it came from there; on a phone (sidebar
       hidden) the bottom-left corner */
    var r = btn.getBoundingClientRect();
    if (r.width && r.right > 0) {
      p.style.left = (r.right + 12) + 'px';
      p.style.bottom = Math.max(8, window.innerHeight - r.bottom) + 'px';
    }
    document.body.appendChild(p);
    setTimeout(function () {
      p.classList.add('is-leaving');
      setTimeout(function () { p.remove(); }, 250);
    }, 5000);
  }

  function load() {
    clearTimeout(timer);
    fetch(box.getAttribute('data-feed'), { headers: { 'X-Requested-With': 'XMLHttpRequest' }, cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (d) {
        var fresh = newest === null ? [] : d.items.filter(function (it) { return it.id > newest && it.unread; });
        data = d;
        newest = Math.max(newest || 0, d.newest || 0);
        render();
        if (fresh.length) {
          var top = fresh[0];
          pop(fresh.length > 1 ? { tone: top.tone, text: top.text + '  (+' + (fresh.length - 1) + ' more)' } : top);
        }
      })
      .catch(function () { /* try again next time */ })
      .then(function () { if (!document.hidden) timer = setTimeout(load, POLL_MS); });
  }

  function markSeen() {
    if (!data.unread) return;
    fetch(box.getAttribute('data-seen'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ upto: data.newest })
    }).catch(function () {});
    data.unread = 0;
    count.hidden = true;
  }

  function open(show) {
    panel.hidden = !show;
    btn.setAttribute('aria-expanded', String(show));
    if (show) {
      var r = btn.getBoundingClientRect();
      panel.style.left = Math.max(8, r.left) + 'px';
      panel.style.bottom = Math.max(8, window.innerHeight - r.top + 8) + 'px';
      render();
      markSeen();
    } else {
      data.items.forEach(function (it) { it.unread = false; });
    }
  }

  clearBtn.addEventListener('click', function (e) {
    e.stopPropagation();
    fetch(box.getAttribute('data-clear'), {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' }, body: '{}'
    }).then(function (r) {
      if (!r.ok) return;
      data = { items: [], unread: 0, newest: data.newest };
      render();
    }).catch(function () {});
  });

  btn.addEventListener('click', function (e) { e.stopPropagation(); open(panel.hidden); });
  document.addEventListener('click', function (e) {
    if (!panel.hidden && !box.contains(e.target) && !panel.contains(e.target)) open(false);
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !panel.hidden) { open(false); btn.focus(); } });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) load(); else clearTimeout(timer); });

  load();
})();
