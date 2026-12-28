// 会话数据层：/api/sessions 列表分页 / 详情 / 统计 / 类型切换 / 删除。
// 逐函数移植自旧 toolkit/webui.py + toolkit/tools/db.py（语义、字段、文案保持一致）。
import fs from "node:fs";
import path from "node:path";
import {
  SESSION_KINDS,
  SESSION_STATUS_ALIASES,
  withReadDb,
  openWrite,
  queryAll,
  queryGet,
  splitSid,
  parseAnomalies,
  validRunId,
  runDirMissing,
  dropPointerValue,
  dbExists,
} from "./db.mjs";
import { isWithin, resolveEvidence, evidenceExists } from "./util.mjs";
import { reconcileRecording, readManifest, validatedSegments } from "./video.mjs";

// ── 录屏旗标 ─────────────────────────────────────────────────────────
// run_id -> { sig, answer }；签名取 video/ 目录 mtimeMs —— 录屏写入/收尾会动它，一变就重算。
const VIDEO_FLAG_CACHE = new Map();

function probeVideoDirLight(videoDir) {
  try {
    for (const name of fs.readdirSync(videoDir).sort()) {
      if (!/^part-.*\.mp4$/.test(name)) continue;
      try {
        const st = fs.statSync(path.join(videoDir, name));
        if (st.isFile() && st.size > 1024) return true;
      } catch {
        /* ignore */
      }
    }
  } catch {
    /* ignore */
  }
  return false;
}

/**
 * 严格探测（webui.py _probe_video_dir 的移植）：
 *   1) reconcile_recording → _read_manifest → _validated_segments（ffprobe 校验）非空即 True；
 *   2) 任何异常/不通过 → 兜底按旧代码读 index.json（文件名合法、resolve 后在 video 目录内、>1KB）。
 */
export function probeVideoDirFull(dirs, videoDir) {
  try {
    reconcileRecording(videoDir);
    const manifest = readManifest(videoDir);
    if (validatedSegments(videoDir, manifest).length) return true;
  } catch {
    /* Broken/old metadata must not break the session list. */
  }
  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(path.join(videoDir, "index.json"), "utf8"));
  } catch {
    return false;
  }
  let realVideo;
  try {
    realVideo = fs.realpathSync(videoDir);
  } catch {
    realVideo = path.resolve(videoDir);
  }
  for (const segment of (manifest && manifest.segments) || []) {
    const name = String((segment && segment.file) || "");
    if (!/^part-\d+\.mp4$/.test(name)) continue;
    const candidate = path.resolve(videoDir, name);
    try {
      if (path.dirname(candidate) !== path.resolve(videoDir)) continue;
      if (path.dirname(fs.realpathSync(candidate)) !== realVideo) continue;
      const st = fs.statSync(candidate);
      if (st.isFile() && st.size > 1024) return true;
    } catch {
      /* ignore */
    }
  }
  return false;
}

/**
 * 该 run 是否有可播放录屏（与 webui.py _run_has_video 一致）。
 * light=true：列表页用的轻量判断（只看是否存在 >1KB 的 part-*.mp4）。
 */
export function runHasVideo(dirs, runId, light = false) {
  if (!validRunId(runId)) return false;
  const runDir = path.join(dirs.storage, "run_history", String(runId));
  try {
    if (!fs.statSync(runDir).isDirectory()) return false;
  } catch {
    return false;
  }
  const videoDir = path.join(runDir, "video");
  let signature;
  try {
    signature = fs.statSync(videoDir).mtimeMs;
  } catch {
    VIDEO_FLAG_CACHE.delete(String(runId));
    VIDEO_FLAG_CACHE.delete(`${runId}:l`);
    return false;
  }
  const key = String(runId) + (light ? ":l" : "");
  const cached = VIDEO_FLAG_CACHE.get(key);
  if (cached && cached.sig === signature) return cached.answer;
  const answer = light ? probeVideoDirLight(videoDir) : probeVideoDirFull(dirs, videoDir);
  VIDEO_FLAG_CACHE.set(key, { sig: signature, answer });
  return answer;
}

/**
 * sessions 行对外前唯一的出口处理：owner_token 是执行者的属主凭证，
 * 只经 `session.py start` 的输出下发，任何读接口都不带出（与 db.py 同口径）。
 */
function publicRow(row) {
  const { owner_token: _secret, ...rest } = row;
  return rest;
}

// ── 列表 ─────────────────────────────────────────────────────────────

