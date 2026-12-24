// T4：用例 / case-specs / 知识库 API（/android-test/api/...）
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { tmpDir, rmrf, writeFile, makeTarget, startServer, getJson } from "./helpers.mjs";

const CAL = "com.zui.calendar";

function setup() {
  const root = tmpDir("atc-cases-");
  const dirs = makeTarget(root);
  const cases = path.join(root, "assets", "cases");
  const cal = path.join(cases, CAL);

  // 1) md + _steps.yaml（带 meta.case_id）
  writeFile(path.join(cal, `${CAL}_备注粘贴_146.md`), `# ${CAL}_备注粘贴_146\r\n\r\n## 步骤\r\n\r\n1. 长按\r\n`);
  writeFile(
    path.join(cal, `${CAL}_备注粘贴_146_steps.yaml`),
    `case: ${CAL}_备注粘贴_146\nmeta:\n  case_id: 146\n  author: "tester"\nsteps:\n  - n: 1\n`,
  );
  // 2) 重号 03 的两个用例（md）
  writeFile(path.join(cal, `${CAL}_启动应用_03.md`), "# 启动应用_03\n");
  writeFile(path.join(cal, `${CAL}_重要日倒数_03.md`), "# 重要日倒数_03\n");
  // 3) 只有 yaml 的用例（无 md）
  writeFile(path.join(cal, `${CAL}_只有描述_77.yaml`), "case: only\nmeta:\n  case_id: 77\n");
  // 4) 只有 md 的用例
  writeFile(path.join(cal, `${CAL}_新模块_88.md`), "# 新模块_88\n");
  // 5) 其它应用 / other 目录 / 根目录文件
  writeFile(path.join(cases, "com.android.settings", "com.android.settings_网络_05.md"), "# net\n");
  writeFile(path.join(cases, "other", "other_忽略_01.md"), "# ignore\n");
  writeFile(path.join(cases, "根目录_99.md"), "# root\n");
  // 6) 非 md/yaml 文件忽略
  writeFile(path.join(cal, "readme.txt"), "ignore\n");

  // 历史会话：验证 run_count / last_* 聚合与 resolve_case_stem 的四条路径
  const db = new DatabaseSync(path.join(root, "storage", "test.db"));
  db.exec(`CREATE TABLE sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    title TEXT,
    user_input TEXT,
    package TEXT,
    status TEXT,
    started_at TEXT,
    anomalies TEXT DEFAULT '[]'
  )`);
  const ins = db.prepare("INSERT INTO sessions (run_id, title, user_input, package, status, started_at) VALUES (?,?,?,?,?,?)");
  ins.run("run-1", `${CAL}_备注粘贴_146`, null, CAL, "PASS", "2026-12-01T10:00:00");
  ins.run("run-2", "重要日倒数_03", `# ${CAL}_重要日倒数_03\n\n步骤`, CAL, "FAIL", "2026-12-02T10:00:00");
  ins.run("run-3", `${CAL}_启动应用_03`, null, CAL, "BLOCKED", "2026-12-03T10:00:00");
  ins.run("run-4", "没有编号的标题", null, CAL, "ERROR", "2026-12-04T10:00:00");
  ins.run("run-5", "根目录_99", null, CAL, "RUNNING", "2026-12-05T10:00:00");
  ins.run("run-6", null, null, CAL, "PASS", "2026-12-06T10:00:00");
  db.close();

  // 知识库
  writeFile(path.join(root, "assets", "knowledge", "com.zui.calendar.md"), "# 日历知识\n");
  writeFile(path.join(root, "assets", "knowledge", "_system.md"), "# 系统\n");
  writeFile(path.join(root, "assets", "knowledge", "notes.txt"), "ignore\n");
  return { root, dirs, cases, cal };
}

