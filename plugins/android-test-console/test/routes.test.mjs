// T1：插件骨架的静态站点 / 路由骨架 / target 解析测试。
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { tmpDir, rmrf, makeTarget, startServer, writeFile } from "./helpers.mjs";
import { resolveDirs, resolveTarget, checkTarget, isWithin } from "../lib/util.mjs";
import { createHandler } from "../lib/routes.mjs";

test("静态站点：/、/index.html、/static/* 正常返回，MIME 与编码正确", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  const dirs = makeTarget(root);
  const srv = await startServer(dirs);
  t.after(() => srv.close());

  let r = await fetch(srv.url("/android-test/"));
  assert.equal(r.status, 200);
  assert.match(r.headers.get("content-type"), /^text\/html; charset=utf-8$/);
  const html = await r.text();
  assert.match(html, /fixture app|static\/app\.js/);

  r = await fetch(srv.url("/android-test/index.html"));
  assert.equal(r.status, 200);
  assert.equal(await r.text(), html);

  r = await fetch(srv.url("/android-test/static/app.js"));
  assert.equal(r.status, 200);
  assert.match(r.headers.get("content-type"), /^application\/javascript; charset=utf-8$/);
  assert.equal(await r.text(), 'console.log("fixture app");\n');

  r = await fetch(srv.url("/android-test/static/style.css"));
  assert.equal(r.status, 200);
  assert.match(r.headers.get("content-type"), /^text\/css; charset=utf-8$/);

  // HEAD：同 GET 状态码、无 body
  r = await fetch(srv.url("/android-test/"), { method: "HEAD" });
  assert.equal(r.status, 200);
  assert.equal(await r.text(), "");
});

test("前缀入口：/android-test 302 到 /android-test/；非本前缀路径 404", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  const dirs = makeTarget(root);
  const srv = await startServer(dirs);
  t.after(() => srv.close());

  let r = await fetch(srv.url("/android-test"), { redirect: "manual" });
  assert.equal(r.status, 302);
  assert.equal(r.headers.get("location"), "/android-test/");

  r = await fetch(srv.url("/android-test-other/"));
  assert.equal(r.status, 404);
  assert.deepEqual(await r.json(), { error: "not found" });

  r = await fetch(srv.url("/"));
  assert.equal(r.status, 404);
});

test("未知路径 / 未知 API → 404 JSON；静态路径的错误方法 → 405", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  const dirs = makeTarget(root);
  const srv = await startServer(dirs);
  t.after(() => srv.close());

  let r = await fetch(srv.url("/android-test/nope"));
  assert.equal(r.status, 404);
  assert.match(r.headers.get("content-type"), /^application\/json; charset=utf-8$/);
  assert.deepEqual(await r.json(), { error: "not found" });

  r = await fetch(srv.url("/android-test/api/nope"));
  assert.equal(r.status, 404);
  assert.deepEqual(await r.json(), { error: "not found" });

  r = await fetch(srv.url("/android-test/static/missing.js"));
  assert.equal(r.status, 404);
  assert.deepEqual(await r.json(), { error: "not found" });

  r = await fetch(srv.url("/android-test/static/app.js"), { method: "POST", body: "{}" });
  assert.equal(r.status, 405);
  assert.deepEqual(await r.json(), { error: "method not allowed" });
});

test("静态目录防穿越：../、%2e%2e、反斜杠、同前缀兄弟目录都 404", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  const dirs = makeTarget(root);
  writeFile(path.join(root, "secret.txt"), "TOP SECRET");
  writeFile(path.join(root, "webui-sibling", "x.txt"), "SIBLING");
  const srv = await startServer(dirs);
  t.after(() => srv.close());

  for (const p of [
    "/android-test/static/../secret.txt",
    "/android-test/static/..%2fsecret.txt",
    "/android-test/static/%2e%2e/secret.txt",
    "/android-test/static/..%5csecret.txt",
    "/android-test/static/..%5c..%5csecret.txt",
    "/android-test/static/%2e%2e%2f%2e%2e%2fsecret.txt",
    "/android-test/static/..%2fwebui-sibling%2fx.txt",
    "/android-test/static/sub/../../secret.txt",
  ]) {
    const r = await fetch(srv.url(p));
    assert.equal(r.status, 404, `${p} 应 404，实际 ${r.status}`);
    const text = await r.text();
    assert.ok(!text.includes("TOP SECRET") && !text.includes("SIBLING"), `${p} 泄露了目录外文件`);
  }
  // 空字节
  const r = await fetch(srv.url("/android-test/static/app.js%00.png"));
  assert.equal(r.status, 404);
});

