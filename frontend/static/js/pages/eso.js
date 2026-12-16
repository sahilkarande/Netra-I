/* ESO page: check and show the chosen key file in each form (same pattern as the import dialog). */
(function () {
  var MAX = 16 * 1024;                     // a key file is about 1 KB
  document.querySelectorAll('form[data-kit-form]').forEach(function (form) {
    var file = form.querySelector('input[type=file]');
    var drop = form.querySelector('.nx-drop');
    var main = drop.querySelector('.nx-drop__main');
    var sub = drop.querySelector('.nx-drop__sub');
    var submit = form.querySelector('button[type=submit]');
    var err = form.querySelector('[data-kit-error]');

    function choose(f) {
      err.textContent = '';
      submit.disabled = true;
      drop.classList.remove('has-file');
      if (!f) return;
      if (f.size > MAX) { err.textContent = 'That is not a security key file (it is over 16 KB).'; return; }
      main.textContent = f.name;
      sub.textContent = Math.max(1, Math.round(f.size / 1024)) + ' KB · click to choose another';
      drop.classList.add('has-file');
      submit.disabled = false;
    }
    file.addEventListener('change', function () { choose(file.files[0]); });
    ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('is-over'); }); });
    ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('is-over'); }); });
    drop.addEventListener('drop', function (e) {
      var f = e.dataTransfer.files && e.dataTransfer.files[0];
      if (!f) return;
      try { file.files = e.dataTransfer.files; } catch (_) {}
      choose(f);
    });
    form.addEventListener('submit', function () {
      submit.disabled = true;
      submit.querySelector('span').textContent = form.getAttribute('data-busy') || 'Working…';
    });
  });
})();
