// 录屏元数据工具：video_file_info / _validated_segments / reconcile_recording 的移植
// （源：toolkit/tools/video_recording.py）。只用于读时校验与「孤儿 worker」元数据修复。
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { isoZonedMillis } from "./util.mjs";

const MAX_SIZE = 1280;
const BIT_RATE = "2M";

/** 旧 video_recording._now()：本地时间带偏移、毫秒精度。 */
export function nowIso() {
  return isoZonedMillis(new Date());
}

function sleepSync(ms) {
  try {
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
  } catch {
    /* ignore */
  }
}

/** 旧 _write_json：原子写（临时文件 + rename，Windows 瞬时锁重试 8 次）。 */
export function writeJsonAtomic(fp, value) {
  fs.mkdirSync(path.dirname(fp), { recursive: true });
  const payload = JSON.stringify(value, null, 2);
  const temp = path.join(
    path.dirname(fp),
    `.${path.basename(fp)}.${process.pid}.${Math.floor(Math.random() * 1e9)}.tmp`,
  );
  let lastErr;
  for (let attempt = 0; attempt < 8; attempt++) {
    try {
      fs.writeFileSync(temp, payload, "utf8");
      fs.renameSync(temp, fp);
      return;
    } catch (err) {
      lastErr = err;
      try {
        fs.unlinkSync(temp);
      } catch {
        /* ignore */
      }
      const code = err && err.code;
      if (code === "EPERM" || code === "EACCES" || code === "EBUSY") {
        sleepSync(25 * (attempt + 1));
        continue;
      }
      throw err;
    }
  }
  throw lastErr;
}

/** 找 ffprobe：PATH 上优先，其次 WinGet 的 Gyan.FFmpeg_* 安装。找不到返回 null。 */
export function findFfprobe(env = process.env) {
  const pathVar = env.PATH || env.Path || "";
  const exts = String(env.PATHEXT || ".EXE;.CMD;.BAT;.COM")
    .split(";")
    .filter(Boolean);
  for (const dir of pathVar.split(path.delimiter).filter(Boolean)) {
    for (const name of ["ffprobe", ...exts.map((e) => "ffprobe" + e)]) {
      const fp = path.join(dir, name);
      try {
        if (fs.statSync(fp).isFile()) return fp;
      } catch {
        /* ignore */
      }
    }
  }
  const local = path.join(env.LOCALAPPDATA || "", "Microsoft", "WinGet", "Packages");
  try {
    if (!fs.statSync(local).isDirectory()) return null;
    const pkgs = fs
      .readdirSync(local)
      .filter((n) => n.startsWith("Gyan.FFmpeg_"))
      .sort()
      .reverse();
    for (const pkg of pkgs) {
      let subs = [];
      try {
        subs = fs.readdirSync(path.join(local, pkg)).sort().reverse();
      } catch {
        /* ignore */
      }
      for (const sub of subs) {
        const fp = path.join(local, pkg, sub, "bin", "ffprobe.exe");
        try {
          if (fs.statSync(fp).isFile()) return fp;
        } catch {
          /* ignore */
        }
      }
    }
  } catch {
    /* ignore */
  }
  return null;
}

/** 旧 video_file_info：size>1024 快速拒绝 + ffprobe 校验有效视频流。 */
export function videoFileInfo(fp, opts = {}) {
  let st;
  try {
    st = fs.statSync(fp);
  } catch {
    return { valid: false, reason: "文件不存在或过小" };
  }
  if (!st.isFile() || st.size <= 1024) return { valid: false, reason: "文件不存在或过小" };
  const ffprobe = "ffprobePath" in opts ? opts.ffprobePath : findFfprobe();
  if (!ffprobe) return { valid: false, reason: "未找到 ffprobe，无法校验视频流" };
  try {
    const r = spawnSync(
      ffprobe,
      [
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height",
        "-of",
        "json",
        String(fp),
      ],
      { encoding: "utf8", timeout: 12000, windowsHide: true, maxBuffer: 32 * 1024 * 1024 },
    );
    if (r.error) throw r.error;
    if (r.status !== 0) {
      const stderr = String(r.stderr || "").trim();
      return { valid: false, reason: stderr.slice(-500) || "ffprobe 校验失败" };
    }
    let parsed;
    try {
      parsed = JSON.parse(String(r.stdout || ""));
    } catch {
      throw new Error("ffprobe 输出不是合法 JSON");
    }
    const streams = (parsed && parsed.streams) || [];
    const video = streams.find(
      (s) =>
        s &&
        s.codec_type === "video" &&
        Number.parseInt(s.width || 0, 10) > 0 &&
        Number.parseInt(s.height || 0, 10) > 0,
    );
    if (video) {
      return {
        valid: true,
        codec: video.codec_name === undefined ? null : video.codec_name,
        width: video.width,
        height: video.height,
      };
    }
    return { valid: false, reason: "文件中没有有效视频流" };
  } catch (exc) {
    return { valid: false, reason: `ffprobe 异常：${exc && exc.message ? exc.message : exc}` };
  }
}

