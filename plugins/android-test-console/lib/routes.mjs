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
import * as sessions from "./sessions.mjs";
import * as cases from "./cases.mjs";
import * as vision from "./vision.mjs";
import * as replay from "./replay.mjs";
import * as media from "./media.mjs";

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
  // 前端资源随 toolkit 更新而更新：禁止浏览器启发式缓存（否则改了 app.js/style.css 刷新仍旧版）。
  return sendBytes(res, 200, body, mimeFor(fp), { "Cache-Control": "no-cache" });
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
      await dispatch(req, res, dirs, { prefix, logger, fetchImpl: options.fetchImpl, videoFileInfoImpl: options.videoFileInfoImpl });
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

    // ── GET /files/<rel> —— storage 下的证据/录屏（mp4 支持 Range）──
    if (p.startsWith("/files/")) {
      const rel = safeDecode(p.slice("/files/".length));
      if (rel === null) return sendJson(res, 404, { error: "not found" });
      return media.serveStorageFile(req, res, dirs, rel, { headOnly: method === "HEAD" });
    }

    // ── GET /api/sessions/<sid>/replay ─────────────────────────
    {
      const m = p.match(/^\/api\/sessions\/([^/]+)\/replay$/);
      if (m) {
        const sid = safeDecode(m[1]);
        if (sid === null) return sendJson(res, 404, { error: "not found" });
        const r = replay.replaySession(dirs, sid);
        return sendJson(res, r.status, r.body);
      }
    }

    // ── GET /api/sessions/<sid>/video ──────────────────────────
    {
      const m = p.match(/^\/api\/sessions\/([^/]+)\/video$/);
      if (m) {
        const sid = safeDecode(m[1]);
        if (sid === null) return sendJson(res, 404, { error: "not found" });
        const r = media.videoInfo(dirs, sid, { videoFileInfoImpl: options.videoFileInfoImpl });
        return sendJson(res, r.status, r.body);
      }
    }

    // ── GET /api/sessions ──────────────────────────────────────
    if (p === "/api/sessions") {
      const showAll = ["1", "true"].includes(query.get("all") ?? "0");
      const statuses = query.getAll("status").filter((x) => x !== "");
      const q = (query.get("q") ?? "").trim().toLowerCase();
      const intOr = (name, dflt) => {
        const raw = query.get(name);
        if (raw === null || !/^[+-]?\d+$/.test(raw.trim())) return dflt;
        return Number.parseInt(raw.trim(), 10);
      };
      const size = Math.max(0, intOr("size", 0));
      const page = Math.max(1, intOr("page", 1));
      const rev = ["1", "true"].includes(query.get("rev") ?? "0");
      const anom = ["1", "true"].includes(query.get("anom") ?? "0");
      // SN（设备序列号，sessions.device）精确过滤；空 = 全部设备
      const sn = (query.get("sn") ?? "").trim();
      const { sessions: items, total, pages } = sessions.sessionsPage(dirs, {
        include: showAll ? ["test", "diag"] : null,
        kind: showAll ? null : "test",
        statuses: statuses.length ? statuses : null,
        sn,
        q,
        rev,
        anom,
        page,
        size,
      });
      // 只对当前页做「轻量」录屏探测（纯文件判断）
      const reviews = sessions.reviewsIndexFor(dirs);
      for (const s of items) {
        s.has_video = sessions.runHasVideo(dirs, s.run_id, true);
        s.reviews_n = (reviews.get(Number(s.local_id ?? s.id)) || []).length;
      }
      return sendJson(res, 200, {
        sessions: items,
        total,
        page,
        size,
        pages,
        stats: sessions.sessionStatsAll(dirs),
        kinds: sessions.sessionKindCountsAll(dirs),
        // SN 下拉选项：按当前范围（正式测试 / 含验证）统计，不受其他筛选影响，
        // 这样选中某个 SN 后下拉里仍能看到其余 SN 并随时切换。
        sns: sessions.sessionSnCounts(dirs, {
          include: showAll ? ["test", "diag"] : null,
          kind: showAll ? null : "test",
        }),
      });
    }

    // ── GET /api/sessions/<sid> ────────────────────────────────
    {
      const m = p.match(/^\/api\/sessions\/([^/]+)$/);
      if (m) {
        const sid = safeDecode(m[1]);
        if (sid === null) return sendJson(res, 404, { error: "not found" });
        const s = sessions.sessionDetail(dirs, sid);
        return sendJson(res, s ? 200 : 404, s || { error: "not found" });
      }
    }

    // ── GET /api/cases ─────────────────────────────────────────
    if (p === "/api/cases") {
      return sendJson(res, 200, { items: cases.scanCaseFiles(dirs) });
    }

    // ── GET /api/cases/<key> ───────────────────────────────────
    {
      const m = p.match(/^\/api\/cases\/([^/]+)$/);
      if (m) {
        const key = safeDecode(m[1]);
        if (key === null) return sendJson(res, 404, { error: "not found" });
        const items = cases.scanCaseFiles(dirs);
        const hit = items.find((it) => String(it.id) === key || it.title === key);
        if (!hit) return sendJson(res, 404, { error: "not found" });
        return sendJson(res, 200, cases.caseDetail(dirs, hit));
      }
    }

    // ── GET /api/knowledge ─────────────────────────────────────
    if (p === "/api/knowledge") {
      return sendJson(res, 200, { items: cases.listKnowledge(dirs) });
    }

    // ── GET /api/knowledge/<name>.md ───────────────────────────
    {
      const m = p.match(/^\/api\/knowledge\/(.+\.md)$/);
      if (m) {
        const name = safeDecode(m[1]);
        if (name === null) return sendJson(res, 404, { error: "not found" });
        const r = cases.readKnowledge(dirs, name);
        return sendJson(res, r.status, r.body);
      }
    }

    // ── GET /api/case-specs ────────────────────────────────────
    if (p === "/api/case-specs") {
      return sendJson(res, 200, { items: cases.listCaseSpecs(dirs) });
    }

    // ── GET /api/case-specs/<title>/rendered ───────────────────
    {
      const m = p.match(/^\/api\/case-specs\/(.+)\/rendered$/);
      if (m) {
        const title = safeDecode(m[1]);
        if (title === null) return sendJson(res, 404, { error: "not found" });
        const r = cases.readSpecRendered(dirs, title);
        return sendJson(res, r.status, r.body);
      }
    }

    // ── GET /api/case-specs/<title> ────────────────────────────
    {
      const m = p.match(/^\/api\/case-specs\/(.+)$/);
      if (m) {
        const title = safeDecode(m[1]);
        if (title === null) return sendJson(res, 404, { error: "not found" });
        const r = cases.readSpec(dirs, title);
        return sendJson(res, r.status, r.body);
      }
    }

    // ── GET /api/vision ────────────────────────────────────────
    if (p === "/api/vision") {
      return sendJson(res, 200, vision.publicVision(dirs));
    }

    // ── GET /api/modules ───────────────────────────────────────
    if (p === "/api/modules") {
      return sendJson(res, 200, { modules: cases.moduleStats(dirs) });
    }

    // ── GET /api/dashboard ─────────────────────────────────────
    if (p === "/api/dashboard") {
      return sendJson(res, 200, {
        overview: cases.caseOverview(dirs),
        modules: cases.moduleStats(dirs),
        recent: sessions.runStatsAll(dirs, 3),
        sessions: sessions.sessionStatsAll(dirs),
      });
    }
  }

  // ── POST ────────────────────────────────────────────────────
  if (method === "POST") {
    // POST /api/sessions/<sid>/kind
    {
      const m = p.match(/^\/api\/sessions\/([^/]+)\/kind$/);
      if (m) {
        const sid = safeDecode(m[1]);
        if (sid === null) return sendJson(res, 404, { error: "not found" });
        let data;
        try {
          data = await readJsonBody(req);
        } catch (err) {
          if (err instanceof BadBody) return sendJson(res, 400, { error: "bad body" });
          throw err;
        }
        const ok = sessions.setSessionKind(dirs, sid, String(data.kind || ""));
        return sendJson(res, ok ? 200 : 400, { ok });
      }
    }

    // POST /api/cases —— 新建用例
    if (p === "/api/cases") {
      let data;
      try {
        data = await readJsonBody(req);
      } catch (err) {
        if (err instanceof BadBody) return sendJson(res, 400, { error: "bad body" });
        throw err;
      }
      const r = cases.createCase(dirs, data);
      return sendJson(res, r.status, r.body);
    }

    // POST /api/cases/<stem>/content —— 改 md 原文
    {
      const m = p.match(/^\/api\/cases\/([^/]+)\/content$/);
      if (m) {
        const stem = safeDecode(m[1]);
        if (stem === null) return sendJson(res, 404, { error: "not found" });
        let data;
        try {
          data = await readJsonBody(req);
        } catch (err) {
          if (err instanceof BadBody) return sendJson(res, 400, { error: "bad body" });
          throw err;
        }
        const r = cases.updateCaseContent(dirs, stem, data);
        return sendJson(res, r.status, r.body);
      }
    }

    // POST /api/case-specs/<title> —— 程序化描述只读，一律 403
    {
      const m = p.match(/^\/api\/case-specs\/(.+)$/);
      if (m) {
        const title = safeDecode(m[1]);
        if (title === null) return sendJson(res, 404, { error: "not found" });
        if (!cases.SPEC_NAME_RE.test(title)) return sendJson(res, 400, { error: "bad name" });
        return sendJson(res, 403, {
          error: "用例程序化描述为只读，不支持通过 WebUI 修改。如需调整请直接编辑文件并重新渲染。",
          readonly: true,
        });
      }
    }

    // POST /api/knowledge/<name>.md —— 保存知识库
    {
      const m = p.match(/^\/api\/knowledge\/(.+\.md)$/);
      if (m) {
        const name = safeDecode(m[1]);
        if (name === null) return sendJson(res, 404, { error: "not found" });
        if (!cases.MD_NAME_RE.test(name)) return sendJson(res, 400, { error: "bad name" });
        let data;
        try {
          data = await readJsonBody(req);
        } catch (err) {
          if (err instanceof BadBody) return sendJson(res, 400, { error: "bad body" });
          throw err;
        }
        const r = cases.writeKnowledge(dirs, name, data.content);
        return sendJson(res, r.status, r.body);
      }
    }

    // POST /api/vision —— 保存视觉模型配置（api_key 留空 = 保留原值）
    if (p === "/api/vision") {
      let data;
      try {
        data = await readJsonBody(req);
      } catch (err) {
        if (err instanceof BadBody) return sendJson(res, 400, { error: "bad body" });
        throw err;
      }
      vision.updateVision(dirs, data);
      return sendJson(res, 200, { ok: true });
    }

    // POST /api/vision/test —— 用已保存配置做连通性验证
    if (p === "/api/vision/test") {
      return sendJson(res, 200, await vision.testVision(dirs, options.fetchImpl || fetch));
    }
  }

  // ── DELETE ──────────────────────────────────────────────────
  if (method === "DELETE") {
    // DELETE /api/sessions/<sid>（?evidence=0|false 保留磁盘证据）
    {
      const m = p.match(/^\/api\/sessions\/([^/]+)$/);
      if (m) {
        const sid = safeDecode(m[1]);
        if (sid === null) return sendJson(res, 404, { error: "not found" });
        const keepEv = ["0", "false"].includes(query.get("evidence") ?? "");
        const r = sessions.deleteSession(dirs, sid, !keepEv);
        return sendJson(res, r.ok ? 200 : 404, r);
      }
    }

    // DELETE /api/cases/<stem>
    {
      const m = p.match(/^\/api\/cases\/([^/]+)$/);
      if (m) {
        const stem = safeDecode(m[1]);
        if (stem === null) return sendJson(res, 404, { error: "not found" });
        const r = cases.deleteCase(dirs, stem);
        return sendJson(res, r.status, r.body);
      }
    }
  }

  // 方法不匹配：对已知静态路径给出 405；其它一律 404 JSON（与旧 webui 对齐）。
  if (!isRead && (p === "/" || p === "/index.html" || p.startsWith("/static/") || p.startsWith("/files/"))) {
    return sendJson(res, 405, { error: "method not allowed" });
  }
  return sendJson(res, 404, { error: "not found" });
}