test("GET /api/cases：扫描 + 历史聚合 + 过滤规则", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });

  const r = await getJson(srv.url("/android-test/api/cases"));
  assert.equal(r.status, 200);
  assert.ok(Array.isArray(r.json.items));
  const byId = new Map(r.json.items.map((it) => [it.id, it]));
  // other/ 目录被跳过；非 md/yaml 被跳过
  assert.ok(![...byId.keys()].some((k) => k.startsWith("other")));
  assert.ok(![...byId.keys()].includes("readme"));
  // 只有 yaml 的用例（没有 md）也在列表里：has_yaml=true, has_md=false
  const yamlOnly = byId.get(`${CAL}_只有描述_77`);
  assert.ok(yamlOnly, "只有 yaml 的用例应被扫描到");
  assert.equal(yamlOnly.has_yaml, true);
  assert.equal(yamlOnly.has_md, false);
  assert.equal(yamlOnly.has_steps, false);
  assert.equal(yamlOnly.case_number, "77");
  assert.equal(yamlOnly.run_count, 0);
  assert.equal(yamlOnly.last_status, null);

  const a = byId.get(`${CAL}_备注粘贴_146`);
  assert.ok(a, "备注粘贴_146 应被扫描到");
  assert.deepEqual(
    { ...a },
    {
      id: `${CAL}_备注粘贴_146`,
      title: `${CAL}_备注粘贴_146`,
      package: CAL,
      case_number: "146",
      has_md: true,
      has_yaml: false,
      has_steps: true,
      run_count: 1,
      last_status: "PASS",
      last_run_at: "2026-12-01T10:00:00",
      last_session_id: 1,
    },
  );

  // ③ 编号唯一 → 命中
  const b = byId.get(`${CAL}_重要日倒数_03`);
  assert.equal(b.run_count, 1);
  assert.equal(b.last_status, "FAIL");
  // ④ 标题前缀命中（启动应用_03 开头）
  const c = byId.get(`${CAL}_启动应用_03`);
  assert.equal(c.run_count, 1);
  assert.equal(c.last_status, "BLOCKED");
  // 根目录文件 package 为空串；历史聚合只查 cases/<package>/ 目录 → 挂不上（旧行为）
  const d = byId.get("根目录_99");
  assert.equal(d.package, "");
  assert.equal(d.case_number, "99");
  assert.equal(d.run_count, 0);
  assert.equal(d.last_status, null);
  // 其它应用
  assert.ok(byId.has("com.android.settings_网络_05"));
  assert.equal(byId.get("com.android.settings_网络_05").run_count, 0);
  assert.equal(byId.get("com.android.settings_网络_05").last_status, null);

  // 排序：按 (app, stem)
  const keys = r.json.items.map((it) => `${it.package}\u0000${it.id}`);
  const sorted = [...keys].sort((x, y) => (x < y ? -1 : x > y ? 1 : 0));
  assert.deepEqual(keys, sorted);
});

test("GET /api/cases/<key>：带 input 原文；缺 md 时退 yaml；未知 404", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const key = `${CAL}_备注粘贴_146`;
  const r = await getJson(srv.url(`/android-test/api/cases/${encodeURIComponent(key)}`));
  assert.equal(r.status, 200);
  assert.equal(r.json.id, key);
  assert.equal(r.json.input, `# ${key}\r\n\r\n## 步骤\r\n\r\n1. 长按\r\n`);

  // 只有 yaml 的用例：input 退化为 yaml 原文
  const y = await getJson(srv.url(`/android-test/api/cases/${encodeURIComponent(`${CAL}_只有描述_77`)}`));
  assert.equal(y.status, 200);
  assert.equal(y.json.id, `${CAL}_只有描述_77`);
  assert.equal(y.json.input, "case: only\nmeta:\n  case_id: 77\n");

  const miss = await getJson(srv.url("/android-test/api/cases/no_such_case_01"));
  assert.equal(miss.status, 404);

  // 路径穿越尝试 → 404（解码后含 / 不匹配任何 item）
  const bad = await getJson(srv.url("/android-test/api/cases/..%2F..%2Fpackage.json"));
  assert.equal(bad.status, 404);
});

