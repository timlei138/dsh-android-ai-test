// T5：看板（/api/modules、/api/dashboard）与视觉模型配置（/api/vision*）。
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, writeFile, makeTarget, startServer, getJson } from "./helpers.mjs";

const CAL = "com.zui.calendar";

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

function localDate(d = new Date()) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function setup() {
  const root = tmpDir("atc-dash-");
  const dirs = makeTarget(root);
  const cases = path.join(root, "assets", "cases");
  const cal = path.join(cases, CAL);
  // 4 条日历用例：分别 PASS / FAIL / BLOCKED / ERROR
  writeFile(path.join(cal, `${CAL}_甲_01.md`), "# 甲_01\n");
  writeFile(path.join(cal, `${CAL}_乙_02.md`), "# 乙_02\n");
  writeFile(path.join(cal, `${CAL}_丙_03.md`), "# 丙_03\n");
  writeFile(path.join(cal, `${CAL}_丁_04.md`), "# 丁_04\n");
  // 另一应用 1 条（从未跑过）
  writeFile(path.join(cases, "com.android.settings", "com.android.settings_网络_05.md"), "# net\n");
  // other/ 不参与统计
  writeFile(path.join(cases, "other", "other_忽略_06.md"), "# ignore\n");

  const db = new DatabaseSync(dirs.db);
  db.exec(SCHEMA);
  const ins = db.prepare(
    "INSERT INTO sessions(run_id,title,package,status,kind,anomalies,reversal_from,started_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?)",
  );
  ins.run("r1", `${CAL}_甲_01`, CAL, "PASS", "test", "[]", "", "2026-12-20T10:00:00", "2026-12-20T10:01:00");
  ins.run("r2", `${CAL}_乙_02`, CAL, "FAIL", "test", JSON.stringify([{ type: "crash" }]), "", "2026-12-20T11:00:00", "2026-12-20T11:01:00");
  ins.run("r3", `${CAL}_丙_03`, CAL, "BLOCKED", "test", "[]", "", "2026-12-21T10:00:00", "2026-12-21T10:01:00");
  ins.run("r4", `${CAL}_丁_04`, CAL, "ERROR", "test", "[]", "", "2026-12-21T11:00:00", "2026-12-21T11:01:00");
  ins.run("r5", "今天的会话_77", CAL, "running", "test", "[]", "", `${localDate()}T09:00:00`, null);
  // 非 test 类型：不进 sessions 统计 / recent
  ins.run("r6", "调试会话", CAL, "PASS", "diag", "[]", "", `${localDate()}T08:00:00`, `${localDate()}T08:01:00`);
  db.close();
  return { root, dirs };
}

test("GET /api/modules：按包聚合用例统计（与用例库同源）", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const r = await getJson(srv.url("/android-test/api/modules"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, {
    modules: [
      { package: "com.android.settings", total: 1, pass: 0, fail: 0, blocked: 0, error: 0, never_run: 1 },
      { package: CAL, total: 4, pass: 1, fail: 1, blocked: 1, error: 1, never_run: 0 },
    ],
  });
});

test("GET /api/dashboard：overview + modules + recent + sessions 统计", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const r = await getJson(srv.url("/android-test/api/dashboard"));
  assert.equal(r.status, 200);
  const d = r.json;
  assert.deepEqual(d.overview, { total: 5, pass: 1, fail: 1, blocked: 1, error: 1, never_run: 1 });
  assert.equal(d.modules.length, 2);
  assert.deepEqual(d.modules[0], {
    package: "com.android.settings",
    total: 1,
    pass: 0,
    fail: 0,
    blocked: 0,
    error: 0,
    never_run: 1,
  });
  // sessions 统计（只统计 kind='test'）
  assert.equal(d.sessions.PASS, 1);
  assert.equal(d.sessions.FAIL, 1);
  assert.equal(d.sessions.BLOCKED, 1);
  assert.equal(d.sessions.ERROR, 1);
  assert.equal(d.sessions.RUNNING, 1);
  assert.equal(d.sessions.total, 5);
  assert.equal(typeof d.sessions.anomaly, "object");
  assert.equal(d.sessions.anomaly.fail_with_crash, 1);
  // recent：最近 3 天（含今天）按天聚合，只含 kind='test'
  assert.ok(Array.isArray(d.recent));
  const today = d.recent.find((x) => x.day === localDate());
  assert.ok(today, "recent 应包含今天的记录");
  assert.equal(today.total, 1);
  assert.equal(today.other, 1); // running 不算 PASS/FAIL/BLOCKED
  assert.ok(!d.recent.some((x) => x.day === "2026-12-20"), "超出 3 天的旧记录不进 recent");
});