/** 全部会话列表（单库直查；webui.py all_sessions 的移植，路由未直接使用，供对照/兼容）。 */
export function allSessions(dirs, { include = null, kind = "test", statuses = null } = {}) {
  const rows = withReadDb(
    dirs,
    (db) => {
      let sql = "SELECT s.* FROM sessions s";
      const prm = [];
      if (include && include.length) {
        sql += ` WHERE COALESCE(s.kind,'test') IN (${include.map(() => "?").join(",")})`;
        prm.push(...include);
      } else if (kind) {
        sql += " WHERE COALESCE(s.kind,'test')=?";
        prm.push(kind);
      }
      sql += " ORDER BY s.id DESC LIMIT ?";
      prm.push(2000);
      return db.prepare(sql).all(...prm);
    },
    [],
  );
  let out = rows.map((r) => ({
    ...publicRow(r),
    local_id: r.id,
    run_id: r.run_id || "",
    has_video: false,
    anomalies: parseAnomalies(r.anomalies),
  }));
  out.sort((a, b) => String(b.started_at || "").localeCompare(String(a.started_at || "")));
  if (statuses && statuses.length) {
    const want = new Set(statuses.filter(Boolean).map((x) => String(x).toUpperCase()));
    out = out.filter((r) => want.has(String(r.status || "").toUpperCase()));
  }
  return out;
}

const SESSIONS_SELECT =
  "SELECT s.*, MAX(0, ROUND((julianday(COALESCE(s.finished_at," +
  " datetime('now','localtime'))) - julianday(s.started_at)) * 86400, 1))" +
  " AS duration_seconds," +
  " (SELECT COUNT(*) FROM events e WHERE e.session_id=s.id) AS event_count," +
  " (SELECT COUNT(*) FROM findings f WHERE f.session_id=s.id" +
  "   AND f.status='FAIL') AS fail_count," +
  " (SELECT COUNT(*) FROM findings f WHERE f.session_id=s.id) AS finding_count" +
  " FROM sessions s";

/**
 * 测试记录的服务端分页（webui.py sessions_page 的移植）。
 * 返回 { sessions, total, pages }（page/size 由调用方回显）。
 */
export function sessionsPage(dirs, opts = {}) {
  const {
    kind = "test",
    include = null,
    statuses = null,
    sn = "",
    q = "",
    rev = false,
    anom = false,
    page: pageIn = 1,
    size = 50,
  } = opts;
  const result = withReadDb(
    dirs,
    (db) => {
      try {
        db.exec("PRAGMA temp_store=MEMORY");
      } catch {
        /* ignore */
      }
      const w = [];
      const prm = [];
      if (include && include.length) {
        w.push(`COALESCE(s.kind,'test') IN (${include.map(() => "?").join(",")})`);
        prm.push(...include);
      } else if (kind) {
        w.push("COALESCE(s.kind,'test')=?");
        prm.push(kind);
      }
      if (statuses && statuses.length) {
        const up = statuses.filter(Boolean).map((x) => String(x).toUpperCase());
        if (up.length) {
          w.push(`UPPER(COALESCE(s.status,'')) IN (${up.map(() => "?").join(",")})`);
          prm.push(...up);
        }
      }
      // SN 过滤：sessions.device 就是被测 Android 设备的序列号（SN）。
      // 与下拉选项同口径（TRIM 后精确匹配），避免设备侧写入带空白时筛不中。
      const snVal = sn == null ? "" : String(sn).trim();
      if (snVal) {
        w.push("TRIM(COALESCE(s.device,''))=?");
        prm.push(snVal);
      }
      if (q) {
        const like = "%" + String(q).replace(/([%_\\])/g, "\\$1") + "%";
        const cond = [
          "(COALESCE(s.title,'') LIKE ? ESCAPE '\\')",
          "(('会话 #'||s.id) LIKE ? ESCAPE '\\')",
          "(LOWER(COALESCE(s.status,'')) LIKE ? ESCAPE '\\')",
        ];
        const qp = [like, like, like];
        const hit = Object.keys(SESSION_STATUS_ALIASES)
          .filter((st) => SESSION_STATUS_ALIASES[st].some((a) => q.includes(a)))
          .sort();
        if (hit.length) {
          cond.push(`UPPER(COALESCE(s.status,'')) IN (${hit.map(() => "?").join(",")})`);
          qp.push(...hit);
        }
        w.push("(" + cond.join(" OR ") + ")");
        prm.push(...qp);
      }
      if (rev) {
        w.push(
          "UPPER(COALESCE(s.status,''))='PASS' AND COALESCE(s.reversal_from,'') NOT IN ('','null')",
        );
      }
      if (anom) {
        w.push("COALESCE(s.anomalies,'') NOT IN ('','[]','null')");
      }
      const where = w.length ? " WHERE " + w.join(" AND ") : "";
      const totalRow = db.prepare("SELECT COUNT(*) AS n FROM sessions s" + where).get(...prm);
      const total = Number(totalRow ? totalRow.n : 0) || 0;
      const pages = size > 0 ? Math.max(1, Math.ceil(total / size)) : 1;
      const page = Math.min(Math.max(1, pageIn), pages);
      const sel = SESSIONS_SELECT + where + " ORDER BY COALESCE(s.started_at,'') DESC, s.id DESC";
      const rows =
        size > 0
          ? db.prepare(sel + " LIMIT ? OFFSET ?").all(...prm, size, (page - 1) * size)
          : db.prepare(sel).all(...prm);
      const out = [];
      for (const r of rows) {
        const row = publicRow(r);
        row.local_id = row.id;
        row.run_id = row.run_id || "";
        row.anomalies = parseAnomalies(row.anomalies);
        let evs = [];
        try {
          evs = db
            .prepare(
              "SELECT evidence FROM events WHERE session_id=?" +
                " AND evidence IS NOT NULL AND evidence != '' LIMIT 50",
            )
            .all(row.id);
        } catch {
          evs = [];
        }
        row.has_evidence = evs.some((e) => evidenceExists(dirs, e.evidence));
        row.stale_run_id = runDirMissing(dirs, row.run_id);
        row.has_video = false;
        out.push(row);
      }
      return { sessions: out, total, pages };
    },
    null,
  );
  if (!result) return { sessions: [], total: 0, pages: 1 };
  return result;
}

