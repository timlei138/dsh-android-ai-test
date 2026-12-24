// 测试辅助：临时目录、fixture target、起临时 HTTP server。
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createHandler } from "../lib/routes.mjs";
import { resolveDirs } from "../lib/util.mjs";

export const silentLogger = { error() {}, warn() {}, info() {}, log() {} };

export function tmpDir(prefix = "atc-") {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

export function rmrf(dir) {
  try {
    fs.rmSync(dir, { recursive: true, force: true });
  } catch {
    /* ignore */
  }
}

export function writeFile(fp, content) {
  fs.mkdirSync(path.dirname(fp), { recursive: true });
  fs.writeFileSync(fp, content);
}

/**
 * 造一份最小 target：webui/index.html + webui/static/* + tools/（+ 可选 assets/storage）。
 * 返回 dirs（resolveDirs 结果，storage 等按 env 覆盖可选）。
 */
export function makeTarget(root, options = {}) {
  const { webui = true, tools = true, assets = true, storage = true } = options;
  fs.mkdirSync(root, { recursive: true });
  if (webui) {
    writeFile(
      path.join(root, "webui", "index.html"),
      '<!DOCTYPE html><html><head><link rel="stylesheet" href="static/style.css"></head><body><main id="main"></main><script src="static/app.js"></script></body></html>',
    );
    // 旧 webui 的布局：webui/index.html 直接引用 static/app.js → 路由 /static/app.js 映射到 webui/app.js
    writeFile(path.join(root, "webui", "app.js"), 'console.log("fixture app");\n');
    writeFile(path.join(root, "webui", "style.css"), "body{color:#000}\n");
  }
  if (tools) fs.mkdirSync(path.join(root, "tools"), { recursive: true });
  if (assets) {
    fs.mkdirSync(path.join(root, "assets", "cases"), { recursive: true });
    fs.mkdirSync(path.join(root, "assets", "knowledge"), { recursive: true });
  }
  if (storage) fs.mkdirSync(path.join(root, "storage"), { recursive: true });
  return resolveDirs(root, {});
}

/** 起一个监听随机端口的临时 server，handler 为插件 routes.createHandler(dirs)。 */
export async function startServer(dirs, options = {}) {
  const handler = createHandler(dirs, { logger: silentLogger, ...options });
  const server = http.createServer(handler);
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const addr = server.address();
  const base = `http://127.0.0.1:${addr.port}`;
  return {
    base,
    server,
    url: (p) => base + p,
    async close() {
      const done = new Promise((resolve) => server.close(() => resolve()));
      try {
        server.closeAllConnections?.();
      } catch {
        /* ignore */
      }
      await done;
    },
  };
}

/** fetch JSON helper：返回 {status, headers, json, text}。 */
export async function getJson(url, init) {
  const r = await fetch(url, init);
  const text = await r.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  return { status: r.status, headers: r.headers, json, text };
}

/** 递归列出目录下所有文件（相对路径，正斜杠）。 */
export function listFiles(root) {
  const out = [];
  const walk = (dir) => {
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const ent of entries) {
      const fp = path.join(dir, ent.name);
      if (ent.isDirectory()) walk(fp);
      else out.push(path.relative(root, fp).replace(/\\/g, "/"));
    }
  };
  walk(root);
  return out.sort();
}
