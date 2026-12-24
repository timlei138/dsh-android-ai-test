// Android 测试控制台 —— 用例 / 用例程序化描述 / 知识库（T4）。
// 语义逐条对齐旧 toolkit/webui.py 的 _scan_case_files / _case_detail / _module_stats /
// _case_overview / knowledge / case-specs / create / update / delete 路由。
// 不依赖第三方库：YAML 只做最小化的 meta.case_id 读取（列表展示用）。
import fs from "node:fs";
import path from "node:path";
import { withReadDb } from "./db.mjs";
import { isoLocalSeconds } from "./util.mjs";

// Python: r"^[\w\u4e00-\u9fff.\-]+\.md$"（\w 含 Unicode 字母数字下划线）
export const MD_NAME_RE = /^[\p{L}\p{N}_\u4e00-\u9fff.\-]+\.md$/u;
// Python: r"^[\w\u4e00-\u9fff.\-（）()]+$"
export const SPEC_NAME_RE = /^[\p{L}\p{N}_\u4e00-\u9fff.\-（）()]+$/u;

export const CASE_NUM_RE = /[_\-](\d{2,4})(?!\d)/;
const PACKAGE_RE = /^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$/;
const NUM_RE = /^\d{2,4}$/;
const MODULE_BAD_RE = /[\s\\/:*?"<>|]/;

const normSlash = (s) => String(s).split(path.sep).join("/");

/** 递归列出目录下所有文件（绝对路径，按相对路径排序）。目录不存在 → []。 */
function walkFiles(root) {
  const out = [];
  if (!root) return out;
  let st;
  try {
    st = fs.statSync(root);
  } catch {
    return out;
  }
  if (!st.isDirectory()) return out;
  const stack = [root];
  while (stack.length) {
    const dir = stack.pop();
    let ents;
    try {
      ents = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const ent of ents) {
      const fp = path.join(dir, ent.name);
      if (ent.isDirectory()) stack.push(fp);
      else if (ent.isFile()) out.push(fp);
    }
  }
  out.sort((a, b) => {
    const ra = normSlash(path.relative(root, a));
    const rb = normSlash(path.relative(root, b));
    return ra < rb ? -1 : ra > rb ? 1 : 0;
  });
  return out;
}

/** 旧 `_find_spec(title, suffix)`：在 cases 目录里递归找 `<title><suffix>` 的第一个文件。 */
export function findSpec(dirs, title, suffix) {
  const want = `${title}${suffix}`;
  const casesDir = dirs && dirs.cases;
  if (!casesDir) return null;
  try {
    if (!fs.statSync(casesDir).isDirectory()) return null;
  } catch {
    return null;
  }
  for (const fp of walkFiles(casesDir)) {
    if (path.basename(fp) === want) return fp;
  }
  return null;
}

// ── resolve_case_stem（common.py 的移植，用于把历史会话挂到用例上） ───────────

const stemsCache = new Map(); // key: casesDir + "\0" + package → { sig, stems }

function caseStems(dirs, pkg) {
  if (!pkg) return [];
  const d = path.join(dirs.cases, pkg);
  let st;
  try {
    st = fs.statSync(d);
  } catch {
    stemsCache.delete(`${dirs.cases}\0${pkg}`);
    return [];
  }
  if (!st.isDirectory()) return [];
  const key = `${dirs.cases}\0${pkg}`;
  const sig = `${st.mtimeMs}:${st.ino ?? ""}`;
  const cached = stemsCache.get(key);
  if (cached && cached.sig === sig) return cached.stems.slice();
  let names = [];
  try {
    names = fs
      .readdirSync(d, { withFileTypes: true })
      .filter((e) => e.isFile() && e.name.endsWith(".md"))
      .map((e) => e.name.slice(0, -3));
  } catch {
    names = [];
  }
  names.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  stemsCache.set(key, { sig, stems: names });
  return names.slice();
}

function stemNum(stem) {
  const m = CASE_NUM_RE.exec(stem);
  return m ? m[1] : null;
}

function stemModule(stem) {
  const m = CASE_NUM_RE.exec(stem);
  return m ? stem.slice(0, m.index).replace(/[_-]+$/, "") : "";
}

function loose(s) {
  return String(s).replace(/[\s\-_/（）()【】\[\]0-9A-Za-z.]+/g, "");
}

/** 把会话的「标题 + 用例原文」解析成用例 md 文件名（不含 .md）。 */
export function resolveCaseStem(dirs, pkg, title, userInput) {
  const stems = caseStems(dirs, pkg);
  if (!stems.length) return null;
  const pool = new Set(stems);
  if (userInput) {
    const first = String(userInput)
      .replace(/^\ufeff+/, "")
      .split(/\r\n|\r|\n/)[0]
      .trim();
    if (first.startsWith("#")) {
      const cand = first.replace(/^#+/, "").trim();
      if (pool.has(cand)) return cand;
    }
  }
  if (!title) return null;
  const t = String(title);
  const hits = stems.filter((s) => t.startsWith(s));
  if (hits.length) return hits.reduce((a, b) => (b.length > a.length ? b : a));
  let m = CASE_NUM_RE.exec(t) || /(\d{2,4})/.exec(t);
  if (!m) return null;
  const num = m[1];
  const cands = stems.filter((s) => stemNum(s) === num);
  if (cands.length === 1) return cands[0];
  if (!cands.length) return null;
  const tn = loose(t);
  const hit = cands.filter((s) => {
    const mod = stemModule(s);
    return mod && tn.includes(loose(mod));
  });
  return hit.length === 1 ? hit[0] : null;
}

// ── 用例扫描 / 聚合 ────────────────────────────────────────────────────────

function caseNumber(stem) {
  const m = CASE_NUM_RE.exec(stem);
  return m ? m[1] : null;
}

/** 旧 `_scan_case_files()`：扫描 assets/cases + 用历史会话聚合 run_count / last_*。 */
export function scanCaseFiles(dirs) {
  const casesDir = dirs && dirs.cases;
  if (!casesDir) return [];
  const found = new Map(); // "app\0stem" → { app, stem, files: {md?, yaml?, steps?} }
  for (const fp of walkFiles(casesDir)) {
    const base = path.basename(fp);
    const ext = path.extname(base).toLowerCase();
    if (ext !== ".md" && ext !== ".yaml") continue;
    const rel = path.relative(casesDir, fp);
    const parts = rel.split(path.sep);
    const app = parts.length > 1 ? parts[0] : "";
    if (app === "other") continue;
    let stem = base.slice(0, -ext.length);
    const isSteps = stem.endsWith("_steps");
    if (isSteps) stem = stem.slice(0, -6);
    const key = `${app}\0${stem}`;
    let slot = found.get(key);
    if (!slot) {
      slot = { app, stem, files: {} };
      found.set(key, slot);
    }
    if (isSteps) slot.files.steps = fp;
    else slot.files[ext] = fp;
  }

  const rows = withReadDb(
    dirs,
    (db) =>
      db
        .prepare(
          "SELECT id, run_id, title, user_input, package, status, started_at FROM sessions WHERE title IS NOT NULL ORDER BY started_at",
        )
        .all(),
    [],
  );
  const byStem = new Map();
  for (const r of rows || []) {
    const pkg = r.package || "com.zui.calendar";
    const stem = resolveCaseStem(dirs, pkg, r.title, r.user_input);
    if (!stem) continue;
    let st = byStem.get(stem);
    if (!st) {
      st = { run_count: 0 };
      byStem.set(stem, st);
    }
    st.run_count += 1;
    st.last_status = r.status;
    st.last_run_at = r.started_at;
    st.last_session_id = r.id;
    st.last_run_id = r.run_id || "";
  }

  const keys = [...found.keys()].sort((a, b) => {
    const A = found.get(a);
    const B = found.get(b);
    if (A.app !== B.app) return A.app < B.app ? -1 : 1;
    return A.stem < B.stem ? -1 : A.stem > B.stem ? 1 : 0;
  });
  const items = [];
  for (const key of keys) {
    const { app, stem, files } = found.get(key);
    if (!files[".md"] && !files[".yaml"]) continue;
    const st = byStem.get(stem) || {};
    items.push({
      id: stem,
      title: stem,
      package: app,
      case_number: caseNumber(stem),
      has_md: !!files[".md"],
      has_yaml: !!files[".yaml"],
      has_steps: !!files.steps,
      run_count: st.run_count || 0,
      last_status: st.last_status ?? null,
      last_run_at: st.last_run_at ?? null,
      last_session_id: st.last_session_id ?? null,
    });
  }
  return items;
}

function readTextSafe(fp) {
  if (!fp) return "";
  try {
    return fs.readFileSync(fp, "utf8");
  } catch {
    return "";
  }
}

/** 旧 `_case_detail(item)`：补上 input（md 原文；没有 md 时退 yaml）。 */
export function caseDetail(dirs, item) {
  const out = { ...item };
  let text = readTextSafe(findSpec(dirs, item.title, ".md"));
  if (!text) text = readTextSafe(findSpec(dirs, item.title, ".yaml"));
  out.input = text;
  return out;
}

/** 旧 `_module_stats()`。 */
export function moduleStats(dirs) {
  const items = scanCaseFiles(dirs);
  const agg = new Map();
  for (const it of items) {
    const pkg = it.package || "未识别";
    let a = agg.get(pkg);
    if (!a) {
      a = { package: pkg, total: 0, pass: 0, fail: 0, blocked: 0, error: 0, never_run: 0 };
      agg.set(pkg, a);
    }
    a.total += 1;
    const st = it.last_status;
    if (!st) a.never_run += 1;
    else if (st === "PASS" || st === "FAIL" || st === "BLOCKED" || st === "ERROR") a[st.toLowerCase()] += 1;
    else a.never_run += 1;
  }
  return [...agg.values()].sort((a, b) => (a.package < b.package ? -1 : a.package > b.package ? 1 : 0));
}

/** 旧 `_case_overview()`。 */
export function caseOverview(dirs) {
  const items = scanCaseFiles(dirs);
  const ov = { total: items.length, pass: 0, fail: 0, blocked: 0, error: 0, never_run: 0 };
  for (const it of items) {
    const key = String(it.last_status || "").toLowerCase();
    if (key === "pass" || key === "fail" || key === "blocked" || key === "error") ov[key] += 1;
    else ov.never_run += 1;
  }
  return ov;
}

// ── 知识库 ────────────────────────────────────────────────────────────────

export function listKnowledge(dirs) {
  const items = [];
  const kd = dirs && dirs.knowledge;
  if (!kd) return items;
  let names;
  try {
    names = fs.readdirSync(kd);
  } catch {
    return items;
  }
  names = names.filter((n) => n.endsWith(".md")).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  for (const name of names) {
    let st;
    try {
      st = fs.statSync(path.join(kd, name));
    } catch {
      continue;
    }
    if (!st.isFile()) continue;
    items.push({ name, size: st.size, mtime: isoLocalSeconds(st.mtime) });
  }
  return items;
}

export function readKnowledge(dirs, name) {
  if (!MD_NAME_RE.test(name)) return { status: 400, body: { error: "bad name" } };
  const fp = path.join(dirs.knowledge, name);
  let st;
  try {
    st = fs.statSync(fp);
  } catch {
    return { status: 404, body: { error: "not found" } };
  }
  if (!st.isFile()) return { status: 404, body: { error: "not found" } };
  try {
    return { status: 200, body: { name, content: fs.readFileSync(fp, "utf8") } };
  } catch {
    return { status: 404, body: { error: "not found" } };
  }
}

export function writeKnowledge(dirs, name, content) {
  if (!MD_NAME_RE.test(name)) return { status: 400, body: { error: "bad name" } };
  if (typeof content !== "string") return { status: 400, body: { error: "bad body" } };
  try {
    fs.mkdirSync(dirs.knowledge, { recursive: true });
    fs.writeFileSync(path.join(dirs.knowledge, name), content, "utf8");
  } catch (err) {
    return { status: 500, body: { error: `写入失败：${err && err.message ? err.message : err}` } };
  }
  return { status: 200, body: { ok: true } };
}

// ── case-specs（程序化描述 YAML，只读） ─────────────────────────────────────

/** 最小 YAML 读取：只取顶层 `meta:` 下的 `case_id`。读不到/解析失败 → null。 */
export function yamlMetaCaseId(text) {
  try {
    const lines = String(text).split(/\r?\n/);
    let inMeta = false;
    let metaIndent = 0;
    for (const line of lines) {
      if (!line.trim() || /^\s*#/.test(line)) continue;
      const indent = (line.match(/^ */) || [""])[0].length;
      if (!inMeta) {
        if (indent === 0 && /^meta:\s*(#.*)?$/.test(line)) {
          inMeta = true;
          metaIndent = indent;
        }
        continue;
      }
      if (indent <= metaIndent) {
        inMeta = false;
        continue;
      }
      const m = line.match(/^\s+case_id:\s*(.*)$/);
      if (!m) continue;
      let v = m[1].trim();
      if (!v) return null;
      const q = v[0];
      if (q === '"' || q === "'") {
        const end = v.indexOf(q, 1);
        v = end > 0 ? v.slice(1, end) : v.slice(1);
        return v;
      }
      v = v.replace(/\s+#.*$/, "").trim();
      if (!v || v === "~" || v === "null") return null;
      if (/^[+-]?\d+(\.\d+)?$/.test(v)) return Number(v);
      return v;
    }
    return null;
  } catch {
    return null;
  }
}

export function listCaseSpecs(dirs) {
  const items = [];
  const casesDir = dirs && dirs.cases;
  if (!casesDir) return items;
  const files = walkFiles(casesDir).filter((fp) => path.extname(fp).toLowerCase() === ".yaml");
  for (const fp of files) {
    let st;
    try {
      st = fs.statSync(fp);
    } catch {
      continue;
    }
    const title = path.basename(fp).slice(0, -".yaml".length);
    let cid = null;
    try {
      cid = yamlMetaCaseId(fs.readFileSync(fp, "utf8"));
    } catch {
      cid = null;
    }
    let md = fp.slice(0, -".yaml".length) + ".md";
    if (title.endsWith("_steps")) md = path.join(path.dirname(fp), `${title.slice(0, -6)}.md`);
    let mdSt;
    try {
      mdSt = fs.statSync(md);
    } catch {
      continue;
    }
    if (!mdSt.isFile()) continue;
    items.push({
      name: path.basename(fp),
      title,
      case_id: cid,
      size: st.size,
      has_md: true,
      mtime: isoLocalSeconds(st.mtime),
    });
  }
  return items;
}

export function readSpec(dirs, title) {
  if (!SPEC_NAME_RE.test(title)) return { status: 400, body: { error: "bad name" } };
  const fp = findSpec(dirs, title, ".yaml") || path.join(dirs.cases, `${title}.yaml`);
  let st;
  try {
    st = fs.statSync(fp);
  } catch {
    return { status: 404, body: { error: "not found" } };
  }
  if (!st.isFile()) return { status: 404, body: { error: "not found" } };
  try {
    return { status: 200, body: { name: path.basename(fp), content: fs.readFileSync(fp, "utf8") } };
  } catch {
    return { status: 404, body: { error: "not found" } };
  }
}

export function readSpecRendered(dirs, title) {
  if (!SPEC_NAME_RE.test(title)) return { status: 400, body: { error: "bad name" } };
  const md = findSpec(dirs, title, ".md") || path.join(dirs.cases, `${title}.md`);
  let st;
  try {
    st = fs.statSync(md);
  } catch {
    return { status: 404, body: { error: "not rendered yet" } };
  }
  if (!st.isFile()) return { status: 404, body: { error: "not rendered yet" } };
  try {
    return { status: 200, body: { name: path.basename(md), content: fs.readFileSync(md, "utf8") } };
  } catch {
    return { status: 404, body: { error: "not rendered yet" } };
  }
}

// ── 写操作：新建 / 编辑 / 删除用例 ──────────────────────────────────────────

function normalizeCrlf(text) {
  return String(text)
    .replace(/^\ufeff+/, "")
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .replace(/\n/g, "\r\n");
}

function relToRoot(dirs, fp) {
  return normSlash(path.relative(dirs.root || dirs.target || "", fp));
}

/** 旧 POST /api/cases：新建 `<package>_<module>_<num>.md`。 */
export function createCase(dirs, data) {
  const packageName = String(data.package || "").trim();
  const moduleName = String(data.module || "").trim();
  const num = String(data.num || "").trim();
  const content = String(data.content || "").trim();
  if (!(packageName && moduleName && num)) {
    return { status: 400, body: { ok: false, error: "包名 / 模块 / 编号 三项均必填" } };
  }
  if (!NUM_RE.test(num)) {
    return { status: 400, body: { ok: false, error: "编号必须是 2-4 位数字（如 176）" } };
  }
  if (!PACKAGE_RE.test(packageName)) {
    return { status: 400, body: { ok: false, error: `包名格式不对：${packageName}（应形如 com.zui.calendar）` } };
  }
  if (MODULE_BAD_RE.test(moduleName)) {
    return {
      status: 400,
      body: { ok: false, error: `模块名不能含空白或 \\ / : * ? " < > |：${moduleName}` },
    };
  }
  const stem = `${packageName}_${moduleName}_${num}`;
  if (!SPEC_NAME_RE.test(stem)) {
    return { status: 400, body: { ok: false, error: `生成的用例名不合法：${stem}` } };
  }
  const d = path.join(dirs.cases, packageName);
  try {
    fs.mkdirSync(d, { recursive: true });
  } catch (err) {
    return { status: 500, body: { ok: false, error: `建目录失败：${err && err.message ? err.message : err}` } };
  }
  const fp = path.join(d, `${stem}.md`);
  if (fs.existsSync(fp)) {
    return {
      status: 409,
      body: {
        ok: false,
        error: `已存在同名用例：${stem}.md（编号 ${num} 已被占用，要么换编号，要么直接编辑那一条）`,
      },
    };
  }
  let dup = [];
  try {
    dup = fs
      .readdirSync(d)
      .filter((n) => n.endsWith(`_${num}.md`))
      .map((n) => n.slice(0, -3))
      .sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  } catch {
    dup = [];
  }
  const body = content || `# ${stem}\n\n## 步骤\n\n1. \n\n## 预期\n\n1. \n`;
  try {
    fs.writeFileSync(fp, normalizeCrlf(body), "utf8");
  } catch (err) {
    return { status: 500, body: { ok: false, error: `写入失败：${err && err.message ? err.message : err}` } };
  }
  const out = { ok: true, stem, path: relToRoot(dirs, fp) };
  if (dup.length) {
    out.warn = `编号 ${num} 在本应用内已有其它用例：${dup.join("、")}。跑的时候要写 \`--case ${moduleName}_${num}\` 消歧。`;
  }
  return { status: 200, body: out };
}

/** 旧 POST /api/cases/<stem>/content：改 md 原文。 */
export function updateCaseContent(dirs, stem, data) {
  if (!SPEC_NAME_RE.test(stem)) return { status: 400, body: { error: "bad name" } };
  const fp = findSpec(dirs, stem, ".md");
  if (!fp) {
    return {
      status: 404,
      body: { error: "这条用例没有 .md 原文文件，无法编辑。（只有程序化描述 YAML 的用例不能在此改）" },
    };
  }
  if (typeof data.content !== "string") return { status: 400, body: { error: "bad body" } };
  if (!data.content.trim()) return { status: 400, body: { error: "用例原文不能为空" } };
  try {
    fs.writeFileSync(fp, normalizeCrlf(data.content), "utf8");
    const st = fs.statSync(fp);
    return {
      status: 200,
      body: { ok: true, path: relToRoot(dirs, fp), bytes: st.size, mtime: isoLocalSeconds(st.mtime) },
    };
  } catch (err) {
    return { status: 500, body: { error: `写入失败：${err && err.message ? err.message : err}` } };
  }
}

/** 旧 DELETE /api/cases/<stem>：删 .md 与 _steps.yaml（只删用例文件，不动历史记录）。 */
export function deleteCase(dirs, stem) {
  if (!SPEC_NAME_RE.test(stem)) return { status: 400, body: { error: "bad name" } };
  const removed = [];
  for (const ext of [".md", "_steps.yaml"]) {
    const fp = findSpec(dirs, stem, ext);
    if (!fp) continue;
    try {
      fs.unlinkSync(fp);
      removed.push(path.basename(fp));
    } catch (err) {
      return { status: 500, body: { error: `删除失败：${err && err.message ? err.message : err}` } };
    }
  }
  if (!removed.length) return { status: 404, body: { ok: false, error: "用例文件不存在" } };
  return { status: 200, body: { ok: true, removed, note: "只删了用例文件，历史测试记录未动" } };
}
