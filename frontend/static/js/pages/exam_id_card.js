/*
 * ID card at the start of the exam (pre-exam check, column 3).
 * The student holds their college ID card next to their face; after a short
 * countdown one picture is taken from the camera already running for the
 * check and sent to the server (services/id_card.py), which reads the PRN
 * and name and compares the photo on the card with the face beside it.
 *
 * It never stops the exam: Proceed waits only until the card has been shown
 * once. Anything not clearly matched goes to the invigilator (live console).
 */
(function () {
  'use strict';

  var item = document.getElementById('sci-idcard');
  if (!item) return;
  var URL_ = item.getAttribute('data-url');
  var status = item.getAttribute('data-status') || '';
  var triesLeft = parseInt(item.getAttribute('data-tries-left'), 10) || 0;
  var btn = document.getElementById('idCardBtn');
  var desc = document.getElementById('sci-idcard-desc');
  var st = document.getElementById('sci-idcard-st');
  var done = status === 'verified' || status === 'approved' || status === 'review' || !triesLeft;

  function icon(name, tone) {
    st.innerHTML = '';
    var i = document.createElement('i');
    i.className = 'bi bi-' + name + (tone ? ' sc-idcard-' + tone : '');
    st.appendChild(i);
  }
  function show(stateText, tone) {
    desc.textContent = stateText;
    if (tone === 'ok') icon('check-circle-fill', 'ok');
    else if (tone === 'warn') icon('hourglass-split', 'warn');
    else icon('dash-circle');
  }
  function settle() {
    if (status === 'verified' || status === 'approved') {
      show('ID card checked', 'ok');
      btn.hidden = true;
    } else if (status === 'review' || status === 'rejected') {
      show('Your invigilator will check your card' + (triesLeft ? '. You can also try once more.' : '.'), 'warn');
      btn.hidden = !triesLeft;
      btn.lastChild.textContent = ' Try again';
    }
    if (typeof scUnblock === 'function') scUnblock('id_card');
  }

  if (done) settle();
  else if (typeof scBlock === 'function') {
    /* the check page builds its gate after this script runs: wait a moment */
    setTimeout(function () { if (!done) scBlock('id_card', 'Show your ID card to proceed'); }, 0);
  }

  /* ── The panel: top middle, under the webcam ── */
  var panel = null, video = null, timer = null;
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }
  function build() {
    panel = el('div', 'idcard-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-label', 'Show your ID card');
    var head = el('div', 'idcard-panel__head');
    head.appendChild(el('small', null, 'ID card'));
    var title = el('b', 'idcard-panel__title', 'Hold your ID card next to your face');
    head.appendChild(title);
    panel.appendChild(head);
    var stage = el('div', 'idcard-panel__stage');
    video = el('video');
    video.muted = true; video.playsInline = true; video.autoplay = true;
    stage.appendChild(video);
    var frame = el('div', 'idcard-panel__frame');
    frame.setAttribute('aria-hidden', 'true');
    stage.appendChild(frame);
    var count = el('div', 'idcard-panel__count');
    count.setAttribute('aria-live', 'assertive');
    stage.appendChild(count);
    panel.appendChild(stage);
    var tips = el('ul', 'idcard-panel__tips');
    ['Photo side towards the camera, next to your face, both clearly visible',
     'Close enough that the PRN is easy to read, held still',
     'No glare: tilt it slightly away from a light'].forEach(function (t) { tips.appendChild(el('li', null, t)); });
    panel.appendChild(tips);
    var row = el('div', 'idcard-panel__row');
    var cancel = el('button', 'idcard-panel__cancel', 'Cancel');
    cancel.type = 'button';
    var take = el('button', 'idcard-panel__take', 'Take the picture');
    take.type = 'button';
    row.appendChild(cancel); row.appendChild(take);
    panel.appendChild(row);
    document.body.appendChild(panel);
    cancel.addEventListener('click', close);
    take.addEventListener('click', function () { countdown(count, title, take); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && panel && !panel.hidden) close(); });
  }
  function open() {
    var source = document.getElementById('calib-video');
    var stream = source && source.srcObject;
    if (!stream) {
      show('The camera is needed for this. Fix the camera first.', 'warn');
      return;
    }
    if (!panel) build();
    panel.hidden = false;
    document.body.classList.add('nx-face-scanning');
    video.srcObject = stream;
    video.play().catch(function () {});
    panel.querySelector('.idcard-panel__take').focus();
  }
  function close() {
    clearInterval(timer);
    if (!panel) return;
    panel.hidden = true;
    document.body.classList.remove('nx-face-scanning');
    video.srcObject = null;
    btn.focus();
  }
  function countdown(count, title, take) {
    take.disabled = true;
    var n = 3;
    count.textContent = n;
    title.textContent = 'Hold it still';
    clearInterval(timer);
    timer = setInterval(function () {
      n -= 1;
      if (n > 0) { count.textContent = n; return; }
      clearInterval(timer);
      count.textContent = '';
      capture(title, take);
    }, 1000);
  }
  function capture(title, take) {
    var w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) { title.textContent = 'The camera is not ready. Try again.'; take.disabled = false; return; }
    var c = document.createElement('canvas');
    c.width = w; c.height = h;
    c.getContext('2d').drawImage(video, 0, 0, w, h);
    title.textContent = 'Reading your card…';
    fetch(URL_, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ image: c.toDataURL('image/jpeg', 0.9) })
    }).then(function (r) { return r.json(); }).then(function (d) {
      take.disabled = false;
      if (!d.success) { title.textContent = d.error || 'That did not work. Try again.'; return; }
      status = d.status;
      triesLeft = d.tries_left;
      done = true;
      if (d.status === 'verified') {
        title.textContent = 'ID card checked. Thank you.';
        setTimeout(close, 1200);
      } else {
        title.textContent = 'Your invigilator will check your card.';
        setTimeout(close, 2200);
      }
      settle();
    }).catch(function () {
      take.disabled = false;
      title.textContent = 'No connection to the server. Try again.';
    });
  }
  btn.addEventListener('click', open);
})();
