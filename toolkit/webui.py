#!/usr/bin/env python3
"""本地 Web 测试台（v2）：测试会话时间线 + 知识库编辑。
零依赖：Python 标准库 http.server。

启动:  python webui.py [--port 8900] [--host 127.0.0.1]
默认只绑 127.0.0.1（本机可访问）。要让同网段别的机器看，显式加
`--host 0.0.0.0` —— Web UI **无鉴权**，删除记录 / 改写知识卡 / 编辑用例
这些接口同网段任意可调，仅限可信内网短时使用。

无论绑在哪，都会校验 Host / Origin / Content-Type（见 `check_request_origin`），
挡住用户浏览器里别的网页向本机测试台发请求（清单 #8）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import socket
import sys
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from common import resolve_case_stem  # noqa: E402
from db import SessionDB, get_db, run_dir_missing  # noqa: E402
from runtime import KNOWLEDGE_DIR, STORAGE_DIR  # noqa: E402

# ★ UTF-8 兜底：Windows 控制台默认 GBK，启动日志里 print 一个 ⚠️ 就崩。
#   实测踩过：webui 起不来，AI 以为是端口问题，换了 5 种启动方式都没想明白 ——
#   实际是一个 print 里的 emoji 编码失败。
try:
    from common import ensure_utf8_stdio
    ensure_utf8_stdio()
except Exception:  # noqa: BLE001
    pass

WEBUI_DIR = ROOT / "webui"


def _read_slice(path: Path, start: int, length: int) -> bytes:
    """从文件里只读 `[start, start+length)`，用于视频 Range 响应。

    直接 `read_bytes()` 再切片会把整个 MP4 读进内存：单段录屏可达几百 MB，
    播放器每拖一次进度条就是一个 Range 请求 —— 拖十次就是十份全文件。
    """
    with path.open("rb") as fh:
        fh.seek(start)
        return fh.read(length)
# 目录一律从 runtime 导入（那里只有一处定义，随工作目录变化）。
MD_NAME_RE = re.compile(r"^[\w\u4e00-\u9fff.\-]+\.md$")

# 用例：assets/cases/<应用>/，按应用分子目录，所以查文件一律 rglob。
# assets 是**资产**（进 git），storage 是**运行产物**（不进 git）。
CASES_DIR = ROOT / "assets" / "cases"
SPEC_NAME_RE = re.compile(r"^[\w\u4e00-\u9fff.\-（）()]+$")

# ── 回放：把点击圆点吸附到 via 指向的那个节点上 ──────────────────────
# 为什么需要：录制时记下的 (x, y) 是 AI 从**上一次返回**的 next[].c 抄来的，
# 而同一帧的 dump.xml 是另一个时刻的快照 —— 两者偶尔差几十像素（页面有动画、
# 列表刚滚动过）。实测 115 个点击帧里，有 8 个的落点根本不在 via 指向的节点
# 范围内，圆点看着就"对不上步骤"。这里改成：只要能解析出那个节点，圆点就钉
# 在节点中心；解析不出来才退回原始 x/y。
_NODE_RE = re.compile(r"<node\b[^>]*>")
_BOUNDS_RE = re.compile(r'bounds="\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]"')
_ATTR_RES = {
    "text": re.compile(r'\btext="([^"]*)"'),
    "rid": re.compile(r'\bresource-id="([^"]*)"'),
    "desc": re.compile(r'\bcontent-desc="([^"]*)"'),
}

# dump 解析结果缓存：一次回放里同一个 dump.xml 会被「命中判定」重复读
# （点击帧用它、上一帧也可能用它），不缓存就要反复 IO + 正则。
# 只缓存**本次请求**内的小 LRU，不跨请求 —— 文件会被后续跑用例覆盖。
_DUMP_CACHE: dict[str, list[tuple[tuple[int, int, int, int], dict[str, str]]]] = {}
_DUMP_CACHE_MAX = 64


_SIZE_CACHE: dict[str, list[int] | None] = {}


def _png_size(evidence: str):
    """读 PNG 头拿原图尺寸 —— 权限帧（kind=perm）的 data_json 里没有 size，
    但回放要给圆点算百分比，必须有原图宽高。"""
    key = str(evidence or "")
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    out = None
    if key:
        try:
            with (ROOT / key).open("rb") as fp:
                head = fp.read(33)
        except OSError:
            head = b""
        if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n":
            w = int.from_bytes(head[16:20], "big")
            h = int.from_bytes(head[20:24], "big")
            if w and h:
                out = [w, h]
    if len(_SIZE_CACHE) >= _DUMP_CACHE_MAX:
        _SIZE_CACHE.clear()
    _SIZE_CACHE[key] = out
    return out


def _dump_nodes(evidence: str):
    """读 `(evidence 的目录)/dump.xml`，解析成 [(bounds, {text,rid,desc})]。"""
    key = str(evidence or "")
    if key in _DUMP_CACHE:
        return _DUMP_CACHE[key]
    nodes: list[tuple[tuple[int, int, int, int], dict[str, str]]] = []
    if key:
        xmlp = (ROOT / key).parent / "dump.xml"
        if xmlp.is_file():
            try:
                txt = xmlp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                txt = ""
            for m in _NODE_RE.finditer(txt):
                node = m.group(0)
                b = _BOUNDS_RE.search(node)
                if not b:
                    continue
                x1, y1, x2, y2 = (int(v) for v in b.groups())
                if x2 <= x1 or y2 <= y1:
                    continue
                attrs = {}
                for k, rx in _ATTR_RES.items():
                    got = rx.search(node)
                    attrs[k] = got.group(1) if got else ""
                nodes.append(((x1, y1, x2, y2), attrs))
    if len(_DUMP_CACHE) >= _DUMP_CACHE_MAX:
        _DUMP_CACHE.clear()
    _DUMP_CACHE[key] = nodes
    return nodes


def _via_keys(via: str) -> list[tuple[str, str]]:
    """从 `rid=xx / text=yy(注释) / desc=zz` 里抽出 [(键, 值)]。

    括号里的是人写的补充说明（如 `text=倒数日（页签）`、`rid=button1(同意)`），
    不是节点属性，先剥掉再比。

    ⚠️ 不能简单按 `/` 切分：`rid=android:id/button1` 里的 `/` 是 rid 本体的一部分
    （真实踩坑：按 `/` 切完变成 `rid=android:id`，永远对不上任何节点）。
    所以按「下一个 `键=` 出现的位置」切段，段尾再削掉分隔符。
    """
    s = via or ""
    marks = list(re.finditer(r"(rid|text|desc)=", s))
    out: list[tuple[str, str]] = []
    for i, m in enumerate(marks):
        key = m.group(1)
        end = marks[i + 1].start() if i + 1 < len(marks) else len(s)
        val = s[m.end():end]
        # 剥掉行内注释与段尾分隔符（`（页签）` / `(同意)` / `/` `,` `;` `、` 空格）
        val = re.sub(r"[（(][^（()）]*[)）]", "", val)
        val = val.strip().rstrip("/,;、 ").strip()
        if val:
            out.append((key, val))
    return out


def _attr_eq(key: str, want: str, got: str) -> bool:
    if key == "rid":
        # dump 里是 com.zui.calendar:id/tabTitle，via 里通常只写 tabTitle。
        # 另外 via 偶尔把 rid 和文字写在一起（`rid=button1/同意`），
        # 此时带 `/` 的整串匹配不上，退回按斜杠切开逐段试。
        cands = [want] + [seg for seg in want.split("/") if seg]
        for c in cands:
            if got == c or got.endswith("/" + c) or got.endswith(":" + c):
                return True
        return False
    return got == want


def _hit_box(evidence: str, x: float, y: float, via: str):
    """在该帧 dump 里找 via 指向的节点，返回 (x1, y1, x2, y2)。

    `via` 里可能写了多个键（`rid=button1 text=同意`），但它们指的是同一个节点 ——
    常见情况是只有部分键对得上（比如那个按钮的 text 在 dump 里是空的）。
    所以排序用「没对上的键数」而不是硬性全中；全中优先，其次包含点击点，再次面积小。
    全都对不上的节点直接淘汰。找不到返回 None。
    """
    if not evidence or not via:
        return None
    keys = _via_keys(via)
    if not keys:
        return None
    nodes = _dump_nodes(evidence)
    if not nodes:
        return None

    hits: list[tuple[int, int, int, int, int, int]] = []
    for (x1, y1, x2, y2), attrs in nodes:
        unmatched = 0
        for key, want in keys:
            if not _attr_eq(key, want, attrs.get(key, "")):
                unmatched += 1
        if unmatched == len(keys):
            continue  # 一个键都没对上 → 不是目标
        inside = x1 <= x <= x2 and y1 <= y <= y2
        # 排序键：先按「没对上的键数」升序（全中优先），再按包含点击点，
        # 最后按面积从小到大（越小的节点越接近真正的目标）。
        hits.append((unmatched, 0 if inside else 1, (x2 - x1) * (y2 - y1), x1, y1, (x2, y2)))

    if not hits:
        return None
    hits.sort(key=lambda h: (h[0], h[1], h[2]))
    best = hits[0]
    if best[1] != 0:
        # 没有任何候选包含点击点 → 用离它最近的那个候选（真·兜底）
        def _dist(h):
            return ((h[3] + h[5][0]) / 2 - x) ** 2 + ((h[4] + h[5][1]) / 2 - y) ** 2

        best = min(hits, key=_dist)
    return best[3], best[4], best[5][0], best[5][1]


# ══════════════════════════════════════════════════════════════════════
# 数据库：单库直查
# ══════════════════════════════════════════════════════════════════════
#
# 所有运行共用 `storage/test.db`，一次 SELECT 就能拿到全部历史和统计。
# 运行之间靠 `sessions.run_id` 字段隔离（见 tools/db.py 顶部说明），
# 不再按目录分库。
#
# 会话 id 是全局自增数字（"12"）。前端和旧链接还可能传
# `<run_id>:<local_id>` 复合形式，`_split_sid` 兼容两种。


def _split_sid(sid: str) -> tuple[str, int | None]:
    """把 `<run_id>:<local_id>` 拆开。纯数字 -> (run_id 为空, id)。

    返回 (run_id, local_id)：
      · "6ea8445e-...:1"  -> ("6ea8445e-...", 1)
      · "12"             -> ("", 12)         直接是全局 session id
      · 解析不了          -> ("", None)
    """
    sid = str(sid or "").strip()
    if ":" in sid:
        head, _, tail = sid.rpartition(":")
        if tail.isdigit():
            return head, int(tail)
        return "", None
    return ("", int(sid)) if sid.isdigit() else ("", None)


def _open_db() -> SessionDB | None:
    """拿数据库连接。打不开返回 None（不该让整页崩）。"""
    try:
        return get_db()
    except Exception:  # noqa: BLE001
        return None


def _parse_anomalies(v) -> list:
    """sessions.anomalies 库里是 JSON 字符串（tools/db.py set_anomalies 写入）；
    统一解析成 list 再下发，前端不用自己 JSON.parse 字符串。坏值→[]。"""
    if isinstance(v, list):
        return v
    try:
        items = json.loads(v or "[]")
    except (ValueError, TypeError):
        return []
    return items if isinstance(items, list) else []


def all_sessions(include: tuple[str, ...] | None = None,
                  kind: str | None = "test",
                  statuses: list[str] | None = None) -> list[dict]:
    """全部会话列表（单库直查，不再跨库合并）。

    每个 session 的 `id` 保持全局数字 id；`run_id` 从库里读，
    前端仍可用 `<run_id>:<id>` 复合形式（`_split_sid` 兼容）。
    """
    db = _open_db()
    if db is None:
        return []
    try:
        rows = db.list_sessions(include=include, kind=kind, limit=2000)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        r = dict(r)
        r.pop("owner_token", None)  # ★ A1（2026-12-25）：列表 API 不带出执行者 token
        r["local_id"] = r.get("id")
        r["run_id"] = r.get("run_id") or ""
        # 录屏旗标不在这算：整表 2000 行逐行探测（目录 stat / 冷缓存 ffprobe）
        # 会把列表首屏拖到分钟级。/api/sessions 分页切片后只对当前页现算。
        r["has_video"] = False
        r["anomalies"] = _parse_anomalies(r.get("anomalies"))
        out.append(r)
    out.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    # 结论筛选（前端「按结论筛选」多选按钮 → URL ?status=PASS&status=FAIL）
    if statuses:
        want = {str(x).upper() for x in statuses if x}
        out = [r for r in out if str(r.get("status") or "").upper() in want]
    return out


def sessions_page(*, kind: str | None = "test",
                  include: tuple[str, ...] | None = None,
                  statuses: list[str] | None = None,
                  q: str = "", rev: bool = False, anom: bool = False,
                  page: int = 1, size: int = 50) -> tuple[list[dict], int, int]:
    """测试记录的服务端分页：过滤（kind/结论/搜索词/反转/异常）、计数、
    LIMIT/OFFSET 全部下推 SQL。SELECT 列里的关联计数子查询与证据落盘检查
    天然只对返回的当前页求值 —— 整表 2000 行逐行查的老路（db.list_sessions
    + 内存过滤）是列表 1 秒多的主因。返回 (本页行, 过滤后总数, 总页数)。
    size<=0 = 全量（兼容不带分页参数的旧链接）。"""
    db = _open_db()
    if db is None:
        return [], 0, 1
    conn = db._conn()
    # 无 LIMIT 的旧链接全量路径：1018 行长文本 ORDER BY 超过 SQLite 512KB
    # 排序阈值会溢写临时库文件，环境 TEMP 不可用时直接抛
    # "unable to open database file"。排序放内存（页查询本来就不溢写）。
    try:
        conn.execute("PRAGMA temp_store=MEMORY")
    except Exception:  # noqa: BLE001
        pass
    w: list[str] = []
    prm: list = []
    if include:
        w.append("COALESCE(s.kind,'test') IN (%s)" % ",".join("?" * len(include)))
        prm += list(include)
    elif kind:
        w.append("COALESCE(s.kind,'test')=?")
        prm.append(kind)
    if statuses:
        up = [str(x).upper() for x in statuses if x]
        if up:
            w.append("UPPER(COALESCE(s.status,'')) IN (%s)" % ",".join("?" * len(up)))
            prm += up
    if q:
        # 搜索框只按标题匹配（2026-12-22 按用户要求收窄）：序号（`会话 #id` 兜底名）
        # 与结论都不再参与 —— 搜 "1183" 不会再把 #1180~#1189 全捞出来。
        # 按结论找记录走 statuses 参数（列表页「按结论筛选」按钮），那条逻辑未动。
        # SQLite LIKE 对 ASCII 天然大小写不敏感；中文本无大小写。
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        w.append("(COALESCE(s.title,'') LIKE ? ESCAPE '\\')")
        prm.append(like)
    if rev:
        w.append("UPPER(COALESCE(s.status,''))='PASS'"
                 " AND COALESCE(s.reversal_from,'') NOT IN ('','null')")
    if anom:
        w.append("COALESCE(s.anomalies,'') NOT IN ('','[]','null')")
    where = (" WHERE " + " AND ".join(w)) if w else ""
    total = conn.execute("SELECT COUNT(*) FROM sessions s" + where, prm).fetchone()[0]
    pages = max(1, -(-total // size)) if size > 0 else 1
    page = min(max(1, page), pages)
    sel = ("SELECT s.*, MAX(0, ROUND((julianday(COALESCE(s.finished_at,"
           " datetime('now','localtime'))) - julianday(s.started_at)) * 86400, 1))"
           " AS duration_seconds,"
           " (SELECT COUNT(*) FROM events e WHERE e.session_id=s.id) AS event_count,"
           " (SELECT COUNT(*) FROM findings f WHERE f.session_id=s.id"
           "   AND f.status='FAIL') AS fail_count,"
           " (SELECT COUNT(*) FROM findings f WHERE f.session_id=s.id) AS finding_count"
           " FROM sessions s") + where + \
          " ORDER BY COALESCE(s.started_at,'') DESC, s.id DESC"
    if size > 0:
        rows = conn.execute(sel + " LIMIT ? OFFSET ?",
                            prm + [size, (page - 1) * size]).fetchall()
    else:
        rows = conn.execute(sel, prm).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["local_id"] = r.get("id")
        r["run_id"] = r.get("run_id") or ""
        r["anomalies"] = _parse_anomalies(r.get("anomalies"))
        # 回放按钮置灰用：至少一帧截图还在磁盘。只对当前页做（旧路径是全表）。
        evs = conn.execute(
            "SELECT evidence FROM events WHERE session_id=?"
            " AND evidence IS NOT NULL AND evidence != '' LIMIT 50",
            (r["id"],)).fetchall()
        r["has_evidence"] = any((ROOT / e["evidence"]).is_file() for e in evs)
        r["stale_run_id"] = run_dir_missing(r.get("run_id"))
        r["has_video"] = False  # 由 /api/sessions 对当前页现算轻量旗标
        out.append(r)
    return out, total, pages


def _session_match(s: dict, q: str) -> bool:
    """搜索谓词：只按标题子串匹配（q 已 lower）—— 与 sessions_page 的 SQL 同口径。
    序号与结论不参与；按结论筛选用列表页下方的结论筛选按钮。"""
    return q in str(s.get("title") or "").lower()


def _reviews_index() -> dict:
    """核查会话按原会话号归组（db.reviews_index）。库打不开 / 老库 → 空。"""
    db = _open_db()
    if db is None:
        return {}
    try:
        return db.reviews_index()
    except Exception:  # noqa: BLE001
        return {}


def _review_view(r: dict) -> dict:
    return {"id": r.get("id"), "title": r.get("title"), "status": r.get("status"),
            "started_at": r.get("started_at"), "finished_at": r.get("finished_at"),
            "summary": (r.get("summary") or "")[:600]}


def session_detail(sid: str, include_events: bool = True) -> dict | None:
    """取单个会话详情（含 events / findings）。sid 可以是复合 id 或纯数字。"""
    _rid, local_id = _split_sid(sid)
    if local_id is None:
        return None
    db = _open_db()
    if db is None:
        return None
    try:
        s = db.get_session(local_id)
    except Exception:  # noqa: BLE001
        return None
    if not s:
        return None
    s = dict(s)
    s["local_id"] = s.get("id")
    s["anomalies"] = _parse_anomalies(s.get("anomalies"))
    s["run_id"] = s.get("run_id") or _rid or ""
    s["stale_run_id"] = run_dir_missing(s.get("run_id"))
    s["has_video"] = _run_has_video(s.get("run_id"))
    s["reviews"] = [_review_view(r) for r in _reviews_index().get(local_id, [])]
    return s


# `_run_has_video` 的判定缓存：run_id -> (video 目录签名, 结论)
# 会话列表一次要判几百条，而「有没有可用录屏」在两次渲染之间几乎不变。
# 签名取 video/ 目录的 mtime_ns —— 录屏写入/收尾会动它，一变就重算。
_VIDEO_FLAG_CACHE: dict[str, tuple[int, bool]] = {}


def _run_has_video(run_id: str | None, light: bool = False) -> bool:
    if not run_id or not re.fullmatch(r"[\w-]{1,80}", str(run_id)):
        return False
    run_dir = STORAGE_DIR / "run_history" / str(run_id)
    # 旧记录（hex12 run_id）的运行目录早就不存在了。不判这一下，
    # 每次列表渲染都会为一个不存在的目录跑一次 reconcile + ffprobe。
    if not run_dir.is_dir():
        return False
    video_dir = run_dir / "video"
    # 绝大多数运行目录里根本没有 video/（从没录过屏）。先看目录在不在，
    # 免得为它走一遍 reconcile：reconcile 里第一件事是 Path.resolve()，
    # 而在 Windows 上对不存在的路径 resolve 要走一次 realpath，
    # 几百条列表就是几百次 nt._getfinalpathname。
    try:
        signature = video_dir.stat().st_mtime_ns
    except OSError:
        _VIDEO_FLAG_CACHE.pop(str(run_id), None)
        _VIDEO_FLAG_CACHE.pop(str(run_id) + ":l", None)
        return False
    key = str(run_id) + (":l" if light else "")
    cached = _VIDEO_FLAG_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    answer = _probe_video_dir_light(video_dir) if light else _probe_video_dir(video_dir)
    _VIDEO_FLAG_CACHE[key] = (signature, answer)
    return answer


def _probe_video_dir_light(video_dir: Path) -> bool:
    """列表页专用的「有没有录屏」判定：只看 video/ 下是否存在 >1KB 的分片文件。
    不跑 reconcile、不跑 ffprobe（_validated_segments 每个分片起一次子进程，
    一页 30 行冷探测就是几分钟——首屏慢的根因）。列表旗标只决定 ▶ 键亮不亮；
    点播放时 /api/sessions/<id>/video 再做严格校验，真不可播会明确报出来。"""
    try:
        for seg in sorted(video_dir.glob("part-*.mp4")):
            if seg.is_file() and seg.stat().st_size > 1024:
                return True
    except OSError:
        pass
    return False


def _probe_video_dir(video_dir: Path) -> bool:
    try:
        from video_recording import reconcile_recording, _read_manifest, _validated_segments
        reconcile_recording(video_dir)
        manifest = _read_manifest(video_dir)
        return bool(_validated_segments(video_dir, manifest))
    except Exception:
        # Broken/old metadata must not break the session list.
        pass
    try:
        manifest = json.loads((video_dir / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for segment in manifest.get("segments") or []:
        name = str(segment.get("file") or "")
        if not re.fullmatch(r"part-\d+\.mp4", name):
            continue
        candidate = (video_dir / name).resolve()
        if candidate.parent == video_dir.resolve() and candidate.is_file() and candidate.stat().st_size > 1024:
            return True
    return False


def session_stats_all() -> dict:
    """全部运行的结论统计（测试记录页顶部那几个数字）。

    `db.session_stats()` 用 `pass_n` / `fail_n` / `blocked_n` / `running_n`
    这种带 `_n` 后缀的字段名。
    """
    # 结论只有 PASS / FAIL / BLOCKED / ERROR 四种，RUNNING 是还没收尾的中间态。
    agg = {"PASS": 0, "FAIL": 0, "BLOCKED": 0,
           "ERROR": 0, "RUNNING": 0, "total": 0}
    KEYMAP = {
        "pass_n": "PASS", "fail_n": "FAIL", "blocked_n": "BLOCKED",
        "running_n": "RUNNING", "error_n": "ERROR",
    }
    db = _open_db()
    if db is None:
        return agg
    try:
        st = db.session_stats() or {}
    except Exception:  # noqa: BLE001
        return agg
    agg["total"] += int(st.get("total") or 0)
    for src, dst in KEYMAP.items():
        agg[dst] += int(st.get(src) or 0)
    # ★ 异常分层（db.session_stats 的 anomaly 键）：崩致失败 vs 功能失败、
    #   带崩放行的 PASS（红旗）、结论翻转。历史不回填 → 只对新收尾会话准确。
    a = st.get("anomaly") or {}
    agg["anomaly"] = {k: int(a.get(k) or 0) for k in
                      ("fail_with_crash", "fail_functional", "pass_with_crash",
                       "verdict_flip", "annotated")}
    return agg


def session_kind_counts_all() -> dict:
    db = _open_db()
    if db is None:
        return {}
    try:
        k = db.session_kind_counts()
    except Exception:  # noqa: BLE001
        return {}
    return {key: int(n or 0) for key, n in (k or {}).items()}


def run_stats_all(days: int = 3) -> list[dict]:
    """最近 N 天每天的执行情况（仪表盘柱状图）。"""
    db = _open_db()
    if db is None:
        return []
    try:
        return db.run_stats(days) or []
    except Exception:  # noqa: BLE001
        return []


def _normalize_crlf(text: str) -> str:
    """统一换行成 CRLF（并去掉 BOM）。

    全库 70 个用例 md 都是 CRLF、无 BOM。浏览器 textarea 里是 LF，
    直接落盘会让每次编辑都变成「整文件重写」的 git 噪音。
    """
    text = text.lstrip("\ufeff")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def _find_spec(title: str, suffix: str) -> Path | None:
    """按名字在 assets/cases/**/ 下找文件。

    为什么不能直接 `CASES_DIR / f"{title}{suffix}"`：
    分子目录后，文件在 `cases/<应用>/<title>.yaml`，
    直接拼根目录会永远找不到（而且报"还没渲染"这种误导性错误）。
    """
    if not CASES_DIR.is_dir():
        return None
    for fp in CASES_DIR.rglob(f"{title}{suffix}"):
        if fp.is_file():
            return fp
    return None


# 用例编号：`com.zui.calendar_168` -> "168"，`联想日历_168 课程表` -> "168"
#
# 前后各加一个约束，两个方向都有实际反例：
#   前面 `[_\-]`   防止把 `com.zui.calendar` 里没有的数字算进来；
#                  也防止 `abc1234` 这种没有分隔符的串被误当编号
#   后面 `(?!\d)`  防止 `1680` 被切出 `168`（那样 168 和 1680 会串）
#
# ⚠️ 这个正则和 tools/session.py 里"提示用 --case 复用"的那个必须一致。
CASE_NUM_RE = re.compile(r"[_\-](\d{2,4})(?!\d)")


def _case_number(text: str) -> str | None:
    """从用例文件名或会话标题里抽用例编号。

    用例在文件里叫 `com.zui.calendar_168`，会话标题叫
    `联想日历_168 课程表-从图库导入` —— 两边唯一稳定的共同点就是 168。
    dashboard 要靠它把"跑过的记录"对到"用例"上。
    """
    m = CASE_NUM_RE.search(str(text or ""))
    return m.group(1) if m else None


def _scan_case_files() -> list[dict]:
    """把 `assets/cases/<应用>/` 下的用例文件列成「用例库」的条目。

    用例的**唯一真相是文件**，数据库只是"跑过的痕迹"：
      · 加一条用例 —— 就是放一个 `.md` 文件
      · 数据库的 cases 表只有"跑过且回写过"的才有记录

    ## 同一条用例的 .md 和 _steps.yaml 怎么合并

    扩展名不同、**文件名同源** = 同一条用例：
      · `.md`         人写的原文（一定有）
      · `_steps.yaml` 跑过之后沉淀的跳转步骤（可能有，与 md 同名）
    一条用例只出一行，`has_steps` 标记有没有跳转步骤。

    ## 运行统计从哪来：按**用例 md 文件名**关联

    用例在文件里（`com.zui.calendar_新建课程表_176`），会话在数据库里
    （`联想日历_176 课程表-从图库导入`），两边名字对不上 —— 用
    `common.resolve_case_stem()` 把会话标题解回 md 文件名再配对。

    ⚠️ 不能用**编号**配对。编号会撞：`com.zui.calendar_启动应用_03` 和
       `com.zui.calendar_重要日倒数_03` 都是 03，按编号汇总时两条用例
       共用同一份次数和最近结论，两条都是错的。
       解不出来的会话（诊断会话、标题对不上任何文件）直接不计入。
    """
    if not CASES_DIR.is_dir():
        return []

    # (应用目录, 标题) -> 该标题下的文件
    found: dict[tuple[str, str], dict[str, Path]] = {}
    # `other/` 是**归档目录**，里面的用例不属于当前用例集。
    # 不排除的话它会当成一个「应用名=other」的包混进用例库。
    SKIP_DIRS = {"other"}
    for fp in sorted(CASES_DIR.rglob("*")):
        if not fp.is_file() or fp.suffix.lower() not in (".md", ".yaml"):
            continue
        # 应用目录名 = 相对 CASES_DIR 的第一段
        try:
            rel = fp.relative_to(CASES_DIR)
        except ValueError:
            continue
        app = rel.parts[0] if len(rel.parts) > 1 else ""
        if app in SKIP_DIRS:
            continue
        # 跳转步骤副产物 `xxx_steps.yaml` 不是用例本身 —— 它是 finish 时
        # 从**同名用例 md** 导出的，所以文件名去掉 `_steps` 就回到主用例上。
        stem = fp.stem
        is_steps = stem.endswith("_steps")
        if is_steps:
            stem = stem[: -len("_steps")]
        slot = found.setdefault((app, stem), {})
        if is_steps:
            slot["steps"] = fp
        else:
            slot[fp.suffix.lower()] = fp

    # ── 扫库，按用例 md 文件名汇总 ────────────────────────
    #
    # 一次遍历拿全：stem -> {run_count, last_status, last_run_at,
    #                        last_session_id, last_run_id}
    # 不逐条用例查库。
    #
    # ⚠️ 关联键是 **stem（md 文件名，含模块名）**，不是编号。
    #    编号会撞：com.zui.calendar_启动应用_03 和 com.zui.calendar_重要日倒数_03
    #    都是 03，按编号汇总时两条用例共用一份统计，次数和最近结论都会串。
    by_stem: dict[str, dict] = {}
    db = _open_db()
    if db is not None:
        try:
            rows = db._conn().execute(
                "SELECT id, run_id, title, user_input, package, status,"
                " started_at FROM sessions WHERE title IS NOT NULL"
                " ORDER BY started_at").fetchall()
        except Exception:  # noqa: BLE001
            rows = []
        for r in rows:
            pkg = r["package"] or "com.zui.calendar"
            stem = resolve_case_stem(pkg, r["title"], r["user_input"])
            # 认不出是哪条用例的会话（诊断会话、标题对不上文件）不计入统计
            if not stem:
                continue
            slot = by_stem.setdefault(stem, {"run_count": 0})
            slot["run_count"] += 1
            # rows 按 started_at 升序遍历，最后写入的就是最近一次
            slot["last_status"] = r["status"]
            slot["last_run_at"] = r["started_at"]
            slot["last_session_id"] = r["id"]
            slot["last_run_id"] = r["run_id"] or ""

    items: list[dict] = []
    for (app, stem), files in sorted(
            found.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        # 只有 `_steps.yaml` 而没有 `.md`/`.yaml` 的，是**孤立的导产物** ——
        # 用例原文都没有，列出来只会在用例库里多几个点进去空白的条目。
        if not (".md" in files or ".yaml" in files):
            continue
        num = _case_number(stem)
        st = by_stem.get(stem, {})
        # id 用标题（前端只用它做 key / 路由），不用数据库自增 id
        items.append({
            "id": stem,
            "title": stem,
            "package": app,
            "case_number": num,
            "has_md": ".md" in files,
            "has_yaml": ".yaml" in files,
            # `_steps.yaml` = 跑过之后导出的跳转步骤，算附属产物，不是独立用例
            "has_steps": "steps" in files,
            "run_count": st.get("run_count") or 0,
            "last_status": st.get("last_status"),
            "last_run_at": st.get("last_run_at"),
            "last_session_id": st.get("last_session_id"),
        })
    return items


def _case_detail(item: dict) -> dict:
    """单条用例详情：列表字段 + 用例原文。

    原文优先读 `.md`（人写的），没有 `.md` 就渲 `.yaml` 的 text。
    前端「用例原文」那个页签直接显示 `input` 字段。
    """
    out = dict(item)
    text = ""
    md = _find_spec(item["title"], ".md")
    if md is not None:
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
    if not text:
        yml = _find_spec(item["title"], ".yaml")
        if yml is not None:
            try:
                text = yml.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
    out["input"] = text
    return out


def _module_stats() -> list[dict]:
    """按应用（包名）聚合用例数与结论分布 —— 供 `/api/modules` 和仪表盘用。

    和 `_scan_case_files()` 同源：从 assets/cases 的文件算，不从 cases 表。
    """
    items = _scan_case_files()
    agg: dict[str, dict] = {}
    for it in items:
        pkg = it.get("package") or "未识别"
        a = agg.setdefault(pkg, {
            "package": pkg, "total": 0, "pass": 0, "fail": 0,
            "blocked": 0, "error": 0, "never_run": 0,
        })
        a["total"] += 1
        st = it.get("last_status")
        if not st:
            a["never_run"] += 1
        elif st in ("PASS", "FAIL", "BLOCKED", "ERROR"):
            a[st.lower()] += 1
        else:
            a["never_run"] += 1
    return sorted(agg.values(), key=lambda x: x["package"])


def _case_overview() -> dict:
    """仪表盘顶部的用例总数 + 结论分布 —— 从文件算。

    用例的唯一真相是 `assets/cases` 下的 md 文件，数据库里没有用例表，
    所以总数和每条用例的最近结论都得现扫一遍文件、再去会话里查。
    """
    items = _scan_case_files()
    ov = {
        "total": len(items),
        "pass": 0, "fail": 0, "blocked": 0, "error": 0,
        "never_run": 0,
    }
    for it in items:
        st = it.get("last_status")
        key = (st or "").lower()
        if key in ("pass", "fail", "blocked", "error"):
            ov[key] += 1
        else:
            ov["never_run"] += 1
    return ov

# ── 视觉模型配置（OpenAI 兼容多模态通道，vision.py 消费）────────────
VISION_KEYS = ("base_url", "model", "api_key")


def _load_vision() -> dict:
    conf = {k: "" for k in VISION_KEYS}
    fp = STORAGE_DIR / "vision.json"
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k in VISION_KEYS:
                conf[k] = str(data.get(k) or "")
    except (OSError, ValueError):
        pass
    return conf


def _save_vision(conf: dict) -> None:
    STORAGE_DIR.mkdir(exist_ok=True)
    (STORAGE_DIR / "vision.json").write_text(
        json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")


def _mask(s: str) -> str:
    """api_key 脱敏回显：只留首 4 与末 4 位。GET 绝不能返回明文。"""
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "*" * (len(s) - 8) + s[-4:]


# 64x64 小图（画了个对勾）：视觉连通性测试用，不依赖本地证据文件。
#
# 尺寸不能太小 —— 服务端要求宽高都 >10，否则直接拒：
#     HTTP 400 "The image length and width do not meet the model restrictions."
# 这种失败看着像"配置错了"，其实是占位图太小，很容易被误读。
_TINY_PNG = base64.b64decode(
    b"iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAABEElEQVR42u2aMR"
    b"KEMAhF45+9Efc/Qo6T3sImo7O7BoEE51Nomf8CKIFsrbWS2VCS2+d4iUg66bXW"
    b"F3mgZ1rf+nhJ7wECEIAABCAAAQhAAAIQwKFOzgdwqB9lwIJ7P8SABSNn6GCI1O"
    b"rnAzxUv1YS61oKWGT71Q0RpFY/DcCwEYiMiTsTwFa9HkAXA+bqlQC6osVD/TCA"
    b"iOiKFif1wwC6hf3Ua0LotPxfJ7iqV+bAfQZv9Waf0TvJ4DQ9gVXhdWWwKha8PP"
    b"CbIUb90xD6pixy5gnbIv70owgYHML1IBIw9sRqJ6w5AFetYSNn2O53/8zXWoxX"
    b"z+YuAQhAAAIQgAAEIEB5z73RjPd303tg4+31ybYDbuB13HUQTMgAAAAASUVORK"
    b"5CYII="
)


def _test_vision() -> dict:
    """用已保存的配置做一次真实连通性验证（不发真图，只验鉴权+模型可用）。"""
    import base64
    import time
    import urllib.error
    import urllib.request

    conf = _load_vision()
    base = (conf.get("base_url") or "").rstrip("/")
    model = conf.get("model") or ""
    key = conf.get("api_key") or ""
    if not (base and model and key):
        return {"ok": False, "error": "配置不完整（base_url / model / api_key 均必填）"}

    b64 = base64.b64encode(_TINY_PNG).decode()
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "回复两个字：可用"},
            {"type": "image_url",
             "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]}],
        "max_tokens": 20,
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        ms = round((time.time() - t0) * 1000)
        text = data["choices"][0]["message"]["content"]
        return {"ok": True, "latency_ms": ms, "model": model,
                "reply": str(text)[:200],
                "usage": data.get("usage"),
                "hint": "连通成功：鉴权与模型均可用"}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        # 400 单独说 —— 它不是"配置错"，是"请求内容被拒"，
        # 说成 api_key 问题会把人带偏。
        if e.code == 400:
            hint = "400 多为请求内容问题（如测试图尺寸不合规）；配置本身可能没填错"
        elif e.code in (401, 403):
            hint = "401/403 多为 api_key 错误"
        elif e.code == 404:
            hint = "404 多为 base_url 少了或多了 /v1"
        else:
            hint = "按 detail 里的 message 定位；鉴权类看 api_key，路径类看 base_url"
        return {"ok": False, "error": f"HTTP {e.code} {e.reason}", "detail": detail,
                "hint": hint}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}",
                "hint": "网络不可达或 base_url 写错（需含 http(s):// 与 /v1 前缀，视服务而定）"}

MIME = {".html": "text/html", ".js": "application/javascript",
        ".css": "text/css", ".png": "image/png", ".xml": "text/xml",
        ".json": "application/json", ".md": "text/markdown", ".log": "text/plain"}


# 清单 #8：请求来源校验。
#   WebUI 无鉴权，但默认只绑回环。真正的威胁是**恶意网页**：用户浏览器里开着
#   别的页面，它能向 http://127.0.0.1:8900 发请求——改 vision 的 base_url 把
#   api_key 发到攻击者那里、改写知识卡 / 用例。三道校验：
#     ① Host 必须是回环名 / IP 字面量 / 本机主机名（挡 DNS rebinding：
#        攻击者域名解析到 127.0.0.1 后 Host 仍是攻击者域名）；
#     ② 改动类请求（POST/DELETE）带 Origin 时必须与 Host 同源；
#        Sec-Fetch-Site=cross-site 一律拒；
#     ③ 带请求体的 POST 必须是 application/json（HTML 表单只能发
#        text/plain / urlencoded / multipart，发 json 必须先过 CORS 预检，而我们不放行）。
#   没带 Origin 的请求（curl、脚本）不拦——浏览器的跨站请求一定带 Origin。
_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}


def _host_only(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if h.startswith("["):                       # [::1]:8900
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _is_ip_literal(h: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


def check_request_origin(method: str, headers, extra_hosts=frozenset()) -> tuple[int, str] | None:
    """返回 None 放行；否则 (状态码, 原因)。纯函数，方便单测。"""
    host = _host_only(headers.get("Host", ""))
    if not (host in _LOOPBACK_NAMES or host in extra_hosts or _is_ip_literal(host)):
        return 403, f"Host 不被允许：{host or '（空）'}"
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        if (headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
            return 403, "拒绝跨站请求"
        origin = headers.get("Origin")
        if origin:
            o = urllib.parse.urlparse(origin)
            if o.scheme not in ("http", "https") or o.netloc.lower() != (headers.get("Host") or "").lower():
                return 403, f"Origin 与 Host 不同源：{origin}"
        if method == "POST" and int(headers.get("Content-Length") or 0) > 0:
            ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return 415, "请求体必须是 application/json"
    return None


class Handler(BaseHTTPRequestHandler):
    extra_hosts: frozenset = frozenset()

    def _guard(self, method: str) -> bool:
        """通过返回 True；被拒已写好响应，调用方直接 return。"""
        bad = check_request_origin(method, self.headers, self.extra_hosts)
        if bad is None:
            return True
        code, why = bad
        self._json({"error": why}, code)
        return False

    def _send(self, code: int, body: bytes, ctype: str, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # extra：个别响应要额外带响应头（下面 _static 用来关缓存）
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        # ⚠️ 容忍客户端断连（2026-11-03）：
        #    删除接口耗时几秒（虽已改为先删库后台清文件），用户在此期间
        #    刷新/关闭页面时，浏览器 abort 连接 → 写响应抛 ConnectionAbortedError
        #    → 之前整段堆栈打到控制台，看起来像服务端坏了，实际操作已成功。
        #    此时无话可说，静默即可。其余异常照常抛出（那才是真 bug）。
        try:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json")
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _static(self, relpath: str):
        fp = (WEBUI_DIR / relpath).resolve()
        # is_relative_to 而非 startswith：字符串前缀会放过同前缀兄弟目录
        if not fp.is_relative_to(WEBUI_DIR) or not fp.is_file():
            return self._json({"error": "not found"}, 404)
        # 前端资源必须每次回来校验（2026-12-23）：本服务原来一个校验器都不发
        # （无 Cache-Control / ETag / Last-Modified），浏览器于是走启发式缓存 ——
        # 普通刷新只重取主文档，app.js 这种子资源**连问都不问**直接用旧副本。
        # 实测踩过：改了渲染逻辑，用户刷新几次都说"没生效"，其实服务端早就是新的。
        # 静态资源就 app.js/echarts 几十 KB 到 1 MB，每次回源换"改了立刻可见"，值。
        # 只影响 _static（前端代码/样式/首页）；录屏走 _serve_video，缓存不动。
        self._send(200, fp.read_bytes(), MIME.get(fp.suffix, "application/octet-stream"),
                   {"Cache-Control": "no-cache"})

    def _replay(self, sid):
        """回放数据：把会话里有截图的事件串成"帧"。

        每帧 = {evidence(图片), x/y(点击坐标，仅动作有), size(原图尺寸),
                kind, action, via, why, detail, ts}

        ⚠️ **坐标换算交给前端按百分比做**：这里给的是**原图坐标系**的 x/y 和
        size，前端用 `left = x/size_w*100%` 定位 —— 这样图片无论被 CSS
        缩放成多大，圆点都不会偏。
        """
        s = session_detail(sid)
        if not s:
            return self._json({"error": "not found"}, 404)

        frames = []
        for e in s.get("events") or []:
            ev = e.get("evidence")
            if not ev:
                continue
            try:
                j = json.loads(e.get("data_json") or "{}")
            except ValueError:
                j = {}
            act = j.get("action") or {}
            size = j.get("size") or []
            # 权限帧（kind=perm）：没有 action，但 data_json.clicked 就是"点掉了哪个按钮"，
            # 和 act 的 x/y 一个性质 —— 回放里也要有圆点（真实缺陷：用户报
            # 「权限弹窗点击也没有红点」）。
            clicked = j.get("clicked") or {}
            cx, cy = (clicked.get("center") or [None, None])[:2]
            via = act.get("via") or ""
            if not via and clicked:
                via = f"rid={str(clicked.get('rid') or '').split('/')[-1]}" if clicked.get("rid") else ""
                if clicked.get("text"):
                    via = (via + " " if via else "") + f"text={clicked['text']}"
            # action 字段可能没存（历史数据），从 detail 首段回退（如"点击 (x,y) via ..."）
            action = act.get("action") or ""
            if not action and e.get("detail"):
                action = str(e["detail"]).split(" ")[0]
            frames.append({
                "seq": e.get("seq"),
                "kind": e.get("kind"),
                "evidence": ev,
                "x": act.get("x") if act.get("x") is not None else cx,
                "y": act.get("y") if act.get("y") is not None else cy,
                "size": size if len(size) == 2 else _png_size(ev),
                "action": action or (j.get("kind") or ""),
                "via": via,
                "why": act.get("why") or (j.get("prompt") or ""),
                "detail": e.get("detail") or "",
                # 图还在不在（被手工清理/误删后为 False）
                "ok": (ROOT / ev).is_file(),
            })

        # ── 给点击帧补「点击前画面」────────────────────────────────
        # ⚠️ act 事件的截图是**动作执行后**（settle 500ms）才拍的，即"结果画面"。
        #    把圆点画在这张图上，点和画面必然对不上（真实缺陷：用户报
        #    「点击的点展示必须和步骤对上」）。实测 136 个点击帧：
        #      圆点画在本帧图上，落点能对上 via 的只有 20.6%；
        #      画在**上一帧**图上，能对上 63.2%。
        #    上一帧的截图正好是这次点击**发生前**的屏幕状态，所以点击帧
        #    默认展示 pre 那张图 + 圆点，字幕里说明"点击前"，看完这一步
        #    再翻一帧就是结果画面（下一帧自己的截图）。
        prev = None
        for f in frames:
            # ⚠️ 只有 act 帧需要"点击前"回溯。权限帧（kind=perm）的截图本身
            #    **就是点击前**的状态（`_snap_perm_dialog` 复制的是点击前已采集
            #    的在途截图，实测 dump 里 permissioncontroller 还在），
            #    给它套 pre 会退到上一张无关画面，圆点反而错位。
            if f["kind"] == "act" and f["x"] is not None and prev is not None and prev["ok"] and prev["size"]:
                f["pre_evidence"] = prev["evidence"]
                f["pre_size"] = prev["size"]
                f["pre_ok"] = True
            else:
                f["pre_evidence"] = None
                f["pre_size"] = None
                f["pre_ok"] = False
            if f["ok"]:
                prev = f

        # ── 圆点吸附：钉到 via 指向的节点中心 ───────────────────────
        # 盘上的 (x, y) 与同帧 dump 偶尔不同步（实测 115 个点击帧有 8 个
        # 落点不在目标节点内）；能解析出节点就以节点为准，圆点才和步骤对上。
        for f in frames:
            f["hit_box"] = None
            f["hit_center"] = None
            if f["x"] is None or not f["ok"]:
                continue
            src = f["pre_evidence"] if f["pre_ok"] else f["evidence"]
            box = _hit_box(src, f["x"], f["y"], f["via"])
            if box:
                f["hit_box"] = list(box)
                f["hit_center"] = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]

        # ── 末尾补一帧：最后一步点击之后的页面 ──────────────────────
        # 每次 act 的截图都是"动作之后"的结果画面，但**最后一次点击之后**
        # 再没有下一次 act 来承载它 —— 用户看到最后一步是"点击前"画面，
        # 之后就没了（真实缺陷：「最后一次点击后的页面好像没有」）。
        # 用最后一张 ok 帧兜住它（它的截图就是那次点击的结果页面）。
        if frames and frames[-1]["x"] is not None and frames[-1]["ok"]:
            last = frames[-1]
            frames.append({
                "seq": f'{last["seq"]}+',
                "kind": "result",
                "evidence": last["evidence"],
                "x": None, "y": None,
                "size": last["size"],
                "action": "结果页面",
                "via": "",
                "why": f'第 {last["seq"]} 步（{last.get("action") or "操作"}）之后的画面',
                "detail": f'第 {last["seq"]} 步执行之后的页面',
                "ok": last["ok"],
                "pre_evidence": None, "pre_size": None, "pre_ok": False,
                # 这一帧不是点击步，不需要圆点；显式给 None，
                # 免得前端/探针读到 undefined
                "hit_box": None, "hit_center": None,
            })

        missing = sum(1 for f in frames if not f["ok"])
        return self._json({
            "session_id": sid,
            "title": s.get("title") or f"会话 #{sid}",
            "status": s.get("status"),
            "frames": frames,
            "total": len(frames),
            "missing": missing,
            # 一张可用的图都没有 → 前端把回放入口置灰
            "playable": any(f["ok"] for f in frames),
        })

    def _storage_file(self, relpath: str):
        """伺服 storage 下的证据文件。

        ⚠️ 事件流里的 evidence 字段来自 common.rel()，是**项目根相对**路径
        （形如 `storage/evidence/.../shot.png`），而本函数历史上按
        **storage 相对**解析 → 拼成 storage/storage/... 恒 404（真实事故：
        记录里所有截图全空白）。故先按 storage 相对试，未命中再按项目根相对试。
        """
        candidates = [STORAGE_DIR / relpath]
        p = Path(relpath)
        if p.parts and p.parts[0] == STORAGE_DIR.name:
            candidates.append(ROOT / p)
        if p.parts and p.parts[0] == "run_history":
            candidates.append(STORAGE_DIR / p)
        for fp in candidates:
            fp = fp.resolve()
            # is_relative_to 而非 startswith：字符串前缀会放过同前缀兄弟目录
            if fp.is_relative_to(STORAGE_DIR) and fp.is_file():
                if fp.suffix.lower() == ".mp4":
                    # ★ 按 Range 只读要的那一段，**不把整个文件读进内存**。
                    #   录屏单段可到几百 MB，播放器拖一次进度条就是一个 Range 请求；
                    #   旧写法 `fp.read_bytes()` 先全读再切片，拖 10 次读 10 份全文件。
                    size = fp.stat().st_size
                    range_header = self.headers.get("Range", "")
                    match = re.match(r"bytes=(\d*)-(\d*)$", range_header)
                    if match:
                        start = int(match.group(1) or 0)
                        end = int(match.group(2) or size - 1)
                        if start >= size or end < start:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        end = min(end, size - 1)
                        chunk = _read_slice(fp, start, end - start + 1)
                        self.send_response(206)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    # 不带 Range 的整段请求也只能流式外发，不能先全读进内存
                    with fp.open("rb") as vf:
                        shutil.copyfileobj(vf, self.wfile, 1024 * 1024)
                    return
                return self._send(200, fp.read_bytes(),
                                  MIME.get(fp.suffix, "application/octet-stream"))
        return self._json({"error": "not found"}, 404)

    # ── GET ─────────────────────────────────────────────────────
    def do_GET(self):  # noqa: N802
        if not self._guard("GET"):
            return
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path.startswith("/static/"):
            return self._static(path[len("/static/"):])
        if path.startswith("/files/"):
            return self._storage_file(urllib.parse.unquote(path[len("/files/"):]))

        if path == "/api/sessions":
            # 默认只看正式测试记录；?all=1 追加**验证/调试**会话。
            # ⚠️ mock（占位/构造数据）**永不出现**——与 session_kind_counts()
            # 口径一致，否则"显示全部"会漏出 mock 而计数里又没有它。
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            show_all = qs.get("all", ["0"])[0] in ("1", "true")
            statuses = [x for x in qs.get("status", []) if x] or None
            # —— 真·服务端分页：过滤/计数/LIMIT-OFFSET 全部下推 SQL，
            #    关联子查询与证据落盘检查只对当前页求值（老路径整表装饰，
            #    是每请求 1 秒多的主因）。不带 size 的旧链接=全量。——
            q = (qs.get("q", [""])[0] or "").strip().lower()
            try:
                size = max(0, int(qs.get("size", ["0"])[0]))
            except ValueError:
                size = 0
            try:
                page = max(1, int(qs.get("page", ["1"])[0]))
            except ValueError:
                page = 1
            items, total, pages = sessions_page(
                include=("test", "diag") if show_all else None,
                kind=None if show_all else "test",
                statuses=statuses, q=q,
                rev=qs.get("rev", ["0"])[0] in ("1", "true"),
                anom=qs.get("anom", ["0"])[0] in ("1", "true"),
                page=page, size=size)
            # 只对当前页做「轻量」录屏探测（纯文件判断，不 spawn ffprobe；
            # 旧链接不带 size 时=全量轻量，同旧行为但便宜得多）。详情页仍走严格校验。
            _rv = _reviews_index()
            for s in items:
                s["has_video"] = _run_has_video(s.get("run_id"), light=True)
                s["reviews_n"] = len(_rv.get(s.get("local_id") or s.get("id"), []))
            return self._json({"sessions": items,
                               "total": total, "page": page, "size": size, "pages": pages,
                               "stats": session_stats_all(),
                               "kinds": session_kind_counts_all()})

        if path == "/api/vision":
            conf = _load_vision()
            conf["api_key_masked"] = _mask(conf.pop("api_key"))
            return self._json(conf)

        if path == "/api/modules":
            # 模块分组从文件算（和用例库同源）
            return self._json({"modules": _module_stats()})

        if path == "/api/dashboard":
            # overview/modules 从文件算；recent/sessions 查库
            return self._json({"overview": _case_overview(),
                               "modules": _module_stats(),
                               "recent": run_stats_all(3),
                               "sessions": session_stats_all()})

        if path == "/api/cases":
            # 用例库 = `assets/cases/` 下的文件（文件才是用例本身，
            # 数据库只是"跑过的痕迹"）
            return self._json({"items": _scan_case_files()})

        m = re.match(r"^/api/cases/([^/]+)$", path)
        if m:
            # id 现在是标题（文件名 stem），不再是数据库自增 id。
            # 先在文件里找；找不到再退回数据库（兼容旧的数字 id 链接）。
            key = urllib.parse.unquote(m.group(1))
            for item in _scan_case_files():
                if str(item["id"]) == key or item["title"] == key:
                    return self._json(_case_detail(item))
            return self._json({"error": "not found"}, 404)

        # session id 现在是 `<uuid>:<local_id>`（也接受旧的纯数字）
        m = re.match(r"^/api/sessions/([^/]+)/replay$", path)
        if m:
            return self._replay(urllib.parse.unquote(m.group(1)))

        m = re.match(r"^/api/sessions/([^/]+)/video$", path)
        if m:
            sid = urllib.parse.unquote(m.group(1))
            s = session_detail(sid, include_events=False)
            if not s:
                return self._json({"error": "not found"}, 404)
            run_id = s.get("run_id") or ""
            if not re.fullmatch(r"[\w-]{1,80}", str(run_id)):
                return self._json({"error": "该记录没有有效的录屏目录"}, 404)
            run_dir = STORAGE_DIR / "run_history" / str(run_id)
            if not run_dir.is_dir():
                return self._json({"error": "该记录的运行目录已不存在（旧格式记录，"
                                            "没有可回放的录屏与证据）"}, 404)
            video_dir = run_dir / "video"
            try:
                from video_recording import reconcile_recording, _validated_segments
                reconcile_recording(video_dir)
            except Exception:
                pass
            try:
                manifest = json.loads((video_dir / "index.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return self._json({"error": "该记录没有录屏"}, 404)
            segments = []
            for segment in manifest.get("segments") or []:
                name = str(segment.get("file") or "")
                if not re.fullmatch(r"part-\d+\.mp4", name):
                    continue
                fp = (video_dir / name).resolve()
                if fp.parent != video_dir.resolve():
                    continue
                try:
                    from video_recording import video_file_info
                    valid = video_file_info(fp).get("valid")
                except Exception:
                    valid = False
                if valid:
                    segments.append({**segment, "url": f"/files/run_history/{run_id}/video/{name}"})
            return self._json({"title": s.get("title") or "", "segments": segments})

        m = re.match(r"^/api/sessions/([^/]+)$", path)
        if m:
            s = session_detail(urllib.parse.unquote(m.group(1)))
            return self._json(s if s else {"error": "not found"},
                              200 if s else 404)

        if path == "/api/knowledge":
            items = []
            if KNOWLEDGE_DIR.is_dir():
                for fp in sorted(KNOWLEDGE_DIR.glob("*.md")):
                    st = fp.stat()
                    items.append({"name": fp.name, "size": st.st_size,
                                  "mtime": datetime.fromtimestamp(st.st_mtime)
                                  .isoformat(timespec="seconds")})
            return self._json({"items": items})

        m = re.match(r"^/api/knowledge/(.+\.md)$", path)
        if m:
            name = urllib.parse.unquote(m.group(1))
            if not MD_NAME_RE.match(name):
                return self._json({"error": "bad name"}, 400)
            fp = KNOWLEDGE_DIR / name
            if not fp.is_file():
                return self._json({"error": "not found"}, 404)
            return self._json({"name": name, "content": fp.read_text(encoding="utf-8")})

        # ── 用例程序化描述（assets/cases/<包名>/*_steps.yaml）──
        if path == "/api/case-specs":
            items = []
            for fp in sorted(CASES_DIR.rglob("*.yaml")):
                st = fp.stat()
                title = fp.stem
                cid = None
                try:
                    import yaml as _y
                    cid = ((_y.safe_load(fp.read_text(encoding="utf-8")) or {})
                           .get("meta") or {}).get("case_id")
                except Exception:  # noqa: BLE001
                    pass
                md = fp.with_suffix(".md")
                # `xxx_steps.yaml` 对应的原文是 `xxx.md`，不是 `xxx_steps.md`
                if fp.stem.endswith("_steps"):
                    md = fp.with_name(fp.stem[: -len("_steps")] + ".md")
                # 没有原文的 `_steps.yaml` 是**孤立的导产物**（用例原文已删掉），
                # 列出来点进去是空白页，直接不列。
                if not md.is_file():
                    continue
                items.append({
                    "name": fp.name, "title": title, "case_id": cid,
                    "size": st.st_size,
                    "has_md": True,
                    "mtime": datetime.fromtimestamp(st.st_mtime)
                    .isoformat(timespec="seconds"),
                })
            return self._json({"items": items})

        # 渲染后的 MD（只读视图）
        m = re.match(r"^/api/case-specs/(.+)/rendered$", path)
        if m:
            title = urllib.parse.unquote(m.group(1))
            if not SPEC_NAME_RE.match(title):
                return self._json({"error": "bad name"}, 400)
            md = _find_spec(title, ".md") or (CASES_DIR / f"{title}.md")
            if not md.is_file():
                return self._json({"error": "not rendered yet"}, 404)
            return self._json({"name": md.name, "content": md.read_text(encoding="utf-8")})

        # YAML 源（可编辑）
        m = re.match(r"^/api/case-specs/(.+)$", path)
        if m:
            title = urllib.parse.unquote(m.group(1))
            if not SPEC_NAME_RE.match(title):
                return self._json({"error": "bad name"}, 400)
            fp = _find_spec(title, ".yaml") or (CASES_DIR / f"{title}.yaml")
            if not fp.is_file():
                return self._json({"error": "not found"}, 404)
            return self._json({"name": fp.name,
                               "content": fp.read_text(encoding="utf-8")})

        return self._json({"error": "not found"}, 404)

    # ── POST ────────────────────────────────────────────────────
    def do_POST(self):  # noqa: N802
        if not self._guard("POST"):
            return
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/vision":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return self._json({"error": "bad body"}, 400)
            conf = _load_vision()
            for k in VISION_KEYS:
                v = str(data.get(k) or "").strip()
                # api_key 留空 = 保留原值（避免只想改 model 却清掉密钥）
                if v or not (k == "api_key" and conf["api_key"]):
                    conf[k] = v
            _save_vision(conf)
            return self._json({"ok": True})

        if path == "/api/vision/test":
            return self._json(_test_vision())

        # session id 可能是 `<run_id>:<local_id>` 复合串（含冒号），
        # 路由要按 `([^/]+)` 匹配，`(\d+)` 会 404。
        m = re.match(r"^/api/sessions/([^/]+)/kind$", path)
        if m:
            _rid, sid = _split_sid(urllib.parse.unquote(m.group(1)))
            _db = get_db()
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return self._json({"error": "bad body"}, 400)
            ok = _db.set_session_kind(sid, str(data.get("kind") or ""))
            return self._json({"ok": ok}, 200 if ok else 400)

        if path == "/api/cases":
            # 新建用例 = 建一个 `assets/cases/<包名>/<包名>_<模块>_<编号>.md`。
            #
            # 文件名格式是**硬约定**（用例的标识就是文件名，`start --case`
            # 按它定位），所以不让用户直接输入文件名，而是收三段再拼：
            # 手拼一定能拼歪（中英文下划线、编号补零、模块名带空格）。
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return self._json({"error": "bad body"}, 400)
            package = str(data.get("package") or "").strip()
            module = str(data.get("module") or "").strip()
            num = str(data.get("num") or "").strip()
            content = str(data.get("content") or "").strip()
            if not (package and module and num):
                return self._json({"ok": False,
                                   "error": "包名 / 模块 / 编号 三项均必填"}, 400)
            if not re.fullmatch(r"\d{2,4}", num):
                return self._json({"ok": False,
                                   "error": "编号必须是 2-4 位数字（如 176）"}, 400)
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+", package):
                return self._json({"ok": False,
                                   "error": f"包名格式不对：{package}（应形如 com.zui.calendar）"}, 400)
            if re.search(r'[\\/:*?"<>|\s]', module):
                return self._json({"ok": False,
                                   "error": f"模块名不能含空白或 \\ / : * ? \" < > |：{module}"}, 400)
            stem = f"{package}_{module}_{num}"
            if not SPEC_NAME_RE.match(stem):
                return self._json({"ok": False,
                                   "error": f"生成的用例名不合法：{stem}"}, 400)
            d = CASES_DIR / package
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                return self._json({"ok": False, "error": f"建目录失败：{e}"}, 500)
            fp = d / f"{stem}.md"
            if fp.exists():
                return self._json({
                    "ok": False,
                    "error": f"已存在同名用例：{stem}.md（编号 {num} 已被占用，"
                             f"要么换编号，要么直接编辑那一条）"}, 409)
            # 同编号但不同模块 = 重号：文件名其实不撞，但 `start --case <编号>`
            # 会歧义。这里只提醒不拦 —— 现有 64 条里已经有 4 组重号（沿用
            # Excel 编号），拦了就自相矛盾。AI 用模块_编号 消歧即可。
            dup = [p.stem for p in d.glob(f"*_{num}.md")]
            body = content or f"# {stem}\n\n## 步骤\n\n1. \n\n## 预期\n\n1. \n"
            try:
                fp.write_text(_normalize_crlf(body), encoding="utf-8", newline="")
            except OSError as e:
                return self._json({"ok": False, "error": f"写入失败：{e}"}, 500)
            out = {"ok": True, "stem": stem,
                   "path": str(fp.relative_to(ROOT)).replace("\\", "/")}
            if dup:
                out["warn"] = (f"编号 {num} 在本应用内已有其它用例："
                               f"{'、'.join(dup)}。跑的时候要写 "
                               f"`--case {module}_{num}` 消歧。")
            return self._json(out)

        # ── 用例原文可编辑 ────────────────────────────────────
        #
        # 写的是 `assets/cases/<应用>/<stem>.md` —— 用例的**唯一真相是文件**。
        # 所以这里不写 sessions.user_input（那是历史快照，改了等于篡改记录），
        # 只写文件。
        #
        # ⚠️ 程序化描述（`_steps.yaml`）仍**只读**：它由"已验证成功的会话"沉淀，
        #    手工改动会破坏它与证据/知识卡的对应关系。改原文后重跑再沉淀即可。
        m = re.match(r"^/api/cases/([^/]+)/content$", path)
        if m:
            stem = urllib.parse.unquote(m.group(1))
            if not SPEC_NAME_RE.match(stem):
                return self._json({"error": "bad name"}, 400)
            fp = _find_spec(stem, ".md")
            if fp is None:
                # 只有 `_steps.yaml` 没有 md 的孤立导产物 —— 没有可编辑的原文
                return self._json({
                    "error": "这条用例没有 .md 原文文件，无法编辑。"
                             "（只有程序化描述 YAML 的用例不能在此改）",
                }, 404)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                content = data["content"]
                if not isinstance(content, str):
                    raise ValueError
            except (ValueError, KeyError):
                return self._json({"error": "bad body"}, 400)
            if not content.strip():
                return self._json({"error": "用例原文不能为空"}, 400)
            try:
                # 全库 70 个用例 md 都是 CRLF、无 BOM —— 按同一格式落盘，
                # 否则每次编辑都会在 git 里变成整文件重写。
                fp.write_text(_normalize_crlf(content), encoding="utf-8",
                              newline="")
            except OSError as e:
                return self._json({"error": f"写入失败：{e}"}, 500)
            st = fp.stat()
            return self._json({
                "ok": True,
                "path": str(fp.relative_to(ROOT)).replace("\\", "/"),
                "bytes": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime)
                .isoformat(timespec="seconds"),
            })

        m = re.match(r"^/api/case-specs/(.+)$", path)
        if m:
            title = urllib.parse.unquote(m.group(1))
            if not SPEC_NAME_RE.match(title):
                return self._json({"error": "bad name"}, 400)
            # 用例程序化描述在本阶段**只读**：YAML 由"已验证成功的会话"沉淀生成，
            # 手工改动会破坏它与证据/知识卡的对应关系。
            # 前端不提供编辑入口；服务端这里也一并拒绝，避免绕过前端直接改。
            return self._json({
                "error": "用例程序化描述为只读，不支持通过 WebUI 修改。"
                         "如需调整请直接编辑文件并重新渲染。",
                "readonly": True,
            }, 403)

        m = re.match(r"^/api/knowledge/(.+\.md)$", path)
        if not m:
            return self._json({"error": "not found"}, 404)
        name = urllib.parse.unquote(m.group(1))
        if not MD_NAME_RE.match(name):
            return self._json({"error": "bad name"}, 400)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            content = data["content"]
            if not isinstance(content, str):
                raise ValueError
        except (ValueError, KeyError):
            return self._json({"error": "bad body"}, 400)
        KNOWLEDGE_DIR.mkdir(exist_ok=True)
        (KNOWLEDGE_DIR / name).write_text(content, encoding="utf-8")
        return self._json({"ok": True})

    def do_DELETE(self):  # noqa: N802
        if not self._guard("DELETE"):
            return
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        path = urllib.parse.urlparse(self.path).path
        m = re.match(r"^/api/cases/([^/]+)$", path)
        if m:
            # 删用例 = 只删**文件**（md + 自动导出的 _steps.yaml）。
            #
            # ★ 历史测试记录一律不动（2026-11-17 用户裁决）。
            #   历史是「当时确实这么跑过」的事实，删用例不该抹掉事实；
            #   反过来，历史里的会话仍指向一个已不存在的 stem —— 这是可接受的，
            #   WebUI 用例库按 stem 关联会话，关联不上就不显示跑过次数而已。
            stem = urllib.parse.unquote(m.group(1))
            if not SPEC_NAME_RE.match(stem):
                return self._json({"error": "bad name"}, 400)
            removed = []
            for ext in (".md", "_steps.yaml"):
                fp = _find_spec(stem, ext)
                if fp is not None:
                    try:
                        fp.unlink()
                        removed.append(fp.name)
                    except OSError as e:
                        return self._json({"error": f"删除失败：{e}"}, 500)
            if not removed:
                return self._json({"ok": False, "error": "用例文件不存在"}, 404)
            return self._json({"ok": True, "removed": removed,
                               "note": "只删了用例文件，历史测试记录未动"})
        m = re.match(r"^/api/sessions/([^/]+)$", path)
        if m:
            # 默认连带删除磁盘证据；?evidence=0 只删库记录
            keep_ev = qs.get("evidence", ["1"])[0] in ("0", "false")
            _rid, sid = _split_sid(urllib.parse.unquote(m.group(1)))
            _db = get_db()
            r = _db.delete_session(sid, remove_evidence=not keep_ev)
            return self._json(r, 200 if r.get("ok") else 404)
        return self._json({"error": "not found"}, 404)

    def log_message(self, *a):  # 静默访问日志
        pass


def _lan_ip() -> str:
    """探测本机对外 IP（UDP 连接不发实际数据包，仅取本地 socket 地址）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main():
    ap = argparse.ArgumentParser(description="Android AI 测试台")
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--host", default="127.0.0.1",
                    help="监听地址，默认 127.0.0.1（仅本机）；"
                         "要让内网别的机器访问用 --host 0.0.0.0（无鉴权，慎用）")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("⚠️ 警告：绑定非回环地址——Web UI 无鉴权，"
              "删除记录 / 改写知识卡 / 编辑用例等接口同网段任意可调用，"
              "仅限可信内网短时使用！")
    lan = _lan_ip()
    # 非回环绑定时，本机 IP / 主机名也是合法 Host（IP 字面量本来就放行，这里补主机名）
    Handler.extra_hosts = frozenset(
        h.lower() for h in {socket.gethostname(), args.host} if h and h != "0.0.0.0")
    show = "127.0.0.1" if args.host in ("127.0.0.1", "localhost", "::1") else lan
    print(f"测试台: http://{show}:{args.port}   (本机访问 http://127.0.0.1:{args.port})")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
