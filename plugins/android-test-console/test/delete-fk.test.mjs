// T11 回归：deleteSession 在 FOREIGN KEY 开启的真实 schema 下必须成功。
//
// 背景：旧 webui 的 Python sqlite3 默认 PRAGMA foreign_keys=OFF，所以旧 db.py
// 先删 sessions 再删子表也不报错；node:sqlite 的 DatabaseSync 默认 foreign_keys=ON，
// 旧顺序会抛 "FOREIGN KEY constraint failed" → ROLLBACK → {ok:false} → 路由 404。
// 本文件用带 REFERENCES 的 schema（照 toolkit/tools/db.py _SCHEMA）建临时库，
// 确保 fixture 真的会拒绝坏顺序，再验证修复后的子表优先删除顺序与证据清理。
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, writeFile, makeTarget, startServer, getJson } from "./helpers.mjs";
import { deleteSession, setSessionKind } from "../lib/sessions.mjs";

// 与 toolkit/tools/db.py 的 _SCHEMA 同形（含 REFERENCES）；补上迁移出来的列。
const SCHEMA = `
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  title TEXT,
  user_input TEXT,
  package TEXT,
  related TEXT,
  device TEXT,
  case_id INTEGER,
  status TEXT DEFAULT 'running',
  kind TEXT DEFAULT 'test',
  terminated INTEGER DEFAULT 0,
  terminate_reason TEXT,
  perm_intent_action TEXT,
  perm_intent_perm TEXT,
  perm_intent_at TEXT,
  perm_denied_keys TEXT,
  knowledge_shown INTEGER DEFAULT 0,
  knowledge_hint_keys TEXT,
  app_version TEXT,
  reversal_from TEXT,
  anomalies TEXT NOT NULL DEFAULT '[]',
  summary TEXT,
  report_path TEXT,
  started_at TEXT,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  seq INTEGER,
  kind TEXT,
  tool TEXT,
  detail TEXT,
  data_json TEXT,
  evidence TEXT,
  duration_ms INTEGER,
  started_at TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  event_id INTEGER,
  status TEXT,
  expect TEXT,
  expect_id INTEGER,
  expect_label TEXT,
  actual TEXT,
  note TEXT,
  created_at TEXT,
  verdict_source TEXT
);
CREATE TABLE IF NOT EXISTS finding_events(
  finding_id INTEGER NOT NULL REFERENCES findings(id),
  event_id INTEGER NOT NULL REFERENCES events(id),
  PRIMARY KEY(finding_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_findings_session ON findings(session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_kind ON sessions(kind);
`;

function makeDb(dirs) {
  const db = new DatabaseSync(dirs.db);
  db.exec(SCHEMA);
  return db;
}

function seedFk(dirs) {
  const db = makeDb(dirs);
  const ins = db.prepare(
    "INSERT INTO sessions(run_id,title,package,status,kind,anomalies,reversal_from,started_at,finished_at)" +
      " VALUES(?,?,?,?,?,?,?,?,?)",
  );
  // 1: 有 events + findings + finding_events + 证据文件（正是原来会失败的形状）
  ins.run("run-fk1", "外键回归_01", "com.zui.calendar", "FAIL", "test", "[]", "", "2026-12-20T10:00:00", "2026-12-20T10:01:00");
  // 2: 另一条也要删（路由级）；带子行，用于验证只删目标会话
  ins.run("run-fk2", "外键回归_02", "com.zui.calendar", "PASS", "test", "[]", "", "2026-12-21T10:00:00", "2026-12-21T10:01:00");
  // 3: 没有任何子行的会话
  ins.run("run-fk3", "外键回归_03", "com.zui.calendar", "PASS", "test", "[]", "", "2026-12-22T10:00:00", "2026-12-22T10:01:00");
  const ev = db.prepare(
    "INSERT INTO events(session_id,seq,kind,tool,detail,data_json,evidence) VALUES(?,?,?,?,?,?,?)",
  );
  ev.run(1, 1, "act", "android_act", "tap", '{"action":{"action":"tap"}}', "storage/run_history/run-fk1/evidence/1/shot.png");
  ev.run(1, 2, "act", "android_act", "tap2", "{}", "storage/run_history/run-fk1/evidence/2/second.png");
  ev.run(2, 1, "act", "android_act", "tap", "{}", "storage/run_history/run-fk2/evidence/1/x.png");
  const find = db.prepare("INSERT INTO findings(session_id,event_id,status,expect,actual,note) VALUES(?,?,?,?,?,?)");
  find.run(1, 1, "FAIL", "ok", "bad", "");
  find.run(1, 2, "PASS", "a", "a", "");
  find.run(2, 1, "PASS", "a", "a", "");
  // finding_events 同时 REFERENCES findings(id) 与 events(id)：孙表必须先删
  db.prepare("INSERT INTO finding_events(finding_id,event_id) VALUES(?,?)").run(1, 1);
  db.prepare("INSERT INTO finding_events(finding_id,event_id) VALUES(?,?)").run(2, 2);
  db.prepare("INSERT INTO finding_events(finding_id,event_id) VALUES(?,?)").run(3, 3);
  db.close();

  // 证据文件（两条会话各一个；会话 2 的用于验证「删 1 不动 2」）
  writeFile(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "1", "shot.png"), "png1");
  writeFile(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "2", "second.png"), "png2");
  writeFile(path.join(dirs.storage, "run_history", "run-fk2", "evidence", "1", "x.png"), "png3");
}

