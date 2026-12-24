// 回放数据：把会话里有截图的事件串成「帧」，并把点击圆点吸附到 via 指向的节点中心。
// 逐函数移植自 toolkit/webui.py 的 _replay / _png_size / _dump_nodes / _via_keys /
// _attr_eq / _hit_box（约 63-235、1001-1130 行）。
import fs from "node:fs";
import path from "node:path";
import { sessionDetail } from "./sessions.mjs";

const NODE_RE = /<node\b[^>]*>/g;
const BOUNDS_RE = /bounds="\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]"/;
const ATTR_RES = {
  text: /\btext="([^"]*)"/,
  rid: /\bresource-id="([^"]*)"/,
  desc: /\bcontent-desc="([^"]*)"/,
};

function isFile(fp) {
  try {
    return fs.statSync(fp).isFile();
  } catch {
    return false;
  }
}

export function pngSize(dirs, evidence, cache) {
  const key = String(evidence || "");
  if (cache.has(key)) return cache.get(key);
  let out = null;
  if (key) {
    let head = Buffer.alloc(0);
    try {
      const fd = fs.openSync(path.join(dirs.root, key), "r");
      try {
        const buf = Buffer.alloc(33);
        const n = fs.readSync(fd, buf, 0, 33, 0);
        head = buf.subarray(0, n);
      } finally {
        fs.closeSync(fd);
      }
    } catch {
      head = Buffer.alloc(0);
    }
    if (
      head.length >= 24 &&
      head.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))
    ) {
      const w = head.readUInt32BE(16);
      const h = head.readUInt32BE(20);
      if (w && h) out = [w, h];
    }
  }
  if (cache.size >= 64) cache.clear();
  cache.set(key, out);
  return out;
}

function dumpNodes(dirs, evidence, cache) {
  const key = String(evidence || "");
  if (cache.has(key)) return cache.get(key);
  const nodes = [];
  if (key) {
    const xmlp = path.join(path.dirname(path.join(dirs.root, key)), "dump.xml");
    if (isFile(xmlp)) {
      let txt = "";
      try {
        txt = fs.readFileSync(xmlp, "utf8");
      } catch {
        txt = "";
      }
      NODE_RE.lastIndex = 0;
      let m;
      while ((m = NODE_RE.exec(txt))) {
        const node = m[0];
        const b = BOUNDS_RE.exec(node);
        if (!b) continue;
        const x1 = Number.parseInt(b[1], 10);
        const y1 = Number.parseInt(b[2], 10);
        const x2 = Number.parseInt(b[3], 10);
        const y2 = Number.parseInt(b[4], 10);
        if (x2 <= x1 || y2 <= y1) continue;
        const attrs = {};
        for (const k of Object.keys(ATTR_RES)) {
          const got = ATTR_RES[k].exec(node);
          attrs[k] = got ? got[1] : "";
        }
        nodes.push([[x1, y1, x2, y2], attrs]);
      }
    }
  }
  if (cache.size >= 64) cache.clear();
  cache.set(key, nodes);
  return nodes;
}

/** 从 `rid=xx / text=yy(注释) / desc=zz` 抽出 [[键, 值]]（括号注释剥掉、按下一个 `键=` 切段）。 */
export function viaKeys(via) {
  const s = String(via || "");
  const marks = [];
  const re = /(rid|text|desc)=/g;
  let m;
  while ((m = re.exec(s))) marks.push({ key: m[1], start: m.index, end: m.index + m[0].length });
  const out = [];
  for (let i = 0; i < marks.length; i++) {
    const mark = marks[i];
    const end = i + 1 < marks.length ? marks[i + 1].start : s.length;
    let val = s.slice(mark.end, end);
    val = val.replace(/[（(][^（()）]*[)）]/g, "");
    val = val.trim().replace(/[\/,;、 ]+$/g, "").trim();
    if (val) out.push([mark.key, val]);
  }
  return out;
}

export function attrEq(key, want, got) {
  if (key === "rid") {
    const cands = [want, ...want.split("/").filter(Boolean)];
    for (const c of cands) {
      if (got === c || got.endsWith("/" + c) || got.endsWith(":" + c)) return true;
    }
    return false;
  }
  return got === want;
}