test("看板/模块在无库、无 cases 时降级不崩", async (t) => {
  const root = tmpDir("atc-dash-empty-");
  const dirs = makeTarget(root);
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  let r = await getJson(srv.url("/android-test/api/modules"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { modules: [] });
  r = await getJson(srv.url("/android-test/api/dashboard"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json.overview, { total: 0, pass: 0, fail: 0, blocked: 0, error: 0, never_run: 0 });
  assert.deepEqual(r.json.modules, []);
  assert.deepEqual(r.json.recent, []);
  // 无库：只有基础计数，没有 anomaly 键（与旧一致）
  assert.deepEqual(r.json.sessions, { PASS: 0, FAIL: 0, BLOCKED: 0, ERROR: 0, RUNNING: 0, total: 0 });
});

test("GET/POST /api/vision：保存、脱敏回显、api_key 留空保留原值、坏文件降级", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const vurl = srv.url("/android-test/api/vision");
  const post = (body, u = vurl) =>
    getJson(u, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });

  // 初始：无 vision.json → 空串
  let r = await getJson(vurl);
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { base_url: "", model: "", api_key_masked: "" });

  // bad body
  r = await post("{oops");
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });

  // 保存完整配置
  const key = "sk-1234567890abcdef";
  r = await post({ base_url: " https://vision.example.com/v1/ ", model: " qwen-vl ", api_key: ` ${key} ` });
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { ok: true });
  const file = path.join(root, "storage", "vision.json");
  const raw = fs.readFileSync(file, "utf8");
  assert.equal(
    raw,
    JSON.stringify({ base_url: "https://vision.example.com/v1/", model: "qwen-vl", api_key: key }, null, 2),
  );
  assert.ok(!raw.endsWith("\n"), "与旧 json.dumps 一致：无尾换行");

  // GET 只回脱敏后的 key，绝无明文
  r = await getJson(vurl);
  assert.equal(r.status, 200);
  assert.equal(r.json.base_url, "https://vision.example.com/v1/");
  assert.equal(r.json.model, "qwen-vl");
  assert.equal(r.json.api_key, undefined);
  assert.equal(r.json.api_key_masked, "sk-1" + "*".repeat(key.length - 8) + "cdef");
  assert.ok(!r.text.includes(key), "GET /api/vision 不得包含 api_key 明文");

  // api_key 留空 = 保留原值；只改 model
  r = await post({ base_url: "https://vision.example.com/v1", model: "qwen-vl-2", api_key: "" });
  assert.equal(r.status, 200);
  let conf = JSON.parse(fs.readFileSync(file, "utf8"));
  assert.equal(conf.model, "qwen-vl-2");
  assert.equal(conf.api_key, key);
  assert.equal(conf.base_url, "https://vision.example.com/v1");

  // 空白 api_key 永远不覆盖已有 key（旧语义：无法经 API 清空 api_key）
  r = await post({ api_key: "   " });
  assert.equal(r.status, 200);
  conf = JSON.parse(fs.readFileSync(file, "utf8"));
  assert.equal(conf.api_key, key);
  // 其余字段按提交值覆盖（空串 → 清空），与旧循环逻辑一致
  assert.equal(conf.model, "");
  assert.equal(conf.base_url, "");

  // 短 key（<=8）全星号；恰好 8 位也全星号
  r = await post({ api_key: "short" });
  assert.equal(r.status, 200);
  r = await getJson(vurl);
  assert.equal(r.json.api_key_masked, "*****");
  r = await post({ api_key: "12345678" });
  r = await getJson(vurl);
  assert.equal(r.json.api_key_masked, "********");
  r = await post({ api_key: "123456789" });
  r = await getJson(vurl);
  assert.equal(r.json.api_key_masked, "1234*6789");

  // vision.json 损坏 → 降级为空配置
  fs.writeFileSync(file, "{not json", "utf8");
  r = await getJson(vurl);
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { base_url: "", model: "", api_key_masked: "" });
  // 非对象 JSON 也降级
  fs.writeFileSync(file, "[1,2,3]", "utf8");
  r = await getJson(vurl);
  assert.deepEqual(r.json, { base_url: "", model: "", api_key_masked: "" });
});

