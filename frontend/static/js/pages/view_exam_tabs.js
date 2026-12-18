/* Faculty exam page tabs. Which tab opens: one named in the address (#tab-paper, or the id of
   something inside a tab such as #bank-title after a form), else the one last used for this
   exam in this browser session (so a form that reloads the page returns to it), else Overview. */
(function () {
  var nav = document.getElementById('examTabs');
  if (!nav) return;
  var tabs = Array.prototype.slice.call(nav.querySelectorAll('[role="tab"]'));
  var KEY = 'netra:examtab:' + nav.getAttribute('data-exam-id');

  function pane(tab) { return document.getElementById(tab.getAttribute('aria-controls')); }

  function show(name, remember) {
    var found = tabs.some(function (t) { return t.getAttribute('data-tab') === name; });
    if (!found) name = 'overview';
    tabs.forEach(function (t) {
      var on = t.getAttribute('data-tab') === name;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      pane(t).hidden = !on;
    });
    if (remember) {
      try { sessionStorage.setItem(KEY, name); } catch (_) {}
      history.replaceState(null, '', '#tab-' + name);
    }
  }

  function fromAddress() {
    var hash = decodeURIComponent(location.hash.slice(1));
    if (!hash) return null;
    if (hash.indexOf('tab-') === 0) return hash.slice(4);
    var target = document.getElementById(hash);
    var holder = target && target.closest('[role="tabpanel"]');
    return holder ? holder.id.replace('pane-', '') : null;
  }

  tabs.forEach(function (t) {
    t.addEventListener('click', function () { show(t.getAttribute('data-tab'), true); });
  });
  nav.addEventListener('keydown', function (e) {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft' && e.key !== 'Home' && e.key !== 'End') return;
    var i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    var n = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1
      : (i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
    tabs[n].focus();
    show(tabs[n].getAttribute('data-tab'), true);
  });

  window.addEventListener('hashchange', function () {
    var name = fromAddress();
    if (name) show(name, false);
  });

  var saved = null;
  try { saved = sessionStorage.getItem(KEY); } catch (_) {}
  var hashTarget = location.hash && location.hash.indexOf('#tab-') !== 0 ? location.hash.slice(1) : null;
  show(fromAddress() || saved || 'overview', false);
  if (hashTarget) {
    var el = document.getElementById(hashTarget);
    if (el) el.scrollIntoView({ block: 'start' });
  }
})();
