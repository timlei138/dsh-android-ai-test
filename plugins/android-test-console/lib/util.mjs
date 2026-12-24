// Android 测试控制台 —— 通用工具（路径解析、MIME、HTTP 响应、JSON body）。
// 纯 Node 内置模块，无第三方依赖。
import path from "node:path";
import fs from "node:fs";

/** 挂在 DSH WebServer 上的路由前缀（无尾斜杠）。 */
export const PREFIX = "/android-test";

/** 扩展名 → Content-Type。与旧 toolkit/webui.py 的 MIME 对齐，并补齐常见证据类型。 */
export const MIME = {
  ".html": "text/html",
  ".htm": "text/html",
  ".js": "application/javascript",
  ".mjs": "application/javascript",
  ".css": "text/css",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".bmp": "image/bmp",
  ".svg": "image/svg+xml",
  ".ico": "image/x-icon",
  ".xml": "text/xml",
  ".json": "application/json",
  ".md": "text/markdown",
  ".log": "text/plain",
  ".txt": "text/plain",
  ".yaml": "text/yaml",
  ".yml": "text/yaml",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".map": "application/json",
};

/** 按扩展名取 MIME（不区分大小写）。 */
export function mimeFor(filePath, fallback = "application/octet-stream") {
  const ext = path.extname(String(filePath || "")).toLowerCase();
  return MIME[ext] || fallback;
}

/** 请求体不是合法 JSON 对象时抛出（路由层转成 400 {"error":"bad body"}）。 */
export class BadBody extends Error {
  constructor() {
    super("bad body");
    this.name = "BadBody";
  }
}

/** 发送 JSON（与旧 webui `_json` 一致：application/json; charset=utf-8，UTF-8 无转义）。 */
export function sendJson(res, code, obj) {
  if (res.writableEnded || res.destroyed) return;
  const body = Buffer.from(JSON.stringify(obj === undefined ? null : obj), "utf8");
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Content-Length", String(body.length));
  res.end(body);
}

/** 发送字节内容（与旧 webui `_send` 一致：Content-Type 后追加 `; charset=utf-8`）。 */
export function sendBytes(res, code, body, ctype = "application/octet-stream", headers = {}) {
  if (res.writableEnded || res.destroyed) return;
  const buf = Buffer.isBuffer(body) ? body : Buffer.from(body);
  res.statusCode = code;
  const ct = String(ctype || "application/octet-stream");
  res.setHeader("Content-Type", ct.includes("charset") ? ct : `${ct}; charset=utf-8`);
  res.setHeader("Content-Length", String(buf.length));
  for (const [k, v] of Object.entries(headers || {})) {
    if (v !== undefined && v !== null) res.setHeader(k, v);
  }
  res.end(buf);
}

/** 发送文本。 */
export function sendText(res, code, text, ctype = "text/plain") {
  sendBytes(res, code, Buffer.from(String(text), "utf8"), ctype);
}

/** 读取 JSON 请求体；不是 JSON 对象 → 抛 BadBody。 */
export async function readJsonBody(req, limit = 8 * 1024 * 1024) {
  const chunks = [];
  let size = 0;
  try {
    for await (const chunk of req) {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      size += buf.length;
      if (size > limit) throw new BadBody();
      chunks.push(buf);
    }
  } catch (err) {
    if (err instanceof BadBody) throw err;
    throw new BadBody();
  }
  const text = Buffer.concat(chunks).toString("utf8");
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new BadBody();
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new BadBody();
  return data;
}

/** 把可选的 config.target 解析成工具层目录（显式优先，否则插件目录的 ../../toolkit）。 */
export function resolveTarget(pluginDir, config = {}) {
  const raw = config && typeof config.target === "string" ? config.target.trim() : "";
  if (raw) return path.resolve(raw);
  return path.resolve(pluginDir, "../../toolkit");
}

/** target 是否像一份工具层：必须有 webui/index.html 与 tools/。 */
export function checkTarget(target) {
  if (!target) return false;
  try {
    return (
      fs.statSync(path.join(target, "webui", "index.html")).isFile() &&
      fs.statSync(path.join(target, "tools")).isDirectory()
    );
  } catch {
    return false;
  }
}

