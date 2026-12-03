/*
 * Runs a student's SQL in the browser (Web Worker + sql.js, SQLite compiled
 * to WebAssembly), on the sample rows only. Same steps as the server's
 * checker (sql_judge.execute_job): a fresh database, the tables, the sample
 * rows, then the query. The page stops this worker if a query runs too long.
 *
 * In:  {id, base, setup: [sql...], sql, mode, check_tables}
 * Out: {id, ok, columns, rows, error} or {id, ok, tables: {name: {columns, rows}}}
 */
/* global initSqlJs */
'use strict';

var SQL = null;
var MAX_ROWS = 2000;

function load(base) {
  if (SQL) return Promise.resolve(SQL);
  importScripts(base + 'sql-wasm.js');
  return initSqlJs({ locateFile: function (f) { return base + f; } }).then(function (s) { SQL = s; return s; });
}

function rowsOf(stmt) {
  var columns = stmt.getColumnNames(), rows = [], truncated = false;
  while (stmt.step()) {
    if (rows.length >= MAX_ROWS) { truncated = true; break; }
    rows.push(stmt.get());
  }
  return { columns: columns, rows: rows, truncated: truncated };
}

function friendly(message, mode) {
  message = String(message || 'The query failed.');
  return message;
}

function tableNames(db) {
  var res = db.exec("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid");
  return res.length ? res[0].values.map(function (r) { return r[0]; }) : [];
}

function run(req) {
  var db = new SQL.Database();
  try {
    try {
      (req.setup || []).forEach(function (s) { if (s) db.exec(s); });
    } catch (e) {
      return { ok: false, error: 'The tables could not be built: ' + e.message };
    }
    var sql = String(req.sql || '').trim();
    if (!sql) return { ok: false, error: 'Write a query first.' };

    if (req.mode === 'modify') {
      var first = sql.replace(/^(\s|--[^\n]*\n|\/\*[\s\S]*?\*\/)+/, '').split(/\s+/)[0].toUpperCase();
      if (['INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'WITH'].indexOf(first) < 0)
        return { ok: false, error: 'Only INSERT, UPDATE and DELETE on the existing tables are allowed in this question.' };
      try { db.exec(sql); } catch (e) { return { ok: false, error: friendly(e.message, 'modify') }; }
      var tables = {};
      (req.check_tables && req.check_tables.length ? req.check_tables : tableNames(db)).forEach(function (name) {
        var st;
        try {
          st = db.prepare('SELECT * FROM "' + String(name).replace(/"/g, '""') + '"');
          tables[name] = rowsOf(st);
        } catch (e) {
          tables[name] = { columns: [], rows: [], error: 'Table ' + name + ' is missing.' };
        } finally { if (st) st.free(); }
      });
      return { ok: true, tables: tables };
    }

    /* select: exactly one statement, and it must read only */
    var statements = [], texts = [];
    try {
      var it = db.iterateStatements(sql);
      for (var s of it) {
        statements.push(s); texts.push(s.getSQL());     /* read now: not available once the loop ends */
        if (statements.length > 1) break;
      }
    } catch (e) {
      statements.forEach(function (x) { x.free(); });
      return { ok: false, error: friendly(e.message, 'select') };
    }
    if (statements.length !== 1) {
      statements.forEach(function (x) { x.free(); });
      return { ok: false, error: statements.length ? 'Write one query only (a single SELECT).' : 'Write a query first.' };
    }
    /* The iterator's statement is not usable once the loop has ended: free it
       and prepare the one statement again */
    statements.forEach(function (x) { try { x.free(); } catch (e) { /* already freed */ } });
    var stmt = null;
    try {
      var verb = String(texts[0] || '').replace(/^(\s|--[^\n]*\n|\/\*[\s\S]*?\*\/)+/, '').split(/[\s(]+/)[0].toUpperCase();
      if (['SELECT', 'WITH', 'VALUES'].indexOf(verb) < 0)
        return { ok: false, error: 'Only SELECT queries are allowed in this question.' };
      stmt = db.prepare(texts[0]);
      var out = rowsOf(stmt);
      if (!out.columns.length) return { ok: false, error: 'The query returned no table. Write a SELECT.' };
      out.ok = true;
      return out;
    } catch (e) {
      return { ok: false, error: friendly(e.message, 'select') };
    } finally { if (stmt) stmt.free(); }
  } finally {
    db.close();
  }
}

self.onmessage = function (ev) {
  var req = ev.data || {};
  load(req.base).then(function () {
    var res;
    try { res = run(req); } catch (e) { res = { ok: false, error: String(e && e.message || e) }; }
    res.id = req.id;
    self.postMessage(res);
  }).catch(function () {
    self.postMessage({ id: req.id, ok: false, unavailable: true, error: 'The SQL engine could not be loaded in this browser.' });
  });
};
