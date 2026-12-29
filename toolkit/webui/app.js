/* Android AI 测试台前端（零依赖 vanilla JS + echarts） */
"use strict";

// 部署前缀：挂在 DSH 的 /android-test 前缀下时带上；旧版根路径（python webui.py）为 ""。
const BASE = /^\/android-test(?=\/|$)/.test(location.pathname) ? "/android-test" : "";
// 后端返回的文件地址（/files/... 等）转成当前部署前缀下的 URL。
const fileUrl = path => (/^[a-z][a-z0-9+.-]*:\/\//i.test(path) ? path : BASE + path);

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
const main = $("#main");
let kbCurrent = null;    // 当前编辑的知识卡名
let caseFilter = "all";  // 用例库当前模块过滤
let showDiag = false;    // 测试记录是否显示验证/调试会话
let recQuery = "";       // 测试记录搜索词（只按标题模糊匹配）
let recSearchTimer = null; // 输入防抖：停止输入 1s 后自动搜索
let recStatusFilter = []; // 测试记录结论筛选（多选）：空=不过滤
let recPage = 1;           // 测试记录当前页（1 起）
let recSize = 50;          // 每页条数（30/50/100，服务端切片）
let caseQuery = "";        // 用例库标题搜索词（局部模糊，不区分大小写）
let recReversalOnly = false; // 只看「上次 FAIL/BLOCKED → 这次 PASS」的翻转记录
let recAnomOnly = false; // 只看带 ⚠ 异常标注（crash/flip/ack…）的会话
let recSn = "";          // 测试记录按设备序列号（SN = sessions.device）筛选；空=全部设备
let recListScroll = 0;   // 进入详情前的列表滚动位置（返回时恢复）
let recListSelected = ""; // 进入详情时点击的记录 id（返回时整行高亮）
let recRestoreList = false; // 下一次渲染测试记录页时是否恢复滚动位置与选中行
let viewSeq = 0;         // 导航令牌：迟到响应不覆盖当前视图

// ── 主题（浅色 / 深色）──
// 默认固定浅色：DSH 本身没有暗色默认，这里也不跟随系统 prefers-color-scheme，
// 避免用户系统开了深色模式后一进控制台就是黑底。深色仅由用户手动切换后记忆。
const THEME_KEY = "dsh-theme";
function getTheme() {
  let saved = null;
  try { saved = localStorage.getItem(THEME_KEY); } catch {}
  return saved === "dark" ? "dark" : "light";
}
function applyTheme(mode) {
  const root = document.documentElement;
  if (mode === "dark") root.setAttribute("data-theme", "dark");
  else root.removeAttribute("data-theme");
  syncThemeButtons(mode);
}
const THEME_ICONS = {
  sun: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>',
  moon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
};
function syncThemeButtons(mode) {
  const dark = (mode || getTheme()) === "dark";
  $$("[data-theme-toggle]").forEach(b => {
    b.innerHTML = dark ? THEME_ICONS.sun : THEME_ICONS.moon;
    b.title = dark ? "切换到浅色主题" : "切换到深色主题";
    b.setAttribute("aria-label", b.title);
  });
}
function setTheme(mode) {
  try { localStorage.setItem(THEME_KEY, mode); } catch {}
  applyTheme(mode);
}
function toggleTheme() { setTheme(getTheme() === "dark" ? "light" : "dark"); }
applyTheme(getTheme());   // 尽早应用，避免首屏闪白

// ── 工具 ──
async function api(path, opts) {
  const r = await fetch(BASE + path, opts);
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}
const esc = s => String(s ?? "").replace(/[&<>"]/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const statusChip = s => s ? `<span class="chip ${esc(s)}">${esc(s)}</span>` : "";
// 翻转标记：上次 FAIL/BLOCKED、这次 PASS —— 这类 PASS 最容易是假的，单独挂个黄徽章。
// 判定依据只认库里的 reversal_from（由 session.py finish 落库），前端不自己猜。
const reversalChip = s => (s && s.status === "PASS" && s.reversal_from)
  ? `<span class="chip REVERSAL" title="上次 ${esc(s.reversal_from)} —— 已自检并写明原因">⚠ 反转</span>`
  : "";
// 核查标记：这条记录被 `--diag` 核查会话复核过（标题「核查 #<本会话号>」）。只是旁证，不改结论。
const reviewCount = s => (s && (s.reviews_n ?? (s.reviews || []).length)) || 0;
const reviewChip = s => reviewCount(s)
  ? `<span class="chip REVIEW" title="被核查过 ${reviewCount(s)} 次，点进详情看核查结论（不改变本条结论）">已核查</span>`
  : "";
// 会话级异常标注（sessions.anomalies，finish 落库时由 tools/session.py _compute_anomalies
// 聚合）。结论四档不动，这层只是过程红旗；前端只展示、不自算。
const ANOM_LABEL = { crash: "跑中崩溃", verdict_flip: "结论翻转", ack_override: "人工放行闸门",
  llm_error: "视觉模型失败", tool_retry: "失败重试" };
const anomLines = s => ((s && s.anomalies) || []).map(a => {
  const t = ANOM_LABEL[a.type] || a.type || "异常";
  if (a.type === "crash") return `${t} ×${a.n}${(a.procs || []).length ? `（${a.procs.join("、")}）` : ""}`;
  if (a.type === "verdict_flip") return `${t}：上次 ${a.from}${a.from_version ? `（${a.from_version}）` : ""} → 本次 ${a.to}${a.to_version ? `（${a.to_version}）` : ""}［基准:${a.baseline === "steps_yaml" ? "steps.yaml" : "库"}］`;
  if (a.type === "ack_override") return `${t}：${(a.gates || []).join("/")}`;
  if (a.type === "llm_error") return `${t} ×${a.n}${a.detail ? `：${a.detail}` : ""}`;
  if (a.type === "tool_retry") return `${t} ×${a.n}${(a.tools || []).length ? `（${a.tools.join("、")}）` : ""}`;
  return t;
});
const anomChip = s => ((s && s.anomalies) || []).length
  ? `<span class="chip ANOM" title="${esc(anomLines(s).join("；"))}">⚠ 异常×${s.anomalies.length}</span>`
  : "";
const hasAnom = s => ((s && s.anomalies) || []).length > 0;
// 独立「异常」列：短名紧凑展示，鼠标悬停看逐条明细（anomLines 同徽章 tooltip）
const ANOM_SHORT = { crash: "崩溃", verdict_flip: "翻转", ack_override: "人工放行",
  llm_error: "模型挂", tool_retry: "重试" };
const anomCell = s => {
  const a = (s && s.anomalies) || [];
  if (!a.length) return `<span class="c-anom"><span class="muted">—</span></span>`;
  const names = a.map(x => esc(ANOM_SHORT[x.type] || x.type || "异常")).join("·");
  return `<span class="c-anom" title="${esc(anomLines(s).join("；"))}"><span class="chip ANOM">${names}</span></span>`;
};

/* 标准时间展示：ISO(含毫秒/无时区) → YYYY-MM-DD HH:MM:SS
   后端存的是本地时间 isoformat（如 2026-09-21T18:57:09.517），
   直接 slice 即可，避免 Date 解析无时区字符串产生偏移。 */
function fmtTime(v, withDate = true) {
  if (!v) return "—";
  const s = String(v).replace("T", " ");
  const date = s.slice(0, 10);
  const time = s.slice(11, 19);
  if (!time) return withDate ? date : "—";
  return withDate ? `${date} ${time}` : time;
}
const fmtDate = v => v ? String(v).replace("T", " ").slice(0, 10) : "—";

/* 耗时：秒 → 时/分/秒可读形式
   0s→"0秒"，45s→"45秒"，90s→"1分30秒"，3725s→"1时2分5秒"
   只保留有意义的高位单位，避免 "0时0分45秒" 这种噪音。 */
function fmtDuration(sec) {
  if (sec === null || sec === undefined || isNaN(sec)) return "—";
  const n = Math.round(Number(sec));
  if (n < 0) return "—";
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  const s = n % 60;
  if (h) return m ? `${h}时${m}分${s}秒` : `${h}时${s}秒`;
  if (m) return `${m}分${s}秒`;
  return `${s}秒`;
}

// 详情接口只给 started_at/finished_at（没有 duration_seconds），现场算一个。
// 未收尾的会话（finished_at 为空）算到"此刻"。
function durationOf(s) {
  if (s.duration_seconds != null) return s.duration_seconds;
  const a = Date.parse(s.started_at);
  if (isNaN(a)) return null;
  const b = s.finished_at ? Date.parse(s.finished_at) : Date.now();
  if (isNaN(b)) return null;
  return (b - a) / 1000;
}

/* 状态中文标签（判定规则见 SKILL.md） */
const statusCN = {
  PASS: "通过", FAIL: "失败", BLOCKED: "阻断", ERROR: "错误",
  running: "执行中",
};
const statusText = s => s ? (statusCN[s] || s) : "—";

/* 会话 id 紧凑显示。
   id 是 `<uuid>:<local_id>` 复合串（多库聚合后才有的），
   列表里只显示 local_id，hover 时才给完整串。
   2026-10-28：列表「#」列原本直接打 s.id，改多库后变成一长串，
   用户反馈「之前是数字，现在不是了」。 */
const sidShort = id => {
  const s = String(id == null ? "" : id);
  const i = s.lastIndexOf(":");
  return i >= 0 ? s.slice(i + 1) : s;
};

/* 用例编号：id 形如 `com.zui.calendar_167`，列表里只显示 167。
   与后端 _case_number() 用同一套提取规则（末尾的 2-4 位数字）。 */
const caseNum = c => {
  if (c && c.number != null && String(c.number).trim() !== "") {
    return String(c.number);
  }
  const m = String((c && c.id) || "").match(/[_\-](\d{2,4})(?!\d)/);
  return m ? m[1] : String((c && c.id) || "—");
};

/* 模块名（包名）友好化 */
const pkgShort = p => {
  if (!p || p === "未识别") return "未识别";
  const parts = String(p).split(".");
  return parts.length > 2 ? parts.slice(-2).join(".") : p;
};

// 成功率 4 段配色：≥90 优秀(绿) / ≥70 良好(蓝绿) / ≥50 偏低(橙) / <50 差(红)
// total=0（还没有用例）时不评级，走默认色。
const rateLevel = (pct, total) => {
  if (!total) return "";
  if (pct >= 90) return "lv-a";
  if (pct >= 70) return "lv-b";
  if (pct >= 50) return "lv-c";
  return "lv-d";
};

// ── 通用弹窗 ──
function modal(title, bodyHTML, footerHTML = "") {
  const el = document.createElement("div");
  el.className = "modal-mask";
  el.innerHTML = `
    <div class="modal">
      <div class="modal-head"><b>${esc(title)}</b><span style="flex:1"></span>
        <button class="ghost modal-x" title="关闭">✕</button></div>
      <div class="modal-body">${bodyHTML}</div>
      ${footerHTML ? `<div class="modal-foot">${footerHTML}</div>` : ""}
    </div>`;
  document.body.appendChild(el);
  const close = () => el.remove();
  $(".modal-x", el).addEventListener("click", close);
  el.addEventListener("click", ev => { if (ev.target === el) close(); });
  // 滚轮穿透。遮罩是 `position:fixed; inset:0`，铺满整个视口，而真正可滚的容器是
  // #main（body 是 overflow:hidden）。回放窗口开着时，鼠标停在"页面其他区域"其实
  // 都停在遮罩上 —— 滚轮既滚不动遮罩、也传不到 #main，页面看着像被冻住
  // （实测：轨迹回放 / 录屏回放）。落在窗口内部不接管：那里 .modal-body 自己能滚，
  // 抢过来反而会破坏窗口内滚动和全屏视频的操作感。
  // 但"落在遮罩上"不等于"落在空白处"：会话详情页的口述区自己限高可滚（.quote，
  // max-height:220px），回放窗一开它常从边上露出来 —— 这时事件目标仍是遮罩，
  // 无脑转给 #main 就变成"想滚那一小块、结果整页跑了"（2026-12-23 实测反馈）。
  // 所以先按坐标问一句：光标底下压着的是不是某个可滚的小块？
  //   是 → 只滚那个小块；否 → 才滚整页。与无遮罩时的 quoteWheel 同一套规则。
  el.addEventListener("wheel", ev => {
    if (ev.target.closest?.(".modal")) return;
    const node = scrollableAtPoint(ev.clientX, ev.clientY) || main;
    const dy = normWheelDelta(node, ev);
    if (!dy) return;
    node.scrollTop += dy;
    ev.preventDefault();
  }, { passive: false });
  return { el, close };
}

// ── 拖动模态框（用于轨迹回放：图较大，常要挪开遮挡）──
// 用 transform: translate() 位移，不改 left/top：面板仍由 flex 居中、不撑坏宽版回放布局。
function makeDraggable(panel, handle) {
  const h = handle || panel.querySelector(".modal-head");
  if (!h) return { reset() {} };
  let dx = 0, dy = 0, sx = 0, sy = 0, dragging = false;
  let base = null;
  const measure = () => {
    const t = panel.style.transform;
    panel.style.transform = "none";
    const r = panel.getBoundingClientRect();
    base = { l: r.left, t: r.top, w: r.width, h: r.height };
    panel.style.transform = t;
  };
  const clamp = () => {
    if (!base) measure();
    const keep = Math.min(120, base.w);
    const minX = -base.l - (base.w - keep);
    const maxX = window.innerWidth - keep - base.l;
    const minY = -base.t;
    const maxY = window.innerHeight - 48 - base.t;
    dx = Math.max(minX, Math.min(maxX, dx));
    dy = Math.max(minY, Math.min(maxY, dy));
  };
  const apply = () => { panel.style.transform = `translate(${dx}px, ${dy}px)`; };
  h.style.cursor = "move";
  h.style.touchAction = "none";
  h.style.userSelect = "none";
  h.title = "按住可拖动窗口（双击标题栏 / 点 ⌖ 复位）";
  h.addEventListener("pointerdown", ev => {
    if (ev.target.closest("button")) return;
    dragging = true; base = null;
    sx = ev.clientX - dx; sy = ev.clientY - dy;
    h.setPointerCapture(ev.pointerId);
    panel.classList.add("dragging");
  });
  h.addEventListener("pointermove", ev => {
    if (!dragging) return;
    dx = ev.clientX - sx; dy = ev.clientY - sy;
    clamp(); apply();
  });
  const end = ev => {
    if (!dragging) return;
    dragging = false;
    panel.classList.remove("dragging");
    try { h.releasePointerCapture(ev.pointerId); } catch {}
  };
  h.addEventListener("pointerup", end);
  h.addEventListener("pointercancel", end);
  const reset = () => { dx = 0; dy = 0; base = null; apply(); };
  h.addEventListener("dblclick", reset);
  window.addEventListener("resize", () => {
    if (dx || dy) { base = null; clamp(); apply(); }
  });
  return { reset };
}

// ── 视图路由（点哪个哪个高亮）──
const VIEWS = {
  dashboard: () => viewDashboard(),
  sessions: () => viewSessions(),
  cases: () => viewCaseLib(),
  knowledge: () => viewKnowledge(),
  vision: () => viewVision(),
};
function activateNav(view) {
  $$(".nav-item").forEach(x => x.classList.toggle("active", x.dataset.view === view));
}
$$(".nav-item").forEach(el =>
  el.addEventListener("click", () => {
    if (el.dataset.view !== "sessions") {
      if (recSearchTimer) { clearTimeout(recSearchTimer); recSearchTimer = null; }
      recRestoreList = false;
    }
    activateNav(el.dataset.view);
    (VIEWS[el.dataset.view] || viewDashboard)();
  }));

// ── echarts 按需加载 ──
// echarts.min.js 约 1MB，同步 <script> 会让整个页面"半天"才出现；
// 只有仪表盘真正要画图时才拉取。首次加载后缓存在 window.echarts。
let _echartsLoading = null;
function loadEcharts() {
  if (window.echarts) return Promise.resolve();
  if (!_echartsLoading) {
    _echartsLoading = new Promise((res, rej) => {
      const s = document.createElement("script");
      s.src = "static/echarts.min.js";
      s.onload = () => res();
      s.onerror = () => { _echartsLoading = null; rej(new Error("echarts 加载失败")); };
      document.head.appendChild(s);
    });
  }
  return _echartsLoading;
}

// ══════════════════ 仪表盘 ══════════════════
let dashCharts = [];
async function viewDashboard() {
  dashCharts.forEach(c => { try { c.dispose(); } catch {} });
  dashCharts = [];
  activateNav("dashboard");
  main.innerHTML = "<div class='sub'>加载中…</div>";
  const d = await api("/api/dashboard");
  const ov = d.overview || {};
  const total = ov.total || 0, pass = ov.pass || 0, fail = ov.fail || 0;
  const blocked = ov.blocked || 0, neverRun = ov.never_run || 0;
  const runPct = total ? Math.round(pass / total * 100) : 0;

  // 最近 3 天：横轴只显示日期（MM-DD），缺失的天补 0
  const labels = ["今天", "昨天", "前天"];
  const today = new Date();
  const threeDays = [];
  for (let i = 0; i < 3; i++) {
    const dt = new Date(today.getTime() - i * 86400000);
    const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
    const r = (d.recent || []).find(x => x.day === key) || {};
    const tot = r.total || 0;
    threeDays.push({
      label: labels[i], date: key,
      total: tot, pass: r.pass || 0, fail: r.fail || 0, blocked: r.blocked || 0,
      passRate: tot ? Math.round((r.pass || 0) / tot * 100) : 0,
      failRate: tot ? Math.round((r.fail || 0) / tot * 100) : 0,
    });
  }
  // 柱状图按时间正序（前天→今天）
  const chartDays = [...threeDays].reverse();

  // 模块：按成功率从低到高排（最需要关注的排最前）
  const mods = (d.modules || []).map(m => {
    const ran = (m.pass || 0) + (m.fail || 0) + (m.blocked || 0);
    return {
      ...m,
      ran,
      passRate: ran ? Math.round((m.pass || 0) / ran * 100) : null,
    };
  }).sort((a, b) => {
    // 无执行记录的排最后；其余按成功率升序
    if (a.passRate === null && b.passRate === null) return b.total - a.total;
    if (a.passRate === null) return 1;
    if (b.passRate === null) return -1;
    return a.passRate - b.passRate;
  });

  main.innerHTML = `
    <h1>概览</h1>

    <div class="panel">
      <div class="dash-top">
        <div class="dash-seg seg-count">
          <div class="seg-label">用例总数</div>
          <div class="big-num">${total}</div>
          <div class="big-rate ${rateLevel(runPct, total)}">整体成功率 <b>${runPct}%</b></div>
        </div>
        <div class="dash-seg seg-pie">
          <div class="seg-label">用例整体成功情况</div>
          <div class="pie-body">
            <div id="chart-cases" class="chart-mid"></div>
            <div class="pie-stats">
              <div class="pie-row"><span class="pk"><i style="background:var(--pass)"></i>成功</span><span class="pv">${pass}</span></div>
              <div class="pie-row"><span class="pk"><i style="background:var(--fail)"></i>失败</span><span class="pv">${fail}</span></div>
              <div class="pie-row"><span class="pk"><i style="background:var(--blocked)"></i>阻断</span><span class="pv">${blocked}</span></div>
              <div class="pie-row"><span class="pk"><i style="background:var(--muted)"></i>未执行</span><span class="pv">${neverRun}</span></div>
            </div>
          </div>
        </div>
        <div class="dash-seg seg-bar">
          <div class="seg-label">最近三天成功 / 失败</div>
          <div id="chart-rate" class="chart-mid"></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-title">按模块 · 按成功率由低到高</div>
      <div class="mod-list">
        ${mods.map(m => `
          <div class="mod-row">
            <div class="mod-head">
              <span class="mod-name" title="${esc(m.package)}">${esc(pkgShort(m.package))}</span>
              <span class="mod-meta">
                ${m.total} 个用例${m.ran ? ` · 已执行 ${m.ran}` : " · 未执行"}
              </span>
              <span class="mod-pct ${m.passRate === null ? "none"
                    : m.passRate >= 80 ? "good" : m.passRate >= 50 ? "mid" : "bad"}">
                ${m.passRate === null ? "—" : m.passRate + "%"}
              </span>
            </div>
            <div class="progress">
              <div class="progress-fill pass" style="width:${m.ran ? (m.pass || 0) / m.ran * 100 : 0}%"></div>
              <div class="progress-fill fail" style="width:${m.ran ? (m.fail || 0) / m.ran * 100 : 0}%"></div>
              <div class="progress-fill blocked" style="width:${m.ran ? (m.blocked || 0) / m.ran * 100 : 0}%"></div>
            </div>
            <div class="mod-legend">
              <span class="lg"><i style="background:var(--pass)"></i>成功 ${m.pass || 0}</span>
              <span class="lg"><i style="background:var(--fail)"></i>失败 ${m.fail || 0}</span>
              <span class="lg"><i style="background:var(--blocked)"></i>阻断 ${m.blocked || 0}</span>
            </div>
          </div>`).join("") || "<div class='muted'>暂无用例</div>"}
      </div>
    </div>`;

  if (!window.echarts) {
    try { await loadEcharts(); }
    catch { $("#chart-cases").innerHTML = "<div class='muted'>echarts 加载失败，图表不可用（其余数据正常）</div>"; return; }
  }
  // 图表配色从 CSS 变量读取：浅色/深色主题各自一套，切换主题时本函数重绘
  const cssVar = (name, fallback) => (getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback);
  const C = { pass: cssVar("--pass", "#12805a"), fail: cssVar("--fail", "#cf3f3f"), blocked: cssVar("--blocked", "#7350c9"), other: cssVar("--muted", "#98a1b5") };
  const TXT = cssVar("--text", "#171b26"), MUTED = cssVar("--muted", "#6b7488"), BORDER = cssVar("--border", "#e5e8ee"), CARD = cssVar("--card", "#ffffff");

  // ① 环形图：用例整体成功情况
  const pie = [
    { name: "成功", value: pass, itemStyle: { color: C.pass } },
    { name: "失败", value: fail, itemStyle: { color: C.fail } },
    { name: "阻断", value: blocked, itemStyle: { color: C.blocked } },
    { name: "未执行", value: neverRun, itemStyle: { color: C.other } },
  ].filter(x => x.value > 0);
  const c1 = echarts.init($("#chart-cases"));
  c1.setOption({
    tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)", backgroundColor: CARD, borderColor: BORDER, textStyle: { color: TXT } },
    series: [{
      type: "pie", radius: ["56%", "80%"], center: ["50%", "50%"],
      itemStyle: { borderColor: CARD, borderWidth: 2 },
      // 计数交给下方图例展示：不在环外甩标签，避免窄列里文字互相挤压。
      label: { show: false },
      labelLine: { show: false },
      emphasis: { scale: true, scaleSize: 4 },
      data: pie.length ? pie : [{ name: "无用例", value: 1, itemStyle: { color: C.other } }],
    }],
  });
  dashCharts.push(c1);
  // ② 柱状图：最近三天成功 / 失败次数（横轴=日期，悬停显示成功/失败/成功率）
  const c2 = echarts.init($("#chart-rate"));
  // 纵坐标只标 3 档：0 / 平均值 / 平均值×2。
  // 平均值 = 近三天「成功+失败」次数的均值。
  // ⚠️ 但取 max(平均值×2, 各天最大值)：否则某天柱子会顶出坐标轴外面（截断）。
  //    例：数据 6/0/0 → 平均值 2，严格按 0/2/4 会截断，故抬到 0/3/6。
  const dayTotals = chartDays.map(x => (x.pass || 0) + (x.fail || 0));
  const avg = dayTotals.length
    ? dayTotals.reduce((a, b) => a + b, 0) / dayTotals.length : 0;
  const avgTick = Math.max(1, Math.round(avg));
  const yMax = Math.max(avgTick * 2, ...dayTotals, 1);
  c2.setOption({
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: "rgba(128, 128, 128, .10)" } },
      backgroundColor: CARD, borderColor: BORDER, textStyle: { color: TXT },
      formatter: ps => {
        const x = chartDays[ps[0].dataIndex];
        const tot = x.total;
        const rate = tot ? Math.round(x.pass / tot * 100) : 0;
        const line = (label, val, color) =>
          `<div style="display:flex;align-items:center;gap:6px">
             <i style="width:9px;height:9px;border-radius:2px;background:${color};display:inline-block"></i>
             <span style="flex:1">${label}</span><b>${val}</b></div>`;
        return `<div style="min-width:150px">
            <div style="font-weight:600;margin-bottom:6px">${x.date}　${x.label}</div>
            ${line("成功", x.pass, C.pass)}
            ${line("失败", x.fail, C.fail)}
            ${x.blocked ? line("阻断", x.blocked, C.blocked) : ""}
            <div style="border-top:1px solid ${BORDER};margin:6px 0 4px"></div>
            <div style="display:flex;gap:6px"><span style="flex:1">执行总数</span><b>${tot}</b></div>
            <div style="display:flex;gap:6px"><span style="flex:1">成功率</span><b>${rate}%</b></div>
          </div>`;
      },
    },
    grid: { left: 42, right: 16, top: 26, bottom: 28 },
    xAxis: {
      type: "category",
      data: chartDays.map(x => x.date),
      axisLabel: { fontSize: 12, color: MUTED },
      axisLine: { show: true, lineStyle: { color: BORDER } },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      max: yMax,
      interval: yMax / 2,          // 只出 0 / 平均值 / 平均值×2 三档
      axisLabel: { fontSize: 12, color: MUTED },
      splitLine: { lineStyle: { color: BORDER } },
    },
    series: [
      { name: "成功", type: "bar", barMaxWidth: 46, barGap: "10%",
        itemStyle: { color: C.pass, borderRadius: [4, 4, 0, 0] },
        label: { show: true, position: "top", fontSize: 13, color: MUTED },
        data: chartDays.map(x => x.pass) },
      { name: "失败", type: "bar", barMaxWidth: 46,
        itemStyle: { color: C.fail, borderRadius: [4, 4, 0, 0] },
        label: { show: true, position: "top", fontSize: 13, color: MUTED },
        data: chartDays.map(x => x.fail) },
    ],
  });
  dashCharts.push(c2);

  if (!viewDashboard._resizeBound) {
    viewDashboard._resizeBound = true;
    window.addEventListener("resize", () =>
      dashCharts.forEach(c => { try { c.resize(); } catch {} }));
  }
}