/**
 * 解析数据目录（D5）。
 * storage = ANDROID_TEST_STORAGE（非空） || <target>/storage
 * assets  = ANDROID_TEST_ASSETS（非空） || <target>/assets
 * knowledge = ANDROID_TEST_KNOWLEDGE（非空） || <assets>/knowledge
 * 绝不使用 process.cwd()。
 */
export function resolveDirs(target, env = process.env) {
  const pick = (name) => {
    const v = env && typeof env[name] === "string" ? env[name].trim() : "";
    return v || "";
  };
  const storageEnv = pick("ANDROID_TEST_STORAGE");
  const assetsEnv = pick("ANDROID_TEST_ASSETS");
  const knowledgeEnv = pick("ANDROID_TEST_KNOWLEDGE");
  const storage = storageEnv ? path.resolve(storageEnv) : path.join(target, "storage");
  const assets = assetsEnv ? path.resolve(assetsEnv) : path.join(target, "assets");
  const knowledge = knowledgeEnv ? path.resolve(knowledgeEnv) : path.join(assets, "knowledge");
  return {
    target,
    root: target,
    webui: path.join(target, "webui"),
    storage,
    assets,
    cases: path.join(assets, "cases"),
    knowledge,
    evidence: path.join(target, "evidence"),
    db: path.join(storage, "test.db"),
  };
}

/** fp 是否位于 root 之内（或就是 root）。比字符串前缀安全（不会放过同前缀兄弟目录）。 */
export function isWithin(root, fp) {
  if (!root || !fp) return false;
  const rel = path.relative(path.resolve(root), path.resolve(fp));
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/**
 * 事件里的 evidence 是「项目根相对」路径（storage/... 或 evidence/...）。
 * 与旧 webui 一致按 target/root 解析；另做一层 storage 覆盖兜底（ANDROID_TEST_STORAGE 指向别处时）。
 */
export function resolveEvidence(dirs, rel) {
  if (!rel) return null;
  const s = String(rel);
  const direct = path.resolve(dirs.root, s);
  try {
    if (fs.statSync(direct).isFile()) return direct;
  } catch {
    /* ignore */
  }
  const norm = s.replace(/\\/g, "/");
  if (norm.startsWith("storage/")) {
    const alt = path.resolve(dirs.storage, norm.slice("storage/".length));
    try {
      if (fs.statSync(alt).isFile()) return alt;
    } catch {
      /* ignore */
    }
  }
  return direct;
}

/** evidence 指向的文件是否存在（is_file）。 */
export function evidenceExists(dirs, rel) {
  if (!rel) return false;
  const fp = resolveEvidence(dirs, rel);
  if (!fp) return false;
  try {
    return fs.statSync(fp).isFile();
  } catch {
    return false;
  }
}

/** 本地时间 YYYY-MM-DDTHH:mm:ss（与 Python datetime.isoformat(timespec="seconds") 一致）。 */
export function isoLocalSeconds(date = new Date()) {
  const d = date instanceof Date ? date : new Date(date);
  const p = (n, w = 2) => String(n).padStart(w, "0");
  return (
    `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}` +
    `T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
  );
}

/** 本地时间 YYYY-MM-DDTHH:mm:ss.mmm（旧 db.py `_now`）。 */
export function isoLocalMillis(date = new Date()) {
  const d = date instanceof Date ? date : new Date(date);
  return `${isoLocalSeconds(d)}.${String(d.getMilliseconds()).padStart(3, "0")}`;
}

/** 带本地时区偏移的毫秒 ISO（旧 video_recording `_now`：astimezone().isoformat(timespec="milliseconds")）。 */
export function isoZonedMillis(date = new Date()) {
  const d = date instanceof Date ? date : new Date(date);
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? "+" : "-";
  const abs = Math.abs(off);
  const p = (n, w = 2) => String(n).padStart(w, "0");
  return (
    `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}` +
    `T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}` +
    `${sign}${p(Math.floor(abs / 60))}:${p(abs % 60)}`
  );
}

/** 安全解码 URI 组件；非法编码返回 null。 */
export function safeDecode(s) {
  try {
    return decodeURIComponent(String(s));
  } catch {
    return null;
  }
}