test("POST /api/cases：新建校验、模板、CRLF 归一、重号 warn、409", async (t) => {
  const { root, dirs, cal } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const post = (body) =>
    getJson(srv.url("/android-test/api/cases"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });

  // bad body
  let r = await post("{not json");
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });

  // 必填
  r = await post({ package: CAL, module: "新模块", num: "" });
  assert.equal(r.status, 400);
  assert.equal(r.json.ok, false);
  assert.equal(r.json.error, "包名 / 模块 / 编号 三项均必填");

  // 编号格式
  r = await post({ package: CAL, module: "新模块", num: "1" });
  assert.equal(r.status, 400);
  assert.equal(r.json.error, "编号必须是 2-4 位数字（如 176）");

  // 包名格式
  r = await post({ package: "calendar", module: "新模块", num: "88" });
  assert.equal(r.status, 400);
  assert.equal(r.json.error, "包名格式不对：calendar（应形如 com.zui.calendar）");

  // 模块名非法字符
  r = await post({ package: CAL, module: "a b", num: "88" });
  assert.equal(r.status, 400);
  assert.equal(r.json.error, `模块名不能含空白或 \\ / : * ? " < > |：a b`);

  // 同名已存在 → 409
  r = await post({ package: CAL, module: "新模块", num: "88" });
  assert.equal(r.status, 409);
  assert.equal(r.json.ok, false);
  assert.match(r.json.error, /^已存在同名用例：com\.zui\.calendar_新模块_88\.md（编号 88 已被占用/);

  // 成功：空 content 用模板；\n → \r\n
  r = await post({ package: CAL, module: "模板", num: "42" });
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.equal(r.json.stem, `${CAL}_模板_42`);
  assert.equal(r.json.path, `assets/cases/${CAL}/${CAL}_模板_42.md`);
  assert.equal(r.json.warn, undefined);
  const fp = path.join(cal, `${CAL}_模板_42.md`);
  const text = fs.readFileSync(fp, "utf8");
  assert.equal(text, `# ${CAL}_模板_42\r\n\r\n## 步骤\r\n\r\n1. \r\n\r\n## 预期\r\n\r\n1. \r\n`);

  // 重号 warn：同包内已有 _88.md → 新建 另一模块_88 给出 warn
  r = await post({ package: CAL, module: "另一模块", num: "88", content: "# 另一模块_88\n" });
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.match(r.json.warn, /编号 88 在本应用内已有其它用例：/);
  assert.ok(r.json.warn.includes(`${CAL}_新模块_88`));
  assert.ok(r.json.warn.includes(`--case 另一模块_88`));
  // content 先 strip（旧行为）再 CRLF 归一 → 单行无尾换行
  assert.equal(fs.readFileSync(path.join(cal, `${CAL}_另一模块_88.md`), "utf8"), "# 另一模块_88");

  // 不合法模块名生成不合法 stem（含特殊字符被前面挡住，这里用纯符号模块名）
  r = await post({ package: CAL, module: "。", num: "88" });
  assert.equal(r.status, 400);
  assert.match(r.json.error, /生成的用例名不合法：/);

  // 新用例出现在列表里
  const list = await getJson(srv.url("/android-test/api/cases"));
  assert.ok(list.json.items.some((it) => it.id === `${CAL}_模板_42`));
});