// ══════════════════ 测试记录 ══════════════════
const STATUS_FILTERS = ["PASS", "FAIL", "BLOCKED", "ERROR"];
// 搜索谓词（只按标题子串匹配）在服务端：_session_match（webui.py）+ sessions_page 的 SQL，
// 与分页同路：先过滤、后切页，前端只渲染当前页。

async function viewSessions() {
  const seq = ++viewSeq;
  activateNav("sessions");
  const restore = recRestoreList;
  recRestoreList = false;
  const restoreScroll = restore ? recListScroll : 0;
  const selectedId = restore ? recListSelected : "";
  if (!restore) { recListScroll = 0; recListSelected = ""; }
  main.innerHTML = "<div class='sub'>加载中…</div>";
  let url = "/api/sessions" + (showDiag ? "?all=1" : "");
  const push = kv => { url += (url.includes("?") ? "&" : "?") + kv; };
  if (recStatusFilter.length) push(recStatusFilter.map(x => "status=" + encodeURIComponent(x)).join("&"));
  const q = recQuery.trim().toLowerCase();
  if (q) push("q=" + encodeURIComponent(q));
  if (recReversalOnly) push("rev=1");
  if (recAnomOnly) push("anom=1");
  if (recSn) push("sn=" + encodeURIComponent(recSn));
  push("page=" + recPage);
  push("size=" + recSize);
  const { sessions, kinds, stats, sns = [],
    total = (sessions || []).length, page = 1, pages = 1 } = await api(url);
  if (seq !== viewSeq) return; // 用户已切走，放弃本次渲染
  const diagN = (kinds && kinds.diag) || 0;
  const testN = (kinds && kinds.test) || 0;
  const matched = sessions;  // 过滤+分页都在服务端做完，这里就是当前页
  const fcount = recStatusFilter.length
    ? ` · 结论筛选 [${recStatusFilter.join("/")}] 命中 <b>${total}</b> 条` : "";
  const rcount = recReversalOnly ? ` · ⚠只看反转 命中 <b>${total}</b> 条` : "";
  const acount = recAnomOnly ? ` · ⚠只看异常 命中 <b>${total}</b> 条` : "";
  const ncount = recSn ? ` · SN [${esc(recSn)}] 命中 <b>${total}</b> 条` : "";
  const an = (stats && stats.anomaly) || {};
  // SN 下拉：选项来自服务端按当前显示范围统计的设备 SN；当前选中值若已不在选项里（如切到不含该设备的范围）也补一个兜底项
  const snList = Array.isArray(sns) ? sns : [];
  const snOpts = [`<option value="">全部 SN</option>`]
    .concat(snList.map(x => `<option value="${esc(x.sn)}"${recSn === x.sn ? " selected" : ""}>${esc(x.sn)}（${x.n}）</option>`));
  if (recSn && !snList.some(x => x.sn === recSn)) {
    snOpts.push(`<option value="${esc(recSn)}" selected>${esc(recSn)}（无匹配）</option>`);
  }

  main.innerHTML = `
    <h1>测试记录</h1>
    <div class="sub rec-stats">正式测试 <b>${testN}</b> 条${diagN ? ` · 验证/调试 <b>${diagN}</b> 条（默认不显示）` : ""}${
      q ? ` · 搜索"${esc(recQuery.trim())}"命中 <b>${total}</b> 条` : ""}${fcount}${rcount}${acount}${ncount}${an.annotated ? ` · ⚠异常标注 <b>${an.annotated}</b>（带崩失败 ${an.fail_with_crash} · 带崩通过 ${an.pass_with_crash} · 翻转 ${an.verdict_flip}）` : ""}</div>
    <div class="lib-toolbar rec-toolbar">
      <span class="rec-search-wrap">
        <input type="search" id="rec-search" class="rec-search" placeholder="按标题搜索…"
          value="${esc(recQuery)}" title="只按标题模糊匹配（不区分大小写），停止输入 1 秒自动搜索；按结论请用最下方的结论筛选">
        <button type="button" id="rec-clear-x" class="rec-clear-x" title="清空搜索"${recQuery ? "" : " hidden"}>✕</button>
      </span>
      <label class="rec-sn-wrap" title="按设备序列号（SN）筛选测试记录">
        <span class="rec-sn-label">SN</span>
        <select id="rec-sn" aria-label="按设备序列号（SN）筛选">${snOpts.join("")}</select>
      </label>
      <span class="rec-grow"></span>
      ${diagN ? `<label class="chk"><input type="checkbox" id="show-diag"${showDiag ? " checked" : ""}>显示验证记录</label>` : ""}
      <button class="ghost sm danger rec-batch-del" id="rec-batch-del" disabled
        title="删除勾选的记录及其截图/日志证据，不可恢复">删除选中</button>
    </div>
    <div class="lib-toolbar rec-toolbar2">
      <div class="rec-filters">
        <span class="rec-flt-label">按结论筛选</span>
        ${STATUS_FILTERS.map(st => `<button class="stab${recStatusFilter.includes(st) ? " on" : ""}"
          data-st="${st}" title="筛选结论为 ${st} 的记录（可多选）">${statusChip(st)}</button>`).join("")}
        <button class="stab${recReversalOnly ? " on" : ""}" id="rec-reversal-only"
          title="只看上次 FAIL/BLOCKED、这次 PASS 的翻转记录（这类 PASS 最容易造假）">只看反转</button>
        <button class="stab${recAnomOnly ? " on" : ""}" id="rec-anom-only"
          title="只看带 ⚠ 异常标注的会话（跑中崩溃/结论翻转/人工放行/模型失败/重试）">只看异常</button>
        ${(recStatusFilter.length || recReversalOnly || recAnomOnly || recSn) ? `<button class="ghost sm" id="rec-flt-clear" title="清除结论 / 反转 / 异常 / SN 筛选">清除筛选</button>` : ""}
      </div>
    </div>
    <div class="list-table recs">
      <div class="lt-head">
        <span class="c-chk"><input type="checkbox" id="rec-sel-all" title="全选 / 全不选（仅当前列表）"></span>
        <span class="c-title">用例 / 记录</span>
        <span class="c-status">结论</span>
        <span class="c-sn">SN</span>
        <span class="c-start">开始时间</span>
        <span class="c-act">操作</span>
      </div>
      ${matched.map(s => `
        <div class="lt-row${s.kind === "diag" ? " diag" : ""}${String(s.id) === selectedId ? " row-selected" : ""}" data-id="${esc(s.id)}">
          <span class="c-chk"><input type="checkbox" class="rec-check" data-id="${esc(s.id)}" title="勾选后可批量删除"></span>
          <div class="c-main">
            <div class="c-title" title="${esc(s.title || `会话 #${s.id}`)}">
              ${s.kind === "diag" ? '<span class="tag-diag">验证</span>' : ""}
              <a class="row-link" data-id="${esc(s.id)}">${esc(s.title || `会话 #${s.id}`)}</a>
            </div>
            <div class="c-meta">
              <span class="c-id" title="记录编号 #${esc(s.id)}">#${esc(sidShort(s.id))}</span>
              <span class="c-dot">·</span>
              <span class="c-pkg" title="${esc(s.package || "")}">${esc(pkgShort(s.package))}</span>
              <span class="c-dot">·</span>
              <span class="c-dur" title="耗时">耗时 ${fmtDuration(s.duration_seconds)}</span>
              <span class="c-dot">·</span>
              <span class="c-cnt" title="事件数 / 断言数">${s.event_count} 事件 / ${s.finding_count} 断言</span>
              ${hasAnom(s) ? `<span class="c-dot">·</span>${anomCell(s)}` : ""}
            </div>
          </div>
          <span class="c-status">${statusChip(s.status)} ${reversalChip(s)} ${reviewChip(s)}</span>
          <span class="c-sn${s.device ? "" : " muted"}" title="${s.device ? `设备 SN：${esc(s.device)}` : "该记录未记录设备 SN"}">${s.device ? esc(s.device) : "—"}</span>
          <span class="c-start">${esc(fmtTime(s.started_at))}</span>
          <span class="c-act">
            <button class="ghost sm" data-replay="${esc(s.id)}"
              ${s.has_evidence ? "" : "disabled"}
              title="${s.has_evidence ? "回放本次执行的轨迹（截图串播）" : "该记录没有可用的截图，无法回放"}">轨迹</button>
            <button class="ghost sm" data-video-replay="${esc(s.id)}"
              ${s.has_video ? "" : "disabled"}
              title="${s.has_video ? "播放本次执行录屏" : "该记录没有可用录屏"}">录屏</button>
            <button class="ghost sm danger" data-del="${esc(s.id)}" title="删除该记录及其截图/日志">删除</button>
          </span>
        </div>`).join("") || ((q && !(recSn || recStatusFilter.length || recReversalOnly || recAnomOnly))
          ? `<div class='lt-empty'>没有标题匹配"${esc(recQuery.trim())}"的记录。</div>`
          : (q || recSn || recStatusFilter.length || recReversalOnly || recAnomOnly)
          ? `<div class='lt-empty'>没有符合当前筛选条件的记录。</div>`
          : "<div class='lt-empty'>还没有记录。用 <code>session.py start</code> 开启会话后由 AI 执行用例。</div>")}
    </div>
    <div class="rec-pager">
      <label>每页
        <select id="rec-size" title="每页展示条数（换页大小回到第 1 页）">
          ${[30, 50, 100].map(n => `<option value="${n}"${recSize === n ? " selected" : ""}>${n}</option>`).join("")}
        </select> 条</label>
      <span class="rec-grow"></span>
      <button class="ghost sm" id="rec-prev" ${page <= 1 ? "disabled" : ""} title="上一页">上一页</button>
      <span class="rec-pager-info">第 <b>${page}</b> / <b>${pages}</b> 页 · 共 <b>${total}</b> 条</span>
      <button class="ghost sm" id="rec-next" ${page >= pages ? "disabled" : ""} title="下一页">下一页</button>
    </div>`;

  // 分页条：上一页 / 下一页 / 每页条数（换页大小回第 1 页）
  const sizeSel = $("#rec-size");
  if (sizeSel) sizeSel.addEventListener("change", () => {
    recSize = Number(sizeSel.value) || 50; recPage = 1; viewSessions();
  });
  const prevBtn = $("#rec-prev");
  if (prevBtn) prevBtn.addEventListener("click", () => { if (page > 1) { recPage = page - 1; viewSessions(); } });
  const nextBtn = $("#rec-next");
  if (nextBtn) nextBtn.addEventListener("click", () => { if (page < pages) { recPage = page + 1; viewSessions(); } });

  // 搜索框：停止输入 1 秒自动搜索；清空立即恢复
  const searchEl = $("#rec-search");
  if (searchEl) {
    searchEl.addEventListener("input", () => {
      recQuery = searchEl.value;
      if (recSearchTimer) { clearTimeout(recSearchTimer); recSearchTimer = null; }
      if (!recQuery.trim()) { recPage = 1; viewSessions(); return; }
      recSearchTimer = setTimeout(() => { recSearchTimer = null; recPage = 1; viewSessions(); }, 1000);
    });
    searchEl.addEventListener("keydown", ev => {
      if (ev.key === "Enter") {
        if (recSearchTimer) { clearTimeout(recSearchTimer); recSearchTimer = null; }
        recQuery = searchEl.value;
        recPage = 1;
        viewSessions();
      }
    });
    const clearX = $("#rec-clear-x");
    if (clearX) {
      clearX.addEventListener("click", () => {
        if (recSearchTimer) { clearTimeout(recSearchTimer); recSearchTimer = null; }
        searchEl.value = "";
        recQuery = "";
        clearX.hidden = true;
        recPage = 1;
        viewSessions();
      });
    }
    searchEl.addEventListener("input", () => {
      if (clearX) clearX.hidden = !searchEl.value;
    });
    if (recQuery) {
      searchEl.focus();
      try { searchEl.setSelectionRange(searchEl.value.length, searchEl.value.length); } catch {}
    }
  }
  const cb = $("#show-diag");
  if (cb) cb.addEventListener("change", () => { showDiag = cb.checked; recPage = 1; viewSessions(); });
  // SN 筛选：选中即查（精确匹配设备序列号）
  const snSel = $("#rec-sn");
  if (snSel) snSel.addEventListener("change", () => { recSn = snSel.value; recPage = 1; viewSessions(); });
  $$(".stab[data-st]", main).forEach(btn =>
    btn.addEventListener("click", () => {
      const st = btn.dataset.st;
      const i = recStatusFilter.indexOf(st);
      if (i >= 0) recStatusFilter.splice(i, 1);
      else recStatusFilter.push(st);
      recPage = 1;
      viewSessions();
    }));
  const revBtn = $("#rec-reversal-only");
  if (revBtn) revBtn.addEventListener("click", () => { recReversalOnly = !recReversalOnly; recPage = 1; viewSessions(); });
  const anomBtn = $("#rec-anom-only");
  if (anomBtn) anomBtn.addEventListener("click", () => { recAnomOnly = !recAnomOnly; recPage = 1; viewSessions(); });
  const clr = $("#rec-flt-clear");
  if (clr) clr.addEventListener("click", () => { recStatusFilter = []; recReversalOnly = false; recAnomOnly = false; recSn = ""; recPage = 1; viewSessions(); });
  if (restore) {
    // 关闭平滑滚动，避免返回列表时从顶部慢慢滚过去
    const prevBehavior = main.style.scrollBehavior;
    main.style.scrollBehavior = "auto";
    main.scrollTop = restoreScroll;
    main.style.scrollBehavior = prevBehavior;
  }
  $$(".row-link", main).forEach(el =>
    el.addEventListener("click", () => {
      recListScroll = main.scrollTop;
      recListSelected = el.dataset.id;
      recRestoreList = true;
      viewSession(el.dataset.id);
    }));
  $$("[data-del]", main).forEach(el =>
    el.addEventListener("click", ev => {
      ev.stopPropagation();
      confirmDeleteSession(el.dataset.del);
    }));
  $$("[data-replay]", main).forEach(el =>
    el.addEventListener("click", ev => {
      ev.stopPropagation();
      replaySession(el.dataset.replay);
    }));
  $$(`[data-video-replay]`, main).forEach(el =>
    el.addEventListener("click", ev => {
      ev.stopPropagation();
      replayVideoSession(el.dataset.videoReplay);
    }));

  // 批量删除
  const selAll = $("#rec-sel-all");
  const batchBtn = $("#rec-batch-del");
  const checkedIds = () => $$(".rec-check:checked", main).map(el => el.dataset.id);
  const syncBatch = () => {
    const ids = checkedIds();
    if (batchBtn) {
      batchBtn.disabled = !ids.length;
      batchBtn.textContent = ids.length ? `删除选中（${ids.length}）` : "删除选中";
    }
    if (selAll) selAll.checked = ids.length > 0 && ids.length === $$(".rec-check", main).length;
  };
  $$(".rec-check", main).forEach(el => el.addEventListener("change", syncBatch));
  if (selAll) selAll.addEventListener("change", () => {
    $$(".rec-check", main).forEach(el => { el.checked = selAll.checked; });
    syncBatch();
  });
  if (batchBtn) batchBtn.addEventListener("click", () => {
    const ids = checkedIds();
    if (ids.length) confirmDeleteSessions(ids);
  });
}

