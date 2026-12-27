# -*- coding: utf-8 -*-
"""judge_prompt：执行/判定两段式的**判定段引导文本与事实包**（契约单一来源）。

用户提案（2026-12-25）：判定不与"当时还看不看得见屏幕"绑定 —— 执行段只落
「事实卡」（观察点 / 实测原文 / 是否没验到 / 绑带证据的当帧事件），finish
--status PASS 封包 → **同一个子 Agent** 第二阶段只读事实包逐条判，再
`finish --judge --verdicts '<逐条JSON>'` 落终态。

为什么单独一个模块（而不是写在 session.py 里、或写进 SKILL.md）：
  · AC-07 要求「引导文本只写一处」—— 落盘文件与返回 prompt 必须同源。
    这里 `build_pack()` 产出 pack dict，`render_guide()` 渲成文本；
    session.py 只做两件事：把 pack 写进文件、把同样的 pack + guide 放进返回。
  · SKILL.md / persona 只放**流程与指针**（什么时候调什么命令），
    不重复这里的判定规则 —— 否则两处会漂移（插件一致性测试也抓这个）。

刻意不做：任何语义正则 / 关键词打分。判定纪律归 SKILL 文字，工具只提供
结构性事实（清单、事实卡、missing 标记、证据路径、覆盖计数）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

#: 调用方没带 handle 时（只读命令、设备工具拦截）的占位。不从库里回填真 token：
#: token 只该出现在开会话的那个执行者手里（属主校验）。
HANDLE_PLACEHOLDER = "<N:owner_token>"


def handle_label(handle: str | None) -> str:
    """把调用方送来的 handle **全文脱敏**成可回显的形状（只保留会话号）。

    判定段的拒收文本会被原样打到 stdout，而 handle 形如 `N:owner_token`。
    调用方本来就持有 token（否则过不了属主校验），但把库里的明文 token 回显
    出去等于扩大了它可能被写进日志/回传的地方 —— 这里一律只回 `N`。
    兼容三种输入：`N` / `N:token` / 旧式纯整数。
    """
    raw = str(handle if handle is not None else "").strip()
    if not raw:
        return HANDLE_PLACEHOLDER
    sid_part = raw.split(":", 1)[0].strip()
    return sid_part if sid_part.isdigit() else HANDLE_PLACEHOLDER


def cli(sub: str, handle: str | None = None, rest: str = "") -> str:
    """给执行者照抄的 session.py 命令 —— 所有提示里的命令都从这里出，保证带 --handle。

    handle 一律经 `handle_label()` 脱敏：提示里出现的是**会话号**（写成
    `--handle N`），执行者照抄自己的整串 handle 即可，库里的 token 不回显。
    """
    cmd = f"session.py {sub} --handle {handle_label(handle)}"
    return f"{cmd} {rest}" if rest else cmd


#: 判定段引导正文。**只在这里写一次**。占位符用 str.format。
_GUIDE = """\
【判定段】执行段已结束，事实包已封存（{pack_path} / facts {fact_n} 张）。
从现在起**只读不操作**：不要再 act / 不要重跑用例，只按事实包逐条判。

一、逐条判（每条预期一条结论，PASS / FAIL / BLOCKED 三选一）
{checklist}

二、三类判据（先分清，再落结论）
  1. 有卡且 observed 站得住 → 按预期原文对照 observed：相符 PASS，不符 FAIL
     （FAIL 写清实测 vs 预期差在哪）。
  2. `missing=1` 的卡 = **覆盖缺口**（执行者没验到）：不能判 PASS。
     判 BLOCKED，并写清缺的是什么（哪个界面没进去 / 哪个控件没找到 / 缺什么前置）。
     （同一预期补了更新的一张卡、且那张 missing=0 时，旧卡只是**历史留痕**——
     缺口按**最新卡**算，`coverage.ok` 与 `need_evidence` 都是这个口径；
     全量历史 missing 卡看 `need_evidence_audit`。）
  3. 执行者做了、但产品没给到 = **产品缺陷**：判 FAIL，写清实测现象与证据路径。
  缺证据不判 PASS：没有事实卡或卡上没证据路径的预期，结论只能是 BLOCKED。