test("POST /api/cases/<stem>/content：编辑校验与写回", async (t) => {
  const { root, dirs, cal } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const stem = `${CAL}_新模块_88`;
  const url = srv.url(`/android-test/api/cases/${encodeURIComponent(stem)}/content`);
  const post = (body, u = url) =>
    getJson(u, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });

  // bad body / 非字符串 content
  let r = await post("xx");
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });
  r = await post({ content: 123 });
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });

  // 空内容
  r = await post({ content: "  \n\t " });
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "用例原文不能为空" });

  // 成功：LF → CRLF，去 BOM
  r = await post({ content: "\ufeff# 改过了\n\n第二行\n" });
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.equal(r.json.path, `assets/cases/${CAL}/${stem}.md`);
  const text = fs.readFileSync(path.join(cal, `${stem}.md`), "utf8");
  assert.equal(text, "# 改过了\r\n\r\n第二行\r\n");
  assert.equal(r.json.bytes, Buffer.byteLength(text, "utf8"));
  assert.match(r.json.mtime, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);

  // 没有 md 的用例 → 404 指定文案
  r = await post({ content: "x" }, srv.url(`/android-test/api/cases/${encodeURIComponent(`${CAL}_只有描述_77`)}/content`));
  assert.equal(r.status, 404);
  assert.equal(r.json.error, "这条用例没有 .md 原文文件，无法编辑。（只有程序化描述 YAML 的用例不能在此改）");

  // 非法 stem（含空格 / 斜杠）
  r = await post({ content: "x" }, srv.url("/android-test/api/cases/bad%20name/content"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
  r = await post({ content: "x" }, srv.url("/android-test/api/cases/..%2F..%2Fevil/content"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
});

test("DELETE /api/cases/<stem>：删 md + _steps.yaml，历史与其它文件不动", async (t) => {
  const { root, dirs, cal } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  const stem = `${CAL}_备注粘贴_146`;
  const r = await getJson(srv.url(`/android-test/api/cases/${encodeURIComponent(stem)}`), { method: "DELETE" });
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.deepEqual(r.json.removed, [`${stem}.md`, `${stem}_steps.yaml`]);
  assert.equal(r.json.note, "只删了用例文件，历史测试记录未动");
  assert.ok(!fs.existsSync(path.join(cal, `${stem}.md`)));
  assert.ok(!fs.existsSync(path.join(cal, `${stem}_steps.yaml`)));
  // 其它用例与数据库不受影响
  assert.ok(fs.existsSync(path.join(cal, `${CAL}_启动应用_03.md`)));
  assert.ok(fs.existsSync(path.join(root, "storage", "test.db")));

  // 再删 → 404
  const again = await getJson(srv.url(`/android-test/api/cases/${encodeURIComponent(stem)}`), { method: "DELETE" });
  assert.equal(again.status, 404);
  assert.deepEqual(again.json, { ok: false, error: "用例文件不存在" });

  // 非法名
  const bad = await getJson(srv.url("/android-test/api/cases/a%20b"), { method: "DELETE" });
  assert.equal(bad.status, 400);
  assert.deepEqual(bad.json, { error: "bad name" });
  const bad2 = await getJson(srv.url("/android-test/api/cases/..%2F..%2Ftest.db"), { method: "DELETE" });
  assert.equal(bad2.status, 400);
  assert.deepEqual(bad2.json, { error: "bad name" });
});

test("知识库：列表 / 读取 / 保存 / 名称校验", async (t) => {
  const { root, dirs } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });

  let r = await getJson(srv.url("/android-test/api/knowledge"));
  assert.equal(r.status, 200);
  assert.deepEqual(
    r.json.items.map((it) => it.name),
    ["_system.md", "com.zui.calendar.md"],
  );
  for (const it of r.json.items) {
    assert.equal(typeof it.size, "number");
    assert.match(it.mtime, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
  }

  r = await getJson(srv.url("/android-test/api/knowledge/com.zui.calendar.md"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { name: "com.zui.calendar.md", content: "# 日历知识\n" });

  // 不存在
  r = await getJson(srv.url("/android-test/api/knowledge/nope.md"));
  assert.equal(r.status, 404);
  assert.deepEqual(r.json, { error: "not found" });

  // 非法名
  r = await getJson(srv.url("/android-test/api/knowledge/a%20b.md"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
  r = await getJson(srv.url("/android-test/api/knowledge/..%2F..%2Fevil.md"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
  r = await getJson(srv.url("/android-test/api/knowledge/sub%2Fa.md"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });

  // 保存（新建 + 覆盖），不归一换行
  const post = (body, u = srv.url("/android-test/api/knowledge/com.zui.calendar.md")) =>
    getJson(u, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });
  r = await post({ content: "# 新知识\nline2\n" });
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { ok: true });
  assert.equal(fs.readFileSync(path.join(root, "assets", "knowledge", "com.zui.calendar.md"), "utf8"), "# 新知识\nline2\n");

  r = await post({ content: "x" }, srv.url("/android-test/api/knowledge/new_one.md"));
  assert.equal(r.status, 200);
  assert.equal(fs.readFileSync(path.join(root, "assets", "knowledge", "new_one.md"), "utf8"), "x");

  // bad body / 非字符串 content
  r = await post("nope");
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });
  r = await post({ content: 5 });
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad body" });

  // 非法名 POST
  r = await post({ content: "x" }, srv.url("/android-test/api/knowledge/bad%20name.md"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
  r = await post({ content: "x" }, srv.url("/android-test/api/knowledge/..%2Fescape.md"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
});

test("case-specs：列表 / 读取 / rendered / POST 403 只读 / 名称校验", async (t) => {
  const { root, dirs, cal } = setup();
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });

  let r = await getJson(srv.url("/android-test/api/case-specs"));
  assert.equal(r.status, 200);
  const items = r.json.items;
  // 只有 yaml 且有 md 的才会出现：备注粘贴_146_steps.yaml 与 只有描述_77.yaml（无 md → 跳过）
  assert.deepEqual(
    items.map((it) => it.title),
    [`${CAL}_备注粘贴_146_steps`],
  );
  const it = items[0];
  assert.equal(it.name, `${CAL}_备注粘贴_146_steps.yaml`);
  assert.equal(it.has_md, true);
  assert.equal(it.case_id, 146);
  assert.equal(typeof it.size, "number");
  assert.match(it.mtime, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);

  // GET /api/case-specs/<title> → yaml 原文
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(it.title)}`));
  assert.equal(r.status, 200);
  assert.equal(r.json.name, `${CAL}_备注粘贴_146_steps.yaml`);
  assert.match(r.json.content, /^case: com\.zui\.calendar_备注粘贴_146\n/);

  // rendered：_steps 标题按旧语义找不到 `xxx_steps.md` → 404 not rendered yet
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(it.title)}/rendered`));
  assert.equal(r.status, 404);
  assert.deepEqual(r.json, { error: "not rendered yet" });
  // 去掉 _steps 的标题可以拿到 md 原文
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(`${CAL}_备注粘贴_146`)}/rendered`));
  assert.equal(r.status, 200);
  assert.equal(r.json.name, `${CAL}_备注粘贴_146.md`);
  assert.match(r.json.content, /^# com\.zui\.calendar_备注粘贴_146/);

  // 普通标题 rendered：有 md
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(`${CAL}_新模块_88`)}/rendered`));
  assert.equal(r.status, 200);
  assert.equal(r.json.content, "# 新模块_88\n");
  // 普通标题 rendered：无 md → 404
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(`${CAL}_只有描述_77`)}/rendered`));
  assert.equal(r.status, 404);
  assert.deepEqual(r.json, { error: "not rendered yet" });

  // 只有 yaml 的：GET 200，rendered 404
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(`${CAL}_只有描述_77`)}`));
  assert.equal(r.status, 200);
  assert.equal(r.json.name, `${CAL}_只有描述_77.yaml`);

  // 不存在
  r = await getJson(srv.url("/android-test/api/case-specs/no_such_spec"));
  assert.equal(r.status, 404);
  assert.deepEqual(r.json, { error: "not found" });

  // 非法名
  r = await getJson(srv.url("/android-test/api/case-specs/bad%20name"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
  r = await getJson(srv.url("/android-test/api/case-specs/..%2F..%2Fx/rendered"));
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });

  // POST 一律 403 readonly
  r = await getJson(srv.url(`/android-test/api/case-specs/${encodeURIComponent(`${CAL}_只有描述_77`)}`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: "hack" }),
  });
  assert.equal(r.status, 403);
  assert.equal(r.json.readonly, true);
  assert.equal(r.json.error, "用例程序化描述为只读，不支持通过 WebUI 修改。如需调整请直接编辑文件并重新渲染。");
  // 文件未被改动
  assert.equal(fs.readFileSync(path.join(cal, `${CAL}_只有描述_77.yaml`), "utf8"), "case: only\nmeta:\n  case_id: 77\n");

  // POST 非法名 → 400
  r = await getJson(srv.url("/android-test/api/case-specs/bad%20name"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  assert.equal(r.status, 400);
  assert.deepEqual(r.json, { error: "bad name" });
});

