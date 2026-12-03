/*
 * Home page (index.html)
 *   The exam hall picture comes alive: students write (a bar fills along each
 *   desk) and submit, now and then the AI flags a moment, and the
 *   invigilator reviews it. Hover a desk to see who and what; click a
 *   flagged desk to review it yourself. When everyone has submitted, a new
 *   exam starts. The hall tilts gently toward the pointer.
 *   Sections ease in as they scroll into view.
 * Everything pauses off screen; with reduced motion the picture stays still.
 * It is an illustration, not data.
 */
(function () {
  'use strict';

  var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ── Sections ease in ─────────────────────────────────────── */
  var reveals = document.querySelectorAll('.nx-reveal');
  if (!still && 'IntersectionObserver' in window && reveals.length) {
    document.documentElement.classList.add('js-reveal');
    var ro = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add('is-in'); ro.unobserve(e.target); }
      });
    }, { threshold: 0.12 });
    reveals.forEach(function (el) { ro.observe(el); });
  }

  var hall = document.getElementById('hall');
  if (!hall) return;
  var grid = document.getElementById('hallGrid');
  var tip = document.getElementById('hallTip');
  var feed = document.getElementById('hallFeed');
  var clock = document.getElementById('hallClock');
  var counts = { writing: document.getElementById('hallWriting'), done: document.getElementById('hallDone'),
                 flag: document.getElementById('hallFlags') };
  var room = hall.querySelector('.nx-hall__room');

  var ICON = { writing: '', done: 'bi-check2', ok: 'bi-check2-circle', you: '' };
  var STATE_TEXT = { writing: 'Writing', done: 'Submitted', flag: 'Flagged: needs a look', ok: 'Reviewed, no issue', you: 'You' };
  /* The violations Netra-I detects, from the chips under the hall:
     {key, icon, label, count, chip}. What the feed says for each: */
  var SAYS = {
    multiple_faces: 'multiple faces in view', tab_switch: 'switched tabs', multi_port: 'external device plugged in (multi port)',
    second_screen: 'second screen connected', phone: 'phone in view', voice: 'talking picked up',
    no_face: 'face not visible', identity: 'a different person at the camera', looking_away: 'looked away for a while',
    devtools: 'developer tools opened', copy_paste: 'tried to copy or paste'
  };
  var kinds = Array.prototype.map.call(document.querySelectorAll('#hallKinds li'), function (li) {
    return { key: li.getAttribute('data-kind'), icon: li.getAttribute('data-icon'), label: li.getAttribute('data-label'),
             chip: li, count: parseInt(li.querySelector('b').textContent, 10) || 0 };
  });
  var kindOf = {};
  kinds.forEach(function (k) {
    kindOf[k.key] = k;
    if (k.chip.classList.contains('is-hit')) k.fade = setTimeout(function () { k.chip.classList.remove('is-hit'); }, 9000);
  });
  var lastKind = null;
  function pickKind() {
    /* every kind gets its turn before any repeats, so the whole list shows up */
    var least = Math.min.apply(null, kinds.map(function (k) { return k.count; }));
    var pool = kinds.filter(function (k) { return k.count === least && k.key !== lastKind; });
    if (!pool.length) pool = kinds;
    var k = pool[Math.floor(Math.random() * pool.length)];
    lastKind = k.key;
    return k;
  }
  function caught(k) {
    k.count++;
    k.chip.querySelector('b').textContent = String(k.count);
    k.chip.classList.add('is-hit');
    k.chip.classList.remove('is-now'); void k.chip.offsetWidth; k.chip.classList.add('is-now');
    /* lit while it is news; the count stays */
    clearTimeout(k.fade);
    k.fade = setTimeout(function () { k.chip.classList.remove('is-hit', 'is-now'); }, 9000);
  }
  var NAMES = ['Aarav', 'Diya', 'Kabir', 'Meera', 'Rohan', 'Isha', 'Vihaan', 'Ananya', 'Arjun', 'Sara',
               'Kunal', 'Nisha', 'Dev', 'Pooja', 'Yash', 'Riya', 'Aditya', 'Tara', 'Neel', 'Zoya',
               'Om', 'Kiara', 'Ishaan', 'Mira', 'Vivaan', 'Anika', 'Reyansh', 'Siya', 'Atharv', 'Leela'];

  var desks = Array.prototype.map.call(grid.querySelectorAll('.nx-hall__desk'), function (el, i) {
    var state = el.classList.contains('is-flag') ? 'flag' : el.classList.contains('is-done') ? 'done'
      : el.classList.contains('is-you') ? 'you' : 'writing';
    return { el: el, i: i, seat: el.getAttribute('data-seat'), name: NAMES[i % NAMES.length], state: state,
             p: parseFloat(el.style.getPropertyValue('--p')) || 0, kind: state === 'flag' ? kindOf[el.getAttribute('data-kind')] : null,
             flaggedAt: state === 'flag' ? Date.now() : 0 };
  });

  function set(d, state, kind) {
    d.state = state;
    if (state === 'flag') d.kind = kind;
    d.el.className = 'nx-hall__desk' + (state === 'writing' ? '' : ' is-' + state);
    var badge = d.el.querySelector('.nx-hall__badge');
    badge.className = 'nx-hall__badge bi ' + (state === 'flag' && kind ? 'bi-' + kind.icon : (ICON[state] || ''));
    if (state !== 'writing') {
      d.el.classList.add('is-pop');
      setTimeout(function () { d.el.classList.remove('is-pop'); }, 450);
    }
    d.el.style.setProperty('--p', d.p.toFixed(3));
  }

  function say(text, tone) {
    var li = document.createElement('li');
    var dot = document.createElement('span');
    dot.className = 'nx-hall__dot is-' + tone;
    li.appendChild(dot);
    li.appendChild(document.createTextNode(text));
    feed.insertBefore(li, feed.firstChild);
    while (feed.children.length > 3) feed.removeChild(feed.lastChild);
  }

  var shown = {};
  function bump(key, n) {
    var el = counts[key];
    if (shown[key] === n) return;
    shown[key] = n;
    el.textContent = String(n);
    el.classList.remove('is-bump'); void el.offsetWidth; el.classList.add('is-bump');
  }
  function tally() {
    var c = { writing: 0, done: 0, flag: 0 };
    desks.forEach(function (d) {
      if (d.state === 'writing' || d.state === 'you' || d.state === 'ok') c.writing++;
      else if (d.state === 'done') c.done++;
      else if (d.state === 'flag') c.flag++;
    });
    bump('writing', c.writing); bump('done', c.done); bump('flag', c.flag);
    return c;
  }

  function review(d, byYou) {
    if (d.state !== 'flag') return;
    set(d, 'ok');
    say(d.seat + ' · ' + (d.kind ? d.kind.label.toLowerCase() + ' ' : '') + 'reviewed' + (byYou ? ' by you' : '') + ', no issue', 'ok');
    tally();
  }

  /* ── The hall at work ─────────────────────────────────────── */
  var started = Date.now();
  var running = false, timer = null, restarting = false;

  function newExam() {
    started = Date.now();
    desks.forEach(function (d, k) {
      d.p = Math.random() * 0.15;
      setTimeout(function () { set(d, d.i === 17 ? 'you' : 'writing'); }, k * 35);
    });
    say('A new exam has started', 'ok');
    setTimeout(tally, desks.length * 35 + 50);
  }

  function tick() {
    var now = Date.now();
    var active = desks.filter(function (d) { return d.state === 'writing' || d.state === 'ok' || d.state === 'you'; });

    active.forEach(function (d) {
      d.p = Math.min(1, d.p + Math.random() * 0.07);
      d.el.style.setProperty('--p', d.p.toFixed(3));
      if (d.p >= 1 && d.state !== 'you' && Math.random() < 0.5) {
        set(d, 'done');
        say(d.seat + ' · ' + d.name + ' submitted', 'done');
      }
    });

    /* now and then the AI flags a moment (never more than two waiting) */
    var waiting = desks.filter(function (d) { return d.state === 'flag'; });
    var writers = active.filter(function (d) { return d.state === 'writing'; });
    if (waiting.length < 2 && writers.length && Math.random() < 0.24) {
      var d = writers[Math.floor(Math.random() * writers.length)];
      var k = pickKind();
      set(d, 'flag', k);
      d.flaggedAt = now;
      caught(k);
      say(d.seat + ' · ' + d.name + ': ' + SAYS[k.key], 'flag');
    }
    /* the invigilator gets to each flag within a few seconds */
    waiting.forEach(function (d) { if (now - d.flaggedAt > 6000 + Math.random() * 3000) review(d); });

    /* everyone but you done: the paper ends and a new one starts */
    var c = tally();
    if (c.writing <= 1 && c.flag === 0 && !restarting) {
      restarting = true;
      var you = desks[17];
      if (you.state === 'you') { set(you, 'done'); say(you.seat + ' · you submitted', 'done'); tally(); }
      setTimeout(function () { restarting = false; newExam(); }, 2500);
    }

    var s = Math.floor((now - started) / 1000);
    clock.textContent = String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  }

  function start() {
    if (running || still) return;
    running = true;
    timer = setInterval(tick, 1100);
  }
  function stop() { running = false; clearInterval(timer); }

  if (!still) {
    if ('IntersectionObserver' in window) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { if (e.isIntersecting && !document.hidden) start(); else stop(); });
      }, { threshold: 0.2 }).observe(hall);
    } else {
      start();
    }
    document.addEventListener('visibilitychange', function () { if (document.hidden) stop(); });
  }

  /* the scan line travels the full height of the room */
  function sizeScan() { room.style.setProperty('--room-h', room.offsetHeight + 'px'); }
  sizeScan();
  window.addEventListener('resize', sizeScan);

  /* ── Pointer: light, tilt, details, review ────────────────── */
  var fine = window.matchMedia && window.matchMedia('(pointer: fine)').matches;
  if (fine) {
    hall.addEventListener('pointermove', function (e) {
      var r = hall.getBoundingClientRect();
      var x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
      hall.style.setProperty('--mx', (x * 100).toFixed(1) + '%');
      hall.style.setProperty('--my', (y * 100).toFixed(1) + '%');
      if (!still) {
        hall.style.setProperty('--ry', ((x - 0.5) * 5).toFixed(2) + 'deg');
        hall.style.setProperty('--rx', ((0.5 - y) * 4).toFixed(2) + 'deg');
      }
    });
    hall.addEventListener('pointerleave', function () {
      hall.style.setProperty('--rx', '0deg');
      hall.style.setProperty('--ry', '0deg');
      tip.hidden = true;
    });
  }

  function deskOf(target) {
    var el = target.closest && target.closest('.nx-hall__desk');
    return el ? desks[Array.prototype.indexOf.call(grid.children, el)] : null;
  }
  grid.addEventListener('pointerover', function (e) {
    var d = deskOf(e.target);
    if (!d) { tip.hidden = true; return; }
    tip.textContent = '';
    var b = document.createElement('b');
    b.textContent = d.seat;
    tip.appendChild(b);
    var text = d.state === 'you' ? 'You · ' + Math.round(d.p * 100) + '% answered'
      : d.name + ' · ' + (d.state === 'flag' ? (d.kind ? d.kind.label : 'Flagged') + ' (click to review)'
      : d.state === 'writing' ? Math.round(d.p * 100) + '% answered' : STATE_TEXT[d.state]);
    tip.appendChild(document.createTextNode(text));
    var r = d.el.getBoundingClientRect(), rr = room.getBoundingClientRect();
    tip.style.left = (r.left - rr.left + r.width / 2) + 'px';
    tip.style.top = (r.top - rr.top) + 'px';
    tip.hidden = false;
  });
  grid.addEventListener('pointerleave', function () { tip.hidden = true; });
  grid.addEventListener('click', function (e) {
    var d = deskOf(e.target);
    if (d && d.state === 'flag') { review(d, true); tip.hidden = true; }
  });

  tally();
})();