三、结论要**逐条提交成 JSON**（手写 summary / --status 不能代替结论）：
  · 结构：{{ "<预期id>": {{ "v": "PASS|FAIL|BLOCKED", "facts": [卡的 id], "why": "一句说明" }} }}
    —— PASS/FAIL 必须引用**本条预期**的事实卡 id；missing 卡不能判 PASS；
    同一预期有多张卡时，**PASS 必须引用本条最新卡**（旧卡不能判 PASS）；
    FAIL/BLOCKED 必须写 why。
  · 提交：先把 JSON 写进文件，再 `{cmd_judge_file}`。
    PowerShell 里不要把 JSON 直接写在命令行上（内层双引号会被剥掉）：
      @'
      {{"<预期id>":{{"v":"PASS","facts":[<卡id>]}}}}
      '@ | Set-Content -Encoding utf8 "{verdict_path}"
    `--status PASS|FAIL|BLOCKED` 可带上做核对（不带则按逐条结论机械派生）。
  · 工具按逐条结论**机械派生**会话结论（全 PASS→PASS；任一 FAIL→FAIL；
    有 BLOCKED→BLOCKED），`--status` 只做核对，与派生不一致会被拒收；
    终态 summary 由工具按逐条结论渲染（你写的 --summary 作为开头一段保留）。

四、校验不过（缺条 / PASS 引了 missing 卡或没引卡 / PASS 引的不是本条最新卡 /
FAIL·BLOCKED 缺 why / 跨条引用）→ **rc=3 拒收、不落终态**，返回 need_evidence 逐条点名：
  · 结论本身要改 → 按 need_evidence 补齐 --verdicts 再交一次；
  · 事实不够 / 要重测 → `{cmd_back}` 回执行段（解封）补卡，再
    `{cmd_seal}` 重新封包、重新判（回退**只走 --back**，没有 reopen）。

五、判定段只读：facts 写入 / check / finding 会被拒；`facts --list`、`report`、
observe/read/vision（只看不改）可以。
判定段里**不带 --judge 的 finish**：无论申报什么（含 FAIL/BLOCKED）一律拒收
（rc=3、不落终态、判定段保持）；没有自动收尾的旁路 —— 落终态只能走上面第三条
的 `finish --judge` 逐条 JSON。