// ── 详情 ─────────────────────────────────────────────────────────────

/** 单个会话详情（含 events / findings / event_ids / event_refs），与 webui.py session_detail 一致。 */
/**
 * 核查会话按原会话号归组（与 db.py reviews_index 一致）：
 * `--diag` 会话、标题以「核查 #<原会话号>」开头。返回 Map<原会话号, 核查会话[]>。
 */
export function reviewsIndex(db) {
  const rows = queryAll(
    db,
    "SELECT id, title, status, started_at, finished_at, summary FROM sessions" +
      " WHERE kind='diag' AND title LIKE '核查%' ORDER BY id",
  );
  const out = new Map();
  for (const r of rows) {
    const m = /^\s*核查\s*#\s*(\d+)(?!\d)/.exec(r.title || "");
    if (!m) continue;
    const key = Number(m[1]);
    if (!out.has(key)) out.set(key, []);
    out.get(key).push({ ...r, summary: String(r.summary || "").slice(0, 600) });
  }
  return out;
}

/** 列表页用：库打不开时返回空 Map。 */
export function reviewsIndexFor(dirs) {
  return withReadDb(dirs, (db) => reviewsIndex(db), new Map());
}

export function sessionDetail(dirs, sid, _includeEvents = true) {
  const [rid, localId] = splitSid(sid);
  if (localId === null || localId === undefined) return null;
  return withReadDb(
    dirs,
    (db) => {
      const row = queryGet(db, "SELECT * FROM sessions WHERE id=?", [localId]);
      if (!row) return null;
      const s = publicRow(row);
      s.events = queryAll(db, "SELECT * FROM events WHERE session_id=? ORDER BY seq", [localId]);
      s.findings = queryAll(db, "SELECT * FROM findings WHERE session_id=? ORDER BY id", [localId]);
      const byId = new Map(s.events.map((e) => [e.id, e]));
      for (const finding of s.findings) {
        let ids = queryAll(
          db,
          "SELECT fe.event_id AS event_id FROM finding_events fe" +
            " LEFT JOIN events e ON e.id=fe.event_id" +
            " WHERE fe.finding_id=?" +
            " ORDER BY COALESCE(e.seq, 999999), fe.event_id",
          [finding.id],
        ).map((r) => r.event_id);
        if (
          finding.event_id !== null &&
          finding.event_id !== undefined &&
          !ids.includes(finding.event_id)
        ) {
          ids = [finding.event_id, ...ids];
        }
        finding.event_ids = ids;
        const refs = [];
        for (const eid of ids) {
          const ev = byId.get(eid);
          if (!ev) continue;
          const evRel = ev.evidence || "";
          refs.push({
            id: eid,
            seq: ev.seq,
            kind: ev.kind,
            has_file: Boolean(evRel) && evidenceExists(dirs, evRel),
          });
        }
        finding.event_refs = refs;
      }
      s.local_id = s.id;
      s.anomalies = parseAnomalies(s.anomalies);
      s.run_id = s.run_id || rid || "";
      s.stale_run_id = runDirMissing(dirs, s.run_id);
      s.has_video = runHasVideo(dirs, s.run_id, false);
      s.reviews = reviewsIndex(db).get(Number(localId)) || [];
      return s;
    },
    null,
  );
}