function confirmDeleteSessions(ids) {
  const m = modal("批量删除测试记录", `
    <div class="warn-text">确定删除 <b>${ids.length}</b> 条记录吗？</div>
    <div class="meta">将同时删除这些记录的事件流、断言，以及<b>磁盘上的截图与日志证据</b>，<b>不可恢复</b>。
    被测 App 本身不受影响。</div>
    <label class="chk" style="margin-top:10px">
      <input type="checkbox" id="del-ev-b" checked> 同时删除截图 / 日志文件
    </label>`,
    `<button class="ghost" data-cancel>取消</button>
     <button class="danger" data-ok>确认删除</button>`);
  $("[data-cancel]", m.el).addEventListener("click", m.close);
  $("[data-ok]", m.el).addEventListener("click", async () => {
    const withEv = $("#del-ev-b", m.el).checked;
    const okBtn = $("[data-ok]", m.el);
    okBtn.disabled = true; okBtn.textContent = "删除中…";
    let okN = 0, failN = 0;
    for (const id of ids) {
      try {
        const r = await api(`/api/sessions/${encodeURIComponent(id)}?evidence=${withEv ? 1 : 0}`,
                            { method: "DELETE" });
        if (r && r.ok) okN++; else failN++;
      } catch { failN++; }
    }
    m.close();
    await viewSessions();
    toast(`批量删除完成：成功 ${okN} 条${failN ? `，失败 ${failN} 条` : ""}`);
  });
}