事实包同时落盘在 {pack_path}，可随时读；`{cmd_list}` 也能看卡。
"""


def _fmt_time(v) -> str:
    return str(v or "")


def build_pack(session: dict, items: list, facts: list, coverage: dict,
               evidence: dict | None = None,
               pack_path: str | None = None) -> dict:
    """封成判定包（唯一数据源）。

    session : sessions 行（id/title/case_id/user_input/stage/run_id/...）
    items   : `_checklist()` 的结果（id/label/text/status/finding_id/actual）
    facts   : `db.facts_of()` 的结果
    coverage: `db.coverage_of()` 的结果
    evidence: {event_id: {"evidence": 路径, "seq": n, "kind": 工具名}}
    """
    row = session or {}
    evidence = evidence or {}
    by_expect: dict[int, list] = {}
    for f in facts:
        by_expect.setdefault(int(f["expect_id"]), []).append(f)
    pack_items = []
    for it in items:
        cards = by_expect.get(int(it["id"]), [])
        pack_items.append({
            "expect_id": it["id"],
            "expect_label": it.get("label"),
            "text": it.get("text"),
            # 执行段的草稿结论（check 勾的，verdict_source=provisional）；
            # 判定段**不必**沿用 —— 它只是"执行者当时怎么想的"这一条事实。
            "execution_status": it.get("status"),
            "execution_actual": it.get("actual") or "",
            "facts": [{"fact_id": f["id"], "point": f.get("point") or "",
                       "observed": f.get("observed") or "",
                       "missing": bool(f.get("missing")),
                       "note": f.get("note") or "",
                       "event_id": f.get("event_id"),
                       "evidence": (evidence.get(f.get("event_id")) or {}).get("evidence"),
                       "evidence_seq": (evidence.get(f.get("event_id")) or {}).get("seq"),
                       "created_at": _fmt_time(f.get("created_at"))}
                      for f in cards],
        })
    # 有卡但没对上任何预期 id 的（执行者写错编号之类）—— 原样摆出来，判官自己看
    valid = {int(it["id"]) for it in items}
    orphans = [f for f in facts if int(f["expect_id"]) not in valid]
    return {
        "session_id": row.get("id"),
        "title": row.get("title"),
        "case": row.get("case_id"),
        "case_text": row.get("user_input") or "",
        "run_id": row.get("run_id"),
        "device": row.get("device"),
        "pack_path": pack_path,
        "packed_at": datetime.now().isoformat(timespec="seconds"),
        "items": pack_items,
        "facts": [dict(f) for f in facts],
        "orphan_facts": [dict(f) for f in orphans],
        "coverage": {k: v for k, v in (coverage or {}).items() if k != "labels"},
        "evidence": evidence,
    }


def _render_checklist(pack: dict) -> str:
    lines = []
    for it in pack.get("items") or []:
        cards = it.get("facts") or []
        lines.append(f"  预期{it.get('expect_label')}（expect_id={it['expect_id']}）"
                     f"「{(it.get('text') or '')[:120]}」")
        if not cards:
            lines.append("      事实卡：无（缺口 —— 这条不能判 PASS）")
            continue
        for c in cards:
            tag = "缺证据(missing)" if c.get("missing") else "有卡"
            ev = c.get("evidence") or "（无证据路径）"
            lines.append(f"      事实卡#{c['fact_id']} [{tag}] point={c.get('point') or '-'}"
                         f" observed={c.get('observed') or '-'}"
                         f" event={c.get('event_id')} 证据={ev}")
        if it.get("execution_status"):
            lines.append(f"      执行段草稿：{it['execution_status']}"
                         f"（{it.get('execution_actual') or ''}）")
    return "\n".join(lines) if lines else "  （本会话没有可判的预期清单）"


def render_guide(pack: dict, handle: str | None = None) -> str:
    """把判定包渲成判定段引导文本（返回给 Agent 的 prompt）。"""
    cov = pack.get("coverage") or {}
    latest_missing = cov.get("latest_missing")
    if latest_missing is None:
        latest_missing = cov.get("missing_facts") or []
    # ok / 当前缺口 = 最新卡口径（OBS-01）；全量 missing 卡只作「历史留痕」计数。
    _hist = len(cov.get("missing_facts") or []) - len(latest_missing)
    _pp = pack.get("pack_path")
    _vp = str(Path(_pp).with_name("verdicts.json")) if _pp else "verdicts.json"
    return _GUIDE.format(
        verdict_path=_vp,
        cmd_judge_file=cli("finish", handle, f'--judge --verdict-file "{_vp}"'),
        cmd_back=cli("finish", handle, "--back"),
        cmd_seal=cli("finish", handle, "--status PASS"),
        cmd_list=cli("facts", handle, "--list"),
        pack_path=_pp or "（未能落盘）",
        fact_n=len(pack.get("facts") or []),
        checklist=_render_checklist(pack),
    ) + (
        f"\n覆盖摘要：清单 {cov.get('must', 0)} 条 / 有卡 {cov.get('covered', 0)} 条"
        f" / 缺卡 {len(cov.get('missing_items') or [])} 条"
        f" / 当前 missing 卡 {len(latest_missing)} 张（按最新卡口径，与 ok 同源）"
        + (f" / 历史 missing 卡 {_hist} 张（已被新卡取代，仅留痕，不影响 ok）"
           if _hist > 0 else "")
        + f" / ok={cov.get('ok')}\n"
    )


def verdicts_skeleton(pack: dict) -> dict:
    """逐条结论的填空骨架：{expect_id: {"v": "", "facts": [], "why": ""}}。

    只给结构，不给结论 —— 防止 Agent 照抄示例里的 v。
    """
    return {str(it.get("expect_id")): {"v": "", "facts": [], "why": ""}
            for it in (pack.get("items") or [])}


def judge_stage_hint(sid: int, pack_path: str | None = None,
                     handle: str | None = None) -> str:
    """判定段里被拒写操作时的统一提示（工具层 guard 与 session.py 共用）。

    只给流程/命令，不复述怎么判 —— 判定纪律只在 `_GUIDE` 写一次。
    """
    where = pack_path or "finish 返回的 prompt"
    return (f"  该做的：读 {where}（或 `{cli('facts', handle, '--list')}`）逐条判定，然后\n"
            f"  {cli('finish', handle, '--judge --verdict-file <路径>')}"
            "（逐条 JSON；也可 --verdicts 内联，PowerShell 下优先 --verdict-file）[--status PASS|FAIL|BLOCKED]。\n"
            f"  确实要补事实卡再操作：`{cli('finish', handle, '--back')}` → 解封回执行段补卡，"
            f"再 `{cli('finish', handle, '--status PASS')}` 重新封包。")


def need_evidence(coverage: dict) -> list:
    """把**当前**覆盖缺口翻成「逐条 need_evidence」（AC-04：哪个 expect_id 缺什么）。

    OBS-01 口径：只看「每条预期的最新一张卡」（与 `coverage.ok`、封包预检
    `_coverage_blockers` 同源）—— 同一预期补了新卡后，旧卡即使 missing=1 也
    不再是缺口，不再出现在这里（否则 `coverage.ok=True` 却 `need_evidence`
    非空，执行者会以为还缺东西）。历史全量 missing 卡见 `need_evidence_audit`。
    """
    cov = coverage or {}
    labels = cov.get("labels") or {}
    latest_missing = cov.get("latest_missing")
    if latest_missing is None:
        latest_missing = cov.get("missing_facts") or []
    out = []
    for eid in cov.get("missing_items") or []:
        out.append({"expect_id": eid, "expect_label": labels.get(eid),
                    "why": "没有事实卡（这条预期执行段没落卡）"})
    for f in latest_missing:
        eid = f.get("expect_id")
        detail = (f.get("observed") or f.get("note") or "").strip()
        out.append({"expect_id": eid, "expect_label": labels.get(eid),
                    "fact_id": f.get("id"),
                    "why": "missing: " + (detail or "执行者标记为没验到")})
    return out


def need_evidence_audit(coverage: dict) -> list:
    """历史审计视图：**全量** missing 卡（含已被同预期新卡取代的旧卡）。

    只给「缺口不洗白」的可见性，**不参与** ok / 封包门 / 判定校验：
    已被新卡取代的旧卡标 `superseded=True`，判官与执行者都能看到「曾经没验到过」。
    """
    cov = coverage or {}
    labels = cov.get("labels") or {}
    latest_missing = cov.get("latest_missing")
    if latest_missing is None:
        latest_missing = cov.get("missing_facts") or []
    latest_ids = {int(f["id"]) for f in latest_missing if f.get("id") is not None}
    latest_of = cov.get("latest_ids") or {}
    out = []
    for f in cov.get("missing_facts") or []:
        fid = f.get("id")
        eid = f.get("expect_id")
        detail = (f.get("observed") or f.get("note") or "").strip()
        _cur = latest_of.get(eid)
        if _cur is None:
            _cur = latest_of.get(str(eid))
        out.append({"expect_id": eid, "expect_label": labels.get(eid),
                    "fact_id": fid,
                    "superseded": int(fid) not in latest_ids,
                    "latest_fact_id": _cur,
                    "why": "missing: " + (detail or "执行者标记为没验到")})
    return out