// ── 统计 ─────────────────────────────────────────────────────────────

/** 结论统计（与 webui.py session_stats_all 一致：打不开库时不含 anomaly 键）。 */
export function sessionStatsAll(dirs) {
  const agg = { PASS: 0, FAIL: 0, BLOCKED: 0, ERROR: 0, RUNNING: 0, total: 0 };
  const st = withReadDb(
    dirs,
    (db) => {
      const row = queryGet(
        db,
        "SELECT COUNT(*) AS total," +
          " SUM(CASE WHEN status='PASS' THEN 1 ELSE 0 END) AS pass_n," +
          " SUM(CASE WHEN status='FAIL' THEN 1 ELSE 0 END) AS fail_n," +
          " SUM(CASE WHEN status='BLOCKED' THEN 1 ELSE 0 END) AS blocked_n," +
          " SUM(CASE WHEN status='running' THEN 1 ELSE 0 END) AS running_n," +
          " SUM(CASE WHEN status='ERROR' THEN 1 ELSE 0 END) AS error_n" +
          " FROM sessions WHERE COALESCE(kind,'test')='test'",
        [],
      );
      if (!row) return null;
      const out = { ...row };
      const anom = {
        fail_with_crash: 0,
        fail_functional: 0,
        pass_with_crash: 0,
        verdict_flip: 0,
        annotated: 0,
      };
      let rows = [];
      try {
        rows = db
          .prepare(
            "SELECT status, anomalies FROM sessions" +
              " WHERE COALESCE(kind,'test')='test' AND status IN ('PASS','FAIL')",
          )
          .all();
      } catch {
        rows = [];
      }
      for (const r of rows) {
        let types = new Set();
        try {
          const arr = JSON.parse(r.anomalies || "[]");
          if (Array.isArray(arr)) {
            types = new Set(arr.filter((a) => a && typeof a === "object").map((a) => a.type));
          }
        } catch {
          types = new Set();
        }
        if (types.size) anom.annotated += 1;
        const hasCrash = types.has("crash");
        if (r.status === "FAIL") {
          if (hasCrash) anom.fail_with_crash += 1;
          else anom.fail_functional += 1;
        } else if (hasCrash) {
          anom.pass_with_crash += 1;
        }
        if (types.has("verdict_flip")) anom.verdict_flip += 1;
      }
      out.anomaly = anom;
      return out;
    },
    null,
  );
  if (!st) return agg;
  agg.total += Number(st.total || 0);
  agg.PASS += Number(st.pass_n || 0);
  agg.FAIL += Number(st.fail_n || 0);
  agg.BLOCKED += Number(st.blocked_n || 0);
  agg.RUNNING += Number(st.running_n || 0);
  agg.ERROR += Number(st.error_n || 0);
  const a = st.anomaly || {};
  agg.anomaly = {
    fail_with_crash: Number(a.fail_with_crash || 0),
    fail_functional: Number(a.fail_functional || 0),
    pass_with_crash: Number(a.pass_with_crash || 0),
    verdict_flip: Number(a.verdict_flip || 0),
    annotated: Number(a.annotated || 0),
  };
  return agg;
}

/** 各类型会话数（mock 不计入）。 */
export function sessionKindCountsAll(dirs) {
  const rows = withReadDb(
    dirs,
    (db) =>
      queryAll(
        db,
        "SELECT COALESCE(kind,'test') AS k, COUNT(*) AS n" +
          " FROM sessions WHERE COALESCE(kind,'test') != 'mock' GROUP BY k",
        [],
        null,
      ),
    null,
  );
  if (!rows) return {};
  const out = {};
  for (const r of rows) out[r.k] = Number(r.n || 0);
  return out;
}