function confirmDeleteSession(id) {
  const m = modal("删除测试记录", `
    <div class="warn-text">确定删除记录 <b>#${esc(id)}</b> 吗？</div>
    <div class="meta">将同时删除该记录的事件流、断言，以及<b>磁盘上的截图与日志证据</b>，<b>不可恢复</b>。
    被测 App 本身不受影响。</div>
    <label class="chk" style="margin-top:10px">
      <input type="checkbox" id="del-ev" checked> 同时删除截图 / 日志文件
    </label>`,
    `<button class="ghost" data-cancel>取消</button>
     <button class="danger" data-ok>确认删除</button>`);
  $("[data-cancel]", m.el).addEventListener("click", m.close);
  $("[data-ok]", m.el).addEventListener("click", async () => {
    const withEv = $("#del-ev", m.el).checked;
    const btn = $("[data-ok]", m.el);
    // ⚠️ 删除可能要几秒（几十个证据文件），必须有「删除中…」反馈，
    //    否则弹窗静止不动，用户以为卡死去刷新 → 连接断 → 状态不一致。
    btn.textContent = "删除中…";
    btn.disabled = true;

    let netOk = true;
    let r = null;
    try {
      r = await api(`/api/sessions/${id}?evidence=${withEv ? 1 : 0}`,
                    { method: "DELETE" });
    } catch (e) {
      netOk = false;         // 响应丢了 ≠ 删除失败，用核实兜底
    }

    // 删后核实：重新拉列表看这条还在不在（唯一可靠的事实）
    let stillThere = false;
    try {
      const list = await api("/api/sessions?all=1&kind=test");
      // ⚠️ 该接口返回 {sessions:[...], stats, kinds}（dict），不是数组
      const rows = (list && list.sessions) || [];
      const localNum = Number(String(id).split(":").pop());
      stillThere = rows.some(x =>
        x.id === id || Number(x.local_id) === localNum);
    } catch (e) { /* 核实失败时保守提示 */ }

    m.close();
    await viewSessions();
    if (stillThere) {
      toast(`删除失败：记录 #${id} 仍存在`);
    } else if (netOk && r && r.ok) {
      toast(`已删除记录 #${id}${withEv ? `，后台清理证据文件中` : ""}`);
    } else {
      // 网络中断但记录已不在 = 实际删成功了
      toast(`已删除记录 #${id}（响应中断，已核实）`);
    }
  });
}

/* 轻量提示条（操作反馈） */
function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 2600);
}

// ── 轨迹回放：把会话的截图串起来播，点击位置画圆点 ──────────────
// 不用录屏、不合成视频 —— 直接用已有截图当"简易录屏"。
// ⚠️ 坐标换算：x/y 是**原图坐标系**（size 是原图尺寸），
//    用百分比 `x/size_w*100%` 定位 → 图片被 CSS 缩成多大都不会偏。
async function replaySession(id) {
  let data;
  try {
    data = await api(`/api/sessions/${id}/replay`);
  } catch (e) {
    toast(`回放数据加载失败：${e.message}`);
    return;
  }
  if (!data || !data.total) {
    toast("这条记录没有可回放的截图");
    return;
  }

  const m = modal(`轨迹回放 · ${data.title}`, `
    <div class="rp">
      <div class="rp-stage">
        <img class="rp-img" alt="帧">
        <div class="rp-box"><div class="rp-dot hidden"></div></div>
        <div class="rp-gone hidden">🖼 该帧的截图已清理</div>
      </div>
      <div class="rp-sub"></div>
      <div class="rp-bar">
        <button class="ghost" data-rp="prev" title="上一帧">⏮</button>
        <button class="ghost rp-play" data-rp="play" title="播放/暂停">▶</button>
        <button class="ghost" data-rp="next" title="下一帧">⏭</button>
        <input class="rp-range" type="range" min="1" max="${data.total}" value="1">
        <span class="rp-count">1 / ${data.total}</span>
        <select class="rp-speed" title="倍速播放：1×=1秒/帧，倍速越高间隔越短">
          <option value="2000">0.5×</option>
          <option value="1000" selected>1×</option>
          <option value="500">2×</option>
          <option value="333">3×</option>
          <option value="200">5×</option>
        </select>
        <button class="ghost rp-recenter" data-rp="recenter" title="把窗口移回屏幕中央">⌖</button>
        <button class="ghost rp-fs" data-rp="fs" title="全屏">⛶</button>
      </div>
      ${data.missing ? `<div class="rp-warn">⚠️ ${data.missing} 帧的截图已被清理，播放时显示占位</div>` : ""}
    </div>`);
  m.el.querySelector(".modal").classList.add("rp-modal");   // 宽版，图才看得清
  const drag = makeDraggable(m.el.querySelector(".modal"));
  $("[data-rp='recenter']", m.el).addEventListener("click", () => drag.reset());
  /* 全屏：整个 .rp 进 top-layer；舞台放开 4/3 固定比，flex 撑满剩余高度，
     图片仍 object-fit:contain 自动留边，圆点靠 layoutBox 按实际尺寸重算。 */
  const fsBtn = $("[data-rp='fs']", m.el);
  const rpEl = $(".rp", m.el);
  fsBtn.addEventListener("click", () => {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    rpEl.requestFullscreen().catch(e2 => toast(`无法全屏：${e2.message}`));
  });
  function onFsChange() {
    if (!document.body.contains(m.el)) { document.removeEventListener("fullscreenchange", onFsChange); return; }
    const on = document.fullscreenElement === rpEl;
    fsBtn.textContent = on ? "✕" : "⛶";
    fsBtn.title = on ? "退出全屏（Esc）" : "全屏";
    setTimeout(layoutBox, 60); setTimeout(layoutBox, 350);
  }
  document.addEventListener("fullscreenchange", onFsChange);

  /* 舞台比例是 CSS 里的**常量 4/3**（电脑屏幕是宽的），任何会话、任何帧、任何朝向
     都不改动 —— 这才是「播放框一致」。图片自己 object-fit: contain：横屏帧
     （3840×2560）刚好铺满，竖屏帧（1904×3040）在固定区域里留左右边。将来真出现
     横竖切换，框也不会跳，只是那一帧的图留边而已。 */
  const img = $(".rp-img", m.el);
  const dot = $(".rp-dot", m.el);
  const box = $(".rp-box", m.el);
  const stage = $(".rp-stage", m.el);
  const sub = $(".rp-sub", m.el);
  const gone = $(".rp-gone", m.el);
  const range = $(".rp-range", m.el);
  const count = $(".rp-count", m.el);
  const playBtn = $(".rp-play", m.el);
  const speedSel = $(".rp-speed", m.el);

  let i = 0;
  let timer = null;

  // 图片解码完 / 窗口尺寸变了 → 重算内容区（圆点靠它对齐）
  img.addEventListener("load", layoutBox);
  const onResize = () => {
    if (!document.body.contains(m.el)) { window.removeEventListener("resize", onResize); return; }
    layoutBox();
  };
  window.addEventListener("resize", onResize);

  /* 把 .rp-box 摆到图片**真实内容区**上（object-fit: contain 之后的那块矩形）。
     舞台尺寸是固定的（CSS aspect-ratio 4/3），图片可能上下或左右留边 ——
     圆点必须在内容区里按百分比定位，否则会被留边带偏。 */
  function layoutBox() {
    const nw = img.naturalWidth, nh = img.naturalHeight;
    const bw = stage.clientWidth, bh = stage.clientHeight;   // ≈ 舞台内框
    if (!nw || !nh || !bw || !bh) { box.style.inset = "0"; return; }
    const s = Math.min(bw / nw, bh / nh);
    const cw = nw * s, ch = nh * s;
    box.style.left = `${(bw - cw) / 2}px`;
    box.style.top = `${(bh - ch) / 2}px`;
    box.style.width = `${cw}px`;
    box.style.height = `${ch}px`;
  }

  function show(n) {
    i = Math.max(0, Math.min(data.total - 1, n));
    const f = data.frames[i];
    range.value = i + 1;
    count.textContent = `${i + 1} / ${data.total}`;

    // ⚠️ 点击帧要展示**点击发生前**的画面，圆点才和画面对得上。
    //    act 的截图是动作执行后（settle 500ms）拍的"结果画面"，
    //    把圆点画在那上面必然错位。后端已算好 pre_evidence（上一帧的图）。
    const isClick = f.x != null && f.y != null;
    const usePre = isClick && f.pre_ok && f.pre_evidence;
    const shownEv = usePre ? f.pre_evidence : f.evidence;
    const shownOk = usePre ? true : f.ok;
    const [w, h] = (usePre ? f.pre_size : f.size) || [];

    // 图片缺失时不留破图；**舞台尺寸保持不变**（CSS 固定 aspect-ratio），
    // 否则整块会塌成一条，看着像页面坏了。
    // ⚠️ 用 `.hidden` class（项目约定，带 !important）而不是 `el.hidden` 属性 ——
    // 属性会被作者样式里的 display 盖掉（真实缺陷：图在却显示"已清理"占位）。
    gone.classList.toggle("hidden", !!shownOk);
    // ⚠️ 用 visibility 而非 display：display:none 会让 img 不占位、舞台塌掉
    img.style.visibility = shownOk ? "visible" : "hidden";
    if (shownOk) img.src = fileUrl(`/files/${shownEv}`);
    // ⚠️ 不按每帧原图改舞台 aspect-ratio —— 那正是「播放框忽大忽小」的根因。
    //    舞台比例打开时按会话主流朝向定一次，播放中恒定；图片自己 contain 缩放。

    // 点击位置圆点：在图片内容区里按**百分比**定位，缩放多少都准。
    // 坐标优先用后端算好的 hit_center（via 指向的那个节点的中心）——
    // 录制存的 x/y 和同帧 dump 偶尔不同步，照 x/y 画会"对不上步骤"。
    const hasDot = shownOk && w && h && isClick;
    dot.classList.toggle("hidden", !hasDot);
    const snapped = hasDot && !!(f.hit_center && f.hit_center.length === 2);
    dot.classList.toggle("rp-dot-snap", snapped);
    if (hasDot) {
      const cx = snapped ? f.hit_center[0] : f.x;
      const cy = snapped ? f.hit_center[1] : f.y;
      dot.style.left = `${(cx / w) * 100}%`;
      dot.style.top = `${(cy / h) * 100}%`;
    }
    // 图片是异步解码的：src 换了之后 naturalWidth 才有效 → 立刻算一次，
    // 同时挂 load 回调兜住「这次还没解码完」的情况。
    layoutBox();

    // 字幕条（在图下方，**不遮挡画面**）
    const parts = [];
    if (f.kind === "result") {
      // 末尾补的「最后一步之后的页面」：它不是一步操作，别写成"第 N 步"
      parts.push(`<span class="rp-sub-n">结果页面</span>`);
      parts.push(`<b>${esc(f.action || "结果页面")}</b>`);
      if (f.why) parts.push(esc(f.why));
    } else {
      parts.push(`<span class="rp-sub-n">第 ${f.seq} 步</span>`);
    }
    if (f.kind === "act") {
      parts.push(`<b>${esc(f.action || "操作")}</b>`);
      if (f.x != null) parts.push(`<code>${f.x}, ${f.y}</code>`);
      if (f.via) parts.push(`<code>${esc(f.via)}</code>`);
      if (f.why) parts.push(esc(f.why));
      // 圆点是不是吸附到了 via 指向的节点（没吸附成说明这一步的 dump 里找不到该节点）
      if (f.hit_center && f.hit_center.length === 2) {
        parts.push(`<span class="rp-snap-tag">圆点在 ${esc(f.via.split(/\s+/)[0] || "目标")} 上</span>`);
      }
    } else if (f.kind === "perm") {
      // 权限弹窗帧：圆点点在"允许/拒绝"按钮上（后端从 clicked.center 取的）
      parts.push(`<b>权限弹窗</b>`);
      if (f.x != null) parts.push(`<code>${f.x}, ${f.y}</code>`);
      if (f.via) parts.push(`<code>${esc(f.via)}</code>`);
      if (f.hit_center && f.hit_center.length === 2) {
        parts.push(`<span class="rp-snap-tag">圆点在按钮上</span>`);
      }
    } else if (f.kind !== "result") {
      parts.push(`<b>${esc(f.kind)}</b>`);
      if (f.detail) parts.push(esc(f.detail));
    }
    sub.innerHTML = parts.join('<span class="rp-sep">·</span>');
  }

  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
    playBtn.textContent = "▶";
  }
  function play() {
    if (timer) { stop(); return; }
    playBtn.textContent = "⏸";
    const tick = () => {
      if (i >= data.total - 1) {
        // 播放到末帧：停播并把进度条/画面复位到起点，
        // 这样一次回放结束后再点播放会从头开始（关闭窗口后重开也是第 1 帧）。
        stop();
        show(0);
        return;
      }
      show(i + 1);
    };
    timer = setInterval(tick, Number(speedSel.value));
  }

  $("[data-rp='prev']", m.el).addEventListener("click", () => { stop(); show(i - 1); });
  $("[data-rp='next']", m.el).addEventListener("click", () => { stop(); show(i + 1); });
  playBtn.addEventListener("click", play);
  range.addEventListener("input", () => { stop(); show(Number(range.value) - 1); });
  speedSel.addEventListener("change", () => { if (timer) { stop(); play(); } });

  // 键盘：← → 翻帧，空格播放/暂停
  const onKey = ev => {
    if (!document.body.contains(m.el)) { document.removeEventListener("keydown", onKey); return; }
    if (ev.key === "ArrowLeft") { stop(); show(i - 1); }
    else if (ev.key === "ArrowRight") { stop(); show(i + 1); }
    else if (ev.key === " ") { ev.preventDefault(); play(); }
  };
  document.addEventListener("keydown", onKey);

  const origClose = $(".modal-x", m.el);
  origClose.addEventListener("click", () => {
    stop();
    window.removeEventListener("resize", onResize);
  });
  show(0);
}

