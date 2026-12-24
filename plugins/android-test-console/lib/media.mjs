// 媒体与文件服务：
//   - /files/<rel>：storage 下的证据/录屏文件（防穿越；mp4 支持 Range 206/416）
//   - /api/sessions/<sid>/video：逐段校验后的录屏分片列表
// 移植自 toolkit/webui.py 的 _storage_file（1131-1185）与 /video 路由（1270-1315），
// 校验依赖来自 toolkit/tools/video_recording.py（见 lib/video.mjs）。
import fs from "node:fs";
import path from "node:path";
import { mimeFor, sendJson, sendBytes, isWithin } from "./util.mjs";
import { sessionDetail } from "./sessions.mjs";
import { reconcileRecording, readManifest, videoFileInfo } from "./video.mjs";

function isFile(fp) {
  try {
    return fs.statSync(fp).isFile();
  } catch {
    return false;
  }
}

function isDir(fp) {
  try {
    return fs.statSync(fp).isDirectory();
  } catch {
    return false;
  }
}

/** 把 relpath 拆成路径段（Python Path 在 Windows 上同时认 / 与 \）。 */
function splitParts(rel) {
  return String(rel)
    .split(/[\\/]+/)
    .filter((seg) => seg !== "" && seg !== ".");
}

/**
 * 旧 _storage_file 的候选解析：
 *   1) <storage>/<rel>
 *   2) rel 以 storage 目录名开头（如 storage/evidence/...，项目根相对）→ <root>/<rel>
 *   3) rel 以 run_history 开头 → <storage>/<rel>
 * 每个候选 resolve 后必须落在 <storage> 之内且是文件。
 */
export function resolveStorageCandidates(dirs, relpath) {
  const parts = splitParts(relpath);
  const candidates = [path.join(dirs.storage, ...parts)];
  if (parts.length && parts[0] === path.basename(dirs.storage)) {
    candidates.push(path.join(dirs.root, ...parts));
  }
  if (parts.length && parts[0] === "run_history") {
    candidates.push(path.join(dirs.storage, ...parts));
  }
  return candidates;
}

/** storage 内不允许经 /files/ 读出的敏感文件后缀（SQLite 主库/日志/WAL/SHM）。 */
const SENSITIVE_SUFFIXES = [".db", ".db-wal", ".db-shm", ".db-journal"];

/**
 * 敏感文件判定（Lead 2026-12-24 加固）：storage 根目录的 `test.db`（及任何
 * `*.db` / `*.db-wal` / `*.db-shm` / `*.db-journal`）与根目录 `vision.json`
 * 不走 /files/ 暴露。命中时调用方按「不存在」处理（404 {"error":"not found"}，
 * 与越界同一响应，不泄露存在性）。证据（png/xml/json/mp4）不受影响。
 */
export function isSensitiveStorageFile(storageResolved, fp) {
  let rel;
  try {
    rel = path.relative(path.resolve(storageResolved), path.resolve(fp));
  } catch {
    return true;
  }
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) return false; // 越界由调用方拦截
  const norm = rel.split(/[\\/]+/).join("/").toLowerCase();
  if (norm === "vision.json") return true;
  const base = norm.slice(norm.lastIndexOf("/") + 1);
  return SENSITIVE_SUFFIXES.some((suffix) => base.endsWith(suffix));
}

function streamFile(res, fp, start, end) {
  return new Promise((resolve) => {
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      resolve();
    };
    let rs;
    try {
      rs = fs.createReadStream(fp, { start, end });
    } catch {
      try {
        res.destroy();
      } catch {
        /* ignore */
      }
      done();
      return;
    }
    rs.on("error", () => {
      try {
        res.destroy();
      } catch {
        /* ignore */
      }
      done();
    });
    rs.on("end", done);
    res.on("close", () => {
      try {
        rs.destroy();
      } catch {
        /* ignore */
      }
      done();
    });
    rs.pipe(res);
  });
}

/**
 * 旧 webui._storage_file 的移植。
 * 返回 Promise<void>；不匹配/越界 → 404 JSON {"error":"not found"}。
 * headOnly=true（HEAD 请求）时只发响应头、不写 body。
 */