function tableCounts(dirs) {
  const db = new DatabaseSync(dirs.db, { readOnly: true });
  try {
    const n = (sql, ...p) => Number(db.prepare(sql).get(...p).n);
    return {
      sessions: n("SELECT COUNT(*) AS n FROM sessions"),
      events: n("SELECT COUNT(*) AS n FROM events"),
      findings: n("SELECT COUNT(*) AS n FROM findings"),
      finding_events: n("SELECT COUNT(*) AS n FROM finding_events"),
      session1: n("SELECT COUNT(*) AS n FROM sessions WHERE id=1"),
      events1: n("SELECT COUNT(*) AS n FROM events WHERE session_id=1"),
      findings1: n("SELECT COUNT(*) AS n FROM findings WHERE session_id=1"),
      // 指向会话 1 的子行（含 finding_events 经 finding 或 event 的两种路径）
      fe1: n(
        "SELECT COUNT(*) AS n FROM finding_events WHERE finding_id IN (SELECT id FROM findings WHERE session_id=1)" +
          " OR event_id IN (SELECT id FROM events WHERE session_id=1)",
      ),
      session2: n("SELECT COUNT(*) AS n FROM sessions WHERE id=2"),
      events2: n("SELECT COUNT(*) AS n FROM events WHERE session_id=2"),
      findings2: n("SELECT COUNT(*) AS n FROM findings WHERE session_id=2"),
      fe2: n(
        "SELECT COUNT(*) AS n FROM finding_events WHERE finding_id IN (SELECT id FROM findings WHERE session_id=2)" +
          " OR event_id IN (SELECT id FROM events WHERE session_id=2)",
      ),
    };
  } finally {
    db.close();
  }
}

async function waitGone(fp, tries = 100) {
  for (let i = 0; i < tries; i++) {
    if (!fs.existsSync(fp)) return true;
    await new Promise((res) => setTimeout(res, 20));
  }
  return !fs.existsSync(fp);
}

