/*
 * SQL questions, shared by the teacher's editor and the exam page.
 *   NetraSql.table(columns, rows, opts)  -> <div> with a small result table
 *   NetraSql.tables(list)                -> the tables of a test case (name, columns, rows)
 *   NetraSql.compare(expected, got, opts)-> {ok, message}   (mirrors sql_judge.compare,
 *                                           for the Run button's hint only; marks are
 *                                           always decided on the server)
 * Every value is set with textContent.
 */
(function () {
  'use strict';

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function show(v) {
    if (v === null || v === undefined) return 'NULL';
    if (v instanceof Uint8Array) return '0x' + Array.prototype.map.call(v.slice(0, 64), function (b) {
      return ('0' + b.toString(16)).slice(-2); }).join('');
    return String(v);
  }

  function table(columns, rows, opts) {
    opts = opts || {};
    var wrap = el('div', 'nx-sqlt');
    if (opts.caption) wrap.appendChild(el('div', 'nx-sqlt__cap', opts.caption));
    var scroll = el('div', 'nx-sqlt__scroll');
    var t = el('table', 'nx-sqlt__table');
    var thead = el('thead'), tr = el('tr');
    (columns || []).forEach(function (c) {
      var th = el('th');
      th.appendChild(document.createTextNode(typeof c === 'string' ? c : c.name));
      if (c && c.type) th.appendChild(el('small', null, c.type));
      tr.appendChild(th);
    });
    thead.appendChild(tr); t.appendChild(thead);
    var tbody = el('tbody');
    var limit = opts.limit || 50;
    (rows || []).slice(0, limit).forEach(function (r) {
      var row = el('tr');
      r.forEach(function (v) {
        var td = el('td', v === null || v === undefined ? 'is-null' : null, show(v));
        row.appendChild(td);
      });
      tbody.appendChild(row);
    });
    if (!rows || !rows.length) {
      var empty = el('tr'), td = el('td', 'is-empty', 'No rows');
      td.colSpan = Math.max(1, (columns || []).length);
      empty.appendChild(td); tbody.appendChild(empty);
    }
    t.appendChild(tbody);
    scroll.appendChild(t);
    wrap.appendChild(scroll);
    var total = opts.total !== undefined ? opts.total : (rows || []).length;
    var note = total + ' row' + (total === 1 ? '' : 's');
    if ((rows || []).length > limit || opts.truncated || total > (rows || []).length) note += ', first ' + Math.min(limit, (rows || []).length) + ' shown';
    wrap.appendChild(el('div', 'nx-sqlt__foot', note));
    return wrap;
  }

  function tables(list) {
    var box = el('div', 'nx-sqlt-list');
    (list || []).forEach(function (t) {
      box.appendChild(table(t.columns, t.rows, { caption: t.name, total: t.count }));
    });
    return box;
  }

  /* ── compare (same rules as the server) ── */
  function key(v, ignoreCase) {
    if (v === null || v === undefined) return '0:';
    if (typeof v === 'number') return '1:' + (Math.round(v * 1e6) / 1e6 + 0);
    if (v instanceof Uint8Array) return '2:' + show(v);
    var s = String(v);
    return '2:' + (ignoreCase ? s.toLowerCase() : s);
  }
  function rowKey(r, ic) { return r.map(function (v) { return key(v, ic); }).join('\u0001'); }
  function counts(keys) {
    var m = {};
    keys.forEach(function (k) { m[k] = (m[k] || 0) + 1; });
    return m;
  }
  function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

  function compareTables(want, have, opts) {
    var wc = want.columns || [], hc = have.columns || [];
    if (wc.length !== hc.length) return { ok: false, message: 'Expected ' + plural(wc.length, 'column') + ', your query returned ' + hc.length + '.' };
    if (opts.names_matter && wc.map(function (c) { return String(c).toLowerCase(); }).join() !== hc.map(function (c) { return String(c).toLowerCase(); }).join())
      return { ok: false, message: 'The column names differ: expected ' + wc.join(', ') + '.' };
    var wr = want.rows || [], hr = have.rows || [];
    if (wr.length !== hr.length) return { ok: false, message: 'Expected ' + plural(wr.length, 'row') + ', your query returned ' + hr.length + '.' };
    var wk = wr.map(function (r) { return rowKey(r, opts.ignore_case); });
    var hk = hr.map(function (r) { return rowKey(r, opts.ignore_case); });
    var a = counts(wk), b = counts(hk);
    for (var k in a) {
      if ((b[k] || 0) < a[k]) {
        var r = wr[wk.indexOf(k)];
        return { ok: false, message: 'Some rows are different, for example (' + r.map(show).join(', ') + ') is missing.' };
      }
    }
    if (opts.order_matters && wk.join('\u0002') !== hk.join('\u0002')) return { ok: false, message: 'The right rows, but in the wrong order.' };
    return { ok: true, message: 'Your result matches the expected result.' };
  }

  function compare(expected, got, opts) {
    opts = opts || {};
    if (!got.ok) return { ok: false, message: got.error || 'The query failed.' };
    if (opts.mode === 'modify') {
      var names = Object.keys(expected.tables || {});
      for (var i = 0; i < names.length; i++) {
        var have = (got.tables || {})[names[i]];
        if (!have) return { ok: false, message: 'Table ' + names[i] + ' is missing.' };
        var res = compareTables(expected.tables[names[i]], have, { ignore_case: opts.ignore_case });
        if (!res.ok) return { ok: false, message: 'Table ' + names[i] + ': ' + res.message };
      }
      return { ok: true, message: 'The tables match the expected result.' };
    }
    return compareTables(expected, got, opts);
  }

  window.NetraSql = { table: table, tables: tables, compare: compare, el: el };
})();