/** 在该帧 dump 里找 via 指向的节点，返回 [x1,y1,x2,y2] 或 null。 */
export function hitBox(dirs, evidence, x, y, via, caches) {
  if (!evidence || !via) return null;
  const keys = viaKeys(via);
  if (!keys.length) return null;
  const nodes = dumpNodes(dirs, evidence, caches.dump);
  if (!nodes.length) return null;
  const hits = [];
  for (const [bounds, attrs] of nodes) {
    const [x1, y1, x2, y2] = bounds;
    let unmatched = 0;
    for (const [key, want] of keys) {
      if (!attrEq(key, want, attrs[key] || "")) unmatched += 1;
    }
    if (unmatched === keys.length) continue;
    const inside = x1 <= x && x <= x2 && y1 <= y && y <= y2;
    hits.push([unmatched, inside ? 0 : 1, (x2 - x1) * (y2 - y1), x1, y1, x2, y2]);
  }
  if (!hits.length) return null;
  hits.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  let best = hits[0];
  if (best[1] !== 0) {
    const dist = (h) => ((h[3] + h[5]) / 2 - x) ** 2 + ((h[4] + h[6]) / 2 - y) ** 2;
    let bestDist = dist(best);
    for (const h of hits) {
      const d = dist(h);
      if (d < bestDist) {
        bestDist = d;
        best = h;
      }
    }
  }
  return [best[3], best[4], best[5], best[6]];
}

function asObject(v) {
  return v && typeof v === "object" && !Array.isArray(v) ? v : {};
}

/**
 * 旧 webui._replay(sid) 的移植。
 * 返回 {status, body}：会话不存在 → 404 {"error":"not found"}。
 */
export function replaySession(dirs, sid) {
  const s = sessionDetail(dirs, sid);
  if (!s) return { status: 404, body: { error: "not found" } };
  const caches = { size: new Map(), dump: new Map() };

  const frames = [];
  for (const e of s.events || []) {
    const ev = e.evidence;
    if (!ev) continue;
    let j;
    try {
      j = JSON.parse(e.data_json || "{}");
    } catch {
      j = {};
    }
    j = asObject(j);
    const act = asObject(j.action);
    const size = j.size || [];
    const clicked = asObject(j.clicked);
    const center =
      Array.isArray(clicked.center) && clicked.center.length ? clicked.center.slice(0, 2) : [null, null];
    const cx = center[0] === undefined ? null : center[0];
    const cy = center[1] === undefined ? null : center[1];
    let via = act.via || "";
    if (!via && Object.keys(clicked).length) {
      via = clicked.rid ? `rid=${String(clicked.rid).split("/").pop()}` : "";
      if (clicked.text) via = (via ? via + " " : "") + `text=${clicked.text}`;
    }
    let action = act.action || "";
    if (!action && e.detail) action = String(e.detail).split(" ")[0];
    frames.push({
      seq: e.seq,
      kind: e.kind,
      evidence: ev,
      x: act.x !== undefined && act.x !== null ? act.x : cx,
      y: act.y !== undefined && act.y !== null ? act.y : cy,
      size: Array.isArray(size) && size.length === 2 ? size : pngSize(dirs, ev, caches.size),
      action: action || j.kind || "",
      via,
      why: act.why || j.prompt || "",
      detail: e.detail || "",
      ok: isFile(path.join(dirs.root, ev)),
    });
  }

  // 点击帧补「点击前画面」
  let prev = null;
  for (const f of frames) {
    if (f.kind === "act" && f.x !== null && prev !== null && prev.ok && prev.size) {
      f.pre_evidence = prev.evidence;
      f.pre_size = prev.size;
      f.pre_ok = true;
    } else {
      f.pre_evidence = null;
      f.pre_size = null;
      f.pre_ok = false;
    }
    if (f.ok) prev = f;
  }

  // 圆点吸附
  for (const f of frames) {
    f.hit_box = null;
    f.hit_center = null;
    if (f.x === null || !f.ok) continue;
    const src = f.pre_ok ? f.pre_evidence : f.evidence;
    const box = hitBox(dirs, src, f.x, f.y, f.via, caches);
    if (box) {
      f.hit_box = [box[0], box[1], box[2], box[3]];
      f.hit_center = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2];
    }
  }

  // 末尾补一帧：最后一步点击之后的页面
  if (frames.length && frames[frames.length - 1].x !== null && frames[frames.length - 1].ok) {
    const last = frames[frames.length - 1];
    frames.push({
      seq: `${last.seq}+`,
      kind: "result",
      evidence: last.evidence,
      x: null,
      y: null,
      size: last.size,
      action: "结果页面",
      via: "",
      why: `第 ${last.seq} 步（${last.action || "操作"}）之后的画面`,
      detail: `第 ${last.seq} 步执行之后的页面`,
      ok: last.ok,
      pre_evidence: null,
      pre_size: null,
      pre_ok: false,
      hit_box: null,
      hit_center: null,
    });
  }

  const missing = frames.filter((f) => !f.ok).length;
  return {
    status: 200,
    body: {
      session_id: sid,
      title: s.title || `会话 #${sid}`,
      status: s.status,
      frames,
      total: frames.length,
      missing,
      playable: frames.some((f) => f.ok),
    },
  };
}
