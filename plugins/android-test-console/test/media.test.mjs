// T6 回放、视频与文件服务：/files Range、/api/sessions/<sid>/replay、/api/sessions/<sid>/video。
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, writeFile, makeTarget, startServer, getJson } from "./helpers.mjs";
import { videoFileInfo, findFfprobe, reconcileRecording } from "../lib/video.mjs";
import { viaKeys, attrEq, hitBox } from "../lib/replay.mjs";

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

function pngWithSize(w, h) {
  const buf = Buffer.alloc(33);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(buf, 0);
  buf.writeUInt32BE(13, 8);
  buf.write("IHDR", 12, "ascii");
  buf.writeUInt32BE(w, 16);
  buf.writeUInt32BE(h, 20);
  return buf;
}

function addSession(db, fields) {
  const cols = Object.keys(fields);
  const st = db.prepare(
    `INSERT INTO sessions(${cols.join(",")}) VALUES(${cols.map(() => "?").join(",")})`,
  );
  return Number(st.run(...cols.map((c) => fields[c])).lastInsertRowid);
}

function addEvent(db, sid, ev) {
  db.prepare(
    "INSERT INTO events(session_id,seq,kind,tool,detail,data_json,evidence) VALUES(?,?,?,?,?,?,?)",
  ).run(sid, ev.seq, ev.kind, "android_act", ev.detail ?? null, ev.data_json ?? null, ev.evidence ?? null);
}

// ── 单元：via 解析 / 属性匹配 ─────────────────────────────────────────

test("T6 via 解析与属性匹配（旧 _via_keys/_attr_eq 语义）", () => {
  assert.deepEqual(viaKeys("rid=btn_ok text=确定（按钮）"), [
    ["rid", "btn_ok"],
    ["text", "确定"],
  ]);
  assert.deepEqual(viaKeys("rid=android:id/button1(同意)/desc=关闭"), [
    ["rid", "android:id/button1"],
    ["desc", "关闭"],
  ]);
  assert.deepEqual(viaKeys(""), []);
  assert.equal(attrEq("rid", "button1", "com.zui.calendar:id/button1"), true);
  assert.equal(attrEq("rid", "button1", "com.zui.calendar:id/button10"), false);
  assert.equal(attrEq("rid", "android:id/button1", "com.zui.calendar:id/button1"), true);
  assert.equal(attrEq("rid", "button1/同意", "com.zui.calendar:id/button1"), true);
  assert.equal(attrEq("text", "确定", "确定"), true);
  assert.equal(attrEq("text", "确定", "确定 "), false);
  assert.equal(attrEq("desc", "a", "b"), false);
});

// ── /files：Range、防穿越、MIME ───────────────────────────────────────