export async function serveStorageFile(req, res, dirs, relpath, { headOnly = false } = {}) {
  const storageResolved = path.resolve(dirs.storage);
  for (const candidate of resolveStorageCandidates(dirs, relpath)) {
    let fp;
    try {
      fp = path.resolve(candidate);
    } catch {
      continue;
    }
    // is_relative_to 而非字符串前缀：字符串前缀会放过同前缀兄弟目录
    if (!isWithin(storageResolved, fp)) continue;
    // 数据库 / vision 配置等敏感文件：与「不存在」同一响应（404 not found）
    if (isSensitiveStorageFile(storageResolved, fp)) continue;
    let st;
    try {
      st = fs.statSync(fp);
    } catch {
      continue;
    }
    if (!st.isFile()) continue;
    if (path.extname(fp).toLowerCase() === ".mp4") {
      const size = st.size;
      const rangeHeader = req.headers && req.headers.range;
      const m = /^bytes=(\d*)-(\d*)$/.exec(String(rangeHeader || ""));
      if (m) {
        const start = m[1] ? Number.parseInt(m[1], 10) : 0;
        const endRaw = m[2] ? Number.parseInt(m[2], 10) : size - 1;
        if (start >= size || endRaw < start) {
          res.statusCode = 416;
          res.setHeader("Content-Range", `bytes */${size}`);
          res.end();
          return;
        }
        const end = Math.min(endRaw, size - 1);
        res.statusCode = 206;
        res.setHeader("Content-Type", "video/mp4");
        res.setHeader("Content-Range", `bytes ${start}-${end}/${size}`);
        res.setHeader("Accept-Ranges", "bytes");
        res.setHeader("Content-Length", String(end - start + 1));
        if (headOnly) {
          res.end();
          return;
        }
        await streamFile(res, fp, start, end);
        return;
      }
      res.statusCode = 200;
      res.setHeader("Content-Type", "video/mp4");
      res.setHeader("Accept-Ranges", "bytes");
      res.setHeader("Content-Length", String(size));
      if (headOnly) {
        res.end();
        return;
      }
      await streamFile(res, fp, 0, Math.max(0, size - 1));
      return;
    }
    let body;
    try {
      body = fs.readFileSync(fp);
    } catch {
      continue;
    }
    if (headOnly) {
      res.statusCode = 200;
      const ct = mimeFor(fp);
      res.setHeader("Content-Type", ct.includes("charset") ? ct : `${ct}; charset=utf-8`);
      res.setHeader("Content-Length", String(body.length));
      res.end();
      return;
    }
    sendBytes(res, 200, body, mimeFor(fp));
    return;
  }
  sendJson(res, 404, { error: "not found" });
}

/**
 * 旧 webui.py /api/sessions/<sid>/video 路由的移植。
 * 返回 {status, body}。opts.videoFileInfoImpl 可注入（测试用，替代真实 ffprobe）。
 */
export function videoInfo(dirs, sid, opts = {}) {
  const s = sessionDetail(dirs, sid, false);
  if (!s) return { status: 404, body: { error: "not found" } };
  const runId = s.run_id || "";
  if (!/^[\w-]{1,80}$/.test(String(runId))) {
    return { status: 404, body: { error: "该记录没有有效的录屏目录" } };
  }
  const runDir = path.join(dirs.storage, "run_history", String(runId));
  if (!isDir(runDir)) {
    return {
      status: 404,
      body: { error: "该记录的运行目录已不存在（旧格式记录，没有可回放的录屏与证据）" },
    };
  }
  const videoDir = path.join(runDir, "video");
  const infoOpts = {};
  if (typeof opts.videoFileInfoImpl === "function") {
    infoOpts.videoFileInfoImpl = opts.videoFileInfoImpl;
  }
  try {
    if (infoOpts.videoFileInfoImpl) {
      // 测试注入：只做读取，不触发 reconcile 写盘
    } else {
      reconcileRecording(videoDir);
    }
  } catch {
    /* ignore */
  }
  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(path.join(videoDir, "index.json"), "utf8"));
  } catch {
    return { status: 404, body: { error: "该记录没有录屏" } };
  }
  const validInfo = (fp) => {
    try {
      if (infoOpts.videoFileInfoImpl) return infoOpts.videoFileInfoImpl(fp);
      return videoFileInfo(fp);
    } catch {
      return { valid: false };
    }
  };
  const segments = [];
  for (const segment of (manifest && manifest.segments) || []) {
    const name = String((segment && segment.file) || "");
    if (!/^part-\d+\.mp4$/.test(name)) continue;
    const fp = path.resolve(videoDir, name);
    if (path.dirname(fp) !== path.resolve(videoDir)) continue;
    const info = validInfo(fp);
    if (info && info.valid) segments.push({ ...segment, url: `/files/run_history/${runId}/video/${name}` });
  }
  return { status: 200, body: { title: s.title || "", segments } };
}

export { readManifest };