test("T11 fixture 自证：node:sqlite 默认 foreign_keys=ON，坏顺序（先删 sessions）确实会被外键拒绝", () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seedFk(dirs);
    const db = new DatabaseSync(dirs.db);
    try {
      assert.equal(Number(db.prepare("PRAGMA foreign_keys").get().foreign_keys), 1, "node:sqlite 默认开启外键");
      // 坏顺序：旧实现先 DELETE FROM sessions → 必须抛 FOREIGN KEY constraint failed
      assert.throws(() => db.prepare("DELETE FROM sessions WHERE id=1").run(), /FOREIGN KEY constraint failed/);
      // 无父行的子记录也插不进去 → 证明 fixture 的外键是真生效的
      assert.throws(
        () => db.prepare("INSERT INTO events(session_id,seq,kind) VALUES(?,?,?)").run(999, 1, "act"),
        /FOREIGN KEY constraint failed/,
      );
      // 数据还在（上面的失败没有破坏 fixture）
      assert.deepEqual(
        { ...tableCounts(dirs) },
        { sessions: 3, events: 3, findings: 3, finding_events: 3, session1: 1, events1: 2, findings1: 2, fe1: 2, session2: 1, events2: 1, findings2: 1, fe2: 1 },
      );
    } finally {
      db.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T11 deleteSession（FK ON）：子表优先删，四表清零，证据文件与目录被清理，别的会话不受影响", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seedFk(dirs);
    const r = deleteSession(dirs, "abc:1");
    assert.equal(r.ok, true, "FK ON 下删除必须成功（旧实现这里返回 ok:false）");
    assert.equal(r.deferred, true);
    assert.equal(r.dirs, 2, "evidence/1 与 evidence/2 两个目录");
    assert.equal(r.files, 2, "两张证据图");
    // 四表里会话 1 的行全部清零
    const c = tableCounts(dirs);
    assert.equal(c.session1, 0, "sessions 行已删");
    assert.equal(c.events1, 0, "events 已删");
    assert.equal(c.findings1, 0, "findings 已删");
    assert.equal(c.fe1, 0, "finding_events 已删");
    // 会话 2 的三张子表行原封不动（finding_events 共剩 1 条 = 会话 2 的）
    assert.equal(c.session2, 1);
    assert.equal(c.events2, 1);
    assert.equal(c.findings2, 1);
    assert.equal(c.fe2, 1);
    assert.equal(c.finding_events, 1);
    // 证据文件（后台清理）
    assert.equal(await waitGone(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "1", "shot.png")), true);
    assert.equal(await waitGone(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "2", "second.png")), true);
    assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "1")), false, "evidence/1 目录已删");
    assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "2")), false, "evidence/2 目录已删");
    assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-fk2", "evidence", "1", "x.png")), true, "会话 2 的证据保留");
    // 再删一次（已不存在）→ ok:false，不抛异常
    const again = deleteSession(dirs, "abc:1");
    assert.equal(again.ok, false);
    assert.equal(again.files, 0);
    // 没有子行的会话也能删
    const r3 = deleteSession(dirs, "abc:3");
    assert.equal(r3.ok, true);
    assert.equal(tableCounts(dirs).sessions, 1);
  } finally {
    rmrf(root);
  }
});

test("T11 deleteSession：removeEvidence=false 时 FK 下仍删库行、保留证据文件", () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seedFk(dirs);
    const r = deleteSession(dirs, "abc:1", false);
    assert.equal(r.ok, true);
    assert.equal(r.files, 0);
    assert.equal(r.dirs, 0);
    const c = tableCounts(dirs);
    assert.equal(c.session1, 0);
    assert.equal(c.events1, 0);
    assert.equal(c.findings1, 0);
    assert.equal(c.fe1, 0);
    assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "1", "shot.png")), true, "evidence 保留");
  } finally {
    rmrf(root);
  }
});

test("T11 路由级 DELETE /api/sessions/<sid>（FK ON）：返回 200 {ok:true}，随后详情 404，子表清零", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seedFk(dirs);
    // setSessionKind 走 UPDATE sessions，不触碰 FK 子表，也应正常
    assert.equal(setSessionKind(dirs, "abc:2", "diag"), true);
    assert.equal(tableCounts(dirs).events2, 1, "改 kind 不影响子表");
    const srv = await startServer(dirs);
    try {
      const r = await getJson(srv.url("/android-test/api/sessions/abc:2"), { method: "DELETE" });
      assert.equal(r.status, 200, "旧实现这里因外键失败返回 404");
      assert.equal(r.json.ok, true);
      assert.equal(r.json.deferred, true);
      assert.equal(r.json.files, 1);
      assert.equal(r.json.dirs, 1);
      const c = tableCounts(dirs);
      assert.equal(c.session2, 0);
      assert.equal(c.events2, 0);
      assert.equal(c.findings2, 0);
      assert.equal(c.fe2, 0);
      assert.equal(c.session1, 1, "会话 1 不受影响");
      assert.equal(c.events1, 2);
      assert.equal(c.findings1, 2);
      assert.equal(c.fe1, 2);
      assert.equal(await waitGone(path.join(dirs.storage, "run_history", "run-fk2", "evidence", "1", "x.png")), true);
      const g = await getJson(srv.url("/android-test/api/sessions/abc:2"));
      assert.equal(g.status, 404, "删除后详情 404");
      // 再删一次 → 404
      const r2 = await getJson(srv.url("/android-test/api/sessions/abc:2"), { method: "DELETE" });
      assert.equal(r2.status, 404);
      assert.equal(r2.json.ok, false);
      // evidence=0 的路径在 FK ON 下也 200 且保留文件
      const r3 = await getJson(srv.url("/android-test/api/sessions/abc:1?evidence=0"), { method: "DELETE" });
      assert.equal(r3.status, 200);
      assert.equal(r3.json.ok, true);
      assert.equal(r3.json.files, 0);
      assert.equal(tableCounts(dirs).session1, 0);
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-fk1", "evidence", "1", "shot.png")), true, "evidence=0 保留文件");
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});