async function replayVideoSession(id) {
  let data;
  try { data = await api(`/api/sessions/${encodeURIComponent(id)}/video`); }
  catch (e) { toast(`录屏加载失败：${e.message}`); return; }
  const segments = data.segments || [];
  if (!segments.length) { toast("这条记录没有可播放的录屏"); return; }
  const opts = segments.map((s, i) => `<option value="${i}">片段 ${i + 1} · ${esc(fmtTime(s.started_at))}</option>`).join("");
  const m = modal(`录屏回放 · ${esc(data.title || "测试记录")}`, `
    <div class="video-replay">
      <video class="video-replay-player" controls playsinline preload="metadata"></video>
      <div class="video-replay-tools">
        <label>录屏片段 <select class="video-replay-segments">${opts}</select></label>
        <label>播放速度 <select class="video-replay-speed">
          <option value="0.5">0.5×</option><option value="1" selected>1×</option>
          <option value="2">2×</option><option value="3">3×</option><option value="5">5×</option>
        </select></label>
        <span class="muted">共 ${segments.length} 段</span>
      </div>
    </div>`);
  const panel = m.el.querySelector(".modal");
  panel.classList.add("video-replay-modal");
  makeDraggable(panel);
  const player = $(".video-replay-player", m.el);
  const select = $(".video-replay-segments", m.el);
  const speed = $(".video-replay-speed", m.el);
  speed.addEventListener("change", () => { player.playbackRate = Number(speed.value); });
  const playSegment = i => {
    const segment = segments[i];
    if (!segment) return;
    player.src = fileUrl(segment.url);
    player.playbackRate = Number(speed.value);
    select.value = String(i);
    player.play().catch(() => {});
  };
  select.addEventListener("change", () => playSegment(Number(select.value)));
  player.addEventListener("ended", () => {
    const next = Number(select.value) + 1;
    if (next < segments.length) playSegment(next);
  });
  playSegment(0);
}

/**
 * 断言下面的「证据」行。
 *
 * 两种引用要分开对待：
 *   1. 截图还在 → 可点链接。**文字用会话内序号 seq**（时间线上标的就是 #seq），
 *      锚点仍用 events.id（唯一）。之前文字写的是主键 id（10353 这种），
 *      跟时间线上的 #2 对不上，看着像「跳错了」。
 *   2. 截图已被清理（历史数据）→ 不给链接，只写「已清理」。
 *      点过去什么都没有，反而让人以为证据丢了。
 */
/** 期望/实际长文按全角句号、分号断行展示（不切 ASCII 点，避免 2.1 / RGB(120.5) 被腰斩） */
function csBreak(t) {
  let s = esc(t || "").replace(/([。；])\s*/g, "$1<br>");
  s = s.replace(/(?:<br>){2,}/g, "<br>").replace(/(?:<br>)+$/, "");
  return s;
}

/** 证据跳转后挂在该事件下方的「返回」按钮（回点击前的滚动位置并闪一下来源断言） */
let _evBack = null;
/* 「断言 ⇄ 事件」双向跳转共用一个落点校正控制器。
 * 截图是懒加载的，跳过去之后上方的图还在陆续撑开，所以要跑一个校正循环
 * （多次瞬时 scrollIntoView + 监听未加载完的图，见正向跳转处注释）。
 * 旧 bug：点「返回断言位置」时正向循环还活着，每 120ms 把页面拽回事件处，
 * 和返回的滚动互相打架 —— 表现就是「原地打转、回不去」。
 * 现在：任何一方发起跳转前先掐掉上一个循环；返回也带自己的短校正。 */
let _jumpCtl = null;
function killJumpCtl() {
  if (!_jumpCtl) return;
  _jumpCtl.dead = true;
  if (_jumpCtl.timer) clearTimeout(_jumpCtl.timer);
  for (const [img, fn] of _jumpCtl.binds) img.removeEventListener("load", fn);
  _jumpCtl = null;
}
function jumpWithSettle(el, block, maxN) {
  killJumpCtl();
  const ctl = { dead: false, timer: 0, binds: [] };
  _jumpCtl = ctl;
  const settle = () => {
    if (ctl.dead || !document.body.contains(el)) return;
    el.scrollIntoView({ block });
  };
  settle();
  let n = 0;
  const again = () => {
    if (ctl.dead || !document.body.contains(el) || n++ > maxN) return;
    settle();
    ctl.timer = setTimeout(again, 120);
  };
  ctl.timer = setTimeout(again, 60);
  $$("img.shot", main).forEach(img => {
    if (!img.complete) {
      const fn = () => settle();
      img.addEventListener("load", fn, { once: true });
      ctl.binds.push([img, fn]);
    }
  });
}
function mountEvBackBtn(el) {
  const oldBtn = document.querySelector(".ev-back");
  if (oldBtn) oldBtn.remove();
  const box = document.createElement("div");
  box.className = "ev-back";
  box.innerHTML = `<button class="ghost" type="button" style="color:var(--pass);font-weight:700">↩ 返回断言位置</button>`;
  box.querySelector("button").addEventListener("click", () => {
    const a = _evBack && _evBack.a;
    // 页面滚的是 #main 容器（overflow-y:auto），window.scrollTo 对它无效；
    // scrollIntoView 会滚最近的可滚动祖先。先掐正向循环，再把断言滚到居中。
    if (a) jumpWithSettle(a, "center", 4); else killJumpCtl();
    const fd = a && a.closest(".finding");
    if (fd) { fd.classList.remove("finding-flash"); void fd.offsetWidth; fd.classList.add("finding-flash"); }
  });
  el.insertAdjacentElement("afterend", box);
}

function evidenceLinks(s, f) {
  const refs = (f.event_refs || []).filter(r => r.seq != null);
  if (!refs.length) return "";
  const html = refs.map(r => {
    const label = `#${esc(r.seq)}`;
    return r.has_file
      ? `<a href="#event-${s.id}-${r.id}">${label}</a>`
      : `<span class="ev-gone-link" title="该事件的截图已被清理，事件条目本身还在">${label}<span class="ev-gone-tag">已清理</span></span>`;
  }).join(" · ");
  return `<div class="small">证据：${html}</div>`;
}


// ── 用例口述渲染：「测试步骤 / 预期结果」按编号分组，同排两列（左步骤右预期）──
// 支持多级编号（2.1、2.2）：同一大号下步骤与预期按行配对，多出来的换行、另一侧留空。
// 无格线纯两列；解析不出两节时退回整块原文。
const CS_STEP_RE   = /^\s{0,3}(?:#{1,6}\s*)?(?:测试|操作|执行)?步骤\s*[:：]?\s*$/;
const CS_EXPECT_RE = /^\s{0,3}(?:#{1,6}\s*)?(?:预期|期望)结果?\s*[:：]?\s*$/;
const CS_HEAD_RE   = /^\s{0,3}#{1,6}\s/;
const CS_META_RE   = /^\s*[-*\uFF0D]\s*(?:应用|用例编号|用例类型|优先级|用例模块|模块|作者)\s*[:：]/;
const CS_ITEM_RE   = /^\s*(\d+(?:[\.．]{1,2}\d+)*)(?:\s*[-~—]\s*(\d+(?:[\.．]{1,2}\d+)*))?(?:([\.．、。)）])\s*)?([\s\S]*)$/
// 合并/枚举编号：`1/2/3.`、`1、2、3.`、`1,2,3.` —— 原文一条预期同时覆盖多条步骤。
// 旧版只认单号（`.`/`．`/`、`/`)` 结尾）与 `-~—` 范围，`/` 和枚举列表一个都不认，
// 于是预期侧解析出 0 项、整条退回单栏原文，左右不能同行（实测 便签_139）。
// 必须带终止符（.．。、)）），否则 `10、12:00 提醒` 这类时间串会被误当成编号列表。
const CS_ENUM_RE   = /^\s*((?:\d{1,2}\s*[/、,，]\s*)+\d{1,2})\s*[\.．。)、）]\s*([^\s].*)$/
const MAX_SPAN     = 12;    // 编号展开上限：防 `1-99.` 之类写法撑出上百行空配对