test("POST /api/vision/test：不完整配置、成功、各类 HTTP 错误、网络不可达", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  // 假上游：按 model 名决定响应
  const seen = [];
  const upstream = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const text = Buffer.concat(chunks).toString("utf8");
    let body = null;
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
    seen.push({ url: req.url, headers: req.headers, body });
    const model = body && body.model;
    const json = (code, obj) => {
      res.writeHead(code, { "Content-Type": "application/json" });
      res.end(JSON.stringify(obj));
    };
    if (model === "ok-model") {
      return json(200, { choices: [{ message: { content: "可用" } }], usage: { total_tokens: 12 } });
    }
    if (model === "long-reply") {
      return json(200, { choices: [{ message: { content: "x".repeat(500) } }] });
    }
    if (model === "no-choices") return json(200, { foo: 1 });
    if (model === "http-401") {
      res.writeHead(401, { "Content-Type": "text/plain" });
      return res.end("unauthorized: bad key");
    }
    if (model === "http-403") {
      res.writeHead(403, { "Content-Type": "text/plain" });
      return res.end("forbidden");
    }
    if (model === "http-404") {
      res.writeHead(404, { "Content-Type": "text/plain" });
      return res.end("no such model");
    }
    if (model === "http-400") {
      res.writeHead(400, { "Content-Type": "text/plain" });
      return res.end("bad image size");
    }
    if (model === "http-500") {
      res.writeHead(500, { "Content-Type": "text/plain" });
      return res.end("x".repeat(600));
    }
    return json(200, { choices: [{ message: { content: "ok" } }] });
  });
  await new Promise((resolve) => upstream.listen(0, "127.0.0.1", resolve));
  const upBase = `http://127.0.0.1:${upstream.address().port}/v1`;

  t.after(async () => {
    await srv.close();
    await new Promise((resolve) => {
      upstream.closeAllConnections?.();
      upstream.close(() => resolve());
    });
    rmrf(root);
  });

  const vurl = srv.url("/android-test/api/vision");
  const turl = srv.url("/android-test/api/vision/test");
  const post = (u, body) =>
    getJson(u, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });
  const setConf = async (model, key = "sk-test-key", base = upBase) => {
    const r = await post(vurl, { base_url: base, model, api_key: key });
    assert.equal(r.status, 200);
  };

  // 不完整配置 → 直接失败，不发请求
  await post(vurl, { base_url: "", model: "", api_key: "" });
  let r = await post(turl, "{}");
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { ok: false, error: "配置不完整（base_url / model / api_key 均必填）" });
  await post(vurl, { base_url: upBase, model: "ok-model", api_key: "" });
  r = await post(turl, "{}");
  assert.deepEqual(r.json, { ok: false, error: "配置不完整（base_url / model / api_key 均必填）" });
  assert.equal(seen.length, 0, "配置不完整时不应发上游请求");

  // 成功：请求体形状、鉴权头、tiny png
  await setConf("ok-model", "sk-test-key");
  r = await post(turl, "{}");
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.equal(typeof r.json.latency_ms, "number");
  assert.ok(r.json.latency_ms >= 0);
  assert.equal(r.json.model, "ok-model");
  assert.equal(r.json.reply, "可用");
  assert.deepEqual(r.json.usage, { total_tokens: 12 });
  assert.equal(r.json.hint, "连通成功：鉴权与模型均可用");
  assert.ok(!r.text.includes("sk-test-key"), "测试结果不得泄露 api_key");
  assert.equal(seen.length, 1);
  const req1 = seen[0];
  assert.equal(req1.url, "/v1/chat/completions");
  assert.equal(req1.headers["content-type"], "application/json");
  assert.equal(req1.headers.authorization, "Bearer sk-test-key");
  assert.equal(req1.body.model, "ok-model");
  assert.equal(req1.body.max_tokens, 20);
  assert.equal(req1.body.messages[0].role, "user");
  assert.equal(req1.body.messages[0].content[0].text, "回复两个字：可用");
  const img = req1.body.messages[0].content[1].image_url.url;
  assert.ok(img.startsWith("data:image/png;base64,"));
  const png = Buffer.from(img.slice("data:image/png;base64,".length), "base64");
  assert.equal(png.length, 329);
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");

  // reply 截断 200 字符
  await setConf("long-reply");
  r = await post(turl, "{}");
  assert.equal(r.json.ok, true);
  assert.equal(r.json.reply.length, 200);

  // 200 但缺 choices → 失败 + 网络类 hint
  await setConf("no-choices");
  r = await post(turl, "{}");
  assert.equal(r.json.ok, false);
  assert.match(r.json.error, /choices/);
  assert.equal(r.json.hint, "网络不可达或 base_url 写错（需含 http(s):// 与 /v1 前缀，视服务而定）");

  // 401/403
  await setConf("http-401");
  r = await post(turl, "{}");
  assert.equal(r.json.ok, false);
  assert.equal(r.json.error, "HTTP 401 Unauthorized");
  assert.equal(r.json.detail, "unauthorized: bad key");
  assert.equal(r.json.hint, "401/403 多为 api_key 错误");

  await setConf("http-403");
  r = await post(turl, "{}");
  assert.equal(r.json.error, "HTTP 403 Forbidden");
  assert.equal(r.json.hint, "401/403 多为 api_key 错误");

  // 404
  await setConf("http-404");
  r = await post(turl, "{}");
  assert.equal(r.json.error, "HTTP 404 Not Found");
  assert.equal(r.json.hint, "404 多为 base_url 少了或多了 /v1");

  // 400
  await setConf("http-400");
  r = await post(turl, "{}");
  assert.equal(r.json.error, "HTTP 400 Bad Request");
  assert.equal(r.json.detail, "bad image size");
  assert.equal(r.json.hint, "400 多为请求内容问题（如测试图尺寸不合规）；配置本身可能没填错");

  // 500：detail 截断到 300，通用 hint
  await setConf("http-500");
  r = await post(turl, "{}");
  assert.equal(r.json.error, "HTTP 500 Internal Server Error");
  assert.equal(r.json.detail.length, 300);
  assert.equal(r.json.hint, "按 detail 里的 message 定位；鉴权类看 api_key，路径类看 base_url");

  // 网络不可达
  await setConf("ok-model", "sk-test-key", "http://127.0.0.1:1/v1");
  r = await post(turl, "{}");
  assert.equal(r.json.ok, false);
  assert.match(r.json.error, /^[A-Za-z]*Error: /);
  assert.equal(r.json.hint, "网络不可达或 base_url 写错（需含 http(s):// 与 /v1 前缀，视服务而定）");
  assert.ok(!r.text.includes("sk-test-key"));

  // GET /api/vision/test 不提供（只允许 POST）
  const g = await getJson(turl);
  assert.equal(g.status, 404);
  assert.deepEqual(g.json, { error: "not found" });
});