test("无数据库 / 无 cases 目录时降级不崩", async (t) => {
  const root = tmpDir("atc-cases-empty-");
  const dirs = makeTarget(root);
  // 删掉 test.db 与 cases 目录（makeTarget 只建空 cases）
  const srv = await startServer(dirs);
  t.after(async () => {
    await srv.close();
    rmrf(root);
  });
  let r = await getJson(srv.url("/android-test/api/cases"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });
  r = await getJson(srv.url("/android-test/api/case-specs"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });
  r = await getJson(srv.url("/android-test/api/knowledge"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });

  fs.rmSync(path.join(root, "assets", "cases"), { recursive: true, force: true });
  fs.rmSync(path.join(root, "assets", "knowledge"), { recursive: true, force: true });
  r = await getJson(srv.url("/android-test/api/cases"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });
  r = await getJson(srv.url("/android-test/api/case-specs"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });
  r = await getJson(srv.url("/android-test/api/knowledge"));
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { items: [] });
  // 写知识库会自动建目录
  r = await getJson(srv.url("/android-test/api/knowledge/fresh.md"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: "hello" }),
  });
  assert.equal(r.status, 200);
  assert.equal(fs.readFileSync(path.join(root, "assets", "knowledge", "fresh.md"), "utf8"), "hello");
});