function csParseItems(bodyLines) {
  const items = [];
  const pushNums = (nums, text, merged) => {
    for (const n of nums) items.push({ label: String(n), top: +n, text, merged });
  };
  for (const ln of bodyLines) {
    const t = ln.trim();
    if (!t) continue;                       // 空行不制造条目，也不并入上一条
    // ① 合并编号 → 按其中每个号展开成同文条目，左右才能逐行对上；
    //    合并来源留在 merged 字段，前端挂 title 说明，不伪装成多条独立预期。
    const em = t.match(CS_ENUM_RE);
    if (em) {
      const nums = [...new Set((em[1].match(/\d{1,2}/g) || []).map(Number))].sort((a, b) => a - b);
      if (nums.length > 1 && nums.length <= MAX_SPAN) {
        pushNums(nums, em[2], em[1].replace(/\s+/g, ""));
        continue;
      }
    }
    const m = ln.match(CS_ITEM_RE);
    // 归一化守卫：纯数字无分隔符（10:00、2026 等时间/年份）不当条号；首段最长 2 位
    if (m && /^\d{1,2}(\.|．|$)/.test(m[1] + (m[3] || "")) && (/[\.．]/.test(m[1]) || m[3])) {
      const norm = s => s.replace(/[\.．]{1,2}/g, ".");
      const label = norm(m[1]) + (m[2] ? "-" + norm(m[2]) : "");
      const top = +m[1].split(/[\.．]/)[0];
      // ② 范围编号 `1-3.` / `1~3.` / `1—3.`：两端都是纯数字且跨度合理时同样展开
      if (m[2] && !/[\.．]/.test(m[1]) && !/[\.．]/.test(m[2])) {
        const a = +m[1], b = +m[2];
        if (b > a && b - a + 1 <= MAX_SPAN) {
          const span = []; for (let i = a; i <= b; i++) span.push(i);
          pushNums(span, m[4] || "", label);
          continue;
        }
      }
      items.push({ label, top, text: m[4] || "" });
      continue;
    }
    // ③ 无编号行：有前项就续行；**没有前项也要留成一条无 label 的条目**。
    //    旧版这里 else-if 链断了没人接，首个无编号行被直接丢弃，于是
    //    「创建闹钟，保存30次 / 闹钟时间到达正常响铃」这种一句话用例解析出 0 项，
    //    整条退回单栏（实测 时钟_05）。
    if (items.length) items[items.length - 1].text += "\n" + t;
    else items.push({ label: "", top: 0, text: t, bare: true });
  }
  return items;
}

