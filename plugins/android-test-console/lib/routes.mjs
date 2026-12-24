// Android 测试控制台 —— 路由分发器（纯函数，不依赖 Cordis，可单测）。
//
// 所有路由都挂在 /android-test 前缀下：
//   /android-test/、/android-test/index.html、/android-test/static/*  → <target>/webui/*
//   /android-test/files/*                                            → <storage>/*（Range）
//   /android-test/api/*                                              → 旧 webui.py 的 JSON API
//
// 与旧 webui.py 的差别（D7）：不再做 Host/Origin 守卫（DSH webServer 路由默认 auth），
// 但保留全部路径校验（SPEC_NAME_RE / MD_NAME_RE / resolve 后必须在根目录内）。
import fs from "node:fs";
import path from "node:path";
import {
  PREFIX,
  BadBody,
  mimeFor,
  sendJson,
  sendText,
  sendBytes,
  readJsonBody,
  checkTarget,
  isWithin,
  safeDecode,
} from "./util.mjs";

const TARGET_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Android 测试控制台 · 未配置</title></head>
<body style="font-family:system-ui,sans-serif;padding:24px;line-height:1.7">
<h2>Android 测试控制台暂不可用（503）</h2>
<p>工具层目录（target）未配置或无效，页面资源与接口无法提供。</p>
<p>请在 DSH 插件 <code>android-test-console</code> 的 <code>config.target</code> 中指定 toolkit 目录（需包含 <code>webui/index.html</code> 与 <code>tools/</code>），
或运行 <code>python install.py --wire</code> 自动回填后重启。</p>
</body></html>`;

const TARGET_TEXT = "Android 测试控制台暂不可用（503）：工具层目录（target）未配置或无效。请在插件 android-test-console 的 config.target 指定包含 webui/index.html 与 tools/ 的 toolkit 目录。";

/** 静态文件：<webui>/<rel>，resolve 后必须在 webui 目录内。 */
export function serveStatic(res, dirs, rel) {
  if (typeof rel !== "string" || rel.includes("\0")) return sendJson(res, 404, { error: "not found" });
  let fp;
  try {
    fp = path.resolve(dirs.webui, rel);
  } catch {
    return sendJson(res, 404, { error: "not found" });
  }
  if (!isWithin(dirs.webui, fp)) return sendJson(res, 404, { error: "not found" });
  let st;
  try {
    st = fs.statSync(fp);
  } catch {
    return sendJson(res, 404, { error: "not found" });
  }
  if (!st.isFile()) return sendJson(res, 404, { error: "not found" });
  let body;
  try {
    body = fs.readFileSync(fp);
  } catch {
    return sendJson(res, 404, { error: "not found" });
  }
  return sendBytes(res, 200, body, mimeFor(fp));
}

/**
 * 创建 HTTP handler：handler(req, res) 处理挂载在 prefix 下的请求。
 * dirs 为 resolveDirs() 的结果（可注入便于测试）。
 */
export function createHandler(dirs, options = {}) {
  const prefix = options.prefix ?? PREFIX;
  const logger = options.logger || console;
  return async function handler(req, res) {
    try {
      await dispatch(req, res, dirs, { prefix, logger });
    } catch (err) {
      try {
        logger.error?.("[android-test-console] handler error:", err && err.stack ? err.stack : err);
      } catch {
        /* ignore */
      }
      if (!res.headersSent) sendJson(res, 500, { error: "internal error" });
      else if (!res.writableEnded) {
        try {
          res.end();
        } catch {
          /* ignore */
        }
      }
    }
  };
}

/**
 * 分发一次请求。req.url 为原始请求目标（含 /android-test 前缀与 query）。
 * 返回 Promise<void>。
 */
export async function dispatch(req, res, dirs, options = {}) {
  const prefix = options.prefix ?? PREFIX;
  const method = String(req.method || "GET").toUpperCase();
  const raw = String(req.url || "/");
  const qi = raw.indexOf("?");
  const rawPath = qi >= 0 ? raw.slice(0, qi) : raw;
  const query = new URLSearchParams(qi >= 0 ? raw.slice(qi + 1) : "");

  // 前缀校验：只接受 /android-test 本身或 /android-test/...
  if (rawPath === prefix) {
    if (method === "GET" || method === "HEAD") {
      res.statusCode = 302;
      res.setHeader("Location", `${prefix}/`);
      res.setHeader("Content-Length", "0");
      res.end();
      return;
    }
    return sendJson(res, 404, { error: "not found" });
  }
  if (!rawPath.startsWith(`${prefix}/`)) return sendJson(res, 404, { error: "not found" });
  const p = rawPath.slice(prefix.length); // 以 "/" 开头

  // target 无效：静态/页面 503 可读文本页；API 503 JSON。不崩溃。
  if (!checkTarget(dirs && dirs.target)) {
    if (p.startsWith("/api/")) return sendJson(res, 503, { error: TARGET_TEXT });
    if (p.startsWith("/files/")) return sendJson(res, 503, { error: TARGET_TEXT });
    return sendText(res, 503, TARGET_HTML, "text/html");
  }

  const isRead = method === "GET" || method === "HEAD";

  // ── 静态资源 ────────────────────────────────────────────────
  if (isRead) {
    if (p === "/" || p === "/index.html") return serveStatic(res, dirs, "index.html");
    if (p.startsWith("/static/")) return serveStatic(res, dirs, p.slice("/static/".length));
  }

  // ── 其余路由由后续任务挂载（T3–T6）──────────────────────────
  // 方法不匹配：对已知静态路径给出 405；其它一律 404 JSON（与旧 webui 对齐）。
  if (!isRead && (p === "/" || p === "/index.html" || p.startsWith("/static/"))) {
    return sendJson(res, 405, { error: "method not allowed" });
  }
  return sendJson(res, 404, { error: "not found" });
}
