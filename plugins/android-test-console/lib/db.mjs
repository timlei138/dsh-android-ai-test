// 会话数据库访问层（node:sqlite）。
//
// 与旧 toolkit/tools/db.py 的差异（计划 D5）：
//   · 读：`new DatabaseSync(dbPath, { readOnly: true })`，每次请求短连接、用完 close；
//   · 写：短连接 `new DatabaseSync(dbPath)`，执行完立刻 close；
//   · 绝不 CREATE TABLE / ALTER / PRAGMA journal_mode=WAL —— 库是工具层（Python）写的，这里只读写数据；
//   · 库不存在 / 表不存在 / 打不开：一律按旧 webui 的「降级」返回（空列表、0、None），不 500。
import fs from "node:fs";
import { DatabaseSync } from "node:sqlite";

/** 会话类型（与 db.py SESSION_KINDS 一致）。 */
export const SESSION_KINDS = ["test", "diag", "mock"];

/** 结论筛选的中文别名（与 webui.py _SESSION_STATUS_ALIASES 一致）。 */
export const SESSION_STATUS_ALIASES = {
  PASS: ["pass", "通过", "成功", "合格", "已通过"],
  FAIL: ["fail", "失败", "不通过", "未通过", "错误"],
  BLOCKED: ["blocked", "阻断", "阻塞", "受阻", "无法判定"],
  ERROR: ["error", "错误"],
  RUNNING: ["running", "执行中", "运行中", "进行中"],
};

/** 数据库文件是否存在（is_file）。 */
export function dbExists(dirs) {
  try {
    return fs.statSync(dirs.db).isFile();
  } catch {
    return false;
  }
}

/**
 * 只读打开数据库；不存在或打不开返回 null。
 * 只读打开失败（例如 WAL 的 -shm 不可写）时，退化为普通打开已有文件（不新建文件）。
 */
export function openRead(dirs) {
  if (!dbExists(dirs)) return null;
  try {
    return new DatabaseSync(dirs.db, { readOnly: true });
  } catch {
    /* fall through */
  }
  try {
    return new DatabaseSync(dirs.db);
  } catch {
    return null;
  }
}

/** 打开写连接（短连接；调用方负责 close）。库不存在返回 null（不创建空库）。 */
export function openWrite(dirs) {
  if (!dbExists(dirs)) return null;
  try {
    return new DatabaseSync(dirs.db);
  } catch {
    return null;
  }
}

/**
 * 只读查询包装：打不开 / 查询抛错 → 返回 fallback。
 * fn(db) 的返回值原样返回。
 */
export function withReadDb(dirs, fn, fallback) {
  let db = null;
  try {
    db = openRead(dirs);
    if (!db) return fallback;
    return fn(db);
  } catch {
    return fallback;
  } finally {
    if (db) {
      try {
        db.close();
      } catch {
        /* ignore */
      }
    }
  }
}

/** 安全执行一条只读语句（异常→fallback）。 */
export function queryAll(db, sql, params = [], fallback = []) {
  try {
    return db.prepare(sql).all(...params);
  } catch {
    return fallback;
  }
}

/** 安全执行一条只读语句取首行（异常→null）。 */
export function queryGet(db, sql, params = []) {
  try {
    return db.prepare(sql).get(...params) ?? null;
  } catch {
    return null;
  }
}

/**
 * 把 `<run_id>:<local_id>` 拆开（与 webui.py _split_sid 一致）。
 * 返回 [runId, localId|null]。
 */
export function splitSid(sid) {
  const s = String(sid ?? "").trim();
  if (s.includes(":")) {
    const i = s.lastIndexOf(":");
    const head = s.slice(0, i);
    const tail = s.slice(i + 1);
    if (/^\d+$/.test(tail)) return [head, Number(tail)];
    return ["", null];
  }
  return /^\d+$/.test(s) ? ["", Number(s)] : ["", null];
}

/** sessions.anomalies 统一解析成 list（坏值→[]）。 */
export function parseAnomalies(v) {
  if (Array.isArray(v)) return v;
  try {
    const items = JSON.parse(v || "[]");
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

/** run_id 形状校验：`[\w-]{1,80}`（与 db.py run_dir_path 一致）。 */
export function validRunId(runId) {
  return typeof runId === "string" && /^[\w-]{1,80}$/.test(runId);
}

/** `storage/run_history/<run_id>` 是否存在（is_dir）；run_id 空/非法 → 视为 missing。 */
export function runDirMissing(dirs, runId) {
  if (!validRunId(runId)) return true;
  try {
    return !fs.statSync(`${dirs.storage}/run_history/${runId}`).isDirectory();
  } catch {
    return true;
  }
}

/**
 * 把值恰好等于 sessionId 的「当前会话指针」文件删掉（旧 db.py drop_pointer_value）。
 * 只按值匹配；任何异常吞掉（删除会话不能因指针清理失败而失败）。
 */
export function dropPointerValue(dirs, sessionId) {
  const base = `${dirs.storage}/current_session`;
  const files = [];
  try {
    if (fs.statSync(base).isFile()) files.push(base);
  } catch {
    /* ignore */
  }
  try {
    for (const name of fs.readdirSync(dirs.storage)) {
      if (name.startsWith("current_session.")) files.push(`${dirs.storage}/${name}`);
    }
  } catch {
    /* ignore */
  }
  let n = 0;
  for (const fp of files) {
    try {
      const txt = fs.readFileSync(fp, "utf8").trim();
      if (!/^[+-]?\d+$/.test(txt) || Number(txt) !== Number(sessionId)) continue;
    } catch {
      continue;
    }
    try {
      fs.unlinkSync(fp);
      n += 1;
    } catch {
      /* ignore */
    }
  }
  return n;
}
