// T3 会话数据层：/api/sessions 列表/详情/统计/类型切换/删除（node:sqlite 读写 + HTTP）。
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, writeFile, makeTarget, startServer, getJson } from "./helpers.mjs";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT, title TEXT, user_input TEXT, package TEXT, related TEXT, device TEXT,
  case_id INTEGER, status TEXT DEFAULT 'running', kind TEXT DEFAULT 'test',
  terminated INTEGER DEFAULT 0, terminate_reason TEXT,
  perm_intent_action TEXT, perm_intent_perm TEXT, perm_intent_at TEXT, perm_denied_keys TEXT,
  knowledge_shown INTEGER DEFAULT 0, knowledge_hint_keys TEXT, app_version TEXT,
  reversal_from TEXT, anomalies TEXT NOT NULL DEFAULT '[]', summary TEXT, report_path TEXT,
  started_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL, seq INTEGER, kind TEXT, tool TEXT, detail TEXT,
  data_json TEXT, evidence TEXT, duration_ms INTEGER, started_at TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL, event_id INTEGER, status TEXT, expect TEXT,
  expect_id INTEGER, expect_label TEXT, actual TEXT, note TEXT, created_at TEXT, verdict_source TEXT
);
CREATE TABLE IF NOT EXISTS finding_events(
  finding_id INTEGER NOT NULL, event_id INTEGER NOT NULL, PRIMARY KEY(finding_id, event_id)
);
`;

function makeDb(dirs) {
  const db = new DatabaseSync(dirs.db);
  db.exec(SCHEMA);
  return db;
}

function seed(dirs) {
  const db = makeDb(dirs);
  const ins = db.prepare(
    "INSERT INTO sessions(run_id,title,package,status,kind,anomalies,reversal_from,started_at,finished_at,device)" +
      " VALUES(?,?,?,?,?,?,?,?,?,?)",
  );
  // 1: PASS with video + evidence; 2: FAIL with anomalies; 3: running; 4: diag; 5: mock
  ins.run("run-aaa", "启动应用_03", "com.zui.calendar", "PASS", "test", "[]", "", "2026-12-20T10:00:00", "2026-12-20T10:01:05", "HA2KABXE");
  ins.run("run-bbb", "图库导入入口_168", "com.zui.calendar", "FAIL", "test", JSON.stringify([{ type: "crash" }, { type: "verdict_flip" }]), "abc", "2026-12-21T09:30:00", "2026-12-21T09:31:00", "HA24ELYE");
  ins.run("run-ccc", "重要日倒数_03", "com.zui.calendar", "running", "test", "[]", "", "2026-12-22T08:00:00", null, "HA2KABXE");
  ins.run("run-ddd", "调试会话", "com.zui.calendar", "PASS", "diag", "[]", "", "2026-12-22T07:00:00", "2026-12-22T07:01:00", "HA24ELYE");
  ins.run("run-eee", "占位样例", "com.zui.calendar", "PASS", "mock", "[]", "", "2026-12-22T06:00:00", "2026-12-22T06:01:00", "HA2KABXE");
  const ev = db.prepare(
    "INSERT INTO events(session_id,seq,kind,tool,detail,data_json,evidence) VALUES(?,?,?,?,?,?,?)",
  );
  ev.run(1, 1, "act", "android_act", "tap", '{"action":{"action":"tap"}}', "storage/run_history/run-aaa/evidence/1/shot.png");
  ev.run(1, 2, "act", "android_act", "tap2", "{}", "storage/run_history/run-aaa/evidence/2/missing.png");
  ev.run(2, 1, "act", "android_act", "tap", "{}", "storage/run_history/run-bbb/evidence/1/x.png");
  db.prepare("INSERT INTO findings(session_id,event_id,status,expect,actual,note) VALUES(?,?,?,?,?,?)").run(1, 1, "PASS", "ok", "ok", "");
  db.prepare("INSERT INTO findings(session_id,event_id,status,expect,actual,note) VALUES(?,?,?,?,?,?)").run(2, 3, "FAIL", "a", "b", "x");
  db.prepare("INSERT INTO finding_events(finding_id,event_id) VALUES(?,?)").run(2, 3);
  db.close();

  // 证据与录屏文件
  writeFile(path.join(dirs.storage, "run_history", "run-aaa", "evidence", "1", "shot.png"), "x");
  writeFile(path.join(dirs.storage, "run_history", "run-aaa", "video", "part-0.mp4"), Buffer.alloc(4096, 1));
  writeFile(
    path.join(dirs.storage, "run_history", "run-aaa", "video", "index.json"),
    JSON.stringify({ segments: [{ file: "part-0.mp4", duration: 3 }] }),
  );
  writeFile(path.join(dirs.storage, "current_session"), "2\n");
  writeFile(path.join(dirs.storage, "current_session.bak"), "3");
}

test("T3 /api/sessions 列表：默认只 test、字段、分页、统计", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    const srv = await startServer(dirs);
    try {
      const r = await getJson(srv.url("/android-test/api/sessions"));
      assert.equal(r.status, 200);
      assert.equal(r.json.total, 3, "默认只列 kind=test（不含 diag/mock）");
      assert.equal(r.json.page, 1);
      assert.equal(r.json.size, 0);
      assert.equal(r.json.pages, 1);
      const ids = r.json.sessions.map((s) => s.id);
      assert.deepEqual(ids, [3, 2, 1], "按 started_at DESC");
      const s1 = r.json.sessions.find((s) => s.id === 1);
      assert.equal(s1.local_id, 1);
      assert.equal(s1.run_id, "run-aaa");
      assert.deepEqual(s1.anomalies, []);
      assert.equal(s1.has_evidence, true);
      assert.equal(s1.stale_run_id, false);
      assert.equal(s1.has_video, true, "run-aaa 有 >1KB 的 part-0.mp4");
      assert.equal(s1.event_count, 2);
      assert.equal(s1.fail_count, 0);
      assert.equal(s1.finding_count, 1);
      assert.equal(typeof s1.duration_seconds, "number");
      assert.ok(Math.abs(s1.duration_seconds - 65) < 0.01, "65s 时长");
      const s2 = r.json.sessions.find((s) => s.id === 2);
      assert.deepEqual(s2.anomalies, [{ type: "crash" }, { type: "verdict_flip" }]);
      assert.equal(s2.has_evidence, false);
      assert.equal(s2.stale_run_id, true);
      assert.equal(s2.has_video, false);
      assert.equal(s2.fail_count, 1);
      const s3 = r.json.sessions.find((s) => s.id === 3);
      assert.equal(s3.run_id, "run-ccc");
      assert.equal(s3.stale_run_id, true);
      // stats
      assert.equal(r.json.stats.total, 3);
      assert.equal(r.json.stats.PASS, 1);
      assert.equal(r.json.stats.FAIL, 1);
      assert.equal(r.json.stats.RUNNING, 1);
      assert.equal(r.json.stats.BLOCKED, 0);
      assert.equal(r.json.stats.ERROR, 0);
      assert.deepEqual(r.json.stats.anomaly, {
        fail_with_crash: 1,
        fail_functional: 0,
        pass_with_crash: 0,
        verdict_flip: 1,
        annotated: 1,
      });
      assert.deepEqual(r.json.kinds, { test: 3, diag: 1 }, "mock 不计入 kinds");
      assert.deepEqual(r.json.sns, [{ sn: "HA2KABXE", n: 2 }, { sn: "HA24ELYE", n: 1 }],
        "SN 下拉：正式测试范围内按会话数降序（不含有 SN 的 mock）");
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 /api/sessions 过滤：all/status/q/rev/anom + 分页", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    const srv = await startServer(dirs);
    try {
      // all=1 追加 diag，仍不含 mock
      let r = await getJson(srv.url("/android-test/api/sessions?all=1"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [3, 4, 2, 1]);
      assert.equal(r.json.total, 4);
      // status 过滤
      r = await getJson(srv.url("/android-test/api/sessions?status=PASS&status=FAIL"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [2, 1]);
      // q 匹配标题
      r = await getJson(srv.url("/android-test/api/sessions?q=" + encodeURIComponent("图库")));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [2]);
      // q 匹配状态中文别名（通过 → PASS）
      r = await getJson(srv.url("/android-test/api/sessions?q=" + encodeURIComponent("通过")));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [1]);
      // q 匹配「会话 #id」
      r = await getJson(srv.url("/android-test/api/sessions?q=" + encodeURIComponent("#3")));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [3]);
      // rev：PASS 且有 reversal_from
      r = await getJson(srv.url("/android-test/api/sessions?rev=1"));
      assert.deepEqual(r.json.sessions, []);
      // anom：有异常
      r = await getJson(srv.url("/android-test/api/sessions?anom=1"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [2]);
      // 分页
      r = await getJson(srv.url("/android-test/api/sessions?size=2&page=1"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [3, 2]);
      assert.equal(r.json.total, 3);
      assert.equal(r.json.pages, 2);
      assert.equal(r.json.size, 2);
      r = await getJson(srv.url("/android-test/api/sessions?size=2&page=2"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [1]);
      // page 越界收敛到末页
      r = await getJson(srv.url("/android-test/api/sessions?size=2&page=99"));
      assert.equal(r.json.page, 99, "回显请求的 page（旧 webui 语义；items 已收敛到末页）");
      assert.deepEqual(r.json.sessions.map((s) => s.id), [1]);
      // 非法 size/page 回默认
      r = await getJson(srv.url("/android-test/api/sessions?size=abc&page=-3"));
      assert.equal(r.json.size, 0);
      assert.equal(r.json.page, 1);
      assert.equal(r.json.sessions.length, 3);
      // LIKE 转义：q=% 不匹配全部
      r = await getJson(srv.url("/android-test/api/sessions?q=%25"));
      assert.equal(r.json.total, 0);
      // SN 过滤：device 即 Android 序列号
      r = await getJson(srv.url("/android-test/api/sessions?sn=HA2KABXE"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [3, 1]);
      assert.equal(r.json.total, 2);
      assert.deepEqual(r.json.sns, [{ sn: "HA2KABXE", n: 2 }, { sn: "HA24ELYE", n: 1 }],
        "SN 选项不随 SN 过滤收缩，仍可切换到其他 SN");
      r = await getJson(srv.url("/android-test/api/sessions?sn=HA24ELYE"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [2]);
      // SN 过滤与结论 / 分页叠加
      r = await getJson(srv.url("/android-test/api/sessions?sn=HA2KABXE&status=PASS"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [1]);
      r = await getJson(srv.url("/android-test/api/sessions?sn=HA2KABXE&size=1&page=2"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [1]);
      assert.equal(r.json.pages, 2);
      // 未知 SN：空列表，选项仍为全量
      r = await getJson(srv.url("/android-test/api/sessions?sn=NOPE"));
      assert.equal(r.json.total, 0);
      assert.deepEqual(r.json.sessions, []);
      assert.equal(r.json.sns.length, 2);
      // all=1（含验证/调试）：SN 计数覆盖 diag
      r = await getJson(srv.url("/android-test/api/sessions?all=1&sn=HA24ELYE"));
      assert.deepEqual(r.json.sessions.map((s) => s.id), [4, 2]);
      assert.deepEqual(r.json.sns, [{ sn: "HA24ELYE", n: 2 }, { sn: "HA2KABXE", n: 2 }]);
      // 空 sn / 前后空白：视同不筛选（路由会 trim）
      r = await getJson(srv.url("/android-test/api/sessions?sn=%20%20"));
      assert.equal(r.json.total, 3);
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 会话详情：events/findings/event_refs/has_file/404", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    const srv = await startServer(dirs);
    try {
      let r = await getJson(srv.url("/android-test/api/sessions/abc:1"));
      assert.equal(r.status, 200);
      assert.equal(r.json.id, 1);
      assert.equal(r.json.local_id, 1);
      assert.equal(r.json.run_id, "run-aaa");
      assert.equal(r.json.has_video, true);
      assert.equal(r.json.stale_run_id, false);
      assert.deepEqual(r.json.events.map((e) => e.seq), [1, 2]);
      assert.equal(r.json.findings.length, 1);
      assert.deepEqual(r.json.findings[0].event_ids, [1]);
      assert.deepEqual(r.json.findings[0].event_refs, [
        { id: 1, seq: 1, kind: "act", has_file: true },
      ]);
      // 纯数字旧 id
      r = await getJson(srv.url("/android-test/api/sessions/2"));
      assert.equal(r.status, 200);
      assert.deepEqual(r.json.anomalies, [{ type: "crash" }, { type: "verdict_flip" }]);
      assert.deepEqual(r.json.findings[0].event_ids, [3]);
      assert.deepEqual(r.json.findings[0].event_refs, [
        { id: 3, seq: 1, kind: "act", has_file: false },
      ]);
      // run_id 空时回退到 sid 的 run 段
      const db = new DatabaseSync(dirs.db);
      db.prepare("UPDATE sessions SET run_id=NULL WHERE id=2").run();
      db.close();
      r = await getJson(srv.url("/android-test/api/sessions/uuid-xyz:2"));
      assert.equal(r.json.run_id, "uuid-xyz");
      assert.equal(r.json.stale_run_id, true);
      // 不存在 / 非法
      for (const sid of ["999", "abc:999", "nope", "abc:xyz"]) {
        r = await getJson(srv.url("/android-test/api/sessions/" + encodeURIComponent(sid)));
        assert.equal(r.status, 404, sid);
        assert.deepEqual(r.json, { error: "not found" });
      }
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 缺库降级：列表空、统计无 anomaly、详情 404、写操作不建库", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    const srv = await startServer(dirs);
    try {
      let r = await getJson(srv.url("/android-test/api/sessions"));
      assert.equal(r.status, 200);
      assert.deepEqual(r.json.sessions, []);
      assert.equal(r.json.total, 0);
      assert.equal(r.json.pages, 1);
      assert.equal(r.json.stats.total, 0);
      assert.equal(r.json.stats.PASS, 0);
      assert.equal("anomaly" in r.json.stats, false, "打不开库时 stats 不含 anomaly 键");
      assert.deepEqual(r.json.kinds, {});
      r = await getJson(srv.url("/android-test/api/sessions/1"));
      assert.equal(r.status, 404);
      r = await getJson(srv.url("/android-test/api/sessions/1/kind"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ kind: "diag" }),
      });
      assert.equal(r.status, 400);
      assert.deepEqual(r.json, { ok: false });
      r = await getJson(srv.url("/android-test/api/sessions/1"), { method: "DELETE" });
      assert.equal(r.status, 404);
      assert.equal(r.json.ok, false);
      assert.equal(fs.existsSync(dirs.db), false, "任何请求都不得创建数据库文件");
      assert.deepEqual(fs.readdirSync(dirs.storage), []);
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 POST kind：合法切换、非法 kind、坏 body", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    const srv = await startServer(dirs);
    try {
      let r = await getJson(srv.url("/android-test/api/sessions/abc:1/kind"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ kind: "diag" }),
      });
      assert.equal(r.status, 200);
      assert.deepEqual(r.json, { ok: true });
      r = await getJson(srv.url("/android-test/api/sessions"));
      assert.equal(r.json.total, 2, "切到 diag 后默认列表不再含它");
      assert.deepEqual(r.json.kinds, { test: 2, diag: 2 });
      r = await getJson(srv.url("/android-test/api/sessions?all=1"));
      assert.equal(r.json.sessions.find((s) => s.id === 1).kind, "diag");
      // 非法 kind → 400 {ok:false}，且不改库
      r = await getJson(srv.url("/android-test/api/sessions/abc:1/kind"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ kind: "bogus" }),
      });
      assert.equal(r.status, 400);
      assert.deepEqual(r.json, { ok: false });
      r = await getJson(srv.url("/android-test/api/sessions/abc:1"));
      assert.equal(r.json.kind, "diag");
      // 不存在的会话：旧语义返回 {ok:true}（UPDATE 0 行）
      r = await getJson(srv.url("/android-test/api/sessions/abc:999/kind"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ kind: "test" }),
      });
      assert.equal(r.status, 200);
      assert.deepEqual(r.json, { ok: true });
      // 坏 body → 400 bad body
      r = await getJson(srv.url("/android-test/api/sessions/abc:1/kind"), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "{not json",
      });
      assert.equal(r.status, 400);
      assert.deepEqual(r.json, { error: "bad body" });
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 DELETE：evidence=0 保留文件；默认清库行+证据+录屏目录+指针；不删别的会话", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    // 会话 2 的 run 目录，用来验证只删该会话证据、不动别的
    writeFile(path.join(dirs.storage, "run_history", "run-bbb", "evidence", "1", "x.png"), "y");
    writeFile(path.join(dirs.storage, "run_history", "run-bbb", "logs", "run.log"), "log");
    const srv = await startServer(dirs);
    try {
      // 1) 不存在 → 404
      let r = await getJson(srv.url("/android-test/api/sessions/999"), { method: "DELETE" });
      assert.equal(r.status, 404);
      assert.equal(r.json.ok, false);
      // 2) evidence=0：只删库行，保留文件
      r = await getJson(srv.url("/android-test/api/sessions/abc:1?evidence=0"), { method: "DELETE" });
      assert.equal(r.status, 200);
      assert.equal(r.json.ok, true);
      assert.equal(r.json.files, 0);
      assert.equal(r.json.dirs, 0);
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-aaa", "evidence", "1", "shot.png")), true, "evidence=0 保留证据");
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-aaa", "video", "part-0.mp4")), true, "evidence=0 保留录屏");
      r = await getJson(srv.url("/android-test/api/sessions/abc:1"));
      assert.equal(r.status, 404, "库行已删");
      // 3) 默认：删会话 2 的库行 + 证据 + 日志目录；run-bbb 里无其它文件，整个 run 目录会被清空
      r = await getJson(srv.url("/android-test/api/sessions/abc:2"), { method: "DELETE" });
      assert.equal(r.status, 200);
      assert.equal(r.json.ok, true);
      assert.equal(r.json.deferred, true);
      assert.equal(r.json.dirs, 1, "run-bbb/evidence/1 一个目录");
      assert.equal(r.json.files, 1);
      // 后台清理：轮询等待
      const waitGone = async (fp) => {
        for (let i = 0; i < 100; i++) {
          if (!fs.existsSync(fp)) return true;
          await new Promise((res) => setTimeout(res, 20));
        }
        return !fs.existsSync(fp);
      };
      assert.equal(await waitGone(path.join(dirs.storage, "run_history", "run-bbb", "evidence", "1", "x.png")), true);
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-bbb", "evidence", "1")), false, "证据目录已删");
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-bbb", "logs", "run.log")), true, "run 目录下其它内容（logs）不受影响");
      assert.equal(fs.existsSync(path.join(dirs.storage, "current_session")), false, "指向被删会话的指针被清掉");
      assert.equal(fs.existsSync(path.join(dirs.storage, "current_session.bak")), true, "指向别的会话的指针保留");
      assert.equal(fs.existsSync(path.join(dirs.storage, "run_history", "run-aaa", "video", "part-0.mp4")), true, "别的会话不受影响");
      // 库行与关联行都删了
      const db = new DatabaseSync(dirs.db, { readOnly: true });
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sessions WHERE id=2").get().n, 0);
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM events WHERE session_id=2").get().n, 0);
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM findings WHERE session_id=2").get().n, 0);
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM finding_events").get().n, 0);
      db.close();
      // 再删一次 → 404
      r = await getJson(srv.url("/android-test/api/sessions/abc:2"), { method: "DELETE" });
      assert.equal(r.status, 404);
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

test("T3 录屏旗标：轻量/严格探测、目录 mtime 缓存失效、非法 run_id", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    const { runHasVideo } = await import("../lib/sessions.mjs");
    assert.equal(runHasVideo(dirs, "bad id"), false);
    assert.equal(runHasVideo(dirs, "nope"), false);
    const runDir = path.join(dirs.storage, "run_history", "r1");
    // 缓存签名取 video/ 目录 mtimeMs（毫秒）：同一毫秒内「写完 part 判 true → 删 part
    // 判 false」会命中旧缓存判 true，这条用例就 flaky 了。显式把目录 mtime 拨到未来,
    // 保证每次判读签名都不同（不依赖机器时间精度）。
    const bumpVideoMtime = () => {
      const t = new Date(Date.now() + 60000 + bumpVideoMtime.n++ * 1000);
      fs.utimesSync(path.join(runDir, "video"), t, t);
    };
    bumpVideoMtime.n = 0;
    fs.mkdirSync(path.join(runDir, "video"), { recursive: true });
    assert.equal(runHasVideo(dirs, "r1", true), false);
    assert.equal(runHasVideo(dirs, "r1", false), false);
    // 小文件（<=1KB）不算
    writeFile(path.join(runDir, "video", "part-0.mp4"), Buffer.alloc(100, 1));
    bumpVideoMtime();
    assert.equal(runHasVideo(dirs, "r1", true), false);
    // >1KB：轻量 true；无 index.json → 严格 false
    writeFile(path.join(runDir, "video", "part-1.mp4"), Buffer.alloc(4096, 1));
    bumpVideoMtime();
    assert.equal(runHasVideo(dirs, "r1", true), true);
    assert.equal(runHasVideo(dirs, "r1", false), false);
    // 写 index.json → 严格 true（先删再写，让 video 目录 mtime 变化以触发缓存失效）
    const writeIndex = (obj) => {
      const idx = path.join(runDir, "video", "index.json");
      try { fs.unlinkSync(idx); } catch { /* ignore */ }
      writeFile(idx, JSON.stringify(obj));
      bumpVideoMtime();
    };
    writeIndex({ segments: [{ file: "part-1.mp4" }] });
    assert.equal(runHasVideo(dirs, "r1", false), true);
    // index.json 指向非法文件名 → false
    writeIndex({ segments: [{ file: "../evil.mp4" }] });
    assert.equal(runHasVideo(dirs, "r1", false), false);
    // 恢复
    writeIndex({ segments: [{ file: "part-1.mp4" }] });
    assert.equal(runHasVideo(dirs, "r1", false), true);
    // 删掉 mp4：缓存应失效（目录 mtime 变了）
    fs.unlinkSync(path.join(runDir, "video", "part-1.mp4"));
    bumpVideoMtime();
    assert.equal(runHasVideo(dirs, "r1", true), false);
    assert.equal(runHasVideo(dirs, "r1", false), false);
  } finally {
    rmrf(root);
  }
});

test("核查挂回原记录：列表 reviews_n、详情 reviews（标题「核查 #N」的 diag 会话）", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    seed(dirs);
    const db = new DatabaseSync(dirs.db);
    const ins = db.prepare(
      "INSERT INTO sessions(run_id,title,package,status,kind,summary,started_at) VALUES(?,?,?,?,?,?,?)",
    );
    ins.run("run-r1", "核查 #2：周数置灰条件", "com.zui.calendar", "PASS", "diag", "同格建课时 1/3/5 置灰", "2026-12-23T08:00:00");
    ins.run("run-r2", "核查 #20：别的会话", "com.zui.calendar", "PASS", "diag", "", "2026-12-23T09:00:00");
    ins.run("run-r3", "核查 #2：但不是 diag", "com.zui.calendar", "PASS", "test", "", "2026-12-23T10:00:00");
    db.close();
    const srv = await startServer(dirs);
    try {
      const list = await getJson(srv.url("/android-test/api/sessions"));
      const s2 = list.json.sessions.find((s) => s.id === 2);
      assert.equal(s2.reviews_n, 1, "只认 diag 且标题以「核查 #2」开头的");
      assert.equal(list.json.sessions.find((s) => s.id === 1).reviews_n, 0);
      const d = await getJson(srv.url("/android-test/api/sessions/2"));
      assert.equal(d.json.reviews.length, 1);
      assert.equal(d.json.reviews[0].title, "核查 #2：周数置灰条件");
      assert.equal(d.json.reviews[0].summary, "同格建课时 1/3/5 置灰");
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});