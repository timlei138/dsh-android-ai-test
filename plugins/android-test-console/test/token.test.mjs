// owner_token 只经 session.py start 的输出流向执行者：控制台任何读接口都不许带出。
import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, makeTarget, startServer, getJson } from "./helpers.mjs";
import { allSessions, sessionDetail, sessionsPage } from "../lib/sessions.mjs";

const TOKEN = "deadbeefcafe0001";

test("列表、分页、详情与 HTTP 接口都不返回 owner_token", async () => {
  const root = tmpDir();
  let server;
  try {
    const dirs = makeTarget(root);
    const db = new DatabaseSync(dirs.db);
    db.exec(`
      CREATE TABLE sessions(id INTEGER PRIMARY KEY, run_id TEXT, title TEXT, status TEXT,
        kind TEXT, device TEXT, anomalies TEXT, reversal_from TEXT, owner_token TEXT,
        package TEXT, summary TEXT, started_at TEXT, finished_at TEXT);
      CREATE TABLE events(id INTEGER PRIMARY KEY, session_id INTEGER, seq INTEGER, kind TEXT,
        tool TEXT, detail TEXT, data_json TEXT, evidence TEXT);
      CREATE TABLE findings(id INTEGER PRIMARY KEY, session_id INTEGER, event_id INTEGER,
        status TEXT, expect TEXT, actual TEXT, note TEXT);
      CREATE TABLE finding_events(finding_id INTEGER, event_id INTEGER);
    `);
    db.prepare(
      "INSERT INTO sessions(id,title,status,kind,anomalies,owner_token,started_at) VALUES(1,'t','running','test','[]',?, '2026-12-22T08:00:00')",
    ).run(TOKEN);
    db.close();

    const all = allSessions(dirs);
    const page = sessionsPage(dirs).sessions;
    const detail = sessionDetail(dirs, "1");
    assert.equal(all.length, 1);
    assert.equal(page.length, 1);
    assert.equal(detail.title, "t");
    for (const row of [...all, ...page, detail]) assert.ok(!("owner_token" in row));

    server = await startServer(dirs);
    for (const path of ["/android-test/api/sessions", "/android-test/api/sessions/1"]) {
      const r = await getJson(server.url(path));
      assert.equal(r.status, 200, path);
      assert.ok(!r.text.includes(TOKEN), path);
    }
  } finally {
    await server?.close();
    rmrf(root);
  }
});