/** 旧 _validated_segments：只留文件名合法、位于 video 目录内且 ffprobe 判定有效的分片。 */
export function validatedSegments(videoDir, manifest, opts = {}) {
  const valid = [];
  const realVideo = path.resolve(videoDir);
  for (const segment of (manifest && manifest.segments) || []) {
    const name = String((segment && segment.file) || "");
    if (!/^part-\d+\.mp4$/.test(name)) continue;
    const fp = path.resolve(videoDir, name);
    if (path.dirname(fp) !== realVideo) continue;
    const info = videoFileInfo(fp, opts);
    if (info.valid) {
      const merged = { ...segment };
      for (const k of ["codec", "width", "height"]) if (k in info) merged[k] = info[k];
      valid.push(merged);
    }
  }
  return valid;
}

/** 旧 recording_status：读 recording.json，坏文件/非对象 → {}。 */
export function recordingStatus(videoDir) {
  try {
    const value = JSON.parse(fs.readFileSync(path.join(videoDir, "recording.json"), "utf8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

/** 旧 _read_manifest：读 index.json，坏文件/非对象 → {}。 */
export function readManifest(videoDir) {
  try {
    const value = JSON.parse(fs.readFileSync(path.join(videoDir, "index.json"), "utf8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return Boolean(err && err.code === "EPERM");
  }
}

/** 旧 _finalize_orphaned_worker：worker 已死时补登记可播放分片并修正元数据（写 index.json/recording.json）。 */
export function finalizeOrphanedWorker(videoDir, status, opts = {}) {
  status = status || recordingStatus(videoDir);
  let manifest = readManifest(videoDir);
  if (!manifest || Object.keys(manifest).length === 0) {
    manifest = {
      version: 2,
      method: "scrcpy",
      serial: status.serial === undefined ? null : status.serial,
      max_size: MAX_SIZE,
      bit_rate: BIT_RATE,
      segments: [],
    };
  }
  if (!Array.isArray(manifest.segments)) manifest.segments = [];
  const known = new Set(manifest.segments.map((item) => String((item && item.file) || "")));
  let names = [];
  try {
    names = fs
      .readdirSync(videoDir)
      .filter((n) => /^part-.*\.mp4$/.test(n))
      .sort();
  } catch {
    names = [];
  }
  for (const name of names) {
    const fp = path.join(videoDir, name);
    if (known.has(name)) continue;
    if (videoFileInfo(fp, opts).valid) {
      let size = 0;
      try {
        size = fs.statSync(fp).size;
      } catch {
        size = 0;
      }
      const t = nowIso();
      manifest.segments.push({
        file: name,
        started_at: t,
        start_requested_at: t,
        ended_at: t,
        size_bytes: size,
      });
    }
  }
  manifest.segments = validatedSegments(videoDir, manifest, opts);
  manifest.errors = Array.isArray(manifest.errors) ? [...manifest.errors] : [];
  writeJsonAtomic(path.join(videoDir, "index.json"), manifest);
  if (manifest.segments.length) {
    writeJsonAtomic(path.join(videoDir, "recording.json"), {
      state: "partial",
      method: "scrcpy",
      serial: manifest.serial === undefined ? null : manifest.serial,
      finished_at: nowIso(),
      segments: manifest.segments.length,
      error: status.error || "worker 意外退出；已恢复可播放片段",
      note: "异常退出后恢复片段；不代表录制完整",
    });
  } else {
    writeJsonAtomic(path.join(videoDir, "recording.json"), {
      state: "error",
      method: "scrcpy",
      serial: manifest.serial === undefined ? null : manifest.serial,
      finished_at: nowIso(),
      error: status.error || "worker 已退出，未找到有效视频",
      segments: 0,
    });
  }
}

/**
 * 旧 reconcile_recording：只有 recording.json 显示 recording/partial 且登记的 worker_pid 已死时，
 * 才补登记分片并修正元数据（与旧 webui 相同的写行为，仅限该 run 的 video 目录）。
 */
export function reconcileRecording(videoDir, opts = {}) {
  const resolved = path.resolve(videoDir);
  const status = recordingStatus(resolved);
  if (!["recording", "partial"].includes(status.state)) return status;
  const pid = status.worker_pid;
  if (!pid) return status;
  let alive = false;
  try {
    alive = pidAlive(Number.parseInt(pid, 10));
  } catch {
    alive = false;
  }
  if (alive) return status;
  finalizeOrphanedWorker(resolved, status, opts);
  return recordingStatus(resolved);
}