test("target 无效：页面 503 可读文本页，API 503 JSON，不崩溃", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  // 情形 A：目录不存在
  const dirsA = resolveDirs(path.join(root, "does-not-exist"), {});
  const srvA = await startServer(dirsA);
  t.after(() => srvA.close());
  let r = await fetch(srvA.url("/android-test/"));
  assert.equal(r.status, 503);
  assert.match(r.headers.get("content-type"), /^text\/html; charset=utf-8$/);
  assert.match(await r.text(), /target/);
  r = await fetch(srvA.url("/android-test/static/app.js"));
  assert.equal(r.status, 503);
  r = await fetch(srvA.url("/android-test/api/sessions"));
  assert.equal(r.status, 503);
  assert.match(r.headers.get("content-type"), /^application\/json; charset=utf-8$/);
  const j = await r.json();
  assert.equal(typeof j.error, "string");
  assert.match(j.error, /target/);

  // 情形 B：目录存在但缺 webui/index.html 或 tools/
  const dirsB = makeTarget(path.join(root, "half"), { tools: false });
  const srvB = await startServer(dirsB);
  t.after(() => srvB.close());
  r = await fetch(srvB.url("/android-test/"));
  assert.equal(r.status, 503);
  r = await fetch(srvB.url("/android-test/api/sessions"));
  assert.equal(r.status, 503);
  assert.equal(checkTarget(dirsB.target), false);
});

test("resolveTarget：显式 target 优先；空则回退 ../../toolkit", () => {
  const pluginDir = path.resolve("C:/somewhere/plugins/android-test-console");
  assert.equal(resolveTarget(pluginDir, { target: "D:/x/toolkit" }), path.resolve("D:/x/toolkit"));
  assert.equal(resolveTarget(pluginDir, { target: "" }), path.resolve(pluginDir, "../../toolkit"));
  assert.equal(resolveTarget(pluginDir, {}), path.resolve(pluginDir, "../../toolkit"));
  assert.equal(resolveTarget(pluginDir, { target: "   " }), path.resolve(pluginDir, "../../toolkit"));
  // 本仓库插件目录回退到 share_v2/toolkit（真实存在且有效）
  const here = path.resolve(import.meta.dirname, "..");
  const fallback = resolveTarget(here, {});
  assert.equal(fallback, path.resolve(here, "../../toolkit"));
  assert.equal(checkTarget(fallback), true);
});

test("resolveDirs：环境变量优先，否则 <target>/*；不用 cwd", () => {
  const target = path.resolve("D:/x/toolkit");
  let d = resolveDirs(target, {});
  assert.equal(d.storage, path.join(target, "storage"));
  assert.equal(d.assets, path.join(target, "assets"));
  assert.equal(d.knowledge, path.join(target, "assets", "knowledge"));
  assert.equal(d.cases, path.join(target, "assets", "cases"));
  assert.equal(d.webui, path.join(target, "webui"));
  assert.equal(d.db, path.join(target, "storage", "test.db"));

  d = resolveDirs(target, {
    ANDROID_TEST_STORAGE: "D:/tmp/st",
    ANDROID_TEST_ASSETS: "D:/tmp/assets",
    ANDROID_TEST_KNOWLEDGE: "D:/tmp/kb",
  });
  assert.equal(d.storage, path.resolve("D:/tmp/st"));
  assert.equal(d.assets, path.resolve("D:/tmp/assets"));
  assert.equal(d.knowledge, path.resolve("D:/tmp/kb"));
  assert.equal(d.cases, path.join(path.resolve("D:/tmp/assets"), "cases"));

  d = resolveDirs(target, { ANDROID_TEST_STORAGE: "  ", ANDROID_TEST_ASSETS: "" });
  assert.equal(d.storage, path.join(target, "storage"));
  assert.equal(d.assets, path.join(target, "assets"));
});

test("isWithin：同前缀兄弟目录不算在内", () => {
  const root = path.resolve("D:/a/webui");
  assert.equal(isWithin(root, path.resolve("D:/a/webui/index.html")), true);
  assert.equal(isWithin(root, root), true);
  assert.equal(isWithin(root, path.resolve("D:/a/webui-sibling/x.txt")), false);
  assert.equal(isWithin(root, path.resolve("D:/a/secret.txt")), false);
});

test("createHandler 捕获内部异常 → 500 JSON（不把进程带崩）", async (t) => {
  const root = tmpDir("atc-t1-");
  t.after(() => rmrf(root));
  const dirs = makeTarget(root);
  // 用 getter 抛错模拟分发过程中的内部异常（这里在 checkTarget(dirs.target) 处触发）。
  const badDirs = {
    ...dirs,
    get target() {
      throw new Error("boom");
    },
  };
  const handler = createHandler(badDirs, { logger: { error() {} } });
  let status = 0;
  let body = "";
  const res = {
    headersSent: false,
    writableEnded: false,
    destroyed: false,
    statusCode: 0,
    setHeader() {},
    end(buf) {
      this.writableEnded = true;
      if (buf) body += buf.toString();
      status = this.statusCode;
    },
  };
  await handler({ method: "GET", url: "/android-test/static/app.js" }, res);
  assert.equal(status, 500);
  assert.deepEqual(JSON.parse(body), { error: "internal error" });
});