/** 各设备序列号（sessions.device，即 SN）的会话数；用于测试记录页的 SN 筛选下拉。 */
export function sessionSnCounts(dirs, { kind = "test", include = null } = {}) {
  const rows = withReadDb(
    dirs,
    (db) => {
      let sql =
        "SELECT TRIM(COALESCE(device,'')) AS sn, COUNT(*) AS n FROM sessions" +
        " WHERE TRIM(COALESCE(device,'')) != ''";
      const prm = [];
      if (include && include.length) {
        sql += ` AND COALESCE(kind,'test') IN (${include.map(() => "?").join(",")})`;
        prm.push(...include);
      } else if (kind) {
        sql += " AND COALESCE(kind,'test')=?";
        prm.push(kind);
      }
      sql += " GROUP BY sn ORDER BY n DESC, sn ASC";
      return queryAll(db, sql, prm, null);
    },
    null,
  );
  if (!rows) return [];
  return rows.map((r) => ({ sn: String(r.sn || ""), n: Number(r.n || 0) }));
}

/** 最近 N 天每天的执行情况（仪表盘柱状图；只统计 kind='test'）。 */
export function runStatsAll(dirs, days = 3) {
  const rows = withReadDb(
    dirs,
    (db) =>
      queryAll(
        db,
        "SELECT substr(started_at,1,10) AS day, COUNT(*) AS total," +
          " SUM(CASE WHEN status='PASS' THEN 1 ELSE 0 END) AS pass," +
          " SUM(CASE WHEN status='FAIL' THEN 1 ELSE 0 END) AS fail," +
          " SUM(CASE WHEN status='BLOCKED' THEN 1 ELSE 0 END) AS blocked," +
          " SUM(CASE WHEN status NOT IN ('PASS','FAIL','BLOCKED')" +
          "     THEN 1 ELSE 0 END) AS other" +
          " FROM sessions WHERE kind='test'" +
          "   AND substr(started_at,1,10) >= date('now','localtime', ?)" +
          " GROUP BY day ORDER BY day DESC",
        [`-${Math.max(0, days - 1)} day`],
        null,
      ),
    null,
  );
  return rows || [];
}

// ── 写：类型切换 / 删除 ──────────────────────────────────────────────

/** 切换会话类型（test / diag / mock）。与 db.py set_session_kind 一致。 */
export function setSessionKind(dirs, sid, kind) {
  if (!SESSION_KINDS.includes(kind)) return false;
  const [, localId] = splitSid(sid);
  if (localId === null || localId === undefined) return false;
  const db = openWrite(dirs);
  if (!db) return false;
  try {
    db.prepare("UPDATE sessions SET kind=? WHERE id=?").run(kind, localId);
    return true;
  } catch {
    return false;
  } finally {
    try {
      db.close();
    } catch {
      /* ignore */
    }
  }
}

function collectFiles(dir, out) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const ent of entries) {
    const fp = path.join(dir, ent.name);
    if (ent.isDirectory()) collectFiles(fp, out);
    else {
      try {
        out.add(fs.realpathSync(fp));
      } catch {
        out.add(fp);
      }
    }
  }
}

function removeEmptyDirs(root) {
  let entries;
  try {
    entries = fs.readdirSync(root, { withFileTypes: true });
  } catch {
    return;
  }
  for (const ent of entries) {
    if (!ent.isDirectory()) continue;
    const fp = path.join(root, ent.name);
    removeEmptyDirs(fp);
    try {
      if (fs.readdirSync(fp).length === 0) fs.rmdirSync(fp);
    } catch {
      /* ignore */
    }
  }
}

/**
 * 删除一次测试记录（db.py delete_session 的移植）。
 * 顺序与旧一致：先删数据库行 → 立刻返回 {ok, files, dirs, deferred:true} → 文件清理放后台。
 * removeEvidence=false 时保留磁盘证据（仍返回 files:0, dirs:0）。
 */
