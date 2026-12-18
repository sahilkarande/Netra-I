/*
 * Every flag and browser event of one attempt (services/attempt_events.py),
 * shared by the analytics review dialog and the live console.
 *
 *   NetraEvents.render(container, data, { onDelete(event, figure, button) })
 *
 * data is the /api/proctor/status reply: counts[], events[], tab_switches.
 * Text from the server is set with textContent only.
 */
(function (global) {
  'use strict';

  var TONES = { identity: 'danger', camera: 'warning', audio: 'warning', device: 'danger',
                browser: 'warning', staff: 'accent', note: 'neutral', other: 'warning' };
  var GROUPS = { identity: 'Identity', camera: 'Camera', audio: 'Microphone', device: 'Devices',
                 browser: 'Browser', staff: 'Staff', note: 'Note', other: 'Other' };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function when(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function render(box, data, opts) {
    opts = opts || {};
    box.textContent = '';
    var events = data.events || [];
    var counts = data.counts || [];

    /* Summary: how many of each kind */
    var sum = el('div', 'nx-events__sum');
    if (counts.length) {
      counts.forEach(function (c) {
        var chip = el('span', 'nx-badge nx-badge--' + (TONES[c.group] || 'warning'));
        chip.appendChild(el('b', 'nx-num', String(c.count)));
        chip.appendChild(document.createTextNode(' ' + c.label));
        sum.appendChild(chip);
      });
    } else {
      sum.appendChild(el('span', 'nx-help', 'No flags for this attempt.'));
    }
    box.appendChild(sum);

    /* Filter: flags only (default) or everything, notes and staff actions too */
    var bar = el('div', 'nx-segmented nx-events__filter');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Show');
    var showAll = false;
    var list = el('ol', 'nx-timeline');
    var empty = el('p', 'nx-help', 'Nothing recorded yet.');
    [['flags', 'Flags'], ['all', 'Everything']].forEach(function (pair) {
      var b = el('button', null, pair[1]);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(pair[0] === 'flags'));
      b.addEventListener('click', function () {
        showAll = pair[0] === 'all';
        bar.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
        draw();
      });
      bar.appendChild(b);
    });
    box.appendChild(bar);
    box.appendChild(list);
    box.appendChild(empty);

    function draw() {
      list.textContent = '';
      var shown = events.filter(function (e) { return showAll || (e.group !== 'note' && e.group !== 'staff'); });
      empty.hidden = shown.length > 0;
      shown.forEach(function (e) {
        var li = el('li', 'nx-timeline__item nx-tone-' + (TONES[e.group] || 'warning'));
        var head = el('div', 'nx-timeline__head');
        head.appendChild(el('b', null, e.label));
        head.appendChild(el('span', 'nx-num nx-help', (GROUPS[e.group] || '') + ' · ' + when(e.at)));
        li.appendChild(head);
        if (e.message) li.appendChild(el('p', 'nx-help', e.message));
        if (e.evidence_url) {
          var fig = el('div', 'nx-evidence');
          var link = el('a'); link.href = e.evidence_url; link.target = '_blank'; link.rel = 'noopener';
          var img = el('img'); img.src = e.evidence_url; img.alt = 'Evidence: ' + e.label; img.loading = 'lazy';
          link.appendChild(img); fig.appendChild(link);
          if (opts.onDelete) {
            var del = el('button', 'nx-btn nx-btn--ghost nx-btn--sm');
            del.type = 'button';
            del.setAttribute('data-nx-confirm', 'Delete image?');
            del.innerHTML = '<i class="bi bi-trash3" aria-hidden="true"></i><span>Delete image</span>';
            del.addEventListener('click', function () { opts.onDelete(e, fig, del); });
            fig.appendChild(del);
          }
          li.appendChild(fig);
        }
        list.appendChild(li);
      });
    }
    draw();
  }

  global.NetraEvents = { render: render };
})(window);