function renderCaseQuote(text) {
  const lines = String(text).split(/\r?\n/);
  const blocks = [];                 // { head: 标题行|null, body: [] }
  let cur = { head: null, body: [] };
  blocks.push(cur);                  // 首块预置：第一个段头之前的内容（预置条件等）不能丢
  for (const ln of lines) {
    if (CS_HEAD_RE.test(ln) || CS_STEP_RE.test(ln) || CS_EXPECT_RE.test(ln)) blocks.push(cur = { head: ln, body: [] });
    else cur.body.push(ln);
  }
  if (blocks[0].head === null && !blocks[0].body.some(l => l.trim())) blocks.shift();
  const kindOf = b => !b.head ? "other"
    : CS_STEP_RE.test(b.head) ? "step"
    : CS_EXPECT_RE.test(b.head) ? "expect" : "other";
  const steps = [], exps = [];
  let stepHead = null, expectHead = null;   // 章节标题原文（"测试步骤"/"预期结果"）不丢
  for (const b of blocks) {
    const k = kindOf(b);
    if (k === "step") { if (!stepHead) stepHead = b.head.replace(/^\s*#+\s*/, "").trim(); csParseItems(b.body).forEach(i => steps.push(i)); }
    else if (k === "expect") { if (!expectHead) expectHead = b.head.replace(/^\s*#+\s*/, "").trim(); csParseItems(b.body).forEach(i => exps.push(i)); }
  }
  // 只有**两侧都**解析不出条目才退回整块原文。旧版要求两侧都有，
  // 于是「步骤未编号 + 预期有编号」（实测 时钟_104）也会整条退回、左右不同行。
  if (!steps.length && !exps.length)
    return `<div class="quote">用例口述：${esc(text)}</div>`;   // 退回原样
  const groups = new Map();          // 大号 -> { L:[步骤项], R:[预期项] }
  const add = (arr, side) => arr.forEach(i => {
    if (!groups.has(i.top)) groups.set(i.top, { L: [], R: [] });
    groups.get(i.top)[side].push(i);
  });
  add(steps, "L"); add(exps, "R");
  const cell = it => {
    if (!it) return `<span class="cs-cell"></span>`;
    // 未编号 → 占位圆点；合并/范围编号 → title 里写明原文写法，免得被读成多条独立预期
    const k = it.label
      ? `<i class="cs-k"${it.merged ? ` title="原文合并编号 ${esc(it.merged)}：这条同时覆盖这些步骤"` : ""}>${esc(it.label)}</i> `
      : `<i class="cs-k" title="原文未编号">·</i> `;
    return `<span class="cs-cell">${k}${esc(it.text)}</span>`;
  };
  const rows = [...groups.keys()].sort((x, y) => x - y).map(tp => {
    const g = groups.get(tp);
    let out = "";
    for (let i = 0; i < Math.max(g.L.length, g.R.length); i++)
      out += `<div class="cs-row">${cell(g.L[i])}${cell(g.R[i])}</div>`;
    return out;
  }).join("");
  const otherText = blocks.filter(b => kindOf(b) === "other")
    .map(b => ((b.head ? b.head + "\n" : "") + b.body.filter(l => !CS_META_RE.test(l)).join("\n")).replace(/^\n+/, ""))
    .join("\n")
    .replace(/^(?:#\s.*|-{3,}[ \t]*|[-*]\s*来源\s*[:：].*)$/gm, "")   // 页头已有标题
    .replace(/\n{3,}/g, "\n\n").trim();
  return `<div class="quote cs-quote">用例口述：` +
    (otherText ? `<div class="cs-pre">${esc(otherText)}</div>` : "") +
    `<div class="cs-cols">` +
    `<div class="cs-row cs-hrow"><span class="cs-h">${esc(stepHead || "测试步骤")}</span>` +
    `<span class="cs-h">${esc(expectHead || "预期结果")}</span></div>` +
    rows + `</div></div>`;
}

// ── 用例口述区：滚轮只滚这一块，滚到边界也不把滚动链交给页面 ──────────────
// .quote 自身是 `max-height:220px; overflow-y:auto`（style.css L164）。原生行为是
// 「内部滚到底 → 顺势滚整页」，读用例时页面被带着跑，左右两列刚对上的行马上就错位。
// 这里就地接管：可滚的只滚自己，到边界也拦住（preventDefault），页面保持不动。
// 内容本来就放得下（不可滚）时不拦 —— 否则鼠标停在这块上页面反而滚不走。
// 用 body 委托：#main 每次切页都整块 innerHTML 重渲染，逐个元素绑会丢。
function normWheelDelta(node, ev) {
  return ev.deltaMode === 1 ? ev.deltaY * 16                 // 行模式
       : ev.deltaMode === 2 ? ev.deltaY * node.clientHeight  // 页模式
       : ev.deltaY;                                          // 像素（默认）
}
// 光标底下（视口坐标）压着的是不是一个「自己能滚」的块。
// 不能直接 elementFromPoint —— 遮罩铺满视口，命中永远是遮罩自己；这里按几何判。
// 只认限高可滚的口述区；内容本来就放得下的不算（那种情况滚整页才是对的）。
function scrollableAtPoint(x, y) {
  if (typeof x !== "number" || typeof y !== "number") return null;
  for (const q of document.querySelectorAll("#main .quote")) {
    if (q.scrollHeight <= q.clientHeight + 1) continue;
    const r = q.getBoundingClientRect();
    if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return q;
  }
  return null;
}
function quoteWheel(ev) {
  const q = ev.target.closest?.(".quote");
  if (!q) return false;
  if (q.scrollHeight <= q.clientHeight + 1) return false;    // 放得下 → 交回页面
  const dy = normWheelDelta(q, ev);
  if (!dy) return false;
  q.scrollTop += dy;          // 已在边界时 scrollTop 不变，但下面照样拦住链式滚动
  ev.preventDefault();
  return true;
}
document.body.addEventListener("wheel", quoteWheel, { passive: false });

async function viewSession(id) {
  main.innerHTML = "<div class='sub'>加载中…</div>";
  let s;
  try { s = await api(`/api/sessions/${id}`); }
  catch (e) { main.innerHTML = `<div class="sub">加载失败：${esc(String((e && e.message) || e))}</div>`; return; }
  const kindLabel = { observe: "观察", act: "操作", read: "读取",
                      note: "备注", state: "状态", logcat: "取证",
                      crash: "崩溃", perm: "权限", vision: "看图" };

  // 相邻事件时间差 = AI 决策耗时；事件自身 duration_ms = 工具执行耗时
  const ts = e => Date.parse(e.created_at);
  let prev = null;
  const gaps = {};
  for (const e of s.events) {
    if (prev !== null && !isNaN(ts(e)) && !isNaN(ts(prev)))
      gaps[e.seq] = Math.max(0, (ts(e) - ts(prev)) / 1000);
    prev = e;
  }
  const getAct = e => { try { return (JSON.parse(e.data_json || "{}").action) || {}; } catch { return {}; } };
  const getCrash = e => {
    try {
      const c = JSON.parse(e.data_json || "{}").crash;
      return c && c.scope ? c : null;
    } catch { return null; }
  };
  const scopeLabel = { target: "被测包", related: "关联包", other: "其他包" };
  const fmtGap = sec => sec >= 60 ? `${Math.floor(sec / 60)}m${Math.round(sec % 60)}s` : `${sec.toFixed(1)}s`;
  // 有无可回放的截图（图可能被手工清理掉）→ 决定回放按钮是否可点
  const hasEv = (s.events || []).some(e => e.evidence);

  main.innerHTML = `
    <nav class="float-nav" aria-label="页面导航">
      <button type="button" class="ghost back" title="返回测试记录列表"><b>←</b>列表</button>
      <button type="button" class="ghost to-top" title="回到本页顶部"><b>↑</b>顶部</button>
    </nav>
    <div class="detail-head">
      <div class="detail-title">
        <h1>${esc(s.title || `会话 #${s.id}`)} ${statusChip(s.status)} ${reversalChip(s)} ${anomChip(s)} ${reviewChip(s)}</h1>
        <div class="session-playback-actions">
          <button class="ghost" data-replay="${s.id}" ${hasEv ? "" : "disabled"}
            title="${hasEv ? "回放本次执行的轨迹（截图串播）" : "该记录没有可用的截图，无法回放"}">轨迹回放</button>
          <button class="ghost" data-video-replay="${s.id}" ${s.has_video ? "" : "disabled"}
            title="${s.has_video ? "播放本次执行录屏" : "该记录没有可用录屏"}">录屏回放</button>
        </div>
      </div>
      <div class="meta">模块 ${esc(s.package || "—")} · 设备 ${esc(s.device || "—")} ·
        开始 ${esc(fmtTime(s.started_at))} → 结束 ${esc(fmtTime(s.finished_at))} · 耗时 ${fmtDuration(durationOf(s))}</div>
      ${s.user_input ? renderCaseQuote(s.user_input) : ""}
      <div class="findings">
        ${s.findings.map((f, fi) => `
          <div class="finding"><span class="row-num" title="断言第 ${fi + 1} 条">${fi + 1}</span>${statusChip(f.status)}
            ${f.expect ? `<b>期望</b>${csBreak(f.expect)}` : ""}
            ${f.actual ? `<div class="f-actual"><b>实际</b>${csBreak(f.actual)}</div>` : ""}
            ${f.note ? `<div class="small">${esc(f.note)}</div>` : ""}
            ${evidenceLinks(s, f)}
          </div>`).join("") || "<span class='muted'>无断言记录</span>"}
      </div>
    </div>
    <div class="final-result">
      <span class="final-label">最终结果</span>${statusChip(s.status)} ${reversalChip(s)} ${anomChip(s)}
      <span class="final-summary">${csBreak(s.summary || (s.status === "running" ? "执行中…" : "未写结论"))}</span>
    </div>
    ${(() => {
      if (s.status !== "PASS" || !s.reversal_from) return "";
      const notes = (s.findings || []).filter(f => (f.note || "").includes("【翻转自检】"))
        .map(f => f.note);
      return `<div class="reversal-box">
        <b>⚠ 翻转自检：上次 ${esc(s.reversal_from)} → 这次 PASS</b>
        ${notes.length
          ? notes.map(n => `<div class="small">${esc(n)}</div>`).join("")
          : `<div class="small">（finding 里没找到翻转自检说明，请核对这条 PASS 是否可靠）</div>`}
        ${s.app_version ? `<div class="small">本轮应用版本：${esc(s.app_version)}</div>` : ""}
      </div>`;
    })()}
    ${(() => {
      const rv = s.reviews || [];
      if (!rv.length) return "";
      return `<div class="review-box">
        <b>核查记录（只作旁证，不改变本条结论）</b>
        ${rv.map(r => `<div class="review-item">
          ${statusChip(r.status)} <a href="#" data-review="${esc(r.id)}">#${esc(r.id)} ${esc(r.title || "")}</a>
          <div class="small">${csBreak(r.summary || (r.status === "running" ? "核查中…" : "未写结论"))}</div>
          <div class="small"><a href="#" data-review="${esc(r.id)}">查看核查会话 #${esc(r.id)} 的证据与时间线 →</a></div>
        </div>`).join("")}
      </div>`;
    })()}
    ${(() => {
      const alines = anomLines(s);
      if (!alines.length) return "";
      return `<div class="reversal-box">
        <b>⚠ 异常标注（结论四档不受影响，这是过程红旗，逐条核对）</b>
        ${alines.map(l => `<div class="small">${esc(l)}</div>`).join("")}
      </div>`;
    })()}
    <h1 style="font-size:16px;margin:18px 0 12px">执行时间线</h1>
    <div class="timeline">
      ${s.events.map((e, ei) => {
        const act = getAct(e);
        const why = act.why || null;
        return `
        <div class="event ${esc(e.kind)}" id="event-${s.id}-${e.id}">
          <div class="event-head">
            <span class="row-num" title="时间线第 ${ei + 1} 行">#${ei + 1}</span>
            <span class="event-tool">${kindLabel[e.kind] || esc(e.kind)} · ${esc(e.tool || "")}</span>
            ${e.duration_ms != null ? `<span class="metric">执行 ${fmtDuration(e.duration_ms / 1000)}</span>` : ""}
            ${gaps[e.seq] != null ? `<span class="metric">决策间隔 ${fmtGap(gaps[e.seq])}</span>` : ""}
            <span class="event-ts">#${e.seq} ${esc(fmtTime(e.started_at || e.created_at))}</span>
          </div>
          ${e.detail ? `<div class="event-detail">${esc(e.detail)}</div>` : ""}
          ${(() => {
            const c = getCrash(e);
            if (!c) return "";
            return `<div class="crash-box ${esc(c.scope)}">
              ⚠️ ${scopeLabel[c.scope] || c.scope} ${esc(c.type || "CRASH")} · ${esc(c.process || "?")}
              ${c.time ? `· ${esc(c.time)}` : ""}
              ${c.log_path ? ` · <a href="${fileUrl("/files/" + esc(c.log_path))}" target="_blank">崩溃前20s日志</a>` : "（无日志）"}
            </div>`;
          })()}
          ${why ? `<div class="why">理由：${esc(why)}</div>` : ""}
          ${(() => {
            const ev = e.evidence;
            if (!ev) return "";
            if (ev.endsWith(".png") || ev.endsWith(".jpg") || ev.endsWith(".jpeg"))
              // ⚠️ 图可能已被清理（cleanup.py 轮转 / 手工删除）——那时别留个破图，
              // 给个"证据已清理"的占位，记录与文本结果照常保留。
              return `<img class="shot" loading="lazy" src="${fileUrl("/files/" + esc(ev))}"
                onerror="this.outerHTML='<div class=&quot;ev-gone&quot;>🖼 证据已清理（${esc(ev.split("/").pop())}）</div>'">`;
            const name = ev.split("/").pop();
            const dl = e.kind === "logcat" || ev.endsWith(".log");
            return `<div class="ev-file">📎 <a href="${fileUrl("/files/" + esc(ev))}"
              target="_blank"${dl ? " download" : ""}>${esc(name)}</a></div>`;
          })()}
        </div>`;
      }).join("") || "<span class='muted'>无事件</span>"}
    </div>`;
  $(".back", main).addEventListener("click", viewSessions);
  $$("[data-review]", main).forEach(a => a.addEventListener("click", ev => {
    ev.preventDefault();
    viewSession(a.dataset.review);
  }));
  $(".to-top", main).addEventListener("click", () => {
    killJumpCtl();   // 证据跳转的校正循环还在跑的话，会把页面又拽回去
    main.scrollTo({ top: 0 });
  });
  const rpBtn = $("[data-replay]", main);
  if (rpBtn) rpBtn.addEventListener("click", () => replaySession(s.id));
  const videoBtn = $("[data-video-replay]", main);
  if (videoBtn) videoBtn.addEventListener("click", () => replayVideoSession(s.id));
  $$("img.shot", main).forEach(img =>
    img.addEventListener("click", () => {
      $("#lightbox-img").src = img.src;
      $("#lightbox").classList.remove("hidden");
    }));

  // 「证据：#N」跳转。
  //
  // 不能只靠浏览器的原生 hash 跳转：事件图是 loading="lazy"，点下去的瞬间
  // 上方那些图还没加载、高度是 0，浏览器按当时的布局算好落点就完事了；
  // 之后图陆续撑开，目标条目被顶到屏幕外（实测 1000182 点 #55 后
  // 目标落在视口下方 1920px，重设 hash 也没用 —— 布局早已不同）。
  // 所以：拦下点击、手动滚，并在图片陆续加载期间反复校正落点。
  //
  // 高亮用 class（.ev-hit）而不是 :target —— replaceState 改 hash 不会让
  // 浏览器重新计算 :target，样式会不亮。:target 规则留着兜底（直接粘贴带
  // # 的 URL 进来时浏览器自己会跳、会亮）。
  main.addEventListener("click", ev => {
    const a = ev.target.closest?.('a[href^="#event-"]');
    if (!a) return;
    const el = document.getElementById(a.getAttribute("href").slice(1));
    if (!el) return;
    ev.preventDefault();
    $$(".event.ev-hit", main).forEach(x => x.classList.remove("ev-hit"));
    el.classList.add("ev-hit");
    _evBack = { a };
    mountEvBackBtn(el);
    jumpWithSettle(el, "start", 12);
    history.replaceState(null, "", "#" + el.id);
  });
}

$("#lightbox").addEventListener("click", () => $("#lightbox").classList.add("hidden"));

// ══════════════════ 用例库 ══════════════════
async function viewCaseLib() {
  activateNav("cases");
  main.innerHTML = "<div class='sub'>加载中…</div>";
  const [{ items }, { modules }] = await Promise.all([
    api("/api/cases"), api("/api/modules"),
  ]);

  // 按模块（包名）分类；用例自身的 package 优先，缺失归「未识别」
  const grpOf = c => c.package || "未识别";
  const groups = new Map();
  for (const c of items) {
    const g = grpOf(c);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(c);
  }
  const groupNames = [...groups.keys()].sort();
  if (caseFilter !== "all" && !groups.has(caseFilter)) caseFilter = "all";
  const inGrp = caseFilter === "all" ? items : (groups.get(caseFilter) || []);
  const cq = caseQuery.trim().toLowerCase();
  const shown = cq ? inGrp.filter(c => String(c.title || c.id || "").toLowerCase().includes(cq)) : inGrp;

  const tabs = `
    <div class="tabs">
      <span class="tab ${caseFilter === "all" ? "on" : ""}" data-g="all">全部 ${items.length}</span>
      ${groupNames.map(g => `
        <span class="tab ${caseFilter === g ? "on" : ""}" data-g="${esc(g)}">
          ${esc(pkgShort(g))} ${groups.get(g).length}</span>`).join("")}
    </div>`;

  main.innerHTML = `
    <h1>用例库</h1>
    <div class="lib-toolbar">
      ${tabs}
      <span style="flex:1"></span>
      <input type="search" id="case-search" class="rec-search" placeholder="按用例标题搜索…"
        value="${esc(caseQuery)}" title="标题局部模糊匹配（不区分大小写），点搜索或按回车生效，与模块分类叠加">
      <button id="case-search-btn">搜索</button>
      ${cq ? `<button class="ghost sm" id="case-search-clear" title="清除标题搜索">清除</button>
      <span class="sub">命中 <b>${shown.length}</b>/${inGrp.length} 条</span>` : ""}
      <button id="case-add">+ 添加用例</button>
    </div>
    <div class="list-table">
      <div class="lt-head">
        <span class="c-id">#</span>
        <span class="c-title">用例标题</span>
        <span class="c-pkg">模块</span>
        <span class="c-status">最近结论</span>
        <span class="c-run">跑过</span>
        <span class="c-start">最近运行</span>
        <span class="c-act">操作</span>
      </div>
      ${shown.map(c => `
        <div class="lt-row" data-id="${c.id}">
          <span class="c-id" title="${esc(c.id)}">${esc(caseNum(c))}</span>
          <span class="c-title" title="${esc(c.title || "(无标题)")}"><a class="row-link" data-id="${c.id}">${esc(c.title || "(无标题)")}</a></span>
          <span class="c-pkg" title="${esc(c.package || "")}">${esc(pkgShort(grpOf(c)))}</span>
          <span class="c-status">${statusChip(c.last_status) || "<span class='muted'>未执行</span>"}</span>
          <span class="c-run">${c.run_count ?? 0} 次</span>
          <span class="c-start">${esc(fmtTime(c.last_run_at))}</span>
          <span class="c-act">
            <button class="ghost sm" data-del="${c.id}">删除</button>
          </span>
        </div>`).join("") || (cq
          ? `<div class='lt-empty'>没有标题包含"${esc(caseQuery.trim())}"的用例。</div>`
          : "<div class='lt-empty'>该分类下暂无用例。</div>")}
    </div>`;

  $$(".tab", main).forEach(el =>
    el.addEventListener("click", () => { caseFilter = el.dataset.g; viewCaseLib(); }));
  $$(".row-link", main).forEach(el =>
    el.addEventListener("click", () => openCaseView(el.dataset.id)));
  $$("[data-del]", main).forEach(el =>
    el.addEventListener("click", () => confirmDeleteCase(el.dataset.del)));
  const cs = $("#case-search");
  const doCaseSearch = () => { caseQuery = cs ? cs.value : caseQuery; viewCaseLib(); };
  if (cs) {
    cs.addEventListener("keydown", ev => { if (ev.key === "Enter") doCaseSearch(); });
    cs.addEventListener("input", () => { if (!cs.value.trim() && caseQuery) { caseQuery = ""; viewCaseLib(); } });
  }
  const csb = $("#case-search-btn");
  if (csb) csb.addEventListener("click", doCaseSearch);
  const csc = $("#case-search-clear");
  if (csc) csc.addEventListener("click", () => { caseQuery = ""; viewCaseLib(); });
  $("#case-add").addEventListener("click", openCaseAdd);
}

function openCaseAdd() {
  // 文件名是用例的标识（`start --case` 按它定位），所以不让用户直接手输文件名，
  // 而是收三段再拼 —— 手拼一定能拼歪（中英文下划线、编号补零、模块名带空格）。
  const m = modal("新建用例", `
    <label class="fld">包名
      <input id="ca-pkg" placeholder="如 com.zui.calendar"></label>
    <label class="fld">模块
      <input id="ca-mod" placeholder="如 图库导入入口"></label>
    <label class="fld">编号（沿用 Excel 里的编号）
      <input id="ca-num" placeholder="如 168" inputmode="numeric"></label>
    <div class="meta" id="ca-name" style="margin:6px 0 10px"></div>
    <label class="fld">用例原文（可留空，留空先建骨架）
      <textarea id="ca-input" spellcheck="false"
        placeholder="前提：...&#10;操作步骤：&#10;1. ...&#10;预期结果：&#10;1. ..."></textarea></label>
    <div class="meta" id="ca-state"></div>`,
    `<button class="ghost" data-cancel>取消</button>
     <button data-ok>添加</button>`);

  // 三段实时拼出文件名给用户看，避免"点了添加才发现拼错"
  const preview = () => {
    const pkg = $("#ca-pkg", m.el).value.trim();
    const mod = $("#ca-mod", m.el).value.trim();
    const num = $("#ca-num", m.el).value.trim();
    const name = (pkg && mod && num) ? `${pkg}_${mod}_${num}` : "";
    $("#ca-name", m.el).innerHTML = name
      ? `将创建：<b>${esc(name)}.md</b>`
      : "包名 / 模块 / 编号 三项填全后显示文件名";
  };
  ["#ca-pkg", "#ca-mod", "#ca-num"].forEach(sel => {
    $(sel, m.el).addEventListener("input", preview);
  });
  preview();

  $("[data-cancel]", m.el).addEventListener("click", m.close);
  $("[data-ok]", m.el).addEventListener("click", async () => {
    const st = $("#ca-state", m.el);
    st.textContent = "保存中…";
    try {
      const r = await api("/api/cases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          package: $("#ca-pkg", m.el).value,
          module: $("#ca-mod", m.el).value,
          num: $("#ca-num", m.el).value,
          content: $("#ca-input", m.el).value,
        }),
      });
      m.close();
      viewCaseLib();
      toast(`已创建 ${r.stem}.md` + (r.warn ? `\n${r.warn}` : ""));
    } catch (e) {
      st.textContent = "保存失败：" + e.message;
    }
  });
}

async function openCaseView(id) {
  const c = await api(`/api/cases/${id}`);
  // 该用例是否已有程序化描述（YAML）。有则开第二个页签，**只读**。
  let spec = null;
  try {
    const { items } = await api("/api/case-specs");
    spec = (items || []).find(x => String(x.case_id) === String(c.id)) || null;
  } catch { /* 用例描述接口不可用时，静默降级为只有原文 */ }

  const tabs = spec
    ? `<div class="casetabs">
         <button class="casetab active" data-tab="src">用例原文</button>
         <button class="casetab" data-tab="yaml">程序化描述 (YAML)</button>
       </div>`
    : "";

  // 只有真有 .md 原文的用例才能编辑（只有 _steps.yaml 的孤立产物没有原文）
  const canEdit = !!c.has_md;

  const m = modal(`用例 #${c.id} · ${c.title || ""}`, `
    <div class="meta" style="margin-bottom:8px">
      模块 ${esc(c.package || "未识别")} · 跑过 ${c.run_count ?? 0} 次 ·
      最近 ${esc(fmtTime(c.last_run_at))} ${statusChip(c.last_status)} ·
      关联记录 ${c.last_session_id ? "#" + c.last_session_id : "—"}
    </div>
    ${tabs}
    <div data-pane="src">
      <div class="panel-title">用例原文</div>
      <pre class="case-pre">${esc(c.input || "(空)")}</pre>
    </div>
    ${spec ? `<div data-pane="yaml" hidden>
      <div class="panel-title">程序化描述
        <span class="muted" style="font-weight:400;font-size:12px">
          · ${esc(spec.name)} · <b>只读</b>（${spec.readonly_reason || "由会话沉淀生成"}）</span>
      </div>
      <pre class="case-pre" id="cyaml">加载中…</pre>
    </div>` : ""}`,
    `<span class="muted" id="c-edit-state" style="margin-right:auto"></span>
     <button class="ghost" data-cancel>关闭</button>
     ${canEdit ? `<button data-edit>编辑原文</button>` : ""}`);
  $("[data-cancel]", m.el).addEventListener("click", m.close);

  if (canEdit) {
    // 编辑态：把「用例原文」那块 pre 换成 textarea，底部按钮换成 保存 / 取消
    const pane = $('[data-pane="src"]', m.el);
    const srcBtn = $("[data-edit]", m.el);
    let draft = c.input || "";

    const enterEdit = () => {
      srcBtn.hidden = true;
      $("[data-cancel]", m.el).hidden = true;
      $(".casetab", m.el) && $$(".casetab", m.el).forEach(b => { b.disabled = true; });
      pane.innerHTML = `
        <div class="panel-title">用例原文 · 编辑中
          <span class="muted" style="font-weight:400;font-size:12px">
            · 保存后直接写回 <code>${esc(c.package)}/${esc(c.id)}.md</code></span></div>
        <textarea class="case-edit" spellcheck="false">${esc(draft)}</textarea>`;
      const ta = $(".case-edit", pane);
      ta.focus();
      const foot = $(".modal-foot", m.el);
      const saveBtn = document.createElement("button");
      saveBtn.textContent = "保存";
      const cancelBtn = document.createElement("button");
      cancelBtn.className = "ghost";
      cancelBtn.textContent = "取消";
      foot.appendChild(cancelBtn);
      foot.appendChild(saveBtn);

      cancelBtn.addEventListener("click", () => { m.close(); openCaseView(c.id); });
      saveBtn.addEventListener("click", async () => {
        const content = ta.value;
        if (!content.trim()) { $("#c-edit-state", m.el).textContent = "原文不能为空"; return; }
        saveBtn.disabled = true;
        $("#c-edit-state", m.el).textContent = "保存中…";
        try {
          const r = await api(`/api/cases/${encodeURIComponent(c.id)}/content`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content }),
          });
          const kb = (r.bytes / 1024).toFixed(1);
          toast(`已保存 · ${r.path} · ${kb} KB`);
          m.close();
          openCaseView(c.id);   // 重新拉一次，显示写回后的真实内容
        } catch (e) {
          saveBtn.disabled = false;
          $("#c-edit-state", m.el).textContent = "保存失败：" + e.message;
        }
      });
    };
    srcBtn.addEventListener("click", enterEdit);
  }

  if (spec) {
    // 惰性加载：切到 YAML 页签时才取内容
    let loaded = false;
    const showTab = async which => {
      $$(".casetab", m.el).forEach(b => b.classList.toggle("active", b.dataset.tab === which));
      $$("[data-pane]", m.el).forEach(p => { p.hidden = p.dataset.pane !== which; });
      if (which === "yaml" && !loaded) {
        loaded = true;
        try {
          const { content } = await api(`/api/case-specs/${encodeURIComponent(spec.title)}`);
          $("#cyaml", m.el).textContent = content;
        } catch (e) {
          $("#cyaml", m.el).textContent = "读取失败：" + e.message;
        }
      }
    };
    $$(".casetab", m.el).forEach(b =>
      b.addEventListener("click", () => { if (!b.disabled) showTab(b.dataset.tab); }));
  }
}

// 用例**原文**可改（写回 assets/cases/<应用>/<stem>.md，格式统一 CRLF）。
// 程序化描述（_steps.yaml）仍只读：它由"已验证成功的会话"沉淀，
// 手工改动会破坏它与证据/知识卡的对应关系 —— 改原文后重跑再沉淀即可。


function confirmDeleteCase(id) {
  const m = modal("删除用例", `
    <div class="warn-text">确定删除用例 <b>${esc(id)}</b> 吗？</div>
    <div class="meta">将删除该用例的<b>文件</b>（.md 与自动导出的 _steps.yaml）。<br>
      <b>历史测试记录一律保留</b> —— 已经跑过的记录、截图、dump 都还在「测试记录」里。<br>
      <b class="danger-text">文件删除后不可恢复。</b></div>`,
    `<button class="ghost" data-cancel>取消</button>
     <button class="danger" data-ok>确认删除</button>`);
  $("[data-cancel]", m.el).addEventListener("click", m.close);
  $("[data-ok]", m.el).addEventListener("click", async () => {
    const btn = $("[data-ok]", m.el);
    btn.disabled = true;
    btn.textContent = "删除中…";
    try {
      const r = await api(`/api/cases/${encodeURIComponent(id)}`, { method: "DELETE" });
      m.close();
      viewCaseLib();
      toast(`已删除 ${(r && r.removed ? r.removed.join("、") : id)}`
            + "（历史测试记录未动）");
    } catch (e) {
      btn.disabled = false;
      btn.textContent = "确认删除";
      toast("删除失败：" + e.message);
    }
  });
}

// ══════════════════ 视觉模型 ══════════════════
async function viewVision() {
  activateNav("vision");
  const c = await api("/api/vision");
  main.innerHTML = `
    <h1>视觉模型</h1>
    <div class="card" style="max-width:620px;cursor:default">
      <div class="kb-bar">
        <b>OpenAI 兼容配置</b>
        <span style="flex:1"></span>
        <span class="muted" id="vs-state"></span>
        <button class="ghost" id="vs-test">测试连接</button>
        <button id="vs-save">保存</button>
      </div>
      <div class="form">
        <label>Base URL<input id="vs-url" placeholder="https://api.example.com/v1" value="${esc(c.base_url || "")}"></label>
        <label>Model<input id="vs-model" placeholder="gpt-4o / qwen-vl-max / glm-4v ..." value="${esc(c.model || "")}"></label>
        <label>API Key<input id="vs-key" type="password" placeholder="${esc(c.api_key_masked || "未配置")}" value=""></label>
        <div class="meta">Key 只显示掩码；留空保存则保留原值。配置文件：storage/vision.json（不入库）。</div>
      </div>
      <div id="vs-result"></div>
    </div>`;

  $("#vs-save").addEventListener("click", async () => {
    const btn = $("#vs-save");
    btn.disabled = true;
    $("#vs-state").textContent = "保存中…";
    await api("/api/vision", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        base_url: $("#vs-url").value,
        model: $("#vs-model").value,
        api_key: $("#vs-key").value,
      }),
    });
    $("#vs-key").value = "";
    $("#vs-state").textContent = "已保存 " + fmtTime(new Date().toISOString());
    btn.disabled = false;
  });

  // 测试连接：先保存当前表单（否则测的是旧配置），再用后端的真实请求验证
  $("#vs-test").addEventListener("click", async () => {
    const btn = $("#vs-test");
    btn.disabled = true;
    const box = $("#vs-result");
    box.innerHTML = `<div class="test-box pending">⏳ 正在用当前配置发起一次真实请求（最多 30s）…</div>`;
    try {
      await api("/api/vision", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_url: $("#vs-url").value,
          model: $("#vs-model").value,
          api_key: $("#vs-key").value,
        }),
      });
      const r = await api("/api/vision/test", { method: "POST" });
      if (r.ok) {
        box.innerHTML = `<div class="test-box ok">
          ✅ <b>连接成功</b> · 耗时 ${r.latency_ms}ms · 模型 <code>${esc(r.model)}</code>
          <div class="meta">模型回复：${esc(r.reply || "(空)")}</div>
          ${r.usage ? `<div class="meta">tokens: ${esc(JSON.stringify(r.usage))}</div>` : ""}
        </div>`;
      } else {
        box.innerHTML = `<div class="test-box err">
          ❌ <b>连接失败</b>：${esc(r.error || "未知错误")}
          ${r.detail ? `<div class="meta">响应：${esc(r.detail)}</div>` : ""}
          ${r.hint ? `<div class="meta">💡 ${esc(r.hint)}</div>` : ""}
        </div>`;
      }
    } catch (e) {
      box.innerHTML = `<div class="test-box err">❌ 请求异常：${esc(e.message)}</div>`;
    }
    btn.disabled = false;
  });
}

// ══════════════════ 知识库 ══════════════════
async function viewKnowledge(name) {
  activateNav("knowledge");
  main.innerHTML = "<div class='sub'>加载中…</div>";
  const { items } = await api("/api/knowledge");
  if (!kbCurrent && items.length) kbCurrent = name || items[0].name;
  let editor = "";
  if (kbCurrent) {
    const { content } = await api(`/api/knowledge/${encodeURIComponent(kbCurrent)}`);
    editor = `
      <div class="kb-editor">
        <div class="kb-bar">
          <b>${esc(kbCurrent)}</b>
          <span style="flex:1"></span>
          <span class="muted" id="kb-state"></span>
          <button id="kb-save">保存</button>
        </div>
        <textarea id="kb-text" spellcheck="false">${esc(content)}</textarea>
      </div>`;
  }
  main.innerHTML = `
    <h1>知识库</h1>
    <div class="kb">
      <div class="kb-list">
        ${items.map(i => `
          <div class="card" data-name="${esc(i.name)}" style="${i.name === kbCurrent ? "border-color:var(--accent);background:var(--accent-soft)" : ""}">
            <div class="title" style="font-size:13.5px">${esc(i.name)}</div>
            <div class="meta">${i.size} 字节 · ${esc(fmtTime(i.mtime))}</div>
          </div>`).join("")}
      </div>
      ${editor}
    </div>`;
  $$(".kb-list .card", main).forEach(el =>
    el.addEventListener("click", () => { kbCurrent = el.dataset.name; viewKnowledge(); }));
  const ta = $("#kb-text");
  if (ta) {
    $("#kb-save").addEventListener("click", async () => {
      const btn = $("#kb-save");
      btn.disabled = true;
      $("#kb-state").textContent = "保存中…";
      await api(`/api/knowledge/${encodeURIComponent(kbCurrent)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: ta.value }),
      });
      $("#kb-state").textContent = "已保存 " + fmtTime(new Date().toISOString());
      btn.disabled = false;
    });
  }
}

activateNav("dashboard");
viewDashboard().finally(() => {
  const sp = document.getElementById("splash");
  if (sp) { sp.classList.add("done"); setTimeout(() => sp.remove(), 340); }
});


/* ── 常驻主题按钮（顶部导航栏右侧，不随视图重建）──
   只绑定一次；切换后同步按钮文字/图标；若正在仪表盘则重绘 ECharts（图表色读 CSS 变量）。 */
(function initGlobalTheme() {
  $$("[data-theme-toggle]").forEach(b =>
    b.addEventListener("click", () => {
      toggleTheme();
      syncThemeButtons();
      const active = $(".nav-item.active");
      if (active && active.dataset.view === "dashboard") viewDashboard();
    }));
  syncThemeButtons();
})();