test("T6 /files：mp4 Range 206/416、无 Range 200、非 mp4、HEAD、防穿越", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    const mp4 = Buffer.alloc(4096);
    for (let i = 0; i < mp4.length; i++) mp4[i] = i % 251;
    writeFile(path.join(dirs.storage, "run_history", "run-1", "video", "part-0.mp4"), mp4);
    writeFile(path.join(dirs.storage, "run_history", "run-1", "evidence", "1", "a.png"), pngWithSize(100, 200));
    writeFile(path.join(dirs.storage, "run_history", "run-1", "evidence", "1", "dump.xml"), "<hierarchy/>");
    // 根目录之外的同前缀兄弟目录，不能被当作 storage 内文件
    writeFile(path.join(root, "storage2", "secret.txt"), "secret");
    writeFile(path.join(root, "webui", "secret.txt"), "webui-secret");
    writeFile(path.join(root, "storage", "test.db"), "db-bytes");
    writeFile(path.join(dirs.storage, "test.db-wal"), "wal-bytes");
    writeFile(path.join(dirs.storage, "test.db-shm"), "shm-bytes");
    writeFile(path.join(dirs.storage, "vision.json"), '{"api_key":"sk-secret"}');
    writeFile(path.join(dirs.storage, "run_history", "run-1", "leak.db"), "leak");
    const srv = await startServer(dirs);
    const fileUrl = srv.url("/android-test/files/run_history/run-1/video/part-0.mp4");
    try {
      // Range 0-99
      let r = await fetch(fileUrl, { headers: { Range: "bytes=0-99" } });
      assert.equal(r.status, 206);
      assert.equal(r.headers.get("content-type"), "video/mp4");
      assert.equal(r.headers.get("content-range"), "bytes 0-99/4096");
      assert.equal(r.headers.get("accept-ranges"), "bytes");
      assert.equal(r.headers.get("content-length"), "100");
      let body = Buffer.from(await r.arrayBuffer());
      assert.equal(body.length, 100);
      assert.ok(body.equals(mp4.subarray(0, 100)));

      // 开区间 4000-
      r = await fetch(fileUrl, { headers: { Range: "bytes=4000-" } });
      assert.equal(r.status, 206);
      assert.equal(r.headers.get("content-range"), "bytes 4000-4095/4096");
      body = Buffer.from(await r.arrayBuffer());
      assert.ok(body.equals(mp4.subarray(4000)));

      // 末尾越界 → 夹到 size-1
      r = await fetch(fileUrl, { headers: { Range: "bytes=4090-99999" } });
      assert.equal(r.status, 206);
      assert.equal(r.headers.get("content-range"), "bytes 4090-4095/4096");
      assert.equal((await r.arrayBuffer()).byteLength, 6);

      // 起点越界 → 416 + bytes */size，无 body
      r = await fetch(fileUrl, { headers: { Range: "bytes=5000-" } });
      assert.equal(r.status, 416);
      assert.equal(r.headers.get("content-range"), "bytes */4096");
      assert.equal((await r.arrayBuffer()).byteLength, 0);

      // end < start → 416
      r = await fetch(fileUrl, { headers: { Range: "bytes=200-100" } });
      assert.equal(r.status, 416);
      assert.equal(r.headers.get("content-range"), "bytes */4096");

      // 无 Range → 200 全量 + Accept-Ranges
      r = await fetch(fileUrl);
      assert.equal(r.status, 200);
      assert.equal(r.headers.get("content-type"), "video/mp4");
      assert.equal(r.headers.get("accept-ranges"), "bytes");
      assert.equal(r.headers.get("content-length"), "4096");
      body = Buffer.from(await r.arrayBuffer());
      assert.ok(body.equals(mp4));

      // 非法 Range 格式 → 旧实现按无 Range 处理（200 全量）
      r = await fetch(fileUrl, { headers: { Range: "bytes=abc" } });
      assert.equal(r.status, 200);
      assert.equal((await r.arrayBuffer()).byteLength, 4096);

      // HEAD 带 Range：只要头不要体
      r = await fetch(fileUrl, { method: "HEAD", headers: { Range: "bytes=0-9" } });
      assert.equal(r.status, 206);
      assert.equal(r.headers.get("content-range"), "bytes 0-9/4096");
      assert.equal(r.headers.get("content-length"), "10");
      assert.equal((await r.arrayBuffer()).byteLength, 0);

      // 非 mp4：200 + MIME + charset（旧 _send 行为）
      r = await fetch(srv.url("/android-test/files/run_history/run-1/evidence/1/a.png"));
      assert.equal(r.status, 200);
      assert.equal(r.headers.get("content-type"), "image/png; charset=utf-8");
      body = Buffer.from(await r.arrayBuffer());
      assert.ok(body.equals(pngWithSize(100, 200)));

      // 事件里的 evidence 是「项目根相对」路径（storage/...）→ 第二种候选解析
      r = await fetch(srv.url("/android-test/files/storage/run_history/run-1/evidence/1/a.png"));
      assert.equal(r.status, 200);
      assert.equal(r.headers.get("content-type"), "image/png; charset=utf-8");

      // 防穿越
      for (const bad of [
        "/android-test/files/../webui/secret.txt",
        "/android-test/files/%2e%2e/webui/secret.txt",
        "/android-test/files/..%2fwebui%2fsecret.txt",
        "/android-test/files/run_history/../../webui/secret.txt",
        "/android-test/files/../storage2/secret.txt",
        "/android-test/files/storage/../webui/secret.txt",
        "/android-test/files/C:/Windows/win.ini",
        // 编码穿越（fetch 不会规范化 %2f）：解码后 .. 逃出 storage → 404
        "/android-test/files/run_history/..%2f..%2ftest.db",
        "/android-test/files/storage/..%2f..%2fwebui%2fsecret.txt",
        "/android-test/files/nope.txt",
        "/android-test/files/",
      ]) {
        r = await fetch(srv.url(bad));
        assert.equal(r.status, 404, `应 404：${bad}`);
        const j = await r.json();
        assert.deepEqual(j, { error: "not found" }, `应 JSON 404：${bad}`);
      }

      // 敏感文件加固：storage 根目录的 db/wal/shm/vision.json 及任何 *.db → 404 not found
      // （与越界同一响应，不泄露存在性；证据/视频不受影响）
      for (const sensitive of [
        "/android-test/files/test.db",
        "/android-test/files/storage/test.db",
        "/android-test/files/test.db-wal",
        "/android-test/files/test.db-shm",
        "/android-test/files/TEST.DB",
        "/android-test/files/vision.json",
        "/android-test/files/run_history/run-1/leak.db",
      ]) {
        r = await fetch(srv.url(sensitive));
        assert.equal(r.status, 404, `敏感文件应 404：${sensitive}`);
        assert.deepEqual(await r.json(), { error: "not found" }, `敏感文件应 JSON 404：${sensitive}`);
      }

      // 非 GET/HEAD 方法 → 405 JSON
      r = await getJson(srv.url("/android-test/files/run_history/run-1/video/part-0.mp4"), {
        method: "POST",
        body: "{}",
      });
      assert.equal(r.status, 405);
      assert.deepEqual(r.json, { error: "method not allowed" });
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

// ── /api/sessions/<sid>/replay ────────────────────────────────────────

test("T6 replay：点击前画面回溯、圆点吸附 hit_box、权限帧、结果帧、缺图、404", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    const db = new DatabaseSync(dirs.db);
    db.exec(SCHEMA);
    // 会话 1：act → act → perm → assert（末帧无 x，不补结果帧）
    const s1 = addSession(db, {
      run_id: "run-rp",
      title: "回放测试",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    const ev1 = "storage/run_history/run-rp/evidence/1/shot1.png";
    const ev2 = "storage/run_history/run-rp/evidence/2/shot2.png";
    const ev3 = "storage/run_history/run-rp/evidence/3/perm.png";
    const ev4 = "storage/run_history/run-rp/evidence/4/assert.png";
    addEvent(db, s1, {
      seq: 1,
      kind: "act",
      evidence: ev1,
      detail: "tap 100,200",
      data_json: JSON.stringify({
        action: { action: "tap", x: 100, y: 200, via: "rid=btn_ok", why: "点确定" },
        size: [1080, 2400],
      }),
    });
    addEvent(db, s1, {
      seq: 2,
      kind: "act",
      evidence: ev2,
      detail: "tap 500,500",
      data_json: JSON.stringify({
        action: { action: "tap", x: 500, y: 500, via: "text=确定" },
        size: [1080, 2400],
      }),
    });
    addEvent(db, s1, {
      seq: 3,
      kind: "perm",
      evidence: ev3,
      detail: "点击 (300,700)",
      data_json: JSON.stringify({
        clicked: { center: [300, 700], rid: "com.zui.calendar:id/allow", text: "允许" },
      }),
    });
    addEvent(db, s1, {
      seq: 4,
      kind: "assert",
      evidence: ev4,
      detail: "断言通过",
      data_json: JSON.stringify({ kind: "assert" }),
    });

    // 会话 2：两个 act，末尾补「结果页面」帧
    const s2 = addSession(db, {
      run_id: "run-rp2",
      title: null,
      status: "FAIL",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T11:00:00",
    });
    addEvent(db, s2, {
      seq: 1,
      kind: "act",
      evidence: "storage/run_history/run-rp2/evidence/1/a.png",
      detail: "tap 10,20",
      data_json: JSON.stringify({
        action: { action: "tap", x: 10, y: 20, why: "第一步" },
        size: [100, 200],
      }),
    });
    addEvent(db, s2, {
      seq: 2,
      kind: "act",
      evidence: "storage/run_history/run-rp2/evidence/2/b.png",
      detail: "tap 30,40",
      data_json: JSON.stringify({ action: { action: "tap", x: 30, y: 40 } }),
    });

    // 会话 3：唯一的图缺失 → 不可播放、missing=1
    const s3 = addSession(db, {
      run_id: "run-rp3",
      title: "缺图",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T12:00:00",
    });
    addEvent(db, s3, {
      seq: 1,
      kind: "act",
      evidence: "storage/run_history/run-rp3/evidence/1/gone.png",
      detail: "tap 1,2",
      data_json: JSON.stringify({ action: { action: "tap", x: 1, y: 2 }, size: [100, 200] }),
    });
    // 会话 4：只有一张断言图，没有任何 x → 不补结果帧
    const s4 = addSession(db, {
      run_id: "run-rp4",
      title: "无点击",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T13:00:00",
    });
    addEvent(db, s4, {
      seq: 1,
      kind: "assert",
      evidence: "storage/run_history/run-rp4/evidence/1/c.png",
      detail: "断言",
      data_json: JSON.stringify({ kind: "assert" }),
    });
    db.close();

    // 落盘：截图（带 PNG 头尺寸）、dump.xml
    writeFile(path.join(root, ev1), pngWithSize(1080, 2400));
    writeFile(
      path.join(path.dirname(path.join(root, ev1)), "dump.xml"),
      '<hierarchy><node text="确定" resource-id="com.zui.calendar:id/btn_ok" content-desc="" bounds="[50,150][150,250]" />' +
        '<node text="" resource-id="com.zui.calendar:id/other" content-desc="" bounds="[0,0][10,10]" /></hierarchy>',
    );
    writeFile(path.join(root, ev2), pngWithSize(1080, 2400));
    writeFile(
      path.join(path.dirname(path.join(root, ev2)), "dump.xml"),
      '<hierarchy><node text="确定" resource-id="com.zui.calendar:id/cancel" content-desc="" bounds="[450,450][550,550]" /></hierarchy>',
    );
    writeFile(path.join(root, ev3), pngWithSize(1080, 2400));
    writeFile(
      path.join(path.dirname(path.join(root, ev3)), "dump.xml"),
      '<hierarchy><node text="允许" resource-id="com.zui.calendar:id/allow" content-desc="" bounds="[250,650][350,750]" /></hierarchy>',
    );
    writeFile(path.join(root, ev4), pngWithSize(1080, 2400));
    writeFile(path.join(root, "storage/run_history/run-rp2/evidence/1/a.png"), pngWithSize(100, 200));
    writeFile(path.join(root, "storage/run_history/run-rp2/evidence/2/b.png"), pngWithSize(100, 200));
    writeFile(path.join(root, "storage/run_history/run-rp4/evidence/1/c.png"), pngWithSize(1080, 2400));

    const srv = await startServer(dirs);
    try {
      // ── 会话 1 ──
      let r = await getJson(srv.url(`/android-test/api/sessions/${s1}/replay`));
      assert.equal(r.status, 200);
      let j = r.json;
      assert.equal(j.session_id, String(s1));
      assert.equal(j.title, "回放测试");
      assert.equal(j.status, "PASS");
      assert.equal(j.total, 4);
      assert.equal(j.missing, 0);
      assert.equal(j.playable, true);
      assert.deepEqual(
        Object.keys(j.frames[0]),
        ["seq", "kind", "evidence", "x", "y", "size", "action", "via", "why", "detail", "ok", "pre_evidence", "pre_size", "pre_ok", "hit_box", "hit_center"],
        "帧字段与旧接口一致",
      );
      const [f1, f2, f3, f4] = j.frames;
      // f1：首帧无 pre；rid 吸附到 btn_ok 中心
      assert.equal(f1.x, 100);
      assert.equal(f1.y, 200);
      assert.deepEqual(f1.size, [1080, 2400]);
      assert.equal(f1.action, "tap");
      assert.equal(f1.via, "rid=btn_ok");
      assert.equal(f1.why, "点确定");
      assert.equal(f1.detail, "tap 100,200");
      assert.equal(f1.ok, true);
      assert.equal(f1.pre_evidence, null);
      assert.equal(f1.pre_size, null);
      assert.equal(f1.pre_ok, false);
      assert.deepEqual(f1.hit_box, [50, 150, 150, 250]);
      assert.deepEqual(f1.hit_center, [100, 200]);
      // f2：pre = f1 的图；via text=确定 在 f1 的 dump 里吸附（不在点击点内 → 最近候选）
      assert.equal(f2.x, 500);
      assert.equal(f2.y, 500);
      assert.equal(f2.via, "text=确定");
      assert.equal(f2.why, "");
      assert.equal(f2.pre_evidence, ev1);
      assert.deepEqual(f2.pre_size, [1080, 2400]);
      assert.equal(f2.pre_ok, true);
      assert.deepEqual(f2.hit_box, [50, 150, 150, 250]);
      assert.deepEqual(f2.hit_center, [100, 200]);
      // f3：权限帧——无 action，x/y 来自 clicked.center，size 由 PNG 头读出，via 由 clicked 合成；不套 pre
      assert.equal(f3.kind, "perm");
      assert.equal(f3.x, 300);
      assert.equal(f3.y, 700);
      assert.deepEqual(f3.size, [1080, 2400]);
      assert.equal(f3.action, "点击");
      assert.equal(f3.via, "rid=allow text=允许");
      assert.equal(f3.pre_ok, false);
      assert.equal(f3.pre_evidence, null);
      assert.deepEqual(f3.hit_box, [250, 650, 350, 750]);
      assert.deepEqual(f3.hit_center, [300, 700]);
      // f4：无坐标断言帧 → x/y null，无 hit_box；末帧 x 为 null → 不补结果帧
      assert.equal(f4.kind, "assert");
      assert.equal(f4.x, null);
      assert.equal(f4.y, null);
      assert.equal(f4.action, "断言通过");
      assert.equal(f4.hit_box, null);
      assert.equal(f4.hit_center, null);

      // ── 会话 2：结果帧 + 标题回退 + 无 size 时由 PNG 头读 ──
      r = await getJson(srv.url(`/android-test/api/sessions/${s2}/replay`));
      assert.equal(r.status, 200);
      j = r.json;
      assert.equal(j.title, `会话 #${s2}`);
      assert.equal(j.total, 3);
      assert.equal(j.missing, 0);
      assert.equal(j.playable, true);
      assert.equal(j.frames[0].why, "第一步");
      assert.equal(j.frames[0].hit_box, null, "无 via → 不吸附");
      assert.deepEqual(j.frames[1].size, [100, 200], "data_json 无 size → PNG 头 [100,200]");
      assert.equal(j.frames[1].pre_evidence, "storage/run_history/run-rp2/evidence/1/a.png");
      const res = j.frames[2];
      assert.deepEqual(res, {
        seq: "2+",
        kind: "result",
        evidence: "storage/run_history/run-rp2/evidence/2/b.png",
        x: null,
        y: null,
        size: [100, 200],
        action: "结果页面",
        via: "",
        why: "第 2 步（tap）之后的画面",
        detail: "第 2 步执行之后的页面",
        ok: true,
        pre_evidence: null,
        pre_size: null,
        pre_ok: false,
        hit_box: null,
        hit_center: null,
      });

      // ── 会话 3：缺图 ──
      r = await getJson(srv.url(`/android-test/api/sessions/${s3}/replay`));
      assert.equal(r.status, 200);
      assert.equal(r.json.missing, 1);
      assert.equal(r.json.playable, false);
      assert.equal(r.json.frames.length, 1);
      assert.equal(r.json.frames[0].ok, false);

      // ── 会话 4：无点击 → 不补结果帧 ──
      r = await getJson(srv.url(`/android-test/api/sessions/${s4}/replay`));
      assert.equal(r.status, 200);
      assert.equal(r.json.total, 1);
      assert.equal(r.json.frames[0].hit_box, null);

      // 不存在 / 非法 sid → 404
      r = await getJson(srv.url("/android-test/api/sessions/99999/replay"));
      assert.equal(r.status, 404);
      assert.deepEqual(r.json, { error: "not found" });
      r = await getJson(srv.url("/android-test/api/sessions/abc/replay"));
      assert.equal(r.status, 404);
      assert.deepEqual(r.json, { error: "not found" });
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

// ── /api/sessions/<sid>/video ─────────────────────────────────────────

test("T6 /video：分片过滤（文件名/resolve/校验）、各种 404 文案", async () => {
  const root = tmpDir();
  try {
    const dirs = makeTarget(root);
    const db = new DatabaseSync(dirs.db);
    db.exec(SCHEMA);
    const sOk = addSession(db, {
      run_id: "run-vid",
      title: "有录屏",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    const sNoDir = addSession(db, {
      run_id: "run-gone",
      title: "目录没了",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    const sBadId = addSession(db, {
      run_id: "bad id!",
      title: "非法 run_id",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    const sNoManifest = addSession(db, {
      run_id: "run-nomani",
      title: "无 index",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    const sNoRun = addSession(db, {
      run_id: null,
      title: "无 run_id",
      status: "PASS",
      kind: "test",
      anomalies: "[]",
      started_at: "2026-12-20T10:00:00",
    });
    db.close();

    const vdir = path.join(dirs.storage, "run_history", "run-vid", "video");
    writeFile(path.join(vdir, "part-0.mp4"), Buffer.alloc(2048, 1));
    writeFile(path.join(vdir, "part-1.mp4"), Buffer.alloc(2048, 2));
    writeFile(path.join(vdir, "part-2.mp4"), Buffer.alloc(2048, 3));
    writeFile(path.join(vdir, "bad.mp4"), Buffer.alloc(2048, 4));
    writeFile(
      path.join(vdir, "index.json"),
      JSON.stringify({
        segments: [
          { file: "part-0.mp4", duration: 5, started_at: "2026-12-20T10:00:00" },
          { file: "part-1.mp4", duration: 6 },
          { file: "bad.mp4", duration: 7 },
          { file: "../part-0.mp4", duration: 8 },
          { file: "part-2.mp4", duration: 9 },
        ],
      }),
    );
    fs.mkdirSync(path.join(dirs.storage, "run_history", "run-nomani", "video"), { recursive: true });

    // 注入校验：part-1 无效；其余看文件是否存在且 >1KB
    const stubInfo = (fp) => {
      const name = path.basename(String(fp));
      if (name === "part-1.mp4") return { valid: false, reason: "stub-invalid" };
      try {
        const st = fs.statSync(fp);
        return { valid: st.isFile() && st.size > 1024 };
      } catch {
        return { valid: false };
      }
    };
    const srv = await startServer(dirs, { videoFileInfoImpl: stubInfo });
    try {
      let r = await getJson(srv.url(`/android-test/api/sessions/${sOk}/video`));
      assert.equal(r.status, 200);
      assert.deepEqual(r.json, {
        title: "有录屏",
        segments: [
          {
            file: "part-0.mp4",
            duration: 5,
            started_at: "2026-12-20T10:00:00",
            url: "/files/run_history/run-vid/video/part-0.mp4",
          },
          { file: "part-2.mp4", duration: 9, url: "/files/run_history/run-vid/video/part-2.mp4" },
        ],
      });
      // 返回的 url 可直接走 /files 播放（带 Range）
      r = await fetch(srv.url(`/android-test${r.json.segments[0].url}`), {
        headers: { Range: "bytes=0-15" },
      });
      assert.equal(r.status, 206);
      assert.equal(r.headers.get("content-range"), "bytes 0-15/2048");

      // 目录已不存在
      r = await getJson(srv.url(`/android-test/api/sessions/${sNoDir}/video`));
      assert.equal(r.status, 404);
      assert.equal(
        r.json.error,
        "该记录的运行目录已不存在（旧格式记录，没有可回放的录屏与证据）",
      );
      // run_id 非法 / 缺失
      for (const sid of [sBadId, sNoRun]) {
        r = await getJson(srv.url(`/android-test/api/sessions/${sid}/video`));
        assert.equal(r.status, 404);
        assert.equal(r.json.error, "该记录没有有效的录屏目录");
      }
      // 运行目录在但无 index.json
      r = await getJson(srv.url(`/android-test/api/sessions/${sNoManifest}/video`));
      assert.equal(r.status, 404);
      assert.equal(r.json.error, "该记录没有录屏");
      // 会话不存在
      r = await getJson(srv.url("/android-test/api/sessions/99999/video"));
      assert.equal(r.status, 404);
      assert.deepEqual(r.json, { error: "not found" });
      r = await getJson(srv.url("/android-test/api/sessions/xyz/video"));
      assert.equal(r.status, 404);
      assert.deepEqual(r.json, { error: "not found" });
    } finally {
      await srv.close();
    }
  } finally {
    rmrf(root);
  }
});

// ── video_file_info / reconcile_recording（真实 ffprobe/ffmpeg，可用才跑）──

function findFfmpeg() {
  const probe = findFfprobe();
  if (!probe) return null;
  const cand = path.join(path.dirname(probe), process.platform === "win32" ? "ffmpeg.exe" : "ffmpeg");
  try {
    if (fs.statSync(cand).isFile()) return cand;
  } catch {
    /* ignore */
  }
  return null;
}

test("T6 video_file_info：过小/不存在拒绝；有 ffprobe 时能识别真实视频流", async (t) => {
  const root = tmpDir();
  try {
    // 不存在 / 过小
    assert.deepEqual(videoFileInfo(path.join(root, "nope.mp4")), {
      valid: false,
      reason: "文件不存在或过小",
    });
    writeFile(path.join(root, "tiny.mp4"), Buffer.alloc(1024, 0));
    assert.equal(videoFileInfo(path.join(root, "tiny.mp4")).valid, false);

    if (!findFfprobe()) {
      t.skip("本机没有 ffprobe（PATH / WinGet），跳过真实视频流校验");
      return;
    }
    // 大于 1KB 但不是视频 → valid false
    writeFile(path.join(root, "fake.mp4"), Buffer.alloc(4096, 0x41));
    const fake = videoFileInfo(path.join(root, "fake.mp4"));
    assert.equal(fake.valid, false, "伪造 mp4 不应通过 ffprobe 校验");
    assert.equal(typeof fake.reason, "string");

    const ffmpeg = findFfmpeg();
    if (!ffmpeg) {
      t.skip("本机没有 ffmpeg，无法生成真实测试视频");
      return;
    }
    const real = path.join(root, "real.mp4");
    const gen = spawnSync(
      ffmpeg,
      [
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=64x48:d=0.3",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        real,
      ],
      { encoding: "utf8", timeout: 30000, windowsHide: true },
    );
    if (gen.status !== 0 || !fs.existsSync(real)) {
      t.skip(`ffmpeg 生成测试视频失败：${String(gen.stderr || "").slice(-200)}`);
      return;
    }
    const info = videoFileInfo(real);
    assert.equal(info.valid, true);
    assert.equal(info.width, 64);
    assert.equal(info.height, 48);
    assert.equal(typeof info.codec, "string");
    assert.equal(info.codec, "h264");

    // reconcile：worker 已死（不存在的 pid）→ 补登记分片、写 index.json / recording.json(partial)
    const vdir = path.join(root, "run_history", "run-orphan", "video");
    fs.mkdirSync(vdir, { recursive: true });
    fs.copyFileSync(real, path.join(vdir, "part-0.mp4"));
    writeFile(
      path.join(vdir, "recording.json"),
      JSON.stringify({ state: "recording", worker_pid: 999999999, serial: "SER-1", error: "" }),
    );
    writeFile(path.join(vdir, "index.json"), JSON.stringify({ segments: [] }));
    const status = reconcileRecording(vdir);
    assert.equal(status.state, "partial");
    const manifest = JSON.parse(fs.readFileSync(path.join(vdir, "index.json"), "utf8"));
    assert.equal(manifest.segments.length, 1);
    assert.equal(manifest.segments[0].file, "part-0.mp4");
    assert.equal(manifest.segments[0].width, 64);
    assert.equal(manifest.segments[0].height, 48);
    assert.ok(manifest.segments[0].size_bytes > 1024);

    // reconcile：pid 活着（用当前进程）→ 不改任何文件
    const vdir2 = path.join(root, "run_history", "run-alive", "video");
    fs.mkdirSync(vdir2, { recursive: true });
    writeFile(
      path.join(vdir2, "recording.json"),
      JSON.stringify({ state: "recording", worker_pid: process.pid, serial: "SER-2" }),
    );
    const before = fs.readFileSync(path.join(vdir2, "recording.json"), "utf8");
    const st2 = reconcileRecording(vdir2);
    assert.equal(st2.state, "recording");
    assert.equal(fs.readFileSync(path.join(vdir2, "recording.json"), "utf8"), before);
    assert.equal(fs.existsSync(path.join(vdir2, "index.json")), false, "worker 活着时不应补写 index.json");
  } finally {
    rmrf(root);
  }
});
