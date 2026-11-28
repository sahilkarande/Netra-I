/*
 * Exam calculator (take_exam.html, only when the exam allows it).
 *
 * A floating scientific calculator. Expressions are parsed by the small
 * recursive-descent parser below, never by JavaScript eval, so nothing typed here can
 * run as code. Works offline; no libraries.
 *
 *   evaluate('2 + 3 × 4')      → 14
 *   evaluate('sin(30)', {deg}) → 0.5
 *
 * Grammar
 *   expr    = term (('+' | '-') term)*
 *   term    = power (('*' | '/' | 'mod') power)*
 *   unary   = ('-' | '+') unary | power       so -2^2 = -(2^2) = -4
 *   power   = postfix ('^' unary)?            right-associative, 2^-1 works
 *   postfix = primary ('!' | '%')*
 *   primary = number | 'pi' | 'e' | 'ans' | func '(' expr ')' | '(' expr ')'
 */
(function (root) {
  'use strict';

  var FUNCS = {
    sin: 1, cos: 1, tan: 1, asin: 1, acos: 1, atan: 1,
    sqrt: 1, cbrt: 1, log: 1, ln: 1, abs: 1, exp: 1
  };

  function normalise(src) {
    return String(src)
      .replace(/×/g, '*').replace(/÷/g, '/').replace(/−/g, '-')
      .replace(/π/g, ' pi ').replace(/√/g, 'sqrt')
      .toLowerCase();
  }

  function tokenize(src) {
    var s = normalise(src), out = [], i = 0, m;
    while (i < s.length) {
      if (/\s/.test(s[i])) { i++; continue; }
      var rest = s.slice(i);
      if ((m = /^(\d+\.?\d*|\.\d+)(e[+-]?\d+)?/.exec(rest))) {
        out.push({ t: 'num', v: parseFloat(m[0]) }); i += m[0].length; continue;
      }
      if ((m = /^[a-z]+/.exec(rest))) {
        out.push({ t: 'id', v: m[0] }); i += m[0].length; continue;
      }
      if ('+-*/^()!%'.indexOf(s[i]) !== -1) { out.push({ t: 'op', v: s[i] }); i++; continue; }
      throw new Error('Unexpected "' + s[i] + '"');
    }
    return out;
  }

  function factorial(n) {
    if (n < 0 || Math.floor(n) !== n) throw new Error('n! needs a whole number');
    if (n > 170) return Infinity;
    var r = 1;
    for (var k = 2; k <= n; k++) r *= k;
    return r;
  }

  function evaluate(src, opts) {
    opts = opts || {};
    var deg = opts.deg !== false;
    var toRad = function (x) { return deg ? x * Math.PI / 180 : x; };
    var fromRad = function (x) { return deg ? x * 180 / Math.PI : x; };
    var toks = tokenize(src), p = 0;

    function peek() { return toks[p]; }
    function isOp(v) { var t = toks[p]; return t && t.t === 'op' && t.v === v; }
    function isId(v) { var t = toks[p]; return t && t.t === 'id' && t.v === v; }
    function expect(v) {
      if (!isOp(v)) throw new Error('Missing "' + v + '"');
      p++;
    }

    function expr() {
      var v = term();
      while (isOp('+') || isOp('-')) { var o = toks[p++].v; var r = term(); v = o === '+' ? v + r : v - r; }
      return v;
    }
    function term() {
      var v = unary();
      while (isOp('*') || isOp('/') || isId('mod')) {
        var o = toks[p++].v, r = unary();
        if (o === '*') v *= r;
        else if (o === '/') { if (r === 0) throw new Error('Cannot divide by zero'); v /= r; }
        else { if (r === 0) throw new Error('Cannot divide by zero'); v = ((v % r) + r) % r; }
      }
      return v;
    }
    function unary() {
      if (isOp('-')) { p++; return -unary(); }
      if (isOp('+')) { p++; return unary(); }
      return power();
    }
    function power() {
      var b = postfix();
      if (isOp('^')) { p++; return Math.pow(b, unary()); }
      return b;
    }
    function postfix() {
      var v = primary();
      for (;;) {
        if (isOp('!')) { p++; v = factorial(v); }
        else if (isOp('%')) { p++; v = v / 100; }
        else break;
      }
      return v;
    }
    function primary() {
      var t = peek();
      if (!t) throw new Error('Incomplete expression');
      if (t.t === 'num') { p++; return t.v; }
      if (isOp('(')) { p++; var v = expr(); expect(')'); return v; }
      if (t.t === 'id') {
        p++;
        if (t.v === 'pi') return Math.PI;
        if (t.v === 'e') return Math.E;
        if (t.v === 'ans') return Number(opts.ans) || 0;
        if (Object.prototype.hasOwnProperty.call(FUNCS, t.v)) {
          expect('('); var a = expr(); expect(')');
          switch (t.v) {
            case 'sin': return Math.sin(toRad(a));
            case 'cos': return Math.cos(toRad(a));
            case 'tan': return Math.tan(toRad(a));
            case 'asin': return fromRad(Math.asin(a));
            case 'acos': return fromRad(Math.acos(a));
            case 'atan': return fromRad(Math.atan(a));
            case 'sqrt': if (a < 0) throw new Error('No square root of a negative'); return Math.sqrt(a);
            case 'cbrt': return Math.cbrt(a);
            case 'log': return Math.log10(a);
            case 'ln': return Math.log(a);
            case 'abs': return Math.abs(a);
            case 'exp': return Math.exp(a);
          }
        }
        throw new Error('Unknown "' + t.v + '"');
      }
      throw new Error('Unexpected "' + t.v + '"');
    }

    if (!toks.length) return 0;
    var result = expr();
    if (p < toks.length) throw new Error('Unexpected "' + toks[p].v + '"');
    if (!isFinite(result)) throw new Error(isNaN(result) ? 'Not a number' : 'Too large');
    return result;
  }

  /* Tidy floating-point noise: 0.1 + 0.2 shows 0.3, sin(180) shows 0 */
  function format(x) {
    if (Math.abs(x) < 1e-12) return '0';
    var r = parseFloat(x.toPrecision(12));
    var s = String(r);
    return s.length > 16 ? r.toExponential(8) : s;
  }

  var api = { evaluate: evaluate, format: format, tokenize: tokenize };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; return; }
  root.NxCalc = api;

  /* ── Widget ─────────────────────────────────────────────────── */
  var panel = document.getElementById('calc-panel');
  var toggle = document.getElementById('btn-calc');
  if (!panel || !toggle) return;

  var exprEl = panel.querySelector('[data-calc-expr]');
  var outEl = panel.querySelector('[data-calc-out]');
  var degBtn = panel.querySelector('[data-calc-deg]');
  var state = { expr: '', ans: 0, deg: true, justEvaluated: false };

  function render(msg, isError) {
    exprEl.textContent = state.expr || '0';
    outEl.textContent = msg !== undefined ? msg : '';
    outEl.classList.toggle('is-error', !!isError);
    degBtn.textContent = state.deg ? 'DEG' : 'RAD';
    degBtn.setAttribute('aria-pressed', String(state.deg));
  }

  function preview() {
    if (!state.expr) return render('');
    try { render('= ' + format(evaluate(state.expr, { deg: state.deg, ans: state.ans }))); }
    catch (_) { render(''); }
  }

  function insert(text) {
    var startsWithOp = /^[+\-×÷^!%]/.test(text) || text === ' mod ';
    if (state.justEvaluated && !startsWithOp) state.expr = '';
    if (state.justEvaluated && startsWithOp) state.expr = 'Ans';
    state.justEvaluated = false;
    state.expr += text;
    preview();
  }

  function run() {
    if (!state.expr) return;
    try {
      var v = evaluate(state.expr, { deg: state.deg, ans: state.ans });
      state.ans = v;
      var shown = format(v);
      render('= ' + shown);
      exprEl.textContent = state.expr;
      state.expr = shown;
      state.justEvaluated = true;
    } catch (e) { render(e.message, true); }
  }

  function act(key) {
    switch (key) {
      case 'clear': state.expr = ''; state.justEvaluated = false; render(''); return;
      case 'back': state.expr = state.expr.replace(/(asin|acos|atan|sin|cos|tan|sqrt|log|ln|abs)\($|Ans$| mod $|.$/, ''); state.justEvaluated = false; preview(); return;
      case 'eq': run(); return;
      case 'deg': state.deg = !state.deg; preview(); return;
      case 'neg': insert('−('); return;
      case 'sq': insert('^2'); return;
      case 'inv': state.expr = '1÷(' + (state.expr || '0') + ')'; state.justEvaluated = false; preview(); return;
      default: insert(key);
    }
  }

  panel.addEventListener('click', function (e) {
    var b = e.target.closest('[data-k]');
    if (b) { act(b.getAttribute('data-k')); }
  });

  /* Keyboard while the calculator has focus */
  panel.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var k = e.key, map = { '*': '×', '/': '÷', '-': '−' };
    if (/^[0-9.]$/.test(k) || '+()^!%'.indexOf(k) !== -1) { insert(k); }
    else if (map[k]) { insert(map[k]); }
    else if (k === 'Enter' || k === '=') { run(); }
    else if (k === 'Backspace') { act('back'); }
    else if (k === 'Escape') { close(); toggle.focus(); }
    else if (k === 'Delete') { act('clear'); }
    else return;
    e.preventDefault();
    e.stopPropagation();
  });

  function open() {
    panel.hidden = false;
    toggle.setAttribute('aria-expanded', 'true');
    panel.focus();
    render();
    preview();
  }
  function close() {
    panel.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
  }
  toggle.addEventListener('click', function () { if (panel.hidden) open(); else close(); });
  panel.querySelector('[data-calc-close]').addEventListener('click', close);

  /* Drag by the header; stays inside the window */
  var head = panel.querySelector('.calc-head');
  head.addEventListener('pointerdown', function (e) {
    if (e.target.closest('button')) return;
    var rect = panel.getBoundingClientRect(), dx = e.clientX - rect.left, dy = e.clientY - rect.top;
    head.setPointerCapture(e.pointerId);
    function move(ev) {
      var x = Math.max(0, Math.min(window.innerWidth - rect.width, ev.clientX - dx));
      var y = Math.max(0, Math.min(window.innerHeight - rect.height, ev.clientY - dy));
      panel.style.left = x + 'px'; panel.style.top = y + 'px';
      panel.style.right = 'auto'; panel.style.bottom = 'auto';
    }
    function up() { head.removeEventListener('pointermove', move); head.removeEventListener('pointerup', up); }
    head.addEventListener('pointermove', move);
    head.addEventListener('pointerup', up);
  });

  render();
})(typeof window !== 'undefined' ? window : this);