export function deleteSession(dirs, sid, removeEvidence = true) {
  const [, localId] = splitSid(sid);
  if (localId === null || localId === undefined) return { ok: false, files: 0, dirs: 0 };
  const db = openWrite(dirs);
  if (!db) return { ok: false, files: 0, dirs: 0 };
  let ok = false;
  let evPaths = [];
  try {
    evPaths = db
      .prepare("SELECT evidence FROM events WHERE session_id=?")
      .all(localId)
      .map((r) => r.evidence)
      .filter(Boolean);
    db.exec("BEGIN IMMEDIATE");
    // 外键顺序（T11）：events/findings 都 REFERENCES sessions(id)，finding_events 又
    // REFERENCES findings(id) 与 events(id)。旧 webui 的 Python sqlite3 默认 foreign_keys=OFF
    // 所以随便删；node:sqlite 的 DatabaseSync 默认 foreign_keys=ON，必须先清孙表、再子表、
    // 最后删 sessions，否则会抛 "FOREIGN KEY constraint failed" 并回滚（表现为删除 404）。
    // 不靠 PRAGMA foreign_keys=OFF 绕过：约束本来就该由删除顺序满足。
    db.prepare(
      "DELETE FROM finding_events WHERE finding_id IN" +
        " (SELECT id FROM findings WHERE session_id=?)" +
        " OR event_id IN (SELECT id FROM events WHERE session_id=?)",
    ).run(localId, localId);
    db.prepare("DELETE FROM findings WHERE session_id=?").run(localId);
    db.prepare("DELETE FROM events WHERE session_id=?").run(localId);
    const cur = db.prepare("DELETE FROM sessions WHERE id=?").run(localId);
    db.exec("COMMIT");
    ok = Number(cur.changes) > 0;
  } catch {
    try {
      db.exec("ROLLBACK");
    } catch {
      /* ignore */
    }
    try {
      db.close();
    } catch {
      /* ignore */
    }
    return { ok: false, files: 0, dirs: 0 };
  }
  try {
    db.close();
  } catch {
    /* ignore */
  }
  try {
    dropPointerValue(dirs, localId);
  } catch {
    /* ignore */
  }
  if (!ok || !removeEvidence) return { ok, files: 0, dirs: 0 };

  // 待删清单在同步段算好（只枚举），unlink/rmtree 放后台。
  const storageRoot = path.resolve(dirs.storage);
  const evidenceRoot = path.resolve(dirs.evidence);
  const allowed = (fp) => {
    try {
      return isWithin(storageRoot, fp) || isWithin(evidenceRoot, fp);
    } catch {
      return false;
    }
  };
  const targets = [];
  const stepDirs = new Set();
  for (const relP of evPaths) {
    let fp = null;
    try {
      fp = path.resolve(dirs.root, relP);
    } catch {
      continue;
    }
    if (!allowed(fp)) {
      const norm = String(relP).replace(/\\/g, "/");
      if (norm.startsWith("storage/")) {
        const alt = path.resolve(dirs.storage, norm.slice("storage/".length));
        if (allowed(alt)) fp = alt;
        else continue;
      } else continue;
    }
    let st = null;
    try {
      st = fs.statSync(fp);
    } catch {
      st = null;
    }
    if (st && st.isFile()) targets.push(fp);
    const parent = path.dirname(fp);
    if (
      parent !== storageRoot &&
      parent !== evidenceRoot &&
      allowed(parent) &&
      (() => {
        try {
          return fs.statSync(parent).isDirectory();
        } catch {
          return false;
        }
      })()
    ) {
      stepDirs.add(parent);
    }
  }
  const autoDirs = [];
  for (const base of ["evidence", "logs"]) {
    const d = path.join(storageRoot, base, String(localId));
    try {
      if (fs.statSync(d).isDirectory()) autoDirs.push(d);
    } catch {
      /* ignore */
    }
  }
  const candidateDirs = [...stepDirs].sort() .concat(autoDirs);
  const counted = new Set(targets.map((t) => { try { return fs.realpathSync(t); } catch { return t; } }));
  for (const d of candidateDirs) collectFiles(d, counted);
  const filesN = counted.size;
  const dirsN = candidateDirs.length;

  // 后台清理（不阻塞响应）
  setImmediate(() => {
    try {
      for (const d of candidateDirs) {
        try {
          fs.rmSync(d, { recursive: true, force: true });
        } catch {
          /* ignore */
        }
      }
      for (const f of targets) {
        try {
          if (fs.statSync(f).isFile()) fs.unlinkSync(f);
        } catch {
          /* ignore */
        }
      }
      const evRoot = path.join(storageRoot, "evidence");
      try {
        if (fs.statSync(evRoot).isDirectory()) removeEmptyDirs(evRoot);
      } catch {
        /* ignore */
      }
    } catch {
      /* ignore */
    }
  });
  return { ok: true, files: filesN, dirs: dirsN, deferred: true };
}

/** 内部：供路由判断库是否存在。 */
export { dbExists };
