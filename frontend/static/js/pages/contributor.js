/* Contributor question bank (docs/security/STEP8_PLAN.md): show chosen images before they are
   sealed, and check the import files' size and type before upload (the server checks again). */
(function () {
  var IMAGE_MAX = 5 * 1024 * 1024;

  document.querySelectorAll('[data-image-pick]').forEach(function (box) {
    var input = box.querySelector('input[type=file]');
    var label = box.querySelector('label');
    var name = label.querySelector('span');
    var thumb = box.querySelector('img');
    var clear = box.querySelector('button');
    var url = null;

    function reset() {
      if (url) { URL.revokeObjectURL(url); url = null; }
      input.value = '';
      name.textContent = 'Add an image';
      label.classList.remove('has-file');
      thumb.hidden = true;
      thumb.removeAttribute('src');
      clear.hidden = true;
    }
    input.addEventListener('change', function () {
      var f = input.files[0];
      if (!f) { reset(); return; }
      if (f.size > IMAGE_MAX || !/^image\/(png|jpeg|webp|gif)$/.test(f.type)) {
        reset();
        name.textContent = 'Use PNG, JPEG, WebP or GIF up to 5 MB';
        return;
      }
      if (url) URL.revokeObjectURL(url);
      url = URL.createObjectURL(f);
      thumb.src = url;
      thumb.hidden = false;
      name.textContent = f.name;
      label.classList.add('has-file');
      clear.hidden = false;
    });
    clear.addEventListener('click', function () { reset(); input.focus(); });
  });

  document.querySelectorAll('form[data-import-form]').forEach(function (form) {
    var submit = form.querySelector('button[type=submit]');
    var err = form.querySelector('[data-import-error]');
    var question = form.querySelector('input[name=file]');
    var inputs = form.querySelectorAll('input[type=file]');

    function check() {
      var problem = '';
      inputs.forEach(function (input) {
        var f = input.files[0];
        var drop = form.querySelector('label[for="' + input.id + '"]');
        var main = drop.querySelector('.nx-drop__main');
        var sub = drop.querySelector('.nx-drop__sub');
        if (!drop.dataset.main) { drop.dataset.main = main.textContent; drop.dataset.sub = sub.textContent; }
        drop.classList.toggle('has-file', !!f);
        main.textContent = f ? f.name : drop.dataset.main;
        sub.textContent = f ? Math.max(1, Math.round(f.size / 1024)) + ' KB · click to choose another' : drop.dataset.sub;
        if (f && f.size > Number(input.dataset.max)) {
          problem = f.name + ' is too large (up to ' + Math.round(Number(input.dataset.max) / 1048576) + ' MB).';
        }
      });
      err.textContent = problem;
      submit.disabled = !question.files[0] || !!problem;
    }
    inputs.forEach(function (input) {
      input.addEventListener('change', check);
      var drop = form.querySelector('label[for="' + input.id + '"]');
      ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('is-over'); }); });
      ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('is-over'); }); });
      drop.addEventListener('drop', function (e) {
        if (!e.dataTransfer.files || !e.dataTransfer.files[0]) return;
        try { input.files = e.dataTransfer.files; } catch (_) {}
        check();
      });
    });
    form.addEventListener('submit', function () {
      submit.disabled = true;
      submit.querySelector('span').textContent = submit.getAttribute('data-busy') || 'Working…';
    });
  });
})();
