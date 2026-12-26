"""session：测试会话生命周期。开会话后，observe/act/read 自动把每次调用
作为事件写入当前会话；AI 只需在断言时记 finding、结束时 finish。

用法：
  python session.py start --title "日历新建课程表" --input "用户口述的用例原文..."
  python session.py finding --status PASS --event-id <ID> --expect "出现新建成功toast" --actual "OCR读到'创建成功'"
  python session.py finish --status PASS --summary "3/4 PASS，1 BLOCKED(无图库权限)"
  python session.py list
  python session.py current
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from pathlib import Path

from common import (ExpectationParseError, case_expectations, emit, find_case_file_by_ref,
                    knowledge_hint, knowledge_hint_key, match_expect_id, resolve_case_stem,
                    steps_hint)
import sqlite3
from db import (  # noqa: I001
    DB_FILE, INTERIM, STATUSES, SessionDB, current_session,
    drop_pointer_value, get_db,
    run_dir_missing, run_dir_path, set_current,
)
from runtime import (
    CASES_DIR, STORAGE_DIR, current_record_dir,
    detect_shell, new_record_dir, require_writable_storage,
)
from video_recording import start_video_recording, stop_video_recording

# 只有这几条不写盘。其余一律进门先实测 storage 可写性 ——
# 否则报错点会漂到后面某个不相干的调用上，根本看不出是 storage 的问题。
_READ_ONLY_CMDS = frozenset({"list", "current", "stats", "report", "facts"})

# Windows 控制台默认 GBK，中文/特殊符号会炸 → 全部 CLI 输出强制 UTF-8
try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


def maybe_file(v: str) -> str:
    """`@路径` → 读 UTF-8 文件内容作为值。

    中文长文本直接放命令行参数，在部分终端/管道里会被 GBK 双重解码
    （旧 skill 的 GBK 事故同族）；用例口述这种长文本一律建议走 @文件。
    """
    if v and v.startswith("@"):
        return Path(v[1:]).read_text(encoding="utf-8")
    return v


# 「弹窗标题」类 rid：出现即说明某个弹层打开了，是最可靠的页内落点。
#
# 2026-10-28 实测为什么需要它：
#   开「上课时间」弹窗后，sig 新增里有 content/parentPanel/customPanel/...
#   还有 button1（确定）。按字母序取第一个 rid 会拿到 `rid=button1` ——
#   而**几乎每个弹窗都有 button1**。下次执行时只要屏幕上还有任意 button1，
#   校验就误判成"弹窗开了"，然后点下一步全错。
#
#   同一轮里三个弹窗的独特标题 rid 分别是不 npTitle / dialog_title / alertTitle，
#   所以按优先级挑，挑到哪个都能唯一指认"哪个弹窗开了"。
_MODAL_TITLE_RIDS = (
    "npTitle", "dialog_title", "alertTitle", "title_template",
    "curriculum_guide_title",
)

# 「通用节点」rid：几个弹窗/页面都有的容器和按钮。
#
# 它们**不能当锚点**（点了不知道点的是哪个控件），
# 也**不能当落点**（屏幕上有它不代表到了目标页面）。
#
# 2026-10-29 实测教训：这轮导出的 17 步里有
#   via: rid=android:id/button1   （确定）
#   via: rid=android:id/button2   （取消）
#   expect: rid=contentPanel / rid=action_bar_root
# 全是通用节点 —— 下次执行时第一步就会误判。
_GENERIC_RIDS = {
    "content", "parentPanel", "customPanel", "custom", "divider",
    "buttonPanel", "button_divider", "button1", "button2", "button3",
    "empty", "topPanel", "action_bar_root", "contentPanel", "custom",
    "alertTitle", "title_template", "android:id/button1",
    "android:id/button2", "android:id/button3", "android:id/content",
}


_OPEN_CLOSE = {"(": ")", "[": "]", "{": "}", "（": "）", "【": "】"}
# 括号里出现这些 = 坐标/位置描述，整条不可执行。
# `\d,\d` 是裸坐标：AI 常直接写 `text=关闭(193,718)` / `rid=xx (952,732)`，
# 前面不带 x=/y= —— 这种换个分辨率就废，必须拒。
_BAD_IN_BRACKET = re.compile(
    r"[xXyY]\s*=\s*-?\d|第\s*\d+\s*[节格行列]|[×x]\s*\d+|\d\s*,\s*\d")


def _strip_brackets(via: str) -> str | None:
    """去掉 via 里的括号注释；括号里是坐标/位置描述则返回 None（整条不可执行）。

    ★ 为什么是「先看括号里是什么」而不是「有括号就拒」（2026-11-17 改）：

    AI 很爱在锚点后面加一句人类注释 —— `rid=themeLayout(text=主题)`、
    `text=设置(hotseat)`。括号里是**正常的文字补充**，锚点本身完全可执行。
    原来一刀切全拒，实测全库 5940 次 tap 里有 1591 次（26%）因此进不了 yaml，
    是所有过滤器里最大的一块。后果很具体：`长按图标_117` 的 start_from 从
    「桌面」退到了「主题预览页」——「桌面 → 设置 → 主题」三步全被丢掉，
    剩下的两步都是页内动作，下次照它走第一步就得自己先摸到主题预览页。

    真正该拒的只有括号里写坐标/位置的那种：
        `弹框外空白（x=300,y=1700）`、`日列选中行上一格 (-1)×22`
    这类换个机型就废，且多半要 AI 现场判断。
    """
    out: list[str] = []
    i = 0
    while i < len(via):
        close = _OPEN_CLOSE.get(via[i])
        if close is None:
            out.append(via[i])
            i += 1
            continue
        j = via.find(close, i + 1)
        if j < 0:
            return None                  # 括号不配对，说不清是什么
        if _BAD_IN_BRACKET.search(via[i + 1:j]):
            return None
        i = j + 1
    return "".join(out)


def _anchors_of(via: str) -> list[str] | None:
    """把 via 拆成可执行的锚点列表；不可执行返回 None。

    可执行 = 纯 `key=value`，多个用逗号/空格分隔，每个值都非空。

    ⚠️ 三类必须拒掉（都是实测踩过的）：
      ① **坐标/位置混入**：`rid=cv_empty_content 第1节 周一格`
         —— rid 有 14 个同名的格子，光凭 rid 不知道点哪个。
         括号里的坐标（`弹框外空白（x=300,y=1700）`）同样拒，见 `_strip_brackets`。
      ② **通用 rid**：`rid=android:id/button1`
         —— 每个弹窗都有，点它等于瞎点。
      ③ **空值 / 非 kv**：`rid=`、`返回`
    """
    if not via:
        return None
    via = _strip_brackets(via)
    if not via:
        return None
    parts = [p for p in re.split(r"[,\s]+", via.strip()) if p]
    if not parts:
        return None
    for p in parts:
        if "=" not in p:
            return None                      # 有人话
        key, _, val = p.partition("=")
        key = key.strip().lower()
        val = val.strip()
        if not key or not val:
            return None                      # `x=` 空值
        if key in ("t", "c"):
            return None                      # 文本/坐标锚点，不稳
        # 值里还有非 ASCII 且不是 rid/desc 常见字符 → 多半混了中文描述
        if key in ("rid", "desc", "id") and any(
                "\u4e00" <= ch <= "\u9fff" for ch in val):
            return None
        # ③ 通用 rid
        if key == "rid" and val in _GENERIC_RIDS:
            return None
        if key == "rid" and val.split("/")[-1] in _GENERIC_RIDS:
            return None
    return parts


def _pick_landing(new_nodes: set[str]) -> str | None:
    """从「点击后新增的节点」里挑一个最可靠的当落点。

    优先级：
      ① 弹窗标题类 rid（npTitle / dialog_title / alertTitle ...）—— 唯一指认某个弹层
      ② 普通 rid（排除 _GENERIC_RIDS 那批通用容器）
      ③ desc
      （text 一律不选：改个文案就废）

    返回形如 `rid=npTitle`，挑不出就 None。
    """
    rids = [str(n) for n in new_nodes if str(n).startswith("rid=")]
    # ① 弹窗标题
    for want in _MODAL_TITLE_RIDS:
        for r in rids:
            if r[4:] == want:
                return r
    # ② 普通 rid：排除"几乎每个页面都有"的通用容器
    specific = sorted(
        r for r in rids
        if r[4:] not in _GENERIC_RIDS
        and r[4:].split("/")[-1] not in _GENERIC_RIDS)
    if specific:
        return specific[0]
    # ③ desc
    descs = sorted(str(n) for n in new_nodes if str(n).startswith("desc="))
    return descs[0] if descs else None


def _case_stem_of(row: dict) -> str | None:
    """一条会话记录对应的用例 md 文件名；对不上返回 None。"""
    return resolve_case_stem(row.get("package") or "", row.get("title"),
                             row.get("user_input"))


def _resolve_expect_id(db, session_id: int, expect_text: str,
                        explicit: int | None = None,
                        explicit_label: str | None = None) -> tuple[int | None, str | None]:
    """把一条断言的 `expect` 对到用例原文的**第几条预期**（expect_id, expect_label）。

    ## 为什么要自动反推

    `expect_id` 如果是纯可选参数，实际没人传 —— AI 记断言时想的是"把看到
    的写下来"，不会先去数第几条。结果字段永远 NULL，跨轮比对仍然做不了。
    所以这里**从会话原文反推**：`sessions.user_input` 存着用例 md 全文
    （`start --case 176` 时写入），解析出预期清单，再拿这条 expect 去对。

    对不上就返回 `(None, None)`，字段留空 —— 不猜、不硬塞一个编号
    （塞错会让"预期3 抖动"这种查询出现假阳性，比没有更糟）。

    显式传了 `explicit` 就优先用它（AI 自己想写时仍可覆盖）。
    """
    if explicit is not None:
        return explicit, (explicit_label or str(explicit))
    try:
        row = db.get_session(session_id) or {}
    except Exception:  # noqa: BLE001
        return None, None
    exps = case_expectations(row.get("user_input"))
    hit = match_expect_id(exps, expect_text)
    if not hit:
        return None, None
    return hit["id"], hit["label"]


# ★ A3-#6 修（2026-12-25）：支持「无崩溃/ANR」「无崩溃、无ANR」这类并列 ——
#   原来否定短语只吃掉「无崩溃」，剩下的「/ANR」再被肯定短语命中 → 误报
#   （#967/#971 finish 被拒）。否定词后允许分隔符（/ 、 ， 和与及或）链式
#   吞掉后续同义词，整串一并视为否定表述。
_CRASH_NEG_RE = re.compile(
    r"(?:无|没有|未(?:发生|见|出现|检测到|捕获|曾)|不存在|不再)[^\n。；;，,]{0,6}?"
    r"(?:崩溃|闪退|crash|anr|fatal)"
    r"(?:\s*[/、,，和与及或]\s*(?:无|没有|未)?\s*(?:崩溃|闪退|crash|anr|fatal))*",
    re.IGNORECASE)
_CRASH_ZERO_RE = re.compile(
    r"crash[_ ]?events?\s*[=:：为]*\s*0"
    r"|(?:no|zero|0)\s*(?:crashes|crash|anrs?)\b"
    r"|0\s*(?:个|条|次)\s*(?:崩溃|crash|anr)",
    re.IGNORECASE)
_CRASH_POS_RE = re.compile(r"崩溃|闪退|crash|anr|fatal\s+exception", re.IGNORECASE)


def _parse_handle(raw) -> tuple[int | None, str | None]:
    """handle 收 `N` 或 `N:owner_token`（start 返回的 handle 字段原样），
    返回 (sid, token)。解析不出 sid 时返回 (None, ...)。"""
    text = str(raw).strip()
    tok = None
    if ":" in text:
        head, _, tail = text.partition(":")
        text, tok = head.strip(), (tail.strip() or None)
    text = text.lstrip("#")
    return (int(text) if text.isdigit() else None), tok


def _sid_or_exit(db, args, *, empty_hint: str = "") -> int:
    """会话号来源：`--id` 优先，其次当前指针；**指针悬空时自愈 + 诚实报错**。

    为什么要有这个函数（2026-12-10 会话 #15 事故）：当前指针被写成了一个库里
    根本不存在的号（#16），而 check/finding/finish 只判断「有没有号」不判断
    「这个号在不在库里」，于是拿着悬空号往下走 —— check 因为查不到 user_input，
    报出来的是**「这条用例的原文里解析不出预期结果段」**，把人和执行者都带到
    别的方向上去了，第 2 条预期当场勾不上。

    规矩（与 `perm-intent` 分支里 2026-11-27 那条注释同源）：不猜、不静默降级。
    号来路不正时说明白，并顺手把按值匹配的悬空指针抹掉（`drop_pointer_value`），
    免得下一次调用继续踩；活会话的指针（值不同）一份都不碰。
    """
    raw = getattr(args, "id", None)
    sid, src = raw, ("id" if raw else None)
    if not sid:
        # ★ B1 修（2026-12-25，多设备实测）：handle 里本来就带精确 sid，
        #   --id 未显式给出时直接用 handle 的 sid，不再读指针文件 ——
        #   原来多设备下指针有多份、拒绝猜测，逼执行者 --id 和 --handle
        #   双传（同一个身份写两遍）。handle 是更强的身份凭证（属主
        #   token 校验在下面照跑），直接采用即可；指针只作最后兜底。
        h0 = getattr(args, "handle", None)
        if h0 is not None:
            sid = _parse_handle(h0)[0]
            if sid:
                src = "handle"
    if not sid:
        sid = current_session()
        if sid:
            src = "pointer"
    if not sid:
        raise SystemExit(empty_hint or
                         "没有进行中的会话，先 session.py start（或用 --id 指定）")
    _row = db.get_session_row(sid)  # 属主校验要 owner_token：走轻量原始行
    if _row is None:
        if src != "pointer":
            raise SystemExit(
                f"会话 #{sid} 在库里不存在（{'--id' if src == 'id' else '--handle'} "
                "给错了？）—— 看有哪些：session.py list")
        n = drop_pointer_value(sid)
        raise SystemExit(
            f"当前会话指针悬空：指针里写着 #{sid}，但库里没有这条会话"
            f"（已按值抹掉 {n} 份指针文件）\n"
            "  这条命令没有判定对象，不猜、不降级：先 session.py list 确认在跑的是哪条，"
            "再给本命令加 --id <真实会话id>；\n"
            "  上一条用例已经收尾的话，正常路径是重新 session.py start。")
    # ★ 指针指向一条**已收尾**的会话，和指向一个不存在的号是同一类事故
    #   （2026-12-10 现场：库里 17 号是 diag 会话，11:44 就 BLOCKED 收尾了，
    #    机器级指针却还写着 17 —— 下一条不带 --id 的 check 会把结论记到它头上，
    #    报出来的还是那句「解析不出预期结果段」，因为 17 号根本没传过 --case）。
    #   只管指针送来的号：人用 --id 显式点名一条已收尾会话（补记、改判）照旧放行。
    if src == "pointer" and str(_row.get("status")) != "running":
        _n = drop_pointer_value(sid)
        raise SystemExit(
            "当前会话指针指向 #%s，可它已经收尾了（status=%s，标题「%s」）——"
            "已按值抹掉 %d 份指针文件。\n"
            "  收尾过的会话不是判定对象：不猜、也不往里写。"
            "先 session.py list 看谁还在跑；\n"
            "  上一条用例确实结束了，正路是重新 session.py start。"
            % (sid, _row.get("status"), _row.get("title") or "", _n))
    # ★ B1：handle 送来的号指向已收尾会话 = 句柄失效（与设备调用侧
    #   handle_rejected 同语义）：拒绝写入，但不动任何指针文件。
    if src == "handle" and str(_row.get("status")) != "running":
        raise SystemExit(
            "会话 #%s 已不在运行中（status=%s，finished_at=%s）—— 句柄失效，"
            "拒绝写入。\n"
            "  收尾过的会话不能再补判定；这条用例该重新 start。\n"
            "  停手，把本条报错原样报回主 Agent。"
            % (sid, _row.get("status"), _row.get("finished_at")))
    h = getattr(args, "handle", None)
    h_sid, h_tok = (None, None) if h is None else _parse_handle(h)
    if h is not None:
        if h_sid is None:
            raise SystemExit(
                f"--handle「{h}」格式不对：应为 start 返回的 handle 字段原样"
                "（`sid` 或 `sid:owner_token`）")
        if h_sid != int(sid):
            raise SystemExit(
                f"--handle {h_sid} 与本次要写入的会话 #{sid} 不是同一条 —— 拒绝。\n"
                "  句柄是这条用例的排队号，记录只能落在它自己的会话里。\n"
                f"  确认一下：#{h_sid} 还在跑吗？它已 finish 的话指针已清，"
                "说明这条用例该重新 start；\n"
                "  句柄拿错了就先 session.py list 看清楚再动。")
    # ★ A1 会话属主校验（2026-12-24 #983 双写事故）：带 owner_token 的会话，
    #   finding/check/findings-batch/finish 必须携带匹配的 `--handle sid:token`。
    #   token 只在 start 的 stdout 出现过 —— 主 Agent 从库/队列只知道 sid，
    #   "派第二个执行者接管同一会话"的路在这里第二次被堵（设备调用侧见
    #   common._set_handle_env）。主 Agent 的清理路径 reap/abandon 不走本函数，
    #   不需要 token，与 persona「结论只有执行者能写」一致。
    want = _row.get("owner_token") if _row else None
    if want and h_tok != want:
        raise SystemExit(
            f"会话 #{sid} 开了属主校验：本命令必须带它自己 start 返回的 "
            f"--handle（形如 {sid}:owner_token）。"
            f"{'没带 --handle' if h is None else '--handle 的 token 不匹配'} → 拒绝写入。\n"
            "  token 只出现在开启这条会话那次 start 的输出里；你不是这条会话的"
            "执行者就不要接管它 —— 停手，把本条报错原样报回主 Agent。\n"
            "  主 Agent 清理死会话走 reap / abandon（不需要 token）。")
    return sid


def _summary_crash_hit(summary: str):
    """summary 剥离否定式后仍含崩溃词 → 返回命中摘录；否则 None。"""
    s = _CRASH_NEG_RE.sub("", summary or "")
    s = _CRASH_ZERO_RE.sub("", s)
    m = _CRASH_POS_RE.search(s)
    if not m:
        return None
    a = max(0, m.start() - 24)
    return (summary or "")[a:m.end() + 24].replace("\n", " ")


def _checklist(db, session_id: int) -> list[dict]:
    """用例的预期清单 × 本会话已记的结论 —— 这就是 checklist。

    ★ 不另建表：清单就是 `sessions.user_input` 里那段「预期结果」，
    用 `common.case_expectations` 拆条（复合预期按 `；` / `。` 拆开）；
    「勾没勾」就等于「findings 里有没有 expect_id 指向它」。清单随 case 走，
    不随会话走 —— 所以不需要额外的存储，也不需要迁移。

    返回 `[{id, label, text, status, finding_id, actual}]`，按用例原文顺序。
    原文里解析不出预期段时返回 `[]`（调用方按「无可对账清单」处理）。
    """
    row = db.get_session(session_id) or {}
    # strict：解析抛错要抛出来（清单 #27），不能和「没有预期段」都变成空清单、
    # 让 finish 的对账整条跳过。
    exps = case_expectations(row.get("user_input"), strict=True)
    if not exps:
        return []
    hits = {f.get("expect_id"): f for f in db.findings_of(session_id)
            if f.get("expect_id")}
    out: list[dict] = []
    for exp in exps:
        finding = hits.get(exp["id"]) or {}
        out.append({"id": exp["id"], "label": exp["label"], "text": exp["text"],
                    "status": finding.get("status"),
                    "finding_id": finding.get("id"),
                    "actual": finding.get("actual") or ""})
    return out


def _pending(items: list[dict]) -> list[dict]:
    """还没记结论的预期（没有对应 finding）—— 就是「没勾的项」。"""
    return [it for it in items if not it.get("status")]


# ══════════════════════════════════════════════════════════════════
# 执行/判定两段式（2026-12-25 用户提案）
#
# 执行段只落「事实卡」（facts 表），不下结论；finish --status PASS 时把
# 清单 + 事实卡 + 证据路径封成判定包（judge_pack.json）并进入判定段；
# 同一 Agent 第二阶段只读事实包逐条判，finish --judge 落终态。
#
# 为什么单独一组函数而不是散在 finish 分支里：facts / check / report /
# finish 四处都要同一套「阶段判断 + 覆盖缺口翻译 + 打包落盘」，
# 抄四份必然漂移（插件一致性测试正是抓"同一纪律写两处"）。
# ══════════════════════════════════════════════════════════════════

def _facts_stage(db, sid: int) -> str:
    """当前阶段（execute / judge）。老库读不到 → 按 execute（与 db 同口径）。"""
    try:
        return db.get_session_stage(sid)
    except Exception:  # noqa: BLE001  阶段读不到不该挡住写出事实卡
        return "execute"


def _judge_only_reject(db, sid: int, cmd: str) -> None:
    """判定段拒绝写操作（facts / check）。**只拒写，读照旧放行**。"""
    if _facts_stage(db, sid) != "judge":
        return
    from judge_prompt import judge_stage_hint
    raise SystemExit(
        f"会话 #{sid} 已在**判定段**：事实包已封，拒绝 {cmd}（只读不操作）。\n"
        + judge_stage_hint(sid))


def _facts_evidence(db, sid: int, facts: list) -> dict:
    """{event_id: {evidence, seq, kind}} —— 判定包里每条事实卡的可追证据路径。

    只查事实卡真正引用的那几个事件；不把整条事件流拖进来。
    """
    want = {f.get("event_id") for f in facts if f.get("event_id") is not None}
    if not want:
        return {}
    out = {}
    for ev in db.list_events(sid):
        if ev.get("id") in want:
            out[ev["id"]] = {"evidence": ev.get("evidence"),
                             "seq": ev.get("seq"), "kind": ev.get("kind"),
                             "tool": ev.get("tool")}
    return out


def _judge_pack_path(row: dict, sid: int) -> Path:
    """判定包落盘位置：与该会话现有 run 目录一致；没有就退到会话目录。"""
    run_id = (row or {}).get("run_id")
    if run_id and not run_dir_missing(run_id):
        _rd = run_dir_path(run_id)
        if _rd is not None:
            return Path(_rd) / "judge_pack.json"
    return STORAGE_DIR / "sessions" / str(sid) / "judge_pack.json"


def _write_judge_pack(pack: dict, path: Path) -> str:
    """判定包落盘（compact JSON，UTF-8）。落盘失败不阻断（返回错误串，
    调用方放进 self_check）—— 判定包里已有内联副本，文件只是第二份账。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(pack, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return ""
    except OSError as exc:
        return f"判定包落盘失败（内联副本仍可用）：{exc}"


def _draft_of(db, sid: int) -> dict:
    """本轮执行段草稿：{expect_id: {"status": "PASS|FAIL|BLOCKED|ERROR|?", "finding_id": int}}。

    同一预期多条 finding 时后写的覆盖先写的（与清单对账 `_checklist` 同口径）。
    草稿只给状态与 id，**不取 actual/note 当回显**（判定段以事实卡为准）。
    """
    out: dict = {}
    for f in db.findings_of(sid):
        eid = f.get("expect_id")
        if eid is None:
            continue
        if (f.get("verdict_source") or "agent") in ("judge", "auto"):
            # 判官/自动收尾写的结论不是「执行段草稿」—— 草稿只看执行段 check 的。
            continue
        out[int(eid)] = {"status": f.get("status") or "?",
                         "finding_id": f.get("finding_id", f.get("id"))}
    return out


def _coverage_struct(cov) -> dict:
    """覆盖摘要（响应/判定包/报告共用）：ok / missing_items / missing_fact_ids。

    **ok 与 db.coverage_of().ok、封包预检 _coverage_blockers 同口径**（OBS-01
    统一）：清单为空 → True；否则「每条预期都有卡 + 每条预期的最新一张卡
    missing=0」才 ok=True。历史 missing 卡（已被同预期新卡取代）不再把 ok 拉成
    False —— 补卡后执行者看到 ok=True 就能直接封包。

    历史缺口不洗白：全量 missing 卡（含已被取代的旧卡）照样列在
    missing_facts（报告/判定包用）、missing_fact_ids（本结构只列**最新卡**
    里 missing 的 id）与 missing_facts_total 里；need_evidence 只报当前缺口，
    历史审计视图见 judge_prompt.need_evidence_audit。

    旧键 missing_facts 保留（下游/旧测试读它）。
    """
    cov = cov or {}
    missing_facts = cov.get("missing_facts") or []
    latest_missing = cov.get("latest_missing")
    if latest_missing is None:
        latest_missing = missing_facts
    missing_items = cov.get("missing_items") or []
    if "ok" in cov:
        ok = bool(cov.get("ok"))
    else:  # 兜底：调用方只给了半截 dict 时按最新卡口径现算
        ok = not missing_items and not latest_missing
    return {
        "ok": ok,
        "must": cov.get("must", 0),
        "covered": cov.get("covered", 0),
        "missing_items": missing_items,
        "missing_fact_ids": [int(f["id"]) for f in latest_missing if f.get("id") is not None],
        "latest_ids": cov.get("latest_ids", {}),
        "total": cov.get("total", 0),
        "missing_count": len(latest_missing),
        "missing_facts_total": len(missing_facts),
    }


def _latest_fact_ids(facts: list) -> dict[int, int]:
    """{expect_id: 最新一张事实卡的 id}（facts 按 id 升序 → 后写的覆盖先写的）。

    C-1 口径：同一预期多张卡时判定/覆盖只看**最新**那张；旧卡留在库里可追溯、
    也全量列在 coverage.missing_facts 里（缺口不洗白）。
    """
    out: dict[int, int] = {}
    for f in facts or []:
        try:
            out[int(f["expect_id"])] = int(f["id"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _facts_pack_sha(facts: list) -> str:
    """事实包指纹（C-2 合并铁律的对照键）：facts 按 id 排，取结构性字段的 sha256。

    只看 id/expect_id/missing/observed/point/event_id —— 不看 note/created_at
    （备注改了不算「新事实」；新落一张卡/改了 observed/missing 才算）。
    """
    import hashlib
    rows = [[int(f.get("id") or 0), int(f.get("expect_id") or 0),
             int(f.get("missing") or 0), f.get("observed") or "",
             f.get("point") or "", f.get("event_id")]
            for f in sorted(facts or [], key=lambda x: int(x.get("id") or 0))]
    return hashlib.sha256(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _auto_merge_reject(db, sid: int, facts: list, verdicts: dict) -> str:
    """C-2 合并铁律：上一轮走过 auto 旁路 → 本轮判官打回后同包同结论不许再落。

    返回拒绝文案（空串 = 放行，正常落终态）。判据只是「事实包指纹相同 + 逐条
    结论逐条相同」——不问为什么判成这样（不做语义判断）。
    """
    try:
        ctx = _reversal_context(db, sid)
    except Exception:  # noqa: BLE001  历史查不到不挡本轮终态
        return ""
    pa = (ctx or {}).get("prev_auto")
    if not pa:
        return ""
    if not pa.get("pack_sha"):
        # 旧版 auto 终态（早于 auto_snapshot 表）：只知「上一次是 auto 旁路」，
        # 没有包指纹 → 只要上次是 auto 就不许用「判官封包」打同一张脸（保守左倾）。
        return ("上一轮（会话#%s）是 auto 旁路落终态（不带 --judge 的自动收尾）；"
                "本轮已改走判官封包，同一用例上一轮的自动结论不能再原样落一遍 —— "
                "请修正逐条结论或 finish --back 补卡。" % (ctx or {}).get("prev_id"))
    if pa.get("pack_sha") != _facts_pack_sha(facts):
        return ""       # 包变了（补卡/改 observed）→ 新证据，允许重新判
    _now = {str(k): str(v.get("v") or "") for k, v in (verdicts or {}).items()}
    _old = pa.get("verdicts") or {}
    _same = bool(_old) and all(_old.get(str(k)) == _now.get(str(k)) for k in _now)         and set(_old) == set(_now)
    if _same:
        return ("上一轮（会话#%s）auto 旁路时，同一份事实包里逐条结论就是 %s；"
                "本轮判官打回后原样再判成一样 —— 合并铁律：打回要有改判，"
                "不能同包同结论。（走了判官通道的终态必须与自动收尾的结论可区分）"
                % ((ctx or {}).get("prev_id"), _old))
    return ""


def _coverage_blockers(cov) -> list[str]:
    """覆盖缺口翻成「拦 PASS」的人话（封包预检 / 判官 PASS 预检共用**这一处**）。

    只按结构性事实（哪条没卡、哪张卡 missing=1），不做任何语义判断。
    返回空列表 = 覆盖齐全。
    """
    cov = cov or {}
    labels = cov.get("labels") or {}
    out = []
    for eid in cov.get("missing_items") or []:
        out.append("预期%s 没有事实卡" % (labels.get(eid) or eid))
    for f in cov.get("latest_missing", cov.get("missing_facts")) or []:
        eid = f.get("expect_id")
        detail = (f.get("observed") or f.get("note") or "").strip()
        out.append("预期%s 的卡#%s 标了没验到%s"
                   % ("%s" % (labels.get(eid) or eid), f.get("id"),
                      ("（%s）" % detail) if detail else ""))
    return out


def _judge_items_view(db, sid: int, items: list) -> list[dict]:
    """判定段返回的逐条视图：清单每条 + 草稿状态 + 本条事实卡（精简）。"""
    facts = db.facts_of(sid)
    draft = _draft_of(db, sid)
    _latest = _latest_fact_ids(facts)
    _ev = _facts_evidence(db, sid, facts)
    view = []
    for it in (items or []):
        eid = int(it["id"])
        _own = [f for f in facts if int(f.get("expect_id") or 0) == eid]
        fs = [{"fid": f["id"], "id": f["id"], "point": f.get("point") or "",
               "observed": f.get("observed") or "",
               "missing": int(f.get("missing") or 0),
               "ev": f.get("evidence_kind") or "",
               "evidence": (_ev.get(f.get("event_id")) or {}).get("evidence") or "",
               "latest": int(f["id"]) == _latest.get(eid)}
              for f in _own]
        view.append({"id": eid, "label": it.get("label") or "",
                     "text": it.get("text") or it.get("expect") or "",
                     "draft": draft.get(eid, {}).get("status", ""),
                     "latest_fact_id": _latest.get(eid),
                     "facts": fs})
    return view


def _auto_judge(db, sid: int, args, summary: str, items: list) -> bool:
    """判定段里**不带 --judge** 的 finish（2026-12-26 C-2 改口径：统一封包）。

    背景：执行段 `finish --status PASS` 封包进判定段后，执行者忘了写逐条判定
    就直接 finish；旧实现按执行段草稿自动派生 —— 草稿全 PASS 时自动落 PASS，
    等于绕过判定段（AC-01 第 1 条）。现在（C-2）：

      · **任何申报**（含 PASS、含不给 --status）→ **一律拒收（rc=3）**：
        不落终态、判定段保持。判 PASS 只能靠 `finish --judge` 逐条 JSON；
        验不了就 `finish --back` 回执行段，改判 BLOCKED（带 why）+补卡后
        `finish --status PASS` 封包，再 `finish --judge --verdicts '{...,"v":"BLOCKED"}'`
        落 BLOCKED。**不再有「不打判官章的自动收尾」这条旁路**
        （旧 verdict_source=auto 旁路：同一份事实包在两条路里各自算结论，
        终态到底是谁下的靠猜 —— 统一成一条路，账能对上）。
      · 覆盖全绿也一样拒：没有逐条判官结论就绝不落 PASS。

    返回 True 表示已落终态并 emit，调用方 return（现在恒为 False）。
    """
    from judge_prompt import need_evidence, need_evidence_audit
    row = db.get_session(sid) or {}
    _facts = db.facts_of(sid)
    _cov = db.coverage_of(sid, items or None)
    _cov_struct = _coverage_struct(_cov)
    _gaps = need_evidence(_cov)
    # OBS-01：need_evidence 只列**当前缺口**（最新卡口径，与 coverage.ok /
    #   封包门同源）；历史 missing 卡（已被新卡取代）另给审计视图，不混在缺口里。
    _audit = need_evidence_audit(_cov)
    _declared = args.status or "（未给）"
    _pack_path = str(_judge_pack_path(row, sid))
    emit(False, {
        "ok": False, "rejected": True, "session_id": sid,
        "stage": "judge", "sealed": True, "status": "running",
        "auto": False, "declared": _declared,
        "error": ("会话已在判定段（事实包已封）：不带 --judge 的 finish 一律不落终态"
                  "（申报 %s 也一样）。判 PASS 只能显式 `finish --judge` 逐条提交结论。"
                  % _declared),
        "judge_pack_path": _pack_path,
        "coverage": _cov_struct, "need_evidence": _gaps,
        "need_evidence_audit": _audit,
        "options": [
            "① `session.py finish --judge --verdicts '<逐条 JSON>' --status <PASS|FAIL|BLOCKED>`"
            "（或 --verdict-file <路径>）—— 判定段唯一落终态的正路",
            "② 缺口/要重测 → `session.py finish --back` 回执行段补卡，再 "
            "`finish --status PASS` 重新封包",
            "③ 真验不了/要判 BLOCKED → 同样走 ①（逐条 v=BLOCKED + why），"
            "或 ② 回执行段补 missing 卡后封包再判 BLOCKED",
        ],
        "hint": ("读 judge_pack.json / 封包时返回的 prompt，逐条给结论；"
                 "缺口就先 finish --back 补卡。"),
    })
    sys.exit(3)


def _derive_verdicts(db, sid: int, items: list, raw) -> tuple[dict, list]:
    """判定段提交的结构校验（只看结构，不看语义）。

    入参 raw：逐条结论 dict {expect_id: {"v": "PASS|FAIL|BLOCKED", "facts": [fid...],
    "why": "..."}}（已由 `_verdicts_payload` 解析）。返回 `(verdicts, errors)`：
    errors 为空才可落终态；每条 error 是 {expect_id, expect_label, why}，同时就是
    给执行者的 `need_evidence` 形状（可直接照做）。

    规则（计划 §2）：
      · 每条预期都要有结论；v ∈ PASS|FAIL|BLOCKED；
      · PASS：必须引用本条事实卡，且所引卡 missing=0，并且**必须引本条最新卡**
        （latest_fact_id：同一预期多张卡时只看最新那张，旧卡不能拿来判 PASS）；
      · FAIL：必须引用本条事实卡，且带 why（非空）；
      · BLOCKED：带 why；
      · facts 里的 fid 必须确实属于本条预期（跨条引用 = 证据对不上，拒收）。
    """
    facts = db.facts_of(sid)
    by_fid = {int(f["id"]): f for f in facts}
    latest_of = _latest_fact_ids(facts)
    errors: list = []

    def _err(it, why):
        errors.append({"expect_id": int(it["id"]),
                       "expect_label": it.get("label") or "",
                       "why": why})

    if not isinstance(raw, dict):
        return {}, [{"expect_id": None, "expect_label": "",
                     "why": "逐条结论必须是 JSON 对象：{\"<预期id>\": {\"v\":..., \"facts\":[...], \"why\":...}}"}]
    item_ids = [int(it["id"]) for it in (items or [])]
    if not item_ids:
        return {}, [{"expect_id": None, "expect_label": "",
                     "why": "本轮没有可判的预期清单（清单解析失败或旧会话）—— 不能用逐条判定收尾，"
                            "请 finish --back 或 finish --status BLOCKED --summary \"…\""}]
    known = set(item_ids)
    extra = sorted(k for k in raw.keys() if str(k) not in {str(i) for i in known})
    verdicts: dict = {}
    for it in (items or []):
        eid = int(it["id"])
        entry = raw.get(str(eid), raw.get(eid))
        if entry is None:
            _err(it, "缺这条的结论（逐条 JSON 里没有该预期 id）")
            continue
        if not isinstance(entry, dict):
            _err(it, "该条结论必须是对象 {\"v\": ..., \"facts\": [...], \"why\": ...}")
            continue
        v = str(entry.get("v") or entry.get("status") or "").strip().upper()
        if v not in ("PASS", "FAIL", "BLOCKED"):
            _err(it, "v 只能是 PASS|FAIL|BLOCKED（收到 %r）" % (entry.get("v"),))
            continue
        fids_raw = entry.get("facts")
        fid_list: list = []
        if isinstance(fids_raw, (list, tuple)):
            for x in fids_raw:
                try:
                    fid_list.append(int(x))
                except (TypeError, ValueError):
                    _err(it, "facts 里的 %r 不是事实卡 id" % (x,))
        elif fids_raw not in (None, ""):
            _err(it, "facts 必须是事实卡 id 数组，如 [12]")
        why = str(entry.get("why") or "").strip()
        # ── 引用的卡：必须存在、属于本条预期 ──
        own = [by_fid[f] for f in fid_list if f in by_fid
               and int(by_fid[f].get("expect_id") or 0) == eid]
        foreign = [f for f in fid_list if f in by_fid
                   and int(by_fid[f].get("expect_id") or 0) != eid]
        ghost = [f for f in fid_list if f not in by_fid]
        if foreign:
            _err(it, "引用了不属于本预期的事实卡 %s（只能引用本条预期 id=%d 的卡）"
                 % (foreign, eid))
        if ghost:
            _err(it, "引用了不存在的事实卡 %s" % (ghost,))
        if v == "PASS":
            if not own:
                _err(it, "PASS 必须引用本条的事实卡（facts:[fid]），且不能是 missing 卡")
            elif any(int(f.get("missing") or 0) for f in own):
                _missing = [int(f["id"]) for f in own if int(f.get("missing") or 0)]
                _err(it, "PASS 引用了 missing 卡 %s（missing=1 的卡表示没验到，不能判 PASS）"
                     % _missing)
            else:
                # 同一预期多张卡：PASS 必须引**本条最新卡**（latest_fact_id）——
                # 旧卡即使 missing=0 也不能拿来判 PASS（否则新卡已 missing=1 时
                # 用旧卡绕过覆盖闸）。
                _latest_id = latest_of.get(eid)
                if _latest_id is not None and _latest_id not in fid_list:
                    _err(it, "PASS 引用的不是本条最新卡：请引用本条最新卡 #%s"
                         "（旧卡 #%s 已不是最新，不能拿来判 PASS）"
                         % (_latest_id, sorted(int(f["id"]) for f in own)))
        elif v == "FAIL":
            if not own:
                _err(it, "FAIL 必须引用本条的事实卡（facts:[fid]）")
            if not why:
                _err(it, "FAIL 必须带 why（说明事实卡与预期哪里不符）")
        elif v == "BLOCKED":
            if not why:
                _err(it, "BLOCKED 必须带 why（说明为什么没验到 / 验不了）")
        if not errors or errors[-1].get("expect_id") != eid:
            verdicts[eid] = {"v": v, "facts": fid_list, "why": why,
                             "observed": "；".join(
                                 (f.get("observed") or "") for f in own if f.get("observed"))}
    if extra:
        errors.append({"expect_id": None, "expect_label": "",
                       "why": "逐条 JSON 里有清单之外的预期 id：%s（本清单只有 %s）"
                              % (extra, item_ids)})
    return verdicts, errors


def _verdicts_payload(args, summary: str) -> tuple[object, str]:
    """解析逐条结论入参：`--verdicts <json>` / `--verdict-file <路径>`。

    返回 `(raw, err)`；两个都没给 → raw=None。**不再从 --summary 里抠 fenced JSON**
    （那是启发式解析，且手写摘要不采信为判定依据）。
    """
    raw_txt = getattr(args, "verdicts", None)
    vfile = getattr(args, "verdict_file", None)
    if vfile:
        try:
            p = Path(vfile)
            if not p.is_file():
                return None, f"--verdict-file 不存在：{vfile}"
            txt = p.read_text(encoding="utf-8")
        except (OSError, ValueError) as e:
            return None, f"--verdict-file 读不了：{e}"
    else:
        txt = raw_txt
    if txt is None or not str(txt).strip():
        return None, ""
    try:
        return json.loads(txt), ""
    except ValueError as e:
        return None, ("逐条结论不是合法 JSON：%s（入参：--verdicts '<json>' 或 --verdict-file <路径>）" % e)


def _finish_judge(db, sid: int, args, summary: str, items: list) -> None:
    """判定段提交：`finish --judge [--status ...] --verdicts '<逐条JSON>'|--verdict-file <路径>`。

    2026-12-26 B-1 改口径（计划 §2 判定接口契约）：
      1. 会话必须在判定段；
      2. 必须给逐条 JSON（`--verdicts` 或 `--verdict-file`）；校验「缺条 / PASS 引用
         missing 卡或没引卡 / FAIL·BLOCKED 缺 why / 引用别条预期的卡」——**校验不过
         一律拒收（rc=3）**：不落终态、不解封、判定段保持，给逐条 need_evidence；
         执行者按提示 `finish --back` 回执行段补卡，或改判 BLOCKED 带 why 再交；
      3. 校验通过：按条 upsert finding（status=判官的 v，actual=所引卡的 observed 或
         why，verdict_source='judge'）；会话结论由结果**机械派生**（全 PASS→PASS；
         任一 FAIL→FAIL；有 BLOCKED→BLOCKED）；`--status` 只作核对，与派生不符拒收；
         `--summary` 只作判官结论文本，不采信为判定依据（工具会拼上逐条摘录）；
      4. 终态走 `_finalize_and_emit`（停录屏 / 导步骤 / 异常标注 / 翻转说明）。
    """
    from judge_prompt import need_evidence, need_evidence_audit
    row = db.get_session(sid) or {}
    stage = _facts_stage(db, sid)
    across = None          # 结题回显：跨页
    if stage != "judge":
        raise SystemExit(
            f"会话 #{sid} 现在不在判定段（stage={stage}）—— --judge 只能用于已封包的会话。\n"
            "  先 `session.py finish --status PASS` 封包进入判定段，再提交判定。")
    _facts = db.facts_of(sid)
    _cov = db.coverage_of(sid, items or None)
    _cov_struct = _coverage_struct(_cov)
    _gaps = need_evidence(_cov)
    _audit = need_evidence_audit(_cov)

    def _reject(errs: list, why_head: str):
        emit(False, {
            "ok": False, "rejected": True, "session_id": sid,
            "stage": "judge", "sealed": True, "status": "running",
            "error": why_head,
            "need_evidence": errs,
            "need_evidence_audit": _audit,
            "coverage": _cov_struct,
            "judge_pack_path": str(_judge_pack_path(row, sid)),
            "next": ("按 need_evidence 处理：① 缺口/要重测 → `session.py finish --back`"
                     " 解封回执行段补卡后重新 `finish --status PASS` 封包；"
                     "② 结论本身就有 → 补齐 `--verdicts` 再 `finish --judge` 提交。"),
        })
        sys.exit(3)

    if getattr(args, "back", False):
        # 判定段里 `finish --judge --back`：解封回执行段（不落终态）。
        # ★ D：--back 次数预算（MAX_BACKS）：判官反复打回、执行者原地打转
        #   会把会话钉死在判定段空转 —— 超预算不再放行（只能判 BLOCKED 落终态
        #   或报回主 Agent），日志每次留痕。
        _n_back = sum(1 for _ev in db.list_events(sid)
                      if _ev.get("kind") == "judge" and _ev.get("tool") == "session finish --back")
        if _n_back >= MAX_BACKS:
            emit(False, {"ok": False, "rejected": True, "session_id": sid,
                         "stage": "judge", "sealed": True, "status": "running",
                         "error": ("finish --back 已用 %d 次（上限 %d）—— 不再解封。"
                                   % (_n_back, MAX_BACKS)),
                         "judge_pack_path": str(_judge_pack_path(row, sid)),
                         "coverage": _cov_struct, "need_evidence": _gaps,
                         "next": ("逐条判 BLOCKED（带 why）落终态，或把 need_evidence "
                                  "原样报回主 Agent；不要无限打回重测。")})
            sys.exit(3)
        reason = (summary or "").strip() or "判定段 --back 回执行段补卡"
        db.unseal_facts(sid)
        db.set_session_stage(sid, "execute")
        db.log_event(sid, "judge", "session finish --back",
                     "判定段 finish --back → 解除封包回执行段",
                     {"reason": reason, "stage": "execute",
                      "back_n": _n_back + 1,
                      "need_evidence": _gaps})
        emit(True, {"ok": True, "session_id": sid, "stage": "execute",
                    "sealed": False, "status": "running",
                    "back_n": _n_back + 1, "back_left": MAX_BACKS - _n_back - 1,
                    "need_evidence": _gaps, "need_evidence_audit": _audit,
                    "coverage": _cov_struct,
                    "hint": ("已解封回执行段：按 need_evidence 补事实卡 / 重测，"
                             "补齐后用 finish --status PASS 重新封包。")})
        return

    raw, perr = _verdicts_payload(args, summary)
    if perr:
        _reject([{"expect_id": None, "expect_label": "", "why": perr}],
                "逐条结论解析失败，未落终态")
    if raw is None:
        emit(False, {
            "ok": False, "rejected": True, "session_id": sid,
            "stage": "judge", "sealed": True, "status": "running",
            "error": ("判定段落终态必须提交逐条结论：`finish --judge --verdicts '<json>'` "
                      "或 `--verdict-file <路径>`（结构 "
                      "{\"<预期id>\":{\"v\":\"PASS\",\"facts\":[卡id],\"why\":\"…\"}}，"
                      "FAIL 要 facts+why，BLOCKED 要 why）。"),
            "judge_pack_path": str(_judge_pack_path(row, sid)),
            "coverage": _cov_struct,
            "need_evidence": _gaps,
            "need_evidence_audit": _audit,
            "next": ("读 judge_pack.json（或封包时返回的 prompt）逐条判定；"
                     "缺口/要重测 → `session.py finish --back` 回执行段补卡。"),
        })
        sys.exit(3)

    verdicts, errs = _derive_verdicts(db, sid, items, raw)
    if errs:
        _reject(errs, "逐条判定校验不过，未落终态（判定段保持）：")
    # ── 机械派生结论 ──
    _vs = [v["v"] for v in verdicts.values()]
    if any(v == "FAIL" for v in _vs):
        _derived = "FAIL"
    elif any(v != "PASS" for v in _vs) or not _vs:
        _derived = "BLOCKED"
    else:
        _derived = "PASS"
    # ── 覆盖闸（结构性）：判 PASS ⇒ 覆盖必须齐全（每条有卡、最新卡 missing=0）。
    #    缺口还在却交「全 PASS」= 逐条结论与事实包自相矛盾，拒收点名。
    #    判 BLOCKED（带 why）恒可落终态 —— 缺口就是没验到；判 FAIL 看产品缺陷。
    if _derived == "PASS":
        _blk = _coverage_blockers(_cov)
        if _blk:
            _gaps2 = need_evidence(_cov)
            for it in (items or []):
                eid = int(it["id"])
                if eid in _cov.get("missing_items", []) or any(
                        int(f.get("expect_id") or 0) == eid
                        for f in (_cov.get("latest_missing") or _cov.get("missing_facts") or [])):
                    _gaps2.append({"expect_id": eid,
                                   "expect_label": it.get("label") or "",
                                   "why": "覆盖不全（%s）却判了 PASS" % "；".join(_blk)})
            _reject(_gaps2, "覆盖有缺口却逐条判 PASS，拒收（未落终态、判定段保持）：%s"
                    % "；".join(_blk))
    _declared = args.status
    # ── C-2 合并铁律：上一轮 auto 旁路 → 同包同结论不许再落 ──
    _merge_err = _auto_merge_reject(db, sid, _facts, verdicts)
    if _merge_err:
        emit(False, {
            "ok": False, "rejected": True, "session_id": sid,
            "stage": "judge", "sealed": True, "status": "running",
            "error": _merge_err,
            "coverage": _cov_struct, "need_evidence": _gaps,
            "need_evidence_audit": _audit,
            "next": ("改判（有 new 证据就 finish --back 补卡 / 改 observed 再封包），"
                     "或把缺口判 BLOCKED（带 why）落终态。"),
        })
        sys.exit(3)
    if _declared and str(_declared).upper() != _derived:
        emit(False, {
            "ok": False, "rejected": True, "session_id": sid,
            "stage": "judge", "sealed": True, "status": "running",
            "error": ("--status %s 与逐条结论机械派生的 %s 不一致，拒收（未落终态）。"
                      "会话结论只能由逐条结论派生：全 PASS→PASS；任一 FAIL→FAIL；有 BLOCKED→BLOCKED。"
                      % (_declared, _derived)),
            "derived": _derived, "declared": _declared,
            "coverage": _cov_struct, "need_evidence": _gaps,
            "need_evidence_audit": _audit,
            "next": "改成与逐条结论一致的 --status 重交，或修正逐条结论。",
        })
        sys.exit(3)
    # ── 按条 upsert finding（verdict_source=judge 由 db.add_finding 落列）──
    summary_txt = (summary or "").strip()
    _lines = []
    # 只给逐条结论里的**结构与文本**；结论由上面机械派生，不是手写 summary。
    for it in (items or []):
        eid = int(it["id"])
        v = verdicts[eid]
        actual = (v["observed"] or v["why"] or "（判官未写说明）").strip()
        note = ("判定段：" + v["v"] + ("：" + v["why"] if v["why"] else ""))
        db.record_verdict(sid, it.get("finding_id"), eid, v["v"],
                          it.get("expect") or it.get("text") or "",
                          it.get("label") or "", actual, note, "judge")
        _lines.append("预期%s【%s】%s" % (it.get("label") or eid, v["v"],
                                         v["why"] or actual))
    _render = ("判定段逐条结论（%d 条）：\n" % len(_lines)) + "\n".join(_lines)
    final_summary = (summary_txt + "\n\n" if summary_txt else "") + _render
    # ★ D1：判官判出 PASS 同样是「本次 PASS」，翻转标记与【反转说明】必须和
    #   执行段 finish --status PASS 同口径算（原来这里写死 reversal_from=None）。
    _rev_from, final_summary = _compute_reversal(db, sid, _derived,
                                                 final_summary, row)
    try:
        db.finish_session(sid, _derived, final_summary, args.package,
                          reversal_from=_rev_from or None)
    except ValueError as _ve:
        _msg = str(_ve)
        _hint = ""
        if "FAIL requires a FAIL finding" in _msg:
            _hint = ("终态门禁未过：%s\n  判 BLOCKED 永远可用；请核对逐条结论。" % _msg)
        raise SystemExit((_hint if _hint else _msg))
    db.mark_findings_verdict_source(sid, "judge")   # provisional/agent → judge 统一
    # 终态：阶段复位 + 解封事实包（D2 终态清封包，与响应 sealed=false 对齐）
    _reset_warn = _reset_stage_after_terminal(db, sid)
    db.log_event(sid, "judge", "session finish --judge",
                 "判定段落终态：" + _derived,
                 {"status": _derived, "declared": _declared or _derived,
                  "verdicts": {str(k): v["v"] for k, v in verdicts.items()},
                  "need_evidence": _gaps,
                  **({"reversal_from": _rev_from} if _rev_from else {})})
    out = _finalize_and_emit(db, sid, _derived, final_summary,
                             reversal_from=_rev_from or None,
                             ack_crash=bool(getattr(args, "ack_crash", False)),
                             cleanup_warning=_reset_warn or None,
                             extra={"stage": "execute", "sealed": False,
                                    "reversal_from": _rev_from or None,
                                    "status": _derived, "verdict_source": "judge",
                                    "auto": False, "derived": _derived,
                                    "declared": _declared or _derived,
                                    "facts": _facts, "coverage": _cov_struct,
                                    "need_evidence": _gaps,
                                    "need_evidence_audit": _audit,
                                    "verdicts": {str(k): v["v"] for k, v in verdicts.items()},
                                    "judge_pack_path": str(_judge_pack_path(row, sid)),
                                    "hint": ("判定已落终态（verdict_source=judge，逐条结论 %d 条）。"
                                             % len(_vs))})
    return


def _draft_items(db, sid: int) -> list[dict]:
    """本轮草稿逐条状态（只用于摘要文字，不参与校验）：[{"label","status"}]。"""
    try:
        rows = _checklist(db, sid)
    except Exception:  # noqa: BLE001
        rows = []
    try:
        draft = _draft_of(db, sid)
    except Exception:  # noqa: BLE001
        draft = {}
    return [{"label": it.get("label"), "status": it.get("status") or "未勾选",
             "draft": draft.get(int(it["id"]), {}).get("status", "")}
            for it in rows]


def _enter_judge_stage(db, sid: int, row: dict, items: list, *,
                       trigger: str = "session finish") -> dict:
    """封事实包 → 进入判定段（**唯一实现**：finish 执行段封包与
    auto_reap 超时封包共用，盘上同一份 judge_pack.json）。

    返回 {pack, pack_path, pack_err, facts, cov, cov_struct}；写盘失败不抛
    （pack_err 进返回、引导照给）—— 落盘坏了不能让会话卡在 running。
    """
    from judge_prompt import build_pack
    facts = db.facts_of(sid)
    cov = db.coverage_of(sid, items)
    pack_path = _judge_pack_path(row, sid)
    pack = build_pack(row, items, facts, cov,
                      evidence=_facts_evidence(db, sid, facts),
                      pack_path=str(pack_path))
    pack_err = _write_judge_pack(pack, pack_path)
    db.seal_facts(sid)
    db.set_session_stage(sid, "judge")
    db.log_event(sid, "judge", trigger,
                 "finish --status PASS → 封事实包、进入判定段",
                 {"stage": "judge", "facts": len(facts),
                  "pack_path": str(pack_path)})
    return {"pack": pack, "pack_path": str(pack_path), "pack_err": pack_err,
            "facts": facts, "cov": cov, "cov_struct": _coverage_struct(cov),
            "pack_sha": _facts_pack_sha(facts)}


def _finalize_and_emit(db, sid: int, status: str, summary: str, *,
                       reversal_from=None, ack_crash: bool = False,
                       extra: dict = None, cleanup_warning: str = None) -> dict:
    """终态收尾总闸（正常 finish / 判定段三条终态路径共用）—— AC-04 的落点。

    规范化 finish 尾部原代码里的是：`_finalize_tail`（停录屏 / 导 _steps.yaml /
    异常标注 / ack）+ 统计 + self_check + 输出。抽成函数后三条判定段路径
    （`_finish_judge` 判定段 PASS / FAIL / BLOCKED 三条路径）都走同一条路，
    不再出现「判定段落了终态但录屏没停、步骤没导、异常没标」。

    关键顺序沿用原实现（这些注释原来写在 finish 命令体里，搬到这里）：
      · **异常标注必须跑在 export_steps 之前** —— 翻转基准读的是旧 steps.yaml，
        导出会把它覆盖；
      · **停录屏必须在结论落库之后** —— 停止要等 scrcpy 把 MP4 尾写好，
        正常一两秒，scrcpy 卡住时要等到 timeout；放前面，这份等待就白压在
        「把结论存下来」上 —— 关窗/超时/崩溃丢的是结论。
      · `crash_n` 用 `crash_scope_counts` 的真实计数（不得硬编码 0）。

    返回输出 dict（已 emit）。
    """
    row = db.get_session(sid) or {}
    try:
        _cs = db.crash_scope_counts(sid)
    except Exception:  # noqa: BLE001
        _cs = {"target_related": 0, "other": 0, "other_procs": [], "total": 0}
    _tail = _finalize_tail(db, sid, status, _ack_crash=ack_crash)
    crash_n = int(_tail.get("_crash_n") or 0)
    _anom_err = _tail.get("_anom_err") or ""
    _video_result = _tail.get("_video") or {"stopped": False, "reason": "未尝试"}
    _step = _tail.get("_step")
    steps_note = (_step or {}).get("note")
    self_check: list = []
    if cleanup_warning:
        self_check.append(cleanup_warning)
    if _cs.get("other"):
        self_check.append(
            "⚠️ 会话含 %d 个其它进程崩溃（%s）—— 不拖结论，"
            "已进异常标注；summary 记得写一行崩溃事实"
            % (_cs["other"], "、".join(_cs.get("other_procs") or []) or "进程名未记录"))
    if not (row.get("app_version") or "") and row.get("package"):
        self_check.append(
            "⚠️ 本轮 app_version 为空（start 读版本失败且 finish 补读也没成功）"
            "—— 翻转对比时版本变化无法判定，只会标「版本未知」")
    if _anom_err:
        self_check.append(f"⚠️ 异常标注写入失败（不影响结论）：{_anom_err}")
    if _step and not steps_note:
        self_check.append("ℹ️ 步骤未导出（export_steps 未返回原因）")
    elif _step is None:
        self_check.append("ℹ️ 步骤未导出：非 test 会话（diag），跳过步骤导出")
    try:
        stats = db.finding_stats(sid)
    except Exception as _se:  # noqa: BLE001  结论已落库，统计失败不挡收尾
        stats = {"error": str(_se)}
    out = {"ok": True, "session_id": sid, "status": status,
           "crash_events": crash_n, "findings": stats, "self_check": self_check,
           "reversal_from": reversal_from,
           "video_recording": _video_result,
           "hint": (f"本会话有 {crash_n} 个崩溃/ANR 事件："
                    f"被测/关联包 {_cs.get('target_related', 0)} 个（→FAIL），"
                    f"其它进程 {_cs.get('other', 0)} 个（不改结论，已进异常标注）"
                    if crash_n else "无崩溃事件")}
    if steps_note:
        out["steps_exported"] = steps_note
        if steps_note.startswith("assets/"):
            out["steps_note"] = (
                "已把本轮「锚点明确+落点可验」的跳转步骤导出。"
                "下次跑同一条用例，start 的 last_steps 会带上这条参考路线。")
    # ★ 异常标注随收尾回显（旧 finish 输出里就有这个字段，webui/执行者都读它）：
    #   判定段的收尾链也必须给，否则「崩溃事实已被标注」这件事在判定段看不见。
    try:
        out["anomalies"] = db.get_anomalies(sid)
    except Exception:  # noqa: BLE001  读不出来不影响结论
        out["anomalies"] = []
    for k, v in (extra or {}).items():
        if v is None:
            continue
        out[k] = v
    # ★ D2「终态清封包」：所有终态路径（正常 finish / finish --judge / abandon /
    #   reap）都从这里出去 —— 落终态即复位 stage=execute、facts_sealed=0，库与
    #   响应 / facts --list 的 sealed 口径一致。放在 extra 合并之后，保证对外字段
    #   不被 extra 里的旧值盖掉；复位失败只记 self_check，不回滚已落的结论。
    _reset_warn = _reset_stage_after_terminal(db, sid)
    if _reset_warn:
        self_check.append(_reset_warn)
    emit(True, out)
    return out


def _judge_summary(sid: int, coverage: dict, items: list, facts: list) -> str:
    """把覆盖摘要翻成一行给人看的结论（判定段进/出都要带）。"""
    from judge_prompt import need_evidence
    gaps = need_evidence(coverage)
    if not gaps:
        return (f"覆盖齐全：清单 {len(items)} 条 / 事实卡 {len(facts)} 张 / "
                f"缺卡 0 条 / missing 卡 0 张")
    return (f"覆盖有缺口：清单 {len(items)} 条 / 事实卡 {len(facts)} 张 / "
            f"缺口 {len(gaps)} 处 —— "
            + "；".join(f"预期{g.get('expect_label')}(id={g.get('expect_id')})"
                        f" {g.get('why')}" for g in gaps))


# ★ 判定一次定案：判据只有预期原文；三态确定（PASS/FAIL/BLOCKED）；
#   判定发生在 check 当下，判完不再改动。
# check 不做任何语义匹配 —— 判定纪律归 SKILL，工具只留结构性约束：
# 证据绑当帧、两次勾选间要有新动作、finish 按 findings 派生整条结论
# （不改单条判定）、翻转要 --reversal-why。
def _check_gate(db, session_id: int) -> tuple[dict | None, str]:
    """勾选前的两道硬校验，返回 `(当前帧事件, 拒绝原因)`。

    ★ 这里的两个判断都是结构性的，不看语义：

    ① **两次勾选之间必须产生新的带证据帧** —— 否则就是会话末尾连着打勾。
       判据只比 seq：上一条 finding 的证据 seq 必须严格小于本次最新带证据
       事件的 seq。没有证据的 state / logcat / perm-intent 等事件也会递增
       seq，**不算数**（CR-F1：旧版把它们算进 cur_max，导致中间插一条无
       证据事件后，第二次勾选仍绑回同一张旧图）。
    ② **证据只能是当下这一帧** —— 取 seq 最大的带证据事件，参数里**不提供**
       `--event`，所以从设计上就没法回头挑一个「更有利」的旧帧。
    """
    events = db.list_events(session_id)
    if not events:
        return None, ("本会话还没有任何事件 —— 先 observe 或 act 一步，"
                      "勾选必须绑在当下这一帧上")
    by_id = {e.get("id"): e for e in events}
    last_seq = 0
    for finding in db.findings_of(session_id):
        for eid in finding.get("event_ids") or []:
            ev = by_id.get(eid)
            if ev:
                last_seq = max(last_seq, ev.get("seq") or 0)
    # ★ CR-F1：候选只能是「带证据」的事件；无证据事件（state grant/clear、
    #   logcat、perm-intent、只读文本调用）虽然也递增 seq，但留不下可判的帧，
    #   旧版把它们算进 cur_max 后，第二次勾选会绑回第一次那张旧图。
    candidates = [e for e in events if e.get("evidence")]
    if last_seq:
        candidates = [e for e in candidates if (e.get("seq") or 0) > last_seq]
    if not candidates:
        if last_seq:
            return None, (
                "自上一次勾选之后没有产生新的截图/视图树 —— 不能连着打勾。"
                "先做一步（observe 或 act）看到新状态，再勾下一条。"
                "为什么卡这个：会话末尾连着打勾时，人只能凭记忆回填，"
                "证据必然从前面挑，判出来的结论和当帧对不上。")
        return None, ("本会话还没有任何带证据的事件（截图/视图树）—— "
                      "先 observe 或 act 一步；只读文本的调用留不下可判的证据")
    # 取 seq 最大的一张，不依赖 list_events 的返回顺序；id 只作并列兜底。
    frame = max(candidates, key=lambda e: (e.get("seq") or 0, e.get("id") or 0))
    return frame, ""


# ── 翻转检测（FAIL/BLOCKED → PASS）───────────────────────────────────
# 用户规则（2026-12-03）：同用例上次 FAIL、这次要判 PASS，必须让 Agent 当面
# 自检「为什么翻转、这次是真 PASS 还是假 PASS」，并把理由永久留进 finding note。
# 设计取舍：status 仍是四档，不做第五种 WARN —— WARN 是"复核状态"不是测试结论，
# 塞进 status 会让全链都要回答"WARN 算不算通过"。翻转做成 PASS 上的标记。

def _reversal_context(db, session_id: int) -> dict | None:
    """同用例上一次有结论的会话 + 每条预期上次的判定。

    没有上一次返回 None（首次跑，不拦）。**查询本身抛错不能当成「没有上一次」**
    （清单 #26：原来返回 None，翻转闸门在库异常时整个失效）—— 返回带 `error`
    的上下文，闸门据此拒绝 PASS（见 `_reversal_unknown`）。
    """
    try:
        prev = db.previous_case_run(session_id)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}", "prev_id": None,
                "prev_status": None, "prev_version": "", "prev_findings": {}}
    if not prev:
        return None
    fs = {}
    for f in prev.get("findings") or []:
        try:
            fs[int(f["expect_id"])] = f
        except (KeyError, TypeError, ValueError):
            continue
    return {"prev_id": prev["id"], "prev_status": prev.get("status"),
            "prev_version": prev.get("app_version") or "", "prev_findings": fs,
            "prev_summary": str(prev.get("summary") or ""),
            "matched_by": prev.get("matched_by"),
            # C-2：上一次可能有一条 auto 旁路留痕（verdict_source=auto）——
            #   本轮走判官封包时把它当对照：同包同结论就不许落终态。
            "prev_auto": prev.get("prev_auto") or None}


def _compute_reversal(db, sid: int, status: str, summary: str,
                      row: dict | None) -> tuple[str, str]:
    """判 PASS 时算「翻转标记」并把【反转说明】追加进 summary。

    **唯一实现**（D1，2026-12-26）：执行段 `finish --status PASS` 原来在命令体里
    现算现拼，判定段 `finish --judge --status PASS` 走的是另一条路、`reversal_from`
    写死 None —— 判官判出来的 PASS 恰好是 AC-04.2 要求留痕的翻转，却没留痕。
    抽成这个函数给两条路共用。

    返回 `(reversal_from, summary)`：没有翻转返回 `("", summary)`（summary 原样）。
    读库异常（`_reversal_context` 返回带 error 的上下文）时**静默不翻转** ——
    这里是终态路径，不能因为查不到上次结论就抛错把会话卡在 running；执行段的
    「查不到上次结论不许直接 PASS」由 `_reversal_unknown` 在勾选/收尾闸里管。
    """
    if status != "PASS":
        return "", summary
    try:
        rc = _reversal_context(db, sid)
    except Exception:  # noqa: BLE001  终态路径：查不到就当没翻转
        return "", summary
    if not rc or rc.get("error") or rc.get("prev_status") not in ("FAIL", "BLOCKED"):
        return "", summary
    _cur_ver = str((row or {}).get("app_version") or "")
    _prev_ver = str(rc.get("prev_version") or "")
    # 分三档：两边都有且相等=未变；一边空=未知；两边都有且不等=已变（最可疑）。
    if _cur_ver and _prev_ver:
        _vtag = "版本未变" if _cur_ver == _prev_ver else "版本已变"
    else:
        _vtag = "版本未知"
    rev = f"{rc['prev_status']}(#{rc['prev_id']})·{_vtag}"
    summary = (summary + "\n\n【反转说明】本次结论由 %s 翻转为 PASS；"
               "每条翻转预期的自检理由见对应 finding note 的【翻转自检】标记。"
               "请复核这次是真通过还是上次误判。" % rev).strip()
    return rev, summary


def _reset_stage_after_terminal(db, sid: int) -> str:
    """落终态之后复位阶段：解封事实包 + stage=execute（D2，「终态清封包」）。

    响应/`facts --list` 一直报 `sealed:false / stage:execute`，库里却还挂着
    facts_sealed=1 —— 两条路各说一套（AC-01.6 抓到的就是这种不一致）。这里让
    库与对外口径对齐。只在 `_finalize_and_emit` 里调，所以所有终态路径
    （正常 finish / `finish --judge` / abandon / reap）都覆盖到。
    先记 stage 再解封：`unseal_facts` 不抛，`set_session_stage` 抛则整体算失败。

    返回空串=成功；否则返回警告文案（结论已经落库，复位失败不挡收尾）。
    """
    try:
        db.set_session_stage(sid, "execute")
        db.unseal_facts(sid)
    except Exception as e:  # noqa: BLE001  结论已落库，不因复位失败回滚
        return f"⚠️ 终态阶段复位失败（结论已落库，不影响判定）：{e}"
    return ""


def _reversal_unknown(ctx: dict | None, target_status: str, why: str) -> str:
    """查不到上次结论（库异常）时，PASS 没有自检理由就不放行。

    返回拒绝文案；放行返回空串。只管 PASS：FAIL/BLOCKED 不会制造假 PASS，不拦。
    """
    if not ctx or not ctx.get("error") or target_status != "PASS":
        return ""
    if why.strip():
        return ""
    return ("查不到上次结论（%s）——翻转闸门无法确认这条用例上次是不是 FAIL，"
            "不能放行 PASS。\n"
            "  先把这条报错原样报给主 Agent；或确认这是首次跑后用 "
            "--reversal-why \"首次跑，已核对库里没有该用例的历史\" 写明理由。"
            % ctx["error"])


def _case_level_reversal_gate(db, sid: int, status: str, eid, why: str) -> str:
    """finding / findings-batch 共用的用例级翻转闸门。

    放行返回翻转标记文本（无翻转返回空串）；该拒绝时直接 SystemExit。
    """
    if status != "PASS":
        return ""
    _fwhy = (why or "").strip()
    _frc = _reversal_context(db, sid)
    _unk = _reversal_unknown(_frc, status, _fwhy)
    if _unk:
        raise SystemExit(_unk)
    _fprev = None
    _fkind = None
    if _frc and _frc.get("prev_id"):
        if eid is not None:
            _isrev, _fprev, _fkind = _reversal_of(_frc, eid, "PASS")
            if not _isrev:
                _fprev = None
        elif _frc.get("prev_status") in ("FAIL", "BLOCKED"):
            _fkind = _frc["prev_status"]
            _fprev = {"actual": next(
                (v.get("actual") for v in _frc["prev_findings"].values()
                 if v.get("status") in ("FAIL", "BLOCKED")), "") or
                (_frc.get("prev_summary") or "")}
    if _fprev is None:
        return ""
    if _fkind == "FAIL" and not _fwhy:
        raise SystemExit(
            "这条用例上次判 FAIL，这次要写 PASS —— 必须先自检为什么翻转。\n"
            "  上次 FAIL 的实际现象：%s\n"
            "  用 --reversal-why \"本次版本 x→y，复现步骤已失效\" 写结论；"
            "理由会永久记进 finding note。"
            % ((_fprev.get("actual") or "")[:300]))
    return (f"【翻转自检】上次(#{_frc['prev_id']}·{_fkind})"
            f"：{(_fprev.get('actual') or '')[:120]}"
            f"；本次判 PASS 的理由：{_fwhy or '（未写理由，BLOCKED→PASS 为软提醒）'}")


def _reversal_of(ctx: dict | None, expect_id: int, target_status: str):
    """本次把第 expect_id 条判成 target_status，相对上次是否翻转。
    只关心 FAIL/BLOCKED → PASS。返回 (是否翻转, 上次那条 finding, 上次结论)。"""
    if not ctx or target_status != "PASS":
        return False, None, ""
    pf = ctx["prev_findings"].get(int(expect_id))
    if not pf:
        return False, None, ""
    st = pf.get("status")
    if st in ("FAIL", "BLOCKED"):
        return True, pf, st
    return False, None, ""


def _abort_started_session(db, sid: int, err: BaseException) -> None:
    """start 建好会话之后中途失败：把它按 ERROR 作废并摘掉指针（清单 #28）。

    尽力而为，自己不许再抛：这是在错误路径上，真正的异常要原样往外抛。
    """
    try:
        db.finish_session(sid, "ERROR",
                          f"start 中途失败，自动作废：{type(err).__name__}: {err}"[:500])
    except Exception:  # noqa: BLE001
        pass
    try:
        drop_pointer_value(sid)
    except Exception:  # noqa: BLE001
        pass


def _running_on_device(db, device: str | None) -> tuple[int | None, dict | None]:
    """本设备上还在 running 的会话：先看指针，再扫库里的 running 占用表。

    只看指针会漏：指针被清/没写，而库里仍有 running 行（并发 start、进程被杀）。
    返回 (会话号, 会话行)；没有返回 (None, None)。
    """
    cur = current_session(device)
    if cur:
        try:
            row = db.get_session(cur)
        except Exception:  # noqa: BLE001
            row = None
        if row and str(row.get("status")) == "running":
            return cur, row
    # ★ 清单 #5 残余：device=None（没指定设备）时不扫占用表。库里 device=NULL 的
    #   running 行是老会话/残留，按 None == None 去匹配会把任何没指定设备的新
    #   start 都挡掉。没指定设备的并发冲突由上面的机器级指针兜住；指定了设备的
    #   start 仍按 serial 精确匹配。NULL 行留给 doctor / reap 处理。
    if device is None:
        return None, None
    try:
        occ = db.running_occupancy()
    except Exception:  # noqa: BLE001
        occ = []
    for o in occ:
        if o.get("device") == device:
            try:
                row = db.get_session(o["id"])
            except Exception:  # noqa: BLE001
                row = None
            if row and str(row.get("status")) == "running":
                return o["id"], row
    return None, None


# ── 僵尸会话自动回收（2026-12-15 用户裁决：「状态改成 Error 我也可以接受。
#    但一定不能让他停止了」）────────────────────────────────────────────
# 实测事故：12-14 晚执行者（session 773）与 12-15 上午（session 774）都在
# 模型吐出一个畸形闭合标签后静默结束 —— 会话永远停在 running，队列的 doing
# 行永远不闭，下一台派发被 start 硬拦，批次停摆直到人工发现。
# 裁决：凡空闲 ≥ AUTO_REAP_IDLE_MIN 的 running 一律视为已死（实测事件间隔
# P99.5 只有 2.4 分钟，30 分钟 ≈ 12 倍安全垫），start 遇到就地按 reap 同款
# 口径回收（ERROR + 落指针 + 收尾录屏），**不再硬拦**；空闲不足阈值的仍是
# 真有人在跑，维持原硬拦 —— 这保住了 2026-12-03「不提供 --force 绕过」裁决
# 的本意：拦的是抢活，不拦收尸。
AUTO_REAP_IDLE_MIN = 30.0
# 判定段 `finish --back` 次数预算（D）：同一会话反复"判官打回 → 补卡 → 重封 →
# 再打回"超过这个数就不再放行解封，只能判 BLOCKED 落终态或报回主 Agent。
MAX_BACKS = 5


def _reap_stale_at_start(db, sid: int, why: str) -> dict | None:
    """就地回收一个确认已死的 running 会话；不是僵尸/回收失败返回 None。

    判据与回收动作与 `reap` 命令完全同源（stale_sessions + finish_session
    + drop_pointer_value + stop_video_recording），只是触发点挪到 start 路上，
    让「下一个派发」永远不被上一个死者堵死。审计信息写进会话 summary。
    """
    try:
        stale = [x for x in db.stale_sessions(max_idle_min=AUTO_REAP_IDLE_MIN)
                 if x["id"] == sid]
    except Exception:  # noqa: BLE001
        return None
    if not stale:
        return None
    s = stale[0]
    reason = (f"自动回收（start 遇到）：{s['idle_min']:g} 分钟无新事件"
              f"（阈值 {AUTO_REAP_IDLE_MIN:g} 分钟），最后活动 {s['last_activity']}，"
              f"已记 {s['events']} 个事件。执行者未收尾（疑似模型静默停止，见 {why}）")
    final = "FAIL" if s["terminated"] else "ERROR"
    try:
        _run_id = (db.get_session(sid) or {}).get("run_id")
        db.finish_session(sid, final, reason)
    except (ValueError, sqlite3.Error, OSError):
        return None
    try:
        _vd = None if run_dir_missing(_run_id) else run_dir_path(_run_id)
        if _vd:
            stop_video_recording(_vd, timeout=5)
    except Exception:  # noqa: BLE001  视频是辅助证据，收不掉不拦收尸
        pass
    drop_pointer_value(sid)
    return {"id": sid, "status": final, "idle_min": s["idle_min"],
            "title": s["title"]}


def _guard_no_running_session(db, device: str | None) -> None:
    """本设备已有 running 会话就拒绝 start；僵尸（空闲 ≥30 分钟）就地回收。

    报错正文**只描述事实并让执行者停下报回主 Agent**，不教执行者 reap/abandon/
    finish：占用裁决归主 Agent（persona 铁律「报错原样报回」），执行者读到
    解法就会自己动手（清单 #15）。
    """
    cur, s = _running_on_device(db, device)
    if not cur:
        return
    # ★ 僵尸出口（2026-12-15）：先判死没死，死了收尸继续，没死才拦。
    _z = _reap_stale_at_start(db, cur, "start 占用检查")
    if _z:
        print(f"⚠️ 已自动回收僵尸会话 #{_z['id']}「{_z['title']}」"
              f"（{_z['idle_min']:g} 分钟无新事件，落 {_z['status']}，"
              f"不计入用例通过率）—— start 继续", file=sys.stderr)
        return
    nev = len(s.get("events") or [])
    age = str(s.get("started_at") or "")[:19]
    last = (s.get("events") or [{}])[-1].get("created_at") or age
    idle = ""
    try:
        from datetime import datetime as _dt
        m = (_dt.now() - _dt.fromisoformat(str(last)[:19])).total_seconds() / 60
        if m >= 10:
            idle = f"\n  最后活动 {str(last)[:19]}（已有 {m:.0f} 分钟没有新事件）"
    except (ValueError, TypeError):
        pass
    raise SystemExit(
        f"已有运行中的会话 #{cur}「{s.get('title') or ''}」\n"
        f"  开始 {age}    已记 {nev} 个事件{idle}\n"
        f"\n"
        f"  你该做的：停下，不要再 start，不要自己收尾别人的会话，"
        f"把这条报错原样报给主 Agent。\n"
        f"  主 Agent 该做的：session.py doctor 看这条会话是谁的、是否还在跑，"
        f"再决定等待还是清理（reap / abandon 由主 Agent 裁决）。")


# ── 异常标注（2026-12-04 用户提案）：status 四档不动，finish 时聚合成 sessions.anomalies ──
# 设计要点（用户裁决）：
#   1. 翻转基准**优先读 steps.yaml** —— 库行可能被手动删，盘上快照不会凭空消失；
#      yaml 没有可比 verdict 时才退回 previous_case_run()（两边都没有 → 不记，保守）。
#   2. 类型共 5 种：crash / verdict_flip / ack_override /
#      tool_retry / llm_error（vision 通道）。JSON 数组开放格式，加类型不动表结构。
#   3. 聚合全部发生在代码里，不靠执行者自觉申报 —— #367 就是崩溃埋在 summary
#      散文里没记账的典型；自觉不可靠，闸门与台账都必须在库这一侧。

def _steps_yaml_verdict(db, session_id: int) -> tuple[str, str]:
    """读同用例 steps.yaml 的上轮判定（**必须在 export_steps 覆盖前调用**）。

    返回 (verdict, app_version)；('','') = 没有可比基准（无包名/解析不出 md/
    文件不存在/旧文件没写 verdict 字段）。
    """
    row = db.get_session(session_id) or {}
    pkg = (row.get("package") or "").strip()
    if not pkg:
        return "", ""
    from common import resolve_case_stem
    stem = resolve_case_stem(pkg, str(row.get("title") or ""),
                             row.get("user_input"))
    if not stem:
        return "", ""
    try:
        txt = (CASES_DIR / pkg / f"{stem}_steps.yaml").read_text(encoding="utf-8")
    except OSError:
        return "", ""

    def _g(key: str) -> str:
        m = re.search(rf"^{key}:\s*(.+)$", txt, re.M)
        v = (m.group(1).strip() if m else "")
        if v.startswith('"'):
            try:
                v = str(json.loads(v))
            except ValueError:
                v = v.strip('"')
        return v

    return _g("verdict"), _g("app_version")


def _finalize_tail(db, sid: int, status: str, *, _crash_n: int = None,
                   _ack_crash: bool = False, _anom_err: str = "",
                   _video_timeout: float = 15.0) -> dict:
    """终态收尾：停录屏 → 导出 _steps.yaml（仅 kind=test）→ 异常标注 → 计数。

    2026-12-26（AC-04 根因）：判定段三条终态路径
    （`_finish_judge` 判定段 PASS / FAIL / BLOCKED）原来只落终态，
    不做这些收尾：录屏不停、steps 不导出、崩溃与 ack 不进异常标注。
    收敛成这一个函数，正常 finish / 判定段 / abandon / reap 都调它。

    ★ 顺序与 effect 都在函数内算好：`finish_session` 之后库里的 status 已是
      终态，`_compute_anomalies` 判翻转时要找「上一轮」，故 `_crash_n` 必须是
      finish 之前用 `crash_scope_counts` 量的真实值；`_ack_crash` 为真时本函数
      自己补落 `ack` 事件（幂等：已有 ack 记录就不再写）。

    返回 {"_anom_err": str, "_crash_n": int, "_step": dict, "_video": dict}；
    "_step" 为 None（kind=diag 或导出失败）或 {"note": str, "kind": str}。
    """
    sid = int(sid)
    row = db.get_session(sid) or {}
    out = {"_anom_err": _anom_err, "_crash_n": _crash_n, "_step": None,
           "_video": None}
    # ── ack-crash 处理（判定段 FAIL/BLOCKED 带 --ack-crash 时）──
    if _ack_crash:
        try:
            seen_ack = False
            for e in db.list_events(sid):
                if e.get("kind") != "ack":
                    continue
                try:
                    _d = json.loads(e.get("data_json") or "{}")
                except (ValueError, TypeError):
                    _d = {}
                if isinstance(_d, dict) and _d.get("ack_crash"):
                    seen_ack = True
                    break
            if not seen_ack:
                db.log_event(sid, "ack", "finish", "finish 闸门人工确认",
                             {"ack_crash": True})
        except Exception as e:  # noqa: BLE001
            out["_anom_err"] = out["_anom_err"] or f"ack-crash 落库失败：{e}"
    # ── 异常标注 ──
    if _crash_n is None:
        try:
            _crash_n = int(db.crash_scope_counts(sid).get("total", 0) or 0)
        except Exception:  # noqa: BLE001
            _crash_n = 0
    out["_crash_n"] = _crash_n
    try:
        db.set_anomalies(sid, _compute_anomalies(db, sid, status,
                                                 _crash_n, _ack_crash))
    except Exception as e:  # noqa: BLE001
        out["_anom_err"] = out["_anom_err"] or f"异常标注写入失败：{e}"
    # ── 停录屏 ──
    try:
        _video_dir = (None if run_dir_missing(row.get("run_id"))
                      else run_dir_path(row.get("run_id")))
        out["_video"] = (stop_video_recording(_video_dir, timeout=_video_timeout)
                         if _video_dir else {"stopped": False,
                                             "reason": ("运行目录已不存在（stale run_id）"
                                                        if row.get("run_id")
                                                        else "run_id 不存在")})
    except Exception as e:  # noqa: BLE001
        out["_video"] = {"stopped": False, "reason": f"停录屏异常：{e}"}
    # ── 步骤导出（仅 kind=test；diag 会话不导出，见原 finish 注释）──
    rec = str(row.get("kind") or "test")
    if rec == "test":
        try:
            steps_note, _skip = export_steps(db, sid)
            out["_step"] = {"note": steps_note, "kind": rec}
        except Exception as e:  # noqa: BLE001
            out["_step"] = {"note": f"步骤导出失败：{e}", "kind": rec}
    return out


def _compute_anomalies(db, session_id: int, status: str, crash_n: int,
                       ack_crash: bool) -> list[dict]:
    """聚合本会话异常标注（纯读 + 返回；写库由调用方做）。"""
    anoms: list[dict] = []
    row = db.get_session(session_id) or {}
    if crash_n:
        procs: list = []
        for ev in db.list_events(session_id):
            if ev.get("kind") != "crash":
                continue
            try:
                d = json.loads(ev.get("data_json") or "{}")
            except ValueError:
                d = {}
            c = d.get("crash") if isinstance(d.get("crash"), dict) else d
            p = str(c.get("process") or "")
            if p and p not in procs:
                procs.append(p)
        anoms.append({"type": "crash", "n": int(crash_n), "procs": procs})
    if status in ("PASS", "FAIL", "BLOCKED", "ERROR"):
        from_v, from_ver, baseline = "", "", "steps_yaml"
        from_v, from_ver = _steps_yaml_verdict(db, session_id)
        # ★ 清单 #1 之后步骤文件只在 PASS 时写，它的 verdict 只会是「最近一次 PASS」。
        #   上一轮若是 FAIL / BLOCKED（没写文件），yaml 还停在更早的 PASS，拿它当基准
        #   会漏掉「FAIL → PASS」这类翻转标注。所以 yaml 说 PASS 而库里更新的一轮
        #   不是 PASS 时，以库为准；yaml 不是 PASS（旧版本留下的）或库里没有，保持原样。
        if not from_v or from_v == "PASS":
            try:
                prev = db.previous_case_run(session_id)
            except Exception:  # noqa: BLE001
                prev = None
            if prev and prev.get("status") and (not from_v or prev["status"] != "PASS"):
                baseline = "db"
                from_v = prev["status"]
                from_ver = prev.get("app_version") or ""
        if (from_v and from_v != status
                and from_v in ("PASS", "FAIL", "BLOCKED", "ERROR")):
            anoms.append({"type": "verdict_flip", "from": from_v, "to": status,
                          "from_version": from_ver,
                          "to_version": str(row.get("app_version") or ""),
                          "baseline": baseline})
    if ack_crash:
        anoms.append({"type": "ack_override", "gates": ["crash"]})
    try:
        tf = db.tool_fail_counts(session_id)
    except Exception:  # noqa: BLE001
        tf = {"vision": 0, "other": 0, "other_tools": [], "vision_detail": []}
    if tf["vision"]:
        anoms.append({"type": "llm_error", "n": tf["vision"],
                      "detail": tf["vision_detail"]})
    if tf["other"]:
        anoms.append({"type": "tool_retry", "n": tf["other"],
                      "tools": tf["other_tools"]})
    return anoms


def _anom_text(a: dict) -> str:
    """一行人话，进 finish 的 self_check（让 Agent 当场看见，不用回头翻库）。"""
    t = a.get("type")
    if t == "crash":
        return f"崩溃×{a.get('n')}（进程：{'、'.join(a.get('procs') or []) or '未知'}）"
    if t == "verdict_flip":
        return (f"结论翻转：上次 {a.get('from')} → 本次 {a.get('to')}"
                f"（基准 {a.get('baseline')}）")
    if t == "ack_override":
        return f"人工确认放行闸门：{'/'.join(a.get('gates') or [])}"
    if t == "llm_error":
        return f"vision 通道失败×{a.get('n')}"
    if t == "tool_retry":
        return f"工具调用失败×{a.get('n')}（{'、'.join(a.get('tools') or [])}）"
    return str(a)


# 这些词出现在 `why` 里的步骤不是「用例本身的路径」，不进步骤文件（清单 #1）：
# 前置/准备/造数/造基线/基线 = 为用例铺的数据；还原/清理 = 收尾；取证 = 为拍证据绕的路。
# 原来只过滤前三个，收尾「还原」步照样被写成路线（每周起始日_68 的 6 步里 5 步是还原）。
_NON_ROUTE_WORDS = ("前置", "准备", "prep", "还原", "取证", "基线", "造数", "清理")


def _is_non_route_why(why: str) -> bool:
    w = (why or "").lower()
    return any(k in w for k in _NON_ROUTE_WORDS)


def _one_line(text: str) -> str:
    """压成单行：yaml 是按行解析的，值里的换行会把下一个字段挂错。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _old_steps_trust(old_text: str) -> tuple[bool, int]:
    """旧步骤文件是否「仍可信」+ 它的步数。

    可信 = 旧 verdict 是 PASS，且里面没有按新规则该被丢掉的步骤（那种文件
    本身就被还原步污染了，不值得保护，允许被更干净的新结果覆盖）。
    """
    om = re.search(r"^step_count:\s*(\d+)", old_text, re.M)
    old_n = int(om.group(1)) if om else 0
    vm = re.search(r"^verdict:\s*(\S+)", old_text, re.M)
    if not vm or vm.group(1).strip().strip('"') != "PASS":
        return False, old_n
    for m in re.finditer(r"^\s+why:\s*(.*)$", old_text, re.M):
        v = m.group(1).strip()
        if v.startswith('"'):
            try:
                v = str(json.loads(v))
            except ValueError:
                pass
        if _is_non_route_why(v):
            return False, old_n
    return True, old_n


def export_steps(db, session_id: int) -> tuple[str | None, str]:
    """把本轮「能复用的跳转步骤」导成 `<md文件名>_steps.yaml`。

    ★ N-06：返回 `(path, skip_reason)` 而不是裸 `str | None`。
    原来三处 `return None` 是**静默**的 —— 会话跑完在 finish 的输出里
    完全看不出「这次没导出步骤」，下次跑同一条用例才发现没有 `_steps.yaml`，
    却不知道是哪一轮、为什么没生成。现在每一处都给出原因，由 finish
    写进 `self_check`，人和 AI 都能看见。

    返回：`(路径, "")` 成功；`(None, 原因)` 没导出。

    ## 存什么

    只存**用例步骤**里那些「锚点明确 + 落点可验」的动作：

        steps:
          - n: 1
            via: rid=btnCreateManually
            why: 用例步骤2：点击手动创建课程表
            expect: activity=.timetable.management.EditTimetableActivity

    ## 落点怎么来

    优先用 AI 写的 `expect`；**没有就退而用点击后的前台 activity**。

    实测（2026-10-28）：AI 大多数点击都不写 `--expect`，
    176 那轮 25 个 act 里 expect 全空。但每个 act 事件都带 `activity`
    （点击后的前台页面）—— 用它当落点，可用率从 0% 涨到 60%+。

    **只收「activity 变了」的**：没变说明是本页内动作（开/关弹窗），
    不是跳转，自动点的意义不大。

    ## 什么时候写（清单 #1）

    **只有 PASS 会话写文件**。FAIL / BLOCKED / ERROR / diag 都不动已有文件
    （失败路径写盘 = 下次 `start` 把一条失败路线当参考喂给执行者）。

    ## 不存什么

    1. **前置准备** —— `why` 里含「前置 / 准备 / 还原 / 取证 / 基线 / 造数 / 清理」字样的。
       同一份用例每次前置可能完全不同（这轮要删课表、下轮不用）。
    2. **带坐标的 via** —— 换机型就废，且这种多半要 AI 现场判断。
    3. **非 tap**（input / swipe 需要额外参数）。
    4. **没有可用落点的**（既没 expect 也没 activity 变化）。

    ## 为什么只存「跳转」不存判定

    跳转是纯机械的（点 A 到 B），代码能做；判定要理解用例，必须 AI 做。
    """
    row = db.get_session(session_id) or {}
    pkg = (row.get("package") or "").strip()
    if not pkg:
        return None, "会话没有记录被测包名，不知道该写进哪个用例目录"
    _st = str(row.get("status") or "")
    if _st != "PASS":
        return None, (f"本会话结论是 {_st or '未知'}，只有 PASS 才写步骤文件"
                      "（已有的步骤文件保持原样，不被失败路径覆盖）")

    rows = db.list_events(session_id) or []
    steps: list[dict] = []

    # 起始页面：取第一条带 activity 的事件（通常是开头那次 observe）。
    # 不用 None 起手 —— 否则第一个 act 的 after 和 None 一比必定"变了"，
    # 会把「本页内动作」误判成跳转（实测 rid=iv_more 就这么被误收过）。
    prev_activity: str | None = None
    prev_sig: set[str] = set()
    for ev in rows:
        try:
            d0 = json.loads(ev.get("data_json") or "{}")
        except ValueError:
            continue
        a0 = str(d0.get("activity") or "").strip()
        if a0:
            prev_activity = a0
            prev_sig = set(d0.get("sig") or [])
            break

    for ev in rows:
        if ev.get("kind") != "act":
            # 非 act（observe/read）也要更新基线，否则差分跨了中间那步会失真
            try:
                dn = json.loads(ev.get("data_json") or "{}")
            except ValueError:
                continue
            an = str(dn.get("activity") or "").strip()
            if an:
                prev_activity = an
            sn = set(dn.get("sig") or [])
            if sn:
                prev_sig = sn
            continue
        try:
            data = json.loads(ev.get("data_json") or "{}")
        except ValueError:
            continue
        act = data.get("action") or {}
        via = str(act.get("via") or "").strip()
        expect = str(act.get("expect") or "").strip()
        why = str(act.get("why") or "").strip()
        after = str(data.get("activity") or "").strip()
        after_sig = set(data.get("sig") or [])

        # ① 前置不要（用例原文里没写、AI 自己补的准备工作）
        if _is_non_route_why(why):
            prev_activity = after or prev_activity
            prev_sig = after_sig or prev_sig
            continue
        # ② 只收 tap
        if act.get("type") != "tap":
            prev_activity = after or prev_activity
            prev_sig = after_sig or prev_sig
            continue
        # ③ 锚点必须可执行（纯 key=value、无坐标/人话、非通用 rid）
        anchor_parts = _anchors_of(via)
        if not anchor_parts:
            prev_activity = after or prev_activity
            prev_sig = after_sig or prev_sig
            continue
        clean_via = ",".join(anchor_parts)

        # ⑤ 落点，三级优先：
        #    ① AI 写的 expect
        #    ② activity 变了 → activity=xxx（真跳转）
        #    ③ activity 没变但 sig 有新增 → 用新增节点当落点（页内动作）
        #
        #    第 ③ 条是 2026-10-28 补的。实测缺失它会导致漏掉必需的一步：
        #      rid=iv_more（打开「更多」菜单）不跳页，activity 不变，
        #      于是被当成"页内无效动作"丢掉 —— 而下一步「选课程表」
        #      恰恰依赖菜单已经打开。丢了它，下次执行第一步就点不到。
        #
        #    sig 是「点击后屏幕上可见的节点集合」（已去重）。
        #    和上一事件的 sig 做差，就知道这一步让什么新东西出现了。
        landing = expect
        in_page = False
        if not landing:
            if after and after != prev_activity:
                landing = f"activity={after}"
            else:
                new_nodes = after_sig - prev_sig
                landing = _pick_landing(new_nodes)
                if landing:
                    in_page = True

        # ★ from_activity 必须是「动作之前」的页面，所以在更新 prev_* 之前取。
        #
        #   2026-10-29 实测踩到：更新语句写在 item 构造之前，
        #   于是 from_activity 记成了「点完之后在哪」。导出结果自相矛盾：
        #
        #     start_from: activity=.timetable.display.TimetableActivity
        #     - n: 1  via: text=课程表
        #       expect: activity=.timetable.display.TimetableActivity
        #     （从课程表页出发，点「课程表」，又到课程表页）
        #
        #   之前没暴露是因为第一步往往是不跳页的页内动作（如 iv_more
        #   开菜单），前后 activity 相同，取错也看不出来。
        from_activity = prev_activity
        prev_activity = after or prev_activity
        prev_sig = after_sig or prev_sig

        if not landing:
            continue

        item = {"n": 0, "why": why[:60], "via": clean_via, "expect": landing,
                "from_activity": from_activity}
        if in_page:
            item["in_page"] = True
        steps.append(item)

    if not steps:
        return None, ("本轮没有「锚点明确 + 落点可验」的跳转步骤"
                      "（AI 没写 --expect，且点击前后 activity 没变）"
                      "—— 不是出错，是这次没什么可复用的")

    # ★ 去重：同一对 (via, expect) 只留一次，留的是「幸存者里最后一次」。
    #
    #   为什么会有重复：AI 可能为了做前置先走一遍、正式执行再走一遍；
    #   收尾「还原」又会把同一个入口再点一次。
    #   前置/还原步在上面已经按 `why` 丢掉了，不会进到这里争「最后一次」——
    #   所以留下的不会是收尾步（清单 #1：原来默认留最后一次，收尾步一旦
    #   没被过滤词命中，就把正式那次顶掉）。
    seen: dict[tuple[str, str], int] = {}
    for i, s_ in enumerate(steps):
        seen[(s_["via"], s_["expect"])] = i
    steps = [s_ for i, s_ in enumerate(steps)
             if seen[(s_["via"], s_["expect"])] == i]
    for i, s_ in enumerate(steps, 1):
        s_["n"] = i

    # 起点校验：第一步点击前在哪。
    #
    # ⚠️ 为什么必须记：steps 第 1 步（如 rid=iv_more）只在**日历首页**存在。
    #   如果下次起点在别的页面，这一步要么找不到（好，会停），
    #   要么**别的页面恰好也有同名 rid** → 点错地方 → 后 8 步全错。
    #   所以记下起点 activity，执行前先验。
    start_from = None
    for s in steps:
        fa = (s.get("from_activity") or "").strip()
        if fa:
            start_from = fa
            break

    # 导出文件名 = 用例 md 的文件名 + `_steps.yaml`（与 md 同名，天然唯一）。
    title = str(row.get("title") or "")
    stem = resolve_case_stem(pkg, title, row.get("user_input"))
    if not stem:
        # 解析不出对应用例 md —— 不硬造一个孤儿产物（WebUI 里只会是空白条目）。
        # 但要**说清是哪一步没成**，否则下次发现没 yaml 只能靠猜。
        return None, (f"解析不出对应的用例 md 文件名（title={title!r}）—— "
                      f"{pkg} 的用例目录里没有能对上的 md；"
                      f"标题里带个用例编号或完整用例名就能对上")
    out_dir = CASES_DIR / pkg
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{stem}_steps.yaml"

    # 步数变少 + 旧文件仍可信：不覆盖（清单 #1，需求 §8.4）。
    #
    #   历史上这里是「照样覆盖」，理由是旧文件可能是脏的、不覆盖会永久锁死
    #   （17 步脏文件 vs 正确的 5 步）。现在脏的来源已经堵上了：只有 PASS 写盘，
    #   还原/造数步被过滤。所以「旧文件仍可信」= 旧 verdict 是 PASS 且里面没有
    #   按新规则该丢的步骤；这种文件被更短的新结果覆盖，多半是这次没走全。
    #   不可信的旧文件（FAIL 时期写的、或混了还原步的）仍允许覆盖，不会锁死。
    drop_note = ""
    if out.is_file():
        try:
            old = out.read_text(encoding="utf-8")
            trusted, old_n = _old_steps_trust(old)
        except (OSError, ValueError):
            trusted, old_n = False, 0
        if old_n > len(steps):
            if trusted:
                return None, (f"新步数 {len(steps)} 比已有可信文件的 {old_n} 少，"
                              f"未覆盖 {out.name}（旧文件是 PASS 且干净）。"
                              "如果路径确实变短了，人工删掉旧文件后下次 PASS 会重新导出；"
                              "否则回看这轮是否没走全")
            drop_note = (f"（已覆盖：步数 {old_n} → {len(steps)}，旧文件不可信"
                         f"（非 PASS 或含还原/造数步）。如果不是路径变短，"
                         f"回看这轮是否没走全）")

    lines = [
        f"# 自动导出：{stem} 的可复用跳转步骤",
        "#",
        "# 只含「锚点明确 + 落点可验 + 非前置」的 tap。",
        "# 前置条件、造数据、判定都不在这里 —— 那些每次都不一样。",
        "#",
        "# 用法：这是给执行者看的**参考路线**，不是自动回放脚本（via 是控件锚点，",
        "# 不含坐标，仍要靠当次界面树找到控件）。每步点完对照 expect，不符就自己接管。",
        "# 只有 verdict=PASS 的路线可信；注意它是**上一次**的实测路径，不是唯一正确路径。",
        f"case: {stem}",
        # ★ 2026-11-26：这里原来是 `Path(str(db.path)).parent.name`，
        #   db.path 是 `storage/test.db` → 恒等于 "storage"。57/57 个
        #   _steps.yaml 全是 `source_run: storage`，等于这个字段没信息量。
        #   正确来源是这一轮的运行目录名（run_id），回放时才找得到证据。
        f"source_run: {row.get('run_id') or 'unknown'}",
        f"last_run: {row.get('started_at') or ''}",
        f"verdict: {row.get('status') or ''}",
        # ★ 翻转检测：被测版本 + 翻转标记 + 本次每条预期的判定原因。
        #   steps.yaml 是**单快照**（覆盖写，只留最新一次），库被手清后它是
        #   「上次为什么 FAIL」的第二保险 —— 值用 JSON 引号包，避免 actual
        #   里的冒号/换行把 yaml 解析弄坏。
        f"app_version: {json.dumps(str(row.get('app_version') or ''), ensure_ascii=False)}",
        f"reversal_note: {json.dumps(str(row.get('reversal_from') or ''), ensure_ascii=False)}",
        f"step_count: {len(steps)}",
    ]
    try:
        _fs = db.findings_of(session_id) or []
    except Exception:  # noqa: BLE001
        _fs = []
    if _fs:
        lines.append("checks:")
        for f in _fs:
            if f.get("expect_id") is None:
                continue
            lines += [
                f"  - expect_id: {f['expect_id']}",
                f"    status: {json.dumps(str(f.get('status') or ''), ensure_ascii=False)}",
                f"    actual: {json.dumps(str(f.get('actual') or ''), ensure_ascii=False)}",
                f"    note: {json.dumps(str(f.get('note') or ''), ensure_ascii=False)}",
            ]
    lines.append("steps:")
    # 起点：第 1 步之前得在哪个页面。执行前先验它，不然可能点错地方。
    if start_from:
        lines[-1:-1] = [f"start_from: activity={start_from}"]
    for s in steps:
        lines += [
            f"  - n: {s['n']}",
            # why 用 JSON 引号写（清单 #10）：yaml 是按行解析的，值里有换行/冒号
            # 会把下一个字段挂错。via / expect 也压成单行。
            f"    why: {json.dumps(_one_line(s['why']), ensure_ascii=False)}",
            f"    via: {_one_line(s['via'])}",
            f"    expect: {_one_line(s['expect'])}",
        ]
        if s.get("in_page"):
            # 不跳页的动作（开/关弹层、切 tab）。expect 验「新节点出现了没」，
            # 不用等 activity 变化。
            lines.append("    in_page: true")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"assets/cases/{pkg}/{out.name}{drop_note}", ""




def main() -> None:
    p = argparse.ArgumentParser(description="测试会话生命周期")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start")
    s.add_argument("--title", default=None)
    s.add_argument("--input", default=None, help="用户口述的用例原文（追溯锚点）")
    s.add_argument("--case", type=str, default=None, dest="case_id",
                   help="引用 assets/cases 下的用例文件，自动带出标题与正文。"
                        "传文件名末尾的编号（如 176）；该编号在本应用内重号时"
                        "传 模块_编号（如 图库导入入口_168）。不要传文件名或路径")
    s.add_argument("--device", default=None)
    s.add_argument("--diag", action="store_true",
                   help="标记为验证/调试会话：不进「测试记录」库、不计入仪表盘成功率。"
                        "用于工具自检、探针验证等非正式测试的跑动")
    s.add_argument("--package", default=None,
                   help="被测包名（强烈建议显式声明）：崩溃分级的 target 依据。"
                        "不声明则靠首个 observe 回填前台包——但被测 App 崩溃后"
                        "前台会回落到桌面，会把被测包崩溃误判成 other")
    s.add_argument("--related", default="",
                   help="关联包（逗号分隔），其崩溃按被测包同样处置（终止+FAIL）；"
                        "其它进程崩溃不改结论、只进异常标注；"
                        "权限框宿主默认已含")
    s.add_argument("--no-restart", action="store_true", dest="no_restart",
                   help="跳过冷启动复位。**默认会 force-stop 并冷启动被测包**，"
                        "把起点钉死在 App 首页——这样用例 YAML 的步骤顺序可直接执行，"
                        "不必迁就「上次停在哪」。仅在用例前提要求「App 已处于某状态」"
                        "（如接着上一步继续）时才跳过。注意：只关进程、不清数据。")

    s = sub.add_parser("finding")
    s.add_argument("--status", required=True, choices=STATUSES)
    s.add_argument("--expect", default="")
    s.add_argument("--actual", default="")
    s.add_argument("--note", default="")
    s.add_argument("--event-id", action="append", type=int, default=[],
                   help="关联本会话证据事件；可重复传入多个事件 ID")
    s.add_argument("--expect-id", type=int, default=None, dest="expect_id",
                   help="这条断言对应用例原文的第几条预期（1 起）。**通常不用传**："
                        "不给就会拿 expect 文本自动去对用例原文；"
                        "只有自动对不上、而你确定是第几条时才手填")
    s.add_argument("--reversal-why", default="", dest="reversal_why",
                   help="上次 FAIL 这次判 PASS 时必填：为什么翻转的真 PASS 自检理由"
                        "（无清单用例走 finding，同样过翻转闸门）")
    s.add_argument("--id", type=int, default=None,
                   help="记录到指定会话（不给就记到当前会话）")
    s.add_argument("--handle", type=str, default=None,
                   help="派发话术里的会话句柄（start 返回的 handle 字段原样，"
                        "形如 N 或 N:owner_token）：与本次写入的会话不一致、"
                        "或属主 token 不匹配就直接报错；带属主校验的会话必须给")

    # ★ 勾 checklist：一个验证点勾一次，证据自动绑当下这一帧。
    #
    # 与 `finding` 的区别只有两点，但正是这两点堵住了假 PASS：
    #   ① 证据不用传（也传不了）—— 自动取最后一条带证据的事件；
    #   ② 每勾一次之间必须有过新的看/动事件，禁止会话末尾集中补写。
    #
    # 为什么需要它：全库 397 个多断言会话里 354 个（89.2%）的 finding 是
    # 会话结束那一刻一次性写进去的 —— 写的时候手上没有"当帧"，只能从历史里
    # 挑看起来最像的那一帧。实测就出了 #619/#1169 这种拿"点击后"的帧去证
    # "进入即应显示"的假 PASS。
    s = sub.add_parser("check", help="勾一条预期：证据自动绑当下这一帧")
    s.add_argument("--status", required=True, choices=STATUSES)
    s.add_argument("--expect-id", type=int, default=None, dest="expect_id",
                   help="清单里第几条预期（1 起，清单见 start 返回的 expect_items）")
    s.add_argument("--expect", default="",
                   help="不想数编号就给预期文本，会自动对到清单里的某一条")
    s.add_argument("--actual", required=True,
                   help="这条预期的实测结果，必须含实测到的值/文案；"
                        "不符就判 FAIL，actual 原样写现象")
    s.add_argument("--note", default="")
    s.add_argument("--reversal-why", default="", dest="reversal_why",
                   help="上次 FAIL 这次判 PASS 时必填：为什么翻转的真 PASS 自检理由")
    s.add_argument("--id", type=int, default=None, help="指定会话（默认当前）")
    s.add_argument("--handle", type=str, default=None,
                   help="派发话术里的会话句柄（start 返回的 handle 字段原样，"
                        "形如 N 或 N:owner_token）：与本次写入的会话不一致、"
                        "或属主 token 不匹配就直接报错；带属主校验的会话必须给")

    # ★ 批量记断言：一次调用写多条
    #
    # 2026-10-28 实测：176 那轮记了 9 次 finding，每次间隔约 6 秒
    # （AI 思考 + 进程冷启动），共 53 秒。合并成一次就没这个开销。
    #
    # 用法：给一个 JSON 文件，内容是数组：
    #   [
    #     {"status": "PASS", "expect": "预期1 ...", "actual": "...",
    #      "event_id": [13]},
    #     {"status": "FAIL", "expect": "预期2 ...", "actual": "...",
    #      "event_id": [15, 16]}
    #   ]
    s = sub.add_parser("findings-batch",
                       help="一次提交多条断言（给 JSON 文件）")
    s.add_argument("--file", required=True,
                   help="JSON 文件：数组，每项 {status, expect, actual, "
                        "event_id:[..], note}")
    s.add_argument("--reversal-why", default="", dest="reversal_why",
                   help="上次 FAIL 这次含 PASS 时必填：为什么翻转的真 PASS 自检理由"
                        "（与 finding 同一套用例级翻转闸门）")
    s.add_argument("--id", type=int, default=None, help="指定会话（默认当前）")
    s.add_argument("--handle", type=str, default=None,
                   help="派发话术里的会话句柄（start 返回的 handle 字段原样，"
                        "形如 N 或 N:owner_token）：与本次写入的会话不一致、"
                        "或属主 token 不匹配就直接报错；带属主校验的会话必须给")

    s = sub.add_parser(
        "finish",
        help="收尾：执行段 --status PASS 封事实包进判定段；--judge 在判定段落终态")
    # --back 是「不落终态、只解封回执行段」的单独动作，不需要 --status
    # （否则文档里的裸 `finish --back` 会被 argparse 以 required 拒掉）。
    s.add_argument("--status", required=False, default=None, choices=STATUSES)
    s.add_argument("--summary", default="")
    s.add_argument("--package", default=None)
    # ⚠️ --device 收下但**不参与逻辑**（2026-11-02）。
    #
    #    真实踩过：跑 168 时 AI 按 start 的参数习惯写了
    #    `finish --status PASS --device HA2DMRBK`，argparse 直接报
    #    「unrecognized arguments: --device」，AI 只好去掉重试 ——
    #    多花一次往返。finish 本来就不需要设备（连库都不连设备），
    #    但为了"同一个会话的 start/finish 参数风格一致"，收下忽略更省事。
    s.add_argument("--device", default=None,
                   help="（兼容用，收下忽略）设备 serial；finish 不连设备")
    s.add_argument("--id", type=int, default=None,
                   help="收尾指定会话（不给就收尾当前会话）")
    s.add_argument("--handle", type=str, default=None,
                   help="派发话术里的会话句柄（start 返回的 handle 字段原样，"
                        "形如 N 或 N:owner_token）：与本次写入的会话不一致、"
                        "或属主 token 不匹配就直接报错；带属主校验的会话必须给")
    s.add_argument("--ack-crash", action="store_true", dest="ack_crash",
                   help="summary 里的崩溃字样属误报（库里 0 个 crash 事件时判 PASS 才需要）。"
                        "ack 会作为事件落库，可审计")
    s.add_argument("--judge", action="store_true", dest="judge",
                   help="判定段提交：会话已由 finish --status PASS 封包进入判定段，"
                        "按事实包逐条判定后用本开关落终态")
    s.add_argument("--verdicts", default="",
                   help="判定段的逐条结论 JSON（首选；@文件 或 --verdict-file 二选一），"
                        "形如 {\\\"1\\\":{\\\"v\\\":\\\"PASS\\\",\\\"facts\\\":[12]},\\\"3\\\":{\\\"v\\\":\\\"BLOCKED\\\",\\\"why\\\":\\\"...\\\"}}")
    s.add_argument("--verdict-file", default=None, dest="verdict_file", metavar="PATH",
                   help="逐条结论 JSON 的路径（文件内容同上；与 --verdicts 二选一，都给以文件为准）")
    s.add_argument("--back", action="store_true", dest="back",
                   help="判定段重开：解封事实包、退回执行段补卡/重测（单独 finish --back，"
                        "或 finish --judge --back；每会话上限 5 次）")

    # ★ 两段式：事实卡（执行段写 / 判定段只读）
    s = sub.add_parser("facts", help="事实卡：执行段落卡（记录观察点/实测原文/是否没验到）")
    s.add_argument("--list", action="store_true", dest="list_facts",
                   help="只读：列出该会话已落事实卡 + 覆盖摘要")
    s.add_argument("--expect-id", type=int, default=None, dest="expect_id",
                   help="清单里第几条预期（1 起，清单见 start 返回的 expect_items）")
    s.add_argument("--expect", default="",
                   help="不想数编号就给预期文本，会自动对到清单里的某一条")
    s.add_argument("--observed", default="",
                   help="实测原文：文案/开/关/颜色/条目数；--missing 时可省或写缺什么")
    s.add_argument("--point", default="",
                   help="观察点：第几步 / 哪个界面 / 哪个控件")
    s.add_argument("--missing", action="store_true",
                   help="这条没验到（覆盖缺口，不是产品缺陷）")
    s.add_argument("--note", default="", help="备注（可选）")
    s.add_argument("--event-id", type=int, default=None, dest="event_id",
                   help="绑定的事件 id；必须带证据。不给则自动绑最新带证据事件")
    s.add_argument("--id", type=int, default=None, help="指定会话（默认当前）")
    s.add_argument("--handle", type=str, default=None,
                   help="start 返回的 handle 原样整串（形如 sid:owner_token）："
                        "按它定位会话并通过属主校验，与本次实际写入的会话"
                        "不一致就直接报错")

    # ★ 事实卡批量：一次落多条（多预期/重测后重新观察都走它；替代 N 次 facts 调用）
    sb = sub.add_parser("facts-batch",
                        help="批量落事实卡：一次写多条（任一不合法整批不写；回退/补卡的快路）")
    sb.add_argument("--file", required=True, help="JSON 数组文件（utf-8），每项一条卡")
    sb.add_argument("--id", type=int, default=None, help="指定会话（默认当前）")
    sb.add_argument("--handle", type=str, default=None,
                    help="start 返回的 handle 原样整串（带属主校验）")

    s = sub.add_parser("resume", help="崩溃终止后人工确认继续（清除终态）")
    s.add_argument("--id", type=int, required=True)
    s.add_argument("--note", default="", help="恢复原因，随事件入库")

    s = sub.add_parser("perm-intent",
                       help="声明/查看/清除权限响应意图（act/observe 遇到权限弹窗时按此自动响应）")
    s.add_argument("--action", default=None, choices=["grant", "deny"],
                   help="遇到权限弹窗点【同意】(grant) 还是【拒绝】(deny)")
    s.add_argument("--perm", default="",
                   help="权限类型标记（如 media_images/camera/location），仅用于记录")
    s.add_argument("--clear", action="store_true", help="清除意图（分支测完就清）")
    s.add_argument("--show", action="store_true", help="只查看当前意图")
    s.add_argument("--id", type=int, default=None, help="指定会话（默认当前）")

    _ls = sub.add_parser("list", help="最近的会话（默认 20 条，--limit 0 = 全部）")
    _ls.add_argument("--limit", type=int, default=None,
                     help="最多返回几条（0 = 全部）。不给时：无过滤条件默认 20 条；"
                          "带 --status/--title-contains 则返回全部匹配，不截断。"
                          "显式传 --limit 时，过滤后的结果也按它截断")
    _ls.add_argument("--status", default=None, choices=list(STATUSES) + ["running"],
                     help="只看某个结论")
    _ls.add_argument("--title-contains", default=None, dest="title_contains",
                     help="标题含这段文字（在全部记录里筛；没显式传 --limit 时返回全部匹配，不截断）")
    _st = sub.add_parser("stats", help="结果统计（只读）：通过率 / 抖动预期 / 单次开销")
    _st.add_argument("--flaky", action="store_true", help="同一句预期跨轮结论反了的抖动清单")
    _st.add_argument("--min-runs", type=int, default=2, dest="min_runs",
                     help="配合 --flaky：至少跑过几轮才算（默认 2）")
    _st.add_argument("--efficiency", type=int, default=None, metavar="SID",
                     help="某个会话的开销：act / observe / swipe / cp_miss / ratio")
    sub.add_parser("current")
    _rp = sub.add_parser("report",
                         help="逐条预期对照报告（只读）：expect｜actual｜status，"
                              "FAIL/BLOCKED 置顶 —— 报告读观察，不读 summary 散文")
    _rp.add_argument("--id", type=int, default=None, metavar="SID",
                     help="某个会话（不给则列所有已收尾会话，FAIL/BLOCKED 会话排前）")
    sub.add_parser("devices", help="列出在线 Android 设备（多设备开工第一步）")
    _doc = sub.add_parser("doctor",
                          help="派发前对账：running 会话/会话号/设备锁/拒绝流水 → "
                               "verdict + exit code（0=可派发，1=有告警，2=有硬拦截）")
    _doc.add_argument("--serial", default=None,
                      help="多设备：只对本机对账（running 会话按 device 过滤、锁/拒绝流水按机）")
    # abandon 以前只解绑指针，**不动 sessions.status** —— 于是被放弃的会话
    # 永远停在 'running'：列表里看着还在跑、仪表盘 running_n 一直不归零
    # （2026-11-09 本机踩过：自测误开的 #51 就是这么变成僵尸的）。
    # 现在它写一条终态收尾。为什么用 ERROR 不用 BLOCKED：BLOCKED 在产品口径里
    # 是「用例的前置不成立、没机会验证」，算缺陷线索；而作废会话是「这条根本没跑」，
    # 进 ERROR 桶（db.session_stats 单列 error_n，日报趋势里落 other），
    # 不会污染 PASS/FAIL/BLOCKED 三条统计。summary 前缀「作废：」让记录自解释。
    a = sub.add_parser("abandon",
                       help="作废一个会话：写终态收尾 + 解绑指针（不产出用例结论）")
    a.add_argument("--id", type=int, default=None,
                   help="会话 id；缺省 = 当前指针指向的会话")
    a.add_argument("--reason", default="",
                   help='作废原因（必填，写进 summary，如 --reason "title 写错重开"）')
    a.add_argument("--device", default=None, help="（兼容用，收下忽略）")

    # reap：批量回收"僵尸会话"（status 还是 running，但早就没人动了）。
    #
    # 为什么必须有：start 的防重复检查只有拦截、没有出口。
    # 实测 2026-11-17 连续三次被残留会话堵住（#1000216/#1000217/#1000218，
    # 都是子 Agent 被中途停止留下的），每次都要人工 abandon 才能继续。
    # 根因不在工具，而在"没有自动收尸机制"。
    r = sub.add_parser("reap",
                       help="回收僵尸会话：把长时间无新事件的 running 会话"
                            "按 ERROR 收尾（不算用例结论）")
    r.add_argument("--idle-min", type=float, default=60.0, dest="idle_min",
                   help="多久没有新事件算僵尸（分钟，默认 60）。"
                        "实测正常跑测试时事件间隔 P99.5 只有 2.4 分钟，60 分钟极安全")
    r.add_argument("--id", type=int, default=None,
                   help="只处理指定会话（仍受 --idle-min 约束）")
    r.add_argument("--dry-run", action="store_true", dest="dry_run",
                   help="只列出会被回收的会话，不动库")

    args = p.parse_args()

    # ★ 两段式：facts 只有当 --list 时是只读；写路径（facts --expect-id ...）要过可写检查。
    _is_read_only_cmd = (args.cmd in _READ_ONLY_CMDS
                         and not (args.cmd == "facts"
                                  and not getattr(args, "list_facts", False)))
    if not _is_read_only_cmd:
        require_writable_storage(args.cmd)

    # ══════════════════════════════════════════════════════════════
    # ★ 先做参数校验，**再**建运行目录
    #
    #   顺序反过来会：`session.py start --title X`（漏了 --input）先
    #   建出一个空的 run_history/<uuid>/ 目录、再报错退出，工作目录里
    #   堆一堆空 uuid 目录，看起来像"跑过了"。
    #
    #   现在：不合法就直接退，一个字节都不写。
    # ══════════════════════════════════════════════════════════════
    db = get_db()

    if args.cmd == "start":
        # ⚠️ 防重复 start（2026-11-02 新增）。
        #
        #    真实事故（10-31 跑 46）：同一目录下建了两个会话 ——
        #      session 1  跑 4 个事件后就被抛弃 → 永远停在 running
        #      session 2  235 个事件 / 32 分钟
        #    旧 session 成了孤儿，既没结论也没人管，污染统计。
        #
        #    根因：`start` 只在「没有 record 目录」时才新建目录，
        #    但**每次都无条件新建 session** 并覆盖 current 指针。
        #
        #    处置：发现还有 running 会话就停下，并给两条明确出路 ——
        #    不要静默新建，也不要硬拦（AI 可能确实需要重开）。
        _guard_no_running_session(db, args.device)

        # ── 定位这条用例是哪份 md 文件 ──────────────────────────────
        #
        # ★ 用例的**唯一真相是磁盘上的 md 文件**（2026-11-17 用户裁决：
        #   「case 表整个删掉」）。数据库里不再有用例表，所以这里只做一件事：
        #   把 `--case` 给的标识解成一份 md，读它的标题行和正文。
        #
        # 标识接受两种写法：
        #   · 纯编号      `--case 176`
        #   · 模块_编号   `--case 图库导入入口_168`
        # 编号在本应用内**已有重号**（启动应用_03 vs 重要日倒数_03），
        # 所以重号时必须用后者；一个编号只命中一条时写编号就行。
        _case_file = find_case_file_by_ref(args.case_id, args.package)
        if _case_file is not None:
            # 文件头是 `# com.zui.calendar_176` 这种标题行，正文才是用例
            _raw = _case_file.read_text(encoding="utf-8", errors="replace")
            title = _raw.splitlines()[0].lstrip("# ").strip() if _raw else None
            user_input = _raw
        else:
            title = maybe_file(args.title) if args.title else None
            user_input = maybe_file(args.input) if args.input else None
        if not title or not user_input:
            raise SystemExit("需要 --case <编号>"
                             "（编号在本应用内重复时写 模块_编号）"
                             "或 --title/--input（新用例，中文长文本用 @文件）")

        # ★ 设备互斥锁（2026-12-03，#367 事故）：start 会做一串设备操作
        #   （logcat setup / 常亮 / 输入法 / 冷启动复位）。锁被占 = 另一个执行者
        #   正在设备上 → 在**建会话、建目录之前**就中止，被拒的 start 不留任何残留。
        import guard
        guard.acquire_device_lock("session.start", serial=args.device)
        # ★ 拿到锁之后必须再查一次（清单 #5）：上面那次检查在锁之外，两个并发
        #   start 都能通过它；先拿到锁的那个建完会话退出、释放锁，后拿到的这个
        #   若不重查，就会在同一台设备上开出第二个 running。
        _guard_no_running_session(db, args.device)

        # ★ 多设备（2026-12-09）：在线数 != 1 台时必传 --device，绝不猜。
        #   单设备路径不变（args.device 可省）。
        from common import online_serials
        _online = online_serials()
        if len(_online) != 1 and not args.device:
            raise SystemExit(
                f"当前在线 {len(_online)} 台设备（{'、'.join(_online) or '0 台'}），"
                "必须显式指定 --device <SN>：\n"
                "  session.py devices    # 列出在线设备\n"
                "  session.py start ... --device HA24ELYE")
        _device_offline_note = ""
        if args.device and _online and args.device not in _online:
            # 不硬拦：start 的设备操作本就是 best-effort（离线也能建会话）。
            # 但要在 note 里说清，别让执行者以为已经绑上并操作了这台设备。
            _device_offline_note = (
                f"⚠️ --device {args.device} 当前不在线（在线：{'、'.join(_online)}）；"
                "会话已绑定该 serial，但设备操作会失败，连上前请确认")

        # ★ 全局占用表检查（2026-12-10 用户裁决：占用状态记库里，绑离线设备的
        #   running 会话硬拦）。此前只查本设备指针（current_session.{SN}），
        #   换插设备后旧设备（已离线）的 running 会话挡不住新设备 start ——
        #   实测 #20 绑 HA24ELYE（已拔），HA2GYP3R 照样开出第二个 running。
        #   判据：查全局 running_occupancy()，逐条分类——
        #     a) 占本设备          → 上面 _cur 检查已拦（指针缺失也兜得住）
        #     b) 占其他**在线**设备 → 合法并行，放行（2026-12-09 多设备需求）
        #     c) 占其他**离线**设备 → 硬拦：设备都不在了还在"跑"，必是残留
        #     d) device=None       → warning 不拦（老会话过渡兼容，同 doctor 口径）
        _occ = db.running_occupancy()
        _offline_block = [o for o in _occ
                          if o["device"] and o["device"] != args.device
                          and o["device"] not in _online]
        # ★ 僵尸出口（2026-12-15，同上裁决）：占着离线设备的 running 若已
        #   空闲 ≥30 分钟，按僵尸就地回收后放行；不足阈值的仍硬拦（可能是
        #   设备闪断、执行者还活着）。
        if _offline_block:
            _still_block = []
            for o in _offline_block:
                _z = _reap_stale_at_start(db, o["id"], "离线设备占用检查")
                if _z:
                    print(f"⚠️ 已自动回收僵尸会话 #{_z['id']}「{_z['title']}」"
                          f"（占用已离线设备 {o['device']}，{_z['idle_min']:g} "
                          f"分钟无新事件，落 {_z['status']}）—— start 继续",
                          file=sys.stderr)
                else:
                    _still_block.append(o)
            _offline_block = _still_block
        if _offline_block:
            _lines = []
            for o in _offline_block:
                _idle = (f"，已 {o['idle_min']:.0f} 分钟无新事件"
                         if o["idle_min"] is not None else "，最后活动时间不可读")
                _lines.append(
                    f"  会话 #{o['id']}「{o['title']}」（{o['kind']}）占用 {o['device']}"
                    f"（当前不在线），始于 {o['started_at']}{_idle}")
            raise SystemExit(
                "有 running 会话占用着【已离线】的设备，疑似残留，不允许再开会话：\n"
                + "\n".join(_lines)
                + "\n\n"
                "  设备都不在线了会话还在 running —— 不是真有人在跑，是没人收尾。\n"
                "  你该做的：停下，不要自己清理，把这条报错原样报给主 Agent。\n"
                "  主 Agent 该做的：人工确认后清掉残留（先 reap --dry-run 看清单）：\n"
                "    session.py reap                # 按 ERROR 收尾回收，不算用例结论\n"
                "    session.py abandon --id <N> --reason \"设备已离线，残留清理\"\n"
                "\n"
                "  （不提供 --force 绕过；"
                "清理残留的唯一正路 = reap / abandon / finish --id，由主 Agent 裁决）")

        # 只有通过重复会话检查和参数校验后才建运行目录。
        _rec = new_record_dir()
        os.environ["ANDROID_TEST_RECORD"] = str(_rec)
        print(json.dumps({"record_dir": str(_rec)}, ensure_ascii=False))

        # ★ A1 会话属主：token 在本进程生成、只随本 stdout 输出一次。
        #   此后设备调用句柄 = f"{sid}:{token}"；check/finish 的 --handle 同值。
        owner_token = secrets.token_hex(8)
        sid = db.start_session(title, user_input, args.device,
                               kind="diag" if args.diag else "test",
                               run_id=_rec.name, owner_token=owner_token)
        # ★ 写入侧也要按设备走。以前 start 不带 serial（写机器级 current_session），
        #   收尾却按 serial 去清（clear_current(sid, serial=row["device"])）——两头根本
        #   不是同一个文件，机器级那份没人清，盘上就留下一条指向已收尾会话的
        #   指针（2026-12-10 的 17 号）。收尾侧现在改成按值抹（见 finish），这里把
        #   写入侧摆正：给了 --device 就写 current_session.<SN>。
        set_current(sid, serial=args.device)
        # ★ 归属句柄：此后**每一次设备调用都带 handle=<这个 sid>**。工具拿它回库
        #   校验两件事 —— 会话还开着吗、它自己的运行目录是哪个；任一不成立就地
        #   报错、不碰设备、不落证据。运行目录的归属只有 `sessions.run_id` 一个
        #   来源，磁盘上不再有任何"当前目录"指针。
        print(json.dumps({"sid": sid, "handle": f"{sid}:{owner_token}",
                          "owner_token": owner_token,
                          "note": "每次设备调用带 handle=这个handle字段原样（sid:owner_token）；"
                                  "check/finish 的 --handle 同值；会话收尾后句柄即失效"},
                         ensure_ascii=False))
        # ★ 清单 #28：会话已经建好、指针已写，此后任何一步抛异常都会留下
        #   一个没人收尾的 running 会话 + 一条指向它的僵尸指针（并且占着设备）。
        #   这里兜住：异常时把会话按 ERROR 作废、摘掉指针，再原样抛出。
        try:
            if args.package:
                # 显式声明优先：首个 observe 的 backfill 不会覆盖已有值
                db.set_package(sid, args.package)
            related = [x.strip() for x in args.related.split(",") if x.strip()]
            if related:
                db.set_related(sid, related)
            # 扩 logcat 缓冲区防冲（-G 5M）+ 清 crash 缓冲区归因；设备不在也不影响建会话
            from common import try_connect
            d = try_connect(args.device)
            if d is not None:
                notes = []
                for cmd, okmsg in (("logcat -G 5M", "logcat 缓冲区已扩到 5M"),
                                   ("logcat -b crash -c", "crash 缓冲区已清空")):
                    try:
                        d.shell(cmd)
                        notes.append(okmsg)
                    except Exception:
                        notes.append(f"{cmd} 失败（可手动 logcat.py setup / clear）")

                # ★ 翻转检测：记录被测 App 版本 —— 上次 FAIL 这次 PASS 时，
                #   "版本变没变"是判断真修好还是假 PASS 的客观锚点（不靠 AI 记忆）。
                try:
                    # ★ review：u2 的 shell() 返回 ShellResponse 对象（truthy），不是 str ——
                    #   直接把它给 re.search 会 TypeError 然后被 except 吞掉，版本锚点静默失效。
                    #   取 .output（与 common.capture 前景、state._perm_granted 同口径）。
                    _ver_txt = (d.shell(f"dumpsys package {args.package}").output or "") if args.package else ""
                    _vm = re.search(r"versionName=([^\s]+)", _ver_txt or "")
                    if _vm:
                        db.set_app_version(sid, _vm.group(1))
                        notes.append(f"被测版本 {_vm.group(1)}")
                except Exception as _ver_err:  # noqa: BLE001
                    notes.append(f"被测版本读取失败：{_ver_err}")

                # ── 屏幕常亮：测试过程中不许灭屏 ────────────────────────────
                # 灭屏的代价不是「白等」那么简单：屏幕一黑，UI 树和截图都拿不到，
                # AI 会判成「控件找不到」，然后按 2 次上限记 BLOCKED —— 一条用例
                # 就这么废了，而真实原因只是设备省电。
                #
                # `svc power stayon true` 对应「充电时不锁屏」，插着 USB 就一直亮。
                # **开了不还原**（用户 2026-11-06 的裁决：「只开不管，一直保持常亮」）：
                # 还原反而会在收尾和下一轮开工之间留一个灭屏窗口。
                # 失败不阻断开工 —— 屏幕设置不成功也该把用例跑完，只在 note 里写明。
                try:
                    d.shell("svc power stayon true")
                    notes.append("屏幕常亮已开启（stayon true）")
                except Exception as e:  # noqa: BLE001
                    notes.append(f"屏幕常亮设置失败：{e}（跑的过程中可能灭屏）")

                # ── u2 输入法：换成 AdbKeyboard 并设为默认 ──────────────────
                # 为什么在开场做（2026-11-05）：换新设备、做过 OTA、或用户手动切回
                # 搜狗之后，`send_keys(clear=True)` 会直接抛
                #   AdbBroadcastError: ADB_KEYBOARD_CLEAR_TEXT failed: Attempt to read
                #   from field 'ExtractedText.text' on a null object reference
                # 这个报错出现在 act 的输出里，AI 很容易误判成「控件坏了」，
                # 然后按「同一目标最多试 2 次」记 BLOCKED —— 实际是环境没准备。
                #
                # 用 u2 自带能力（_input.py:49 set_input_ime）：没装就先装
                # （内置 assets/app-uiautomator.apk），装了就 ime enable/set +
                # settings put secure default_input_method。已就绪时只花 ~145ms。
                # 不自己在 connect() 里做 —— 那是每次工具调用都付的代价。
                try:
                    d.set_input_ime(True)
                    notes.append(f"输入法已就绪（{d.current_ime()}）")
                except Exception as e:  # noqa: BLE001
                    notes.append(f"输入法设置失败：{e}（会打不了字，先手动确认设备输入法）")
                device_note = "；".join(notes)
            else:
                device_note = "设备未连接（连上后手动跑 logcat.py setup + logcat.py clear）"
            if _device_offline_note:
                device_note = device_note + "；" + _device_offline_note

            # ── 冷启动复位：把起点钉死在「App 冷启动后的首页」────────────────
            # 为什么默认做（2026-10-15 定）：起点如果取决于「上一次停在哪个界面」，
            # 那么用例 YAML 的步骤顺序就没法直接用 —— 复跑时设备可能停在链路中间，
            # 判据对不上，只能靠人去「迁就设备现在在哪」（这正是「融合」要解决的问题）。
            # 冷启动把这个问题从根上消掉：**不管上次停在哪，冷启动后一定在首页**，
            # 于是「从首页按固定路径走到 s1」成为可能，YAML 顺序即可直接执行。
            #
            # ⚠️ 只 force-stop（关进程），**不清数据**。
            # 「清数据」（pm clear / pm revoke）是**用例明确要求**时才做的事
            # （如「首次使用」「清除日历的数据」「测首次授权」）——见 SKILL「清理的范围跟着用例走」。
            # 拿 pm clear 当默认复位＝拿大锤砸一切：会清掉本用例要用的前置数据。
            restart_note = None
            pkg = args.package
            # ★ 结构化回报「这次有没有冷启动」（清单 #11）：原来只混在 note 长句里，
            #   而且只有传了 --package 才会冷启动——执行者看不到「没冷启动」这件事，
            #   以为设备还停在原页面。
            cold_start = {"done": False, "reason": ""}
            if args.no_restart:
                cold_start["reason"] = "传了 --no-restart，已跳过冷启动，起点不固定"
            elif not pkg:
                cold_start["reason"] = ("没传 --package，未冷启动（同时拿不到 last_steps、"
                                        "app_version 为空、崩溃归因可能记成其它进程）")
            elif d is None:
                cold_start["reason"] = "设备未连接，未冷启动"
            if d is not None and pkg and not args.no_restart:
                try:
                    d.app_stop(pkg)
                    d.app_start(pkg)
                    cold_start = {"done": True, "reason": f"已 force-stop + 启动 {pkg}（不清数据）"}
                    restart_note = f"已冷启动复位 {pkg}（起点固定为 App 首页）"
                    # ★ 落位自动确认（2026-12-04 裁决：这是工具行为，不归知识卡管）。
                    #   start 自己看清"落到哪了"并把 activity 落 note 事件——
                    #   steps.yaml 的「起始页面」从这里锚定（export_steps 取首条带
                    #   activity 的事件），执行者不再需要为"确认在哪"补拍一帧。
                    #   未落位（隐私弹框/锁屏/启动慢）才由它明确指示"先 observe 一帧"。
                    try:
                        import time as _t
                        _t.sleep(1.2)
                        cur = d.app_current() or {}
                        fa = f"{cur.get('package') or '?'}/{cur.get('activity') or '?'}"
                        db.log_event(sid, "note", "session", f"冷启动落位 {fa}",
                                     {"activity": fa, "package": cur.get("package")})
                        if cur.get("package") == pkg:
                            restart_note = (f"已冷启动复位 {pkg}，落位确认 {fa}"
                                            "——start 已代查，无需再拍帧确认在哪；"
                                            "要当前页 rid 清单才 observe，且只拍一次")
                        else:
                            restart_note = (f"已冷启动复位 {pkg}，但**未落位**：前台是 {fa}"
                                            "（隐私弹框/锁屏/启动慢都可能）——"
                                            "先 observe 一帧处理，再开始用例")
                    except Exception:  # noqa: BLE001  探测失败不拖垮 start
                        pass
                except Exception as e:  # noqa: BLE001
                    cold_start = {"done": False, "reason": f"冷启动失败：{e}"}
                    restart_note = f"冷启动复位失败：{e}（起点未固定，需自行确认当前界面）"
            elif args.no_restart:
                restart_note = "已跳过冷启动复位（--no-restart），**起点不固定**，需自行确认当前界面"
            if restart_note:
                device_note = f"{device_note}；{restart_note}"

            # 录屏在 App 冷启动后开始，落入本次唯一 run_history 目录。
            # 录屏是辅助证据；环境不支持时只提示，不阻断测试用例。
            video_note = "录屏未启动（设备未连接）"
            if d is not None:
                try:
                    _serial = args.device or getattr(d, "serial", None)
                    _size = d.window_size()
                    _video = start_video_recording(_serial, current_record_dir(), _size)
                    video_note = ("录屏已启动"
                                  if _video.get("started")
                                  else f"录屏未启动：{_video.get('reason') or '未知原因'}")
                except Exception as _video_error:
                    video_note = f"录屏未启动：{_video_error}"
            device_note = f"{device_note}；{video_note}"

            (STORAGE_DIR / f".crash_seen_{sid}").unlink(missing_ok=True)
            out = {"ok": True, "session_id": sid, "related": related,
                   "cold_start": cold_start,
                   "note": f"后续 observe/act/read 自动记入本会话；{device_note}"}
            if not args.package:
                out.setdefault("warnings", []).append(
                    "start 没带 --package：不冷启动、拿不到 last_steps、app_version 为空，"
                    "被测包崩溃还可能被记成其它进程。派发话术应带 --package 和 --device")

            # ★ 环境探测：告诉 AI 这台机器上该用什么 shell 语法。
            #
            #   用户要求：「skills 应该能够根据当前用户的设备情况。
            #             自动调整命令的格式和写法。而不是我们强制限定死。」
            #
            #   所以不是让 AI 自己猜、也不是在 SKILL 里写死"Windows 用 PS"，
            #   而是在开场把探测结果直接给它。
            out["env"] = detect_shell()
            # 知识卡浮现：有卡就提示路径 + 小节索引（按卡键去重，见 common.knowledge_hint_key）
            #
            # ★ N-05：去重键从「会话级布尔」改成「按卡」。这里 args.package 可能为空
            #   （start 时还没看到设备），那就 key="" 不提示、不落标记，
            #   留给第一个 observe 补 —— 与原来的行为一致。
            _kkey = knowledge_hint_key(args.package)
            hint = (knowledge_hint(args.package, shown_keys=db.knowledge_hint_keys(sid))
                    if _kkey else None)
            if hint:
                out["knowledge_hint"] = hint
                # 只要发出了 hint 就落标记（无卡包也有 system_card 提示，同样别重复发）
                db.mark_knowledge_hint(sid, _kkey)
            # 上次走过的跳转步骤：纯参考，不自动执行。
            # 每次跑同一条用例，AI 都要重新摸「更多按钮在哪、菜单里哪个是课程表」——
            # 这些是机械跳转，finish 时已经导出到 steps.yaml，开场给它看。
            # ★ 预期清单随 start 返回：执行时清单就在手边，不必再专门跑命令查。
            #   勾到哪了由每次 check 的返回（remaining / remaining_ids / hint）顺带给出。
            #   整条链路只有「check 顺手记一条」这一个判定动作，没有「专门检查」。
            try:
                _items = _checklist(db, sid)
                if _items:
                    out["expect_items"] = [
                        {"id": it["id"], "label": it["label"], "text": it["text"]}
                        for it in _items
                    ]
            except Exception as e:  # noqa: BLE001
                out.setdefault("warnings", []).append(
                    f"预期清单读取失败（{e}）——check / finish 会因同一原因被拒，先报给主 Agent")
            try:
                steps = steps_hint(args.package, title, user_input)
                if steps:
                    out["last_steps"] = steps
            except Exception as e:  # noqa: BLE001
                out.setdefault("warnings", []).append(f"步骤提示读取失败：{e}")
            # ★ 翻转检测：同用例上次若 FAIL/BLOCKED，开场就把"上次为什么没过"摔给 Agent。
            #   上次 FAIL → 本次判 PASS 时 check 会硬要求自检理由；BLOCKED → 只提醒。
            try:
                _rc = _reversal_context(db, sid)
                if _rc and _rc.get("prev_status") in ("FAIL", "BLOCKED"):
                    _fails = [{"expect_id": k, "actual": (v.get("actual") or "")[:300]}
                              for k, v in _rc["prev_findings"].items()
                              if v.get("status") in ("FAIL", "BLOCKED")]
                    out["reversal_watch"] = {
                        "prev_run": _rc["prev_id"],
                        "prev_verdict": _rc["prev_status"],
                        "prev_version": _rc["prev_version"],
                        # ★ 复审缺口1：title 兜底命中的基准可信度有信号了 ——
                        #   用例改名后 title 匹配会失配，Agent/WebUI 据此提示
                        "matched_by": _rc.get("matched_by"),
                        "prev_failures": _fails,
                        "rule": ("本次若把上次 FAIL 的预期判 PASS，check 会要求 --reversal-why 自检，"
                                 "理由永久写进 finding note"),
                    }
            except Exception:  # noqa: BLE001
                pass
            print(json.dumps(out, ensure_ascii=False))
        except BaseException as _start_err:
            _abort_started_session(db, sid, _start_err)
            raise
    elif args.cmd == "finding":
        sid = _sid_or_exit(db, args)
        # ★ B-2：判定段里 finding 一律拒（含 PASS）—— 只加阶段闸；
        #   **不改**执行段 finding --status PASS 的既有拒绝行为（test_checklist 钉住）。
        _judge_only_reject(db, sid, "finding 写入（判定段只读不操作）")
        # ★ 有清单时 PASS 只能走 check：finding 没有「证据绑当帧 + 两次勾选之间
        #   必须有新动作」的门禁，放它写 PASS 等于把 checklist 护栏整个拆掉。
        #   用户裁决（2026-11-29）：「代码确定就不依赖 Agent；假 PASS 比判 FAIL 更危险」。
        if args.status == "PASS" and _checklist(db, sid):
            raise SystemExit(
                "这条用例有预期清单，PASS 必须用 check 一条一条勾"
                "（证据自动绑当帧、两次勾选之间要有新动作）。\n"
                "  finding 只在没有清单（自由文本用例）时用。")
        _exp_text = maybe_file(args.expect)
        _eid, _elab = _resolve_expect_id(db, sid, _exp_text,
                                          getattr(args, "expect_id", None))
        # ★ 翻转闸门（清单 #26）：finding 原来完全没有。无清单用例的 finding
        #   往往没有 expect_id，没法逐条比，所以退到用例级：上次整条 FAIL、
        #   这次写 PASS，同样要 --reversal-why。
        _note = maybe_file(args.note)
        _fwhy = (getattr(args, "reversal_why", "") or "").strip()
        _marker = _case_level_reversal_gate(db, sid, args.status, _eid, _fwhy)
        if _marker:
            _note = f"{_note}；{_marker}" if _note.strip() else _marker
        fid = db.add_finding(sid, args.status, _exp_text,
                             maybe_file(args.actual), _note,
                             event_ids=args.event_id,
                             expect_id=_eid, expect_label=_elab)
        emit(True, {"finding_id": fid, "evidence_event_ids": args.event_id,
                    "expect_id": _eid, "expect_label": _elab})
    elif args.cmd == "facts":
        # ★ 两段式：写事实卡（--list 是只读分支）。写入只在执行段；判定段拒写。
        sid = _sid_or_exit(db, args)
        if args.list_facts:
            _items, _cl_err = [], ""
            try:
                _items = _checklist(db, sid)
            except ExpectationParseError as _ce:
                _cl_err = str(_ce)
            _facts = db.facts_of(sid, args.expect_id)
            # 覆盖口径与封包/判定同源：db.coverage_of 原始结构 +
            # `_coverage_struct`（ok/missing_items/missing_fact_ids）一起给，
            # 免得执行者和工具算完对不上（旧版只给前者，seen 键名各异）。
            _cov_raw = db.coverage_of(sid, _items if _items else None)
            _row = db.get_session(sid) or {}
            emit(True, {"ok": True, "session_id": sid,
                        "stage": _facts_stage(db, sid),
                        "sealed": bool(_row.get("facts_sealed")),
                        "facts": _facts,
                        "coverage": dict(_cov_raw, **{
                            k: v for k, v in _coverage_struct(_cov_raw).items()
                            if k not in _cov_raw}),
                        "blockers": _coverage_blockers(_cov_raw),
                        "count": len(_facts),
                        "latest_ids": _latest_fact_ids(_facts),
                        **({"error": _cl_err} if _cl_err else {})})
        else:
            _judge_only_reject(db, sid, "facts 写入")
            _items = _checklist(db, sid)
            if args.expect_id is not None:
                _eid = args.expect_id
                if not any(it["id"] == _eid for it in _items):
                    raise SystemExit(
                        f"清单里没有第 {_eid} 条预期（共 {len(_items)} 条，"
                        "清单见 start 返回的 expect_items）—— expect_id 不合法，拒绝落卡")
            else:
                _txt = maybe_file(args.expect)
                if not _txt.strip():
                    raise SystemExit("要指定给哪条预期落卡：--expect-id N（或 --expect \"预期文本\"）")
                _eid, _ = _resolve_expect_id(db, sid, _txt, None)
                if _eid is None:
                    raise SystemExit(
                        "这句 expect 对不上用例原文的任何一条预期 —— expect_id 不合法，拒绝落卡。\n"
                        "  对照 start 返回的 expect_items，再用 --expect-id N 指定")
            _observed = maybe_file(args.observed)
            _point = maybe_file(args.point)
            _note = maybe_file(args.note)
            if not args.missing and not str(_observed).strip():
                raise SystemExit(
                    "事实卡要 --observed 实测原文（看到什么/读到什么）；"
                    "真没验到就加 --missing 并写原因")
            _prev = db.facts_of(sid, _eid)      # 本预期已有的卡（审计用）
            _fid = db.add_fact(sid, _eid, observed=_observed, point=_point,
                               missing=bool(args.missing), note=_note,
                               event_id=args.event_id)
            _all = db.facts_of(sid)
            _one = [f for f in _all if f["id"] == _fid]
            _one = _one[0] if _one else {}
            # ★ C-1 审计：同一预期多张卡时判定只看最新那张；旧卡不删不洗白，
            #   这里把「哪张被最新卡取代」写进事件流（事后能追）。
            _superseded = [{"fact_id": f["id"], "missing": int(f.get("missing") or 0),
                            "observed": (f.get("observed") or "")[:120]}
                           for f in _prev]
            if _superseded:
                db.log_event(sid, "facts", "session facts",
                             "预期%s 落新卡 #%s（取代 %d 张旧卡的判定地位）"
                             % (_eid, _fid, len(_superseded)),
                             data={"expect_id": _eid, "fact_id": _fid,
                                   "latest_fact_id": _fid,
                                   "superseded": _superseded})
            _cov_w = db.coverage_of(sid, _items)
            emit(True, {"ok": True, "session_id": sid, "fact_id": _fid,
                        "expect_id": _eid, "point": _point,
                        "observed": _observed, "missing": bool(args.missing),
                        "event_id": _one.get("event_id"),
                        "latest_fact_id": _fid,
                        "superseded_fact_ids": [f["id"] for f in _prev],
                        "coverage": _coverage_struct(_cov_w),
                        "blockers": _coverage_blockers(_cov_w),
                        "hint": (("事实卡已落。逐条落完覆盖缺口时再 finish --status PASS"
                                  " 封包进入判定段") if _coverage_blockers(_cov_w) else
                                 "事实卡已落、覆盖已齐：check 勾草稿 → finish --status PASS 封包")})
    elif args.cmd == "facts-batch":
        # ★ 一次落多条事实卡（D 项）：执行段专用。**任一不合法整批不写** ——
        #   与 findings-batch 同口径（避免写一半：前面的卡落进去、后面的失败）。
        #   每项形如 {"expect_id": 1, "observed": "...", "point": "...",
        #             "missing": false, "event_id": 12}（expect_id 可写数字或数字串）。
        sid = _sid_or_exit(db, args)
        _judge_only_reject(db, sid, "facts-batch 写入（判定段只读不操作）")
        _items_b = _checklist(db, sid)
        try:
            _raw_b = Path(maybe_file(args.file)).read_text(encoding="utf-8-sig")
            _batch = json.loads(_raw_b)
        except (OSError, ValueError) as exc:
            raise SystemExit(f"读不了事实卡文件：{exc}")
        if not isinstance(_batch, list) or not _batch:
            raise SystemExit('文件内容要是非空数组：每项 {"expect_id":1,"observed":"..."}')
        # ① 先做**全部结构校验**（不再写库）
        _prep = []
        _known_ids = {it["id"] for it in _items_b}
        for _i, _it in enumerate(_batch, 1):
            if not isinstance(_it, dict):
                raise SystemExit(f"第 {_i} 项不是对象")
            try:
                _e = int(_it.get("expect_id"))
            except (TypeError, ValueError):
                raise SystemExit(f"第 {_i} 项 expect_id 必须是正整数，收到 {_it.get('expect_id')!r}")
            if _e < 1 or (_items_b and _e not in _known_ids):
                raise SystemExit(
                    f"第 {_i} 项 expect_id={_e} 不在本会话预期清单里"
                    f"（共 {len(_items_b)} 条）—— expect_id 不合法，整批不写")
            _obs = str(_it.get("observed") or "")
            _miss = bool(_it.get("missing"))
            if not _miss and not _obs.strip():
                raise SystemExit(
                    f"第 {_i} 项（预期{_e}）缺 observed 实测原文；"
                    "真没验到就写 missing:true 并在 observed 里写缺什么")
            _ev = _it.get("event_id")
            if _ev is not None:
                try:
                    _ev = int(_ev)
                except (TypeError, ValueError):
                    raise SystemExit(f"第 {_i} 项 event_id 不是整数：{_it.get('event_id')!r}")
            _prep.append({"expect_id": _e, "observed": _obs,
                          "point": str(_it.get("point") or ""), "missing": _miss,
                          "note": str(_it.get("note") or ""), "event_id": _ev})
        # ② 逐条落库（db.add_fact 有完整性校验；这里已在同一进程同一阶段，
        #    事实卡表不会因并发写坏数据；失败时补偿删除已写的，保证「整批」）。
        _prev_b = {e: db.facts_of(sid, e) for e in {x["expect_id"] for x in _prep}}
        _written = []
        try:
            for _p in _prep:
                _fid = db.add_fact(sid, _p["expect_id"], observed=_p["observed"],
                                   point=_p["point"], missing=_p["missing"],
                                   note=_p["note"], event_id=_p["event_id"])
                _written.append((_fid, _p["expect_id"]))
        except ValueError as exc:
            # 补偿：本批已写的删掉（事件万一写过头也无所谓：facts 行已撤）
            for _fid, _ in _written:
                try:
                    db._conn().execute("DELETE FROM facts WHERE id=?", (_fid,))
                    db._conn().commit()
                except Exception:  # noqa: BLE001
                    pass
            raise SystemExit(f"事实卡批量写入失败（整批撤销，库回到批量前）：{exc}")
        # ③ 审计事件（C-1）+ 覆盖
        for _fid, _e in _written:
            _old = _prev_b.get(_e) or []
            if _old:
                db.log_event(sid, "facts", "session facts-batch",
                             "预期%s 落新卡 #%s（取代 %d 张旧卡的判定地位）"
                             % (_e, _fid, len(_old)),
                             data={"expect_id": _e, "fact_id": _fid,
                                   "latest_fact_id": _fid,
                                   "superseded": [{"fact_id": f["id"],
                                                   "missing": int(f.get("missing") or 0),
                                                   "observed": (f.get("observed") or "")[:120]}
                                                  for f in _old]})
        _all_b = db.facts_of(sid)
        _by_id = {f["id"]: f for f in _all_b}
        _cov_b = db.coverage_of(sid, _items_b)
        emit(True, {"ok": True, "session_id": sid, "count": len(_written),
                    "facts": [_by_id.get(f) for f, _ in _written],
                    "fact_ids": [f for f, _ in _written],
                    "coverage": _coverage_struct(_cov_b),
                    "blockers": _coverage_blockers(_cov_b),
                    "latest_ids": _latest_fact_ids(_all_b),
                    "hint": (("落卡完毕；覆盖仍有缺口，见 blockers/coverage"
                              " —— 补齐后再 check → finish --status PASS")
                             if _coverage_blockers(_cov_b) else
                             "落卡完毕、覆盖已齐：check 勾草稿 → finish --status PASS 封包")})

    elif args.cmd == "check":
        sid = _sid_or_exit(db, args)
        # ★ B-2：判定段**一律**拒 check（含 --status FAIL/BLOCKED）—— 判定段是
        #   只读事实包，结论只能由 `finish --judge` 的逐条 JSON 落。
        _judge_only_reject(db, sid, "check 写入（判定段只读，结论只能由 finish --judge 提）")
        items = _checklist(db, sid)
        if not items:
            raise SystemExit(
                "这条用例的原文里解析不出「预期结果」段，没有可勾的清单。\n"
                "  常见原因：start 时没传 --case，或 user_input 不是用例原文。\n"
                "  这种情况用 session.py finding --status ... --expect ... --event-id ... 记")
        target = None
        if args.expect_id is not None:
            for item in items:
                if item["id"] == args.expect_id:
                    target = item
                    break
            if target is None:
                raise SystemExit(f"清单里没有第 {args.expect_id} 条预期"
                                 f"（共 {len(items)} 条，清单见 start 返回的 expect_items）")
        else:
            _text = maybe_file(args.expect)
            if not _text.strip():
                raise SystemExit("要指定勾哪一条：--expect-id N（或 --expect \"预期文本\"）")
            _eid, _ = _resolve_expect_id(db, sid, _text, None)
            if _eid is None:
                raise SystemExit(
                    "这句 expect 对不上用例原文的任何一条预期。\n"
                    "  对照 start 返回的 expect_items，再用 --expect-id N 指定")
            for item in items:
                if item["id"] == _eid:
                    target = item
                    break
        if target["status"]:
            raise SystemExit(
                f"第 {target['id']} 条已经勾过了（{target['status']}，"
                f"finding #{target['finding_id']}）。\n"
                "  判错了就在 summary 里写「更正 finding#N」，不要重复占位。")
        frame, why = _check_gate(db, sid)
        if frame is None:
            raise SystemExit(why)
        # ★ 翻转硬门禁：上次 FAIL 这条、这次要判 PASS —— 没写自检理由不放行。
        #   把上次 FAIL 的实际现象当面摔给 Agent，逼它回答"版本变了/bug 修了/
        #   还是上次判错了"，不许糊里糊涂勾过去（假 PASS 比误判 FAIL 更危险）。
        _rev_ctx = _reversal_context(db, sid)
        _is_rev, _rev_pf, _rev_kind = _reversal_of(
            _rev_ctx, target["id"], args.status)
        _unk = _reversal_unknown(_rev_ctx, args.status, args.reversal_why)
        if _unk:
            raise SystemExit(_unk)
        if _is_rev and _rev_kind == "FAIL" and not args.reversal_why.strip():
            raise SystemExit(
                "第 %s 条上次判 FAIL，这次要判 PASS —— 必须先自检为什么翻转。\n"
                "  上次 FAIL 的实际现象：%s\n"
                "  请回答：是版本变了、bug 修了，还是上次判错了？\n"
                "  用 --reversal-why \"本次版本 x→y，复现步骤已失效\" 写结论；"
                "理由会永久记进 finding note。"
                % (target["label"], (_rev_pf.get("actual") or "")[:300]))
        _note = maybe_file(args.note)
        if _rev_pf is not None:
            # ★ review BUG-2：BLOCKED→PASS 是软提醒（不拦），未写理由时
            #   不能写成光秃秃的"（未写理由）"—— 看记录的人会以为是 Agent
            #   故意留空。点明这是软提醒路径，不是漏写。
            _why = (args.reversal_why.strip()
                    or ("（未写理由，BLOCKED→PASS 为软提醒）" if _rev_kind == "BLOCKED"
                        else "（未写理由）"))
            _marker = (f"【翻转自检】上次(#{_rev_ctx['prev_id']}·{_rev_kind})"
                       f"：{( _rev_pf.get('actual') or '')[:120]}"
                       f"；本次判 PASS 的理由：{_why}")
            _note = f"{_note}；{_marker}" if _note.strip() else _marker
        _expect_text = f"预期{target['label']} {target['text']}".strip()
        _actual_text = maybe_file(args.actual)
        # ★ 两段式（2026-12-25）：check 写的 finding 是**执行段草稿**，
        #   verdict_source='provisional'；判定段定案时统一改写成 'judge'。
        #   （finding 子命令的 PASS 拒绝行为不动 —— test_checklist 钉住。）
        fid = db.add_finding(sid, args.status, _expect_text,
                             _actual_text, _note,
                             event_ids=[frame["id"]],
                             expect_id=target["id"], expect_label=target["label"],
                             verdict_source="provisional")
        # 勾选本身留一条轻量事件（不带证据），事后能看出"什么时候勾的"。
        # ⚠️ 它 kind=check，不参与 _check_gate 的「新事件」判据。
        db.log_event(sid, "check", "session check",
                     f"勾第{target['id']}条 → {args.status}"
                     f"（证据 event {frame['id']} / seq {frame.get('seq')}）",
                     data={"expect_id": target["id"], "status": args.status,
                           "event_id": frame["id"], "finding_id": fid})
        left = _pending(_checklist(db, sid))
        out = {"ok": True, "finding_id": fid, "expect_id": target["id"],
               "expect_label": target["label"], "status": args.status,
               "evidence_event_id": frame["id"],
               "evidence_seq": frame.get("seq"),
               "verdict_source": "provisional",
               "remaining": len(left),
               "remaining_ids": [it["id"] for it in left]}
        if _rev_pf is not None:
            out["reversal"] = {"from": _rev_kind,
                               "prev_run": _rev_ctx["prev_id"],
                               "why": (args.reversal_why.strip()
                                       or ("（未写理由，BLOCKED→PASS 为软提醒）" if _rev_kind == "BLOCKED"
                                           else "（未写理由）"))}
        if left:
            out["hint"] = ("还剩 %d 条没勾：%s —— 一条一条来，每条都先看到新状态"
                           % (len(left), "、".join(f"预期{it['label']}" for it in left)))
        else:
            out["hint"] = "清单已全部勾完，可以 finish 了"
        emit(True, out)
    elif args.cmd == "findings-batch":
        # 一次写多条断言。任何一条不合法就整批不写（避免写一半）。
        sid = _sid_or_exit(db, args)
        _judge_only_reject(db, sid, "findings-batch 写入（判定段只读不操作）")
        try:
            # ★ utf-8-sig：PowerShell 的 `Set-Content -Encoding utf8` 会写
            #   BOM，直接 json.loads 会报 "Unexpected UTF-8 BOM"。
            #   实测（2026-10-28）：AI 写断言文件必然用 Set-Content，必踩。
            raw = Path(maybe_file(args.file)).read_text(encoding="utf-8-sig")
            items = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise SystemExit(f"读不了断言文件：{exc}")
        if not isinstance(items, list) or not items:
            raise SystemExit("文件内容要是非空数组")
        # ★ 同 finding 分支：有清单时 PASS 只能走 check，堵住批量末尾回填。
        if any(it.get("status") == "PASS" for it in items) and _checklist(db, sid):
            raise SystemExit(
                "这条用例有预期清单，含 PASS 的批量写入被拒："
                "PASS 必须用 check 一条一条勾（证据绑当帧、防末尾集中回填）。")
        # 先校验
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                raise SystemExit(f"第 {i} 项不是对象")
            st = it.get("status")
            if st not in STATUSES:
                raise SystemExit(
                    f"第 {i} 项 status 不合法：{st!r}（可用 {'/'.join(STATUSES)}）")
            if not it.get("expect"):
                raise SystemExit(f"第 {i} 项缺 expect")
        _bwhy = (getattr(args, "reversal_why", "") or "").strip()
        _resolved = []
        for it in items:
            _et = it.get("expect", "")
            _eid, _elab = _resolve_expect_id(db, sid, _et, it.get("expect_id"))
            # 翻转闸门先于任何写入：整批要么全写要么全不写
            _mk = _case_level_reversal_gate(db, sid, it["status"], _eid, _bwhy)
            _resolved.append((_et, _eid, _elab, _mk))
        ids = []
        _matched = []
        for it, (_et, _eid, _elab, _mk) in zip(items, _resolved):
            ev = it.get("event_id") or it.get("event_ids") or []
            if isinstance(ev, int):
                ev = [ev]
            ids.append([int(x) for x in ev])
            _bn = it.get("note", "")
            if _mk:
                _bn = f"{_bn}；{_mk}" if str(_bn).strip() else _mk
            fid = db.add_finding(sid, it["status"], _et,
                                 it.get("actual", ""), _bn,
                                 event_ids=ids[-1],
                                 expect_id=_eid, expect_label=_elab)
            _matched.append({"finding_id": fid, "expect_id": _eid,
                             "expect_label": _elab})
            ids[-1] = fid
        _unmatched = sum(1 for m in _matched if m["expect_id"] is None)
        emit(True, {"count": len(items), "finding_ids": ids,
                    "expects": _matched,
                    "note": ("批量写入完成" if not _unmatched else
                             f"批量写入完成；其中 {_unmatched} 条对不上用例原文的预期"
                             "（expect_id 留空，不影响结论，只是跨轮比对少了这一条）")})
    elif args.cmd == "resume":
        # 用途只有一个：**崩溃终止后人工确认继续**（清除终态，否则工具仍拒绝执行）。
        #
        # ⚠️ 顺序要紧：先校验理由，**通过后才清终态**。
        # 反过来会导致"无理由被拒"的那次调用已把终态抹掉，
        # 第二次不带理由的 resume 反而放行（真实 bug）。
        # ★ 根因修复（2026-12-10）：校验必须在**任何状态变更之前**。这里曾经把一个库里
        #   根本不存在的号写进了当前指针：resume --id 16 → 下面三步（clear_termination /
        #   set_session_status）全是 UPDATE，命中 0 行静默通过，只有 set_current(16) 真写进了
        #   文件 → 指针悬空，而且它把正在跑的 #15 顶掉了（finish 的 clear_current(15) 因值不匹配
        #   直接 return，16 就永远留在那儿）。db.set_current 本身不查库（单测要求它能离线写），
        #   所以守卫放在唯一会拿别人的号来 set_current 的入口上。
        if not db.get_session(args.id):
            raise SystemExit(
                f"会话 #{args.id} 在库里不存在，resume 什么都不做"
                "（尤其不会去动当前会话指针）。\n"
                "  看有哪些会话：session.py list")
        # ★ AC-06.3：判定段会话（stage=judge + 事实包已封）崩溃后 resume，
        #   必须**退回执行段**：解封 facts、stage=execute，然后再清终态
        #   置 running —— 绝不允许出现「running + stage=judge + sealed=1」。
        _res_row = db.get_session(args.id) or {}
        _was_judge_stage = False
        try:
            _was_judge_stage = (_facts_stage(db, args.id) == "judge"
                                or bool(_res_row.get("facts_sealed")))
        except Exception:  # noqa: BLE001  老库缺列时按 execute 处理
            _was_judge_stage = False
        was_terminated = db.get_termination(args.id)
        note = maybe_file(args.note) if args.note else ""
        if was_terminated and not note:
            raise SystemExit(
                f"会话 #{args.id} 因崩溃被终止，继续执行必须给出理由："
                f"resume --id {args.id} --note \"为什么可以继续（如已确认偶发、已恢复前置）\"")
        if _was_judge_stage:
            try:
                db.unseal_facts(args.id)
                db.set_session_stage(args.id, "execute")
                db.mark_findings_verdict_source(args.id, "agent")
            except Exception as _re:  # noqa: BLE001
                raise SystemExit(f"resume 失败：判定段复位出错：{_re}")
        db.clear_termination(args.id)
        db.set_session_status(args.id, "running")
        # 与 start 同路：按这条会话自己绑的 serial 写指针
        set_current(args.id, serial=(db.get_session(args.id) or {}).get("device"))
        if note:
            db.log_event(args.id, "note", "session resume", note)
        if _was_judge_stage:
            db.log_event(args.id, "note", "session resume",
                         "判定段会话 resume → 已解封事实包、退回执行段（stage=execute）")
        out = {"ok": True, "session_id": args.id, "status": "running"}
        if _was_judge_stage:
            out["was_judge_stage"] = True
            out["stage"] = "execute"
            out["facts_sealed"] = False
            out["note"] = ("判定段会话 resume：已解封事实包并退回执行段（stage=execute）；"
                           "继续执行请补卡/重测后重新 finish --status PASS 封包")
        if was_terminated:
            out["note"] = "已清除崩溃终态，会话恢复运行"
            out["was_terminated"] = True
            out["terminate_reason"] = was_terminated
            out["crash_note"] = ("提醒：本会话已记录过崩溃，最终结论仍不能是 PASS"
                                 "（finish 会硬拒）；按现行口径应判 FAIL")
        print(json.dumps(out, ensure_ascii=False))
    elif args.cmd == "finish":
        sid = _sid_or_exit(
            db, args,
            empty_hint="没有进行中的会话（要收尾别的会话请加 --id）")
        summary = maybe_file(args.summary)
        # ④ 判定段里不带 --judge 的 finish：**一律拒收**（评审裁决 2026-12-26，
        #   见 _auto_judge 注释）。判定段落终态只有一条路：`finish --judge
        #   --verdicts '<逐条JSON>'`（或 --verdict-file）；缺口/要重测走
        #   `finish --back` 解封回执行段。旧的「按草稿自动收尾」旁路已删。
        _in_judge_stage = _facts_stage(db, sid) == "judge"
        if _in_judge_stage and args.judge:
            # 判定段里**显式 --judge**：交给 _finish_judge（B-1 起是逐条结论接口）：
            # 必须给 --verdicts/--verdict-file；校验不过一律拒收（不解封、不落终态），
            # 覆盖缺口不拦「判 BLOCKED 带 why」；`--judge --back` = 解封回执行段。
            _pre_items = None
            try:
                _pre_items = _checklist(db, sid)
            except Exception:  # noqa: BLE001
                _pre_items = None
            _finish_judge(db, sid, args, summary, _pre_items or [])
            return
        if _in_judge_stage and getattr(args, "back", False):
            # ⑤③ 显式退回执行段（唯一的回退入口，没有 reopen）：解封 + 回
            #   执行段（不落终态）。给执行者一条「自行决定重测/补卡」的路，
            #   不受 --verdicts 校验是否通过的影响。
            db.unseal_facts(sid)
            db.set_session_stage(sid, "execute")
            db.log_event(sid, "judge", "session finish --back",
                         "判定段 finish --back → 解除封包回执行段",
                         {"stage": "execute"})
            emit(True, {"ok": True, "session_id": sid, "stage": "execute",
                        "sealed": False, "status": "running",
                        "hint": ("已解封回执行段：补 facts 卡 / 重测后用 "
                                 "finish --status PASS 重新封包，或直接判 BLOCKED/FAIL。")})
            return
        if _in_judge_stage:
            _pre_items = None
            try:
                _pre_items = _checklist(db, sid)
            except Exception:  # noqa: BLE001  清单解析失败就按空清单（派生只看覆盖摘要）
                _pre_items = None
            _auto_judge(db, sid, args, summary, _pre_items or [])
            return
        if getattr(args, "judge", False) and args.status != "PASS":
            # 执行段直接 `--judge`（没先封包）：拒收并给下一步（评审 §1.5 缺口）。
            emit(False, {
                "ok": False, "rejected": True, "session_id": sid,
                "stage": "execute", "sealed": False, "status": "running",
                "error": ("会话还在执行段（未封事实包）—— --judge 只能用于已封包的会话。\n"
                          "  判定段的入口是执行段 `finish --status PASS`（先 check 完各条预期）。"),
                "options": [
                    "① 先把各条预期 check 完，再 `session.py finish --status PASS` 封包进判定段",
                    "② 没验完就收尾：`session.py finish --status BLOCKED --summary \"哪几条没验到\"`",
                ],
            })
            sys.exit(3)
        if not args.status:
            # --back 已在上方单独处理；到这里（执行段 / 旧流程）没有 --status 就没法落结论
            raise SystemExit(
                "finish 需要 --status（PASS / FAIL / BLOCKED / ERROR）；"
                "只有判定段的 `finish --back` 可以不带 --status。")
        _session_row = db.get_session(sid) or {}
        _run_id = _session_row.get("run_id")
        # ★ review BUG-1：start 时 --package 可能没传，版本读取落空 ——
        #   而 observe 的 backfill_package 会把前台包回填进 sessions.package。
        #   这里补读一次：版本锚点是翻转自检的客观依据，不能因为入口参数
        #   省略就整条失效。
        _ver_err = ""
        if not _session_row.get("app_version") and _session_row.get("package"):
            # ★ 复审缺口2/3：补读失败要留痕（否则线上"版本未知"无从排查），
            #   连接要释放（finish 后还有 observe 等调用，别多占 adb）。
            try:
                import common as _common_mod
                _d = _common_mod.try_connect(
                    _session_row.get("device") or getattr(args, "device", None))
                if _d is None:
                    _ver_err = "try_connect(None) 连不上设备"
                else:
                    try:
                        _txt = (_d.shell(f"dumpsys package {_session_row['package']}").output or "")
                        import re as _re
                        _m = _re.search(r"versionName=([^\s]+)", _txt)
                        if _m:
                            db.set_app_version(sid, _m.group(1))
                            _session_row["app_version"] = _m.group(1)
                    finally:
                        try:
                            if hasattr(_d, "disconnect"):
                                _d.disconnect()
                        except Exception:
                            pass
            except Exception as _e:  # noqa: BLE001
                _ver_err = str(_e)  # 设备不在/超时/包不存在 —— 原因进 self_check
        # ★ N-11：旧会话的 run_id 是 hex12，单库化后指向的目录**早就不存在**。
        #   照着拼只会在后面白等录屏 timeout。
        #   目录不在就不拼（_video_dir=None），并把这件事写进返回，让人看得见。
        _stale_run = bool(_run_id) and run_dir_missing(_run_id)
        _video_dir = None if _stale_run else run_dir_path(_run_id)
        # ★ 崩溃闸门（口径修订 2026-12-04，替代 12-02 的「一律 FAIL」）：
        #   被测/关联包崩溃 → 会话早已终态化，这里兜住漏网的不许 PASS；
        #   **其它进程**崩溃 → 不拦 PASS —— 用例按其预期判定，崩溃事实由
        #   crash 事件 + anomalies 标注 + webui 徽章全程留痕（用户：「112 都
        #   完成了那就是 PASS，只不过有异常，标记出来」）。
        #   scope 不明的旧式事件宁可拦下来，不许静默放行。
        _cs = db.crash_scope_counts(sid)
        _crash_n = _cs["total"]
        if _cs["target_related"] + _cs["unknown"] and args.status == "PASS":
            raise SystemExit(
                "本会话检测到 %d 个**被测/关联包**崩溃（另有 %d 个 scope 不明）—— "
                "不能判 PASS。结论请改 FAIL，并在 summary 写明崩溃包、"
                "类型（CRASH/ANR）与 crash.log 证据路径。"
                "（其它进程崩溃不拦 PASS，会进异常标注）"
                % (_cs["target_related"], _cs["unknown"]))
        # ★ 崩溃关键词闸门（#367：崩溃发生在无会话空窗 → 监视器不在场 → 零 crash
        #   事件，执行者自裁「崩的不是被测包」放行）。PASS + summary 自己提到
        #   崩溃 + 库里无 crash 事件 → 要么漏抓（结论应 FAIL），要么措辞误报
        #   （加 --ack-crash 放行，ack 落库）。否定式（无/未/没有崩溃、
        #   crash_events=0）已剥离，不会误伤。
        _crash_hit = _summary_crash_hit(summary) if not _crash_n else None
        if args.status == "PASS" and not _crash_n:
            _hit = _crash_hit
            if _hit and not args.ack_crash:
                raise SystemExit(
                    "summary 提到崩溃（…%s…）但库里 0 个崩溃事件，却要判 PASS。\n"
                    "  崩溃该有事件留痕（监视器不在场时可能零事件）。两种可能：\n"
                    "  ① 真崩了但没被抓到：崩的是被测/关联包 → 结论改 FAIL；"
                    "是其它进程 → 结论可按预期判，但请把崩溃写清并加 --ack-crash 重收；\n"
                    "  ② 措辞误报（如转述\"无崩溃\"）→ 加 --ack-crash 重收（ack 会落库，可审计）。" % _hit)
        # ★ checklist 对账：判 PASS 时清单必须全勾完。
        #   漏勾的预期 = "这条根本没验证" —— 按四态语义那是 BLOCKED，不是 PASS。
        #   放在 finish_session 之前拦：那一步已经会因「PASS 却含非 PASS finding」
        #   报错，但报的是内部口径，不如这里直接点名哪几条没勾。
        #   清单解析失败时：判 PASS 必须拒绝（没法对账就不能放行，清单 #27）；
        #   其它结论（FAIL/BLOCKED/ERROR）不依赖对账，允许收尾，只在 self_check 提一行。
        _cl_err = ""
        try:
            _items = _checklist(db, sid)
        except ExpectationParseError as _ce:
            if args.status == "PASS":
                raise
            _items, _cl_err = [], str(_ce)
        _pend = _pending(_items)
        # ★ 兜底：即使绕过 check 直接塞了 PASS finding，只要它的 expect_id
        #   没对上清单里的任何一条，就不算「当前证据对上当前预期」，PASS 不收。
        if args.status == "PASS" and _items:
            _valid = {it["id"] for it in _items}
            _stray = [f for f in db.findings_of(sid)
                      if f.get("status") == "PASS" and f.get("expect_id") not in _valid]
            if _stray:
                raise SystemExit(
                    "有 %d 条 PASS 结论没有对上用例清单里的任何一条预期"
                    "（expect_id 为空或不在清单内）—— 这种 PASS 证明不了"
                    "「当前证据对上当前预期」，只能用 check 逐条勾。" % len(_stray))
        if _items and _pend and args.status == "PASS":
            raise SystemExit(
                "还有 %d 条预期没勾，不能判 PASS：\n  %s\n"
                "  每条预期都要有自己的一条结论；漏勾说明这条没验证到。\n"
                "  真没机会验的（前置不成立 / 进不去 / 页面打不开），结论用 BLOCKED "
                "并在 summary 里写明原因。"
                % (len(_pend),
                   "\n  ".join(f"预期{it['label']} {it['text'][:60]}"
                               for it in _pend)))
        # ★ 翻转落库：本次判 PASS 且存在 FAIL/BLOCKED → PASS，写 reversal_from
        #   标记（webui 用它显示"PASS ⚠反转"），并把反转说明追加进 summary。
        _rev_from, summary = _compute_reversal(db, sid, args.status, summary,
                                               _session_row)
        # ★ 用例级结论由工具算（2026-12-19，三条律之二：三态确定）：
        #   任一 FAIL → FAIL；无 FAIL 有 BLOCKED → BLOCKED；否则 PASS。
        #   执行者给的 --status 只是申报，与算出的不符就拒收 —— 结论不许
        #   由申报覆盖观察（05 那条的教训：actual 写不符、status 盖 PASS）。
        if (args.status in ("PASS", "FAIL", "BLOCKED")
                and not args.judge and not _session_row.get("terminated")):
            # ★ 两段式：`finish --judge` 是**判定段定案**，结论按事实卡判、可以
            #   与执行段草稿（findings）不同（草稿 FAIL 但判官看事实后判 PASS、
            #   或草稿 PASS 但判官判 BLOCKED）—— 所以 --judge 不受「派生结论
            #   与申报一致」这条执行段闸门约束；终态合法性仍由 finish_session
            #   的 findings 口径兜底（PASS 需全 PASS 等）。执行段申报照旧。
            # 崩溃终态豁免：工具已裁决 FAIL，会话可能根本没有 findings。
            _fstats = [f.get("status") for f in db.findings_of(sid)
                       if (f.get("verdict_source") or "agent")
                       not in ("judge", "auto")]
            # 兜底：只有判官/自动收尾章、执行段一条草稿都没有时，退回全量统计
            # （不让「没有草稿」静默变成无依据的 PASS）。
            if not _fstats:
                _fstats = [f.get("status") for f in db.findings_of(sid)]
            # 一条结论都没有的会话（中途作废 / 清单解析失败）没有派生依据，
            # 不替它发明一个 PASS —— 保持申报值，交回原有校验链。
            if _fstats:
                if "FAIL" in _fstats:
                    _derived = "FAIL"
                elif "BLOCKED" in _fstats:
                    _derived = "BLOCKED"
                else:
                    _derived = "PASS"
                if args.status != _derived:
                    raise SystemExit(
                        "--status %s 与各条预期的结论算出的 %s 不一致，拒收。\n"
                        "  用例级结论由工具按 findings 派生：任一 FAIL→FAIL；"
                        "无 FAIL 有 BLOCKED→BLOCKED；否则 PASS。\n"
                        "  改法：按预期逐条 check（不符的那条判 FAIL），"
                        "再用派生出的结论 finish。" % (args.status, _derived))
        # ══════════════════════════════════════════════════════════
        # ★ 两段式（2026-12-25）：上面是现有全部闸门（对账 / 派生 / 翻转），
        #   走到这里说明「申报结论 + findings + 清单」三边已经自洽 ——
        #   现在才轮到判定段：PASS 不直接落终态，而是封包进判定段。
        #   FAIL/BLOCKED/ERROR（非 --judge）照旧直接落终态，verdict_source=agent。
        # ══════════════════════════════════════════════════════════
        if args.status == "PASS" and _items:
            # 进入判定段：封事实包 → 落盘 + 内联 → 返回判定引导。
            # ★ 覆盖预检（C-1）：判 PASS 封包前覆盖必须齐全（每条有卡、最新卡
            #   missing=0）—— 不把已知缺口带进判定段「再封一次、再判 BLOCKED」。
            #   数据不足找执行者补卡/重测；真验不了就当面 finish --status BLOCKED。
            from judge_prompt import need_evidence, render_guide, verdicts_skeleton
            _facts = db.facts_of(sid)
            _cov = db.coverage_of(sid, _items)
            _blk = _coverage_blockers(_cov)
            if _blk:
                emit(False, {
                    "ok": False, "rejected": True, "session_id": sid,
                    "stage": "execute", "sealed": False, "status": "running",
                    "error": ("覆盖有缺口，不能封包判 PASS（未进判定段）："
                              + "；".join(_blk)),
                    "need_evidence": need_evidence(_cov),
                    "coverage": _coverage_struct(_cov),
                    "hint": ("按 need_evidence 补事实卡 / 重测后再 finish --status PASS；"
                             "真验不了就 `session.py facts --id <sid> --expect-id <id> --missing"
                             " --observed 缺什么` 后 `session.py finish --status BLOCKED"
                             " --summary 哪几条没验到` 直接收尾（不用进判定段）。"),
                })
                sys.exit(3)
            _seal = _enter_judge_stage(db, sid, _session_row, _items)
            _pack = _seal["pack"]
            _pack_path = _seal["pack_path"]
            _pack_err = _seal["pack_err"]
            emit(True, {
                "ok": True, "session_id": sid, "stage": "judge",
                "status": "running", "sealed": True,
                "judge_pack_path": _pack_path, "pack_path": _pack_path,
                "guide_version": _pack.get("guide_version"),
                "coverage": _seal["cov_struct"],
                "facts": _facts,
                "items": _judge_items_view(db, sid, _items),
                "verdicts_template": verdicts_skeleton(_pack),
                "prompt": render_guide(_pack),
                "next": ("判定段（只读事实包，只能由判官落终态）：逐条给结论后 "
                         "session.py finish --judge --verdicts '<逐条JSON>' "
                         "--status <PASS|FAIL|BLOCKED>；"
                         "缺口或要重测 → session.py finish --back 回执行段补卡再封包。"),
                **({"warning": _pack_err} if _pack_err else {}),
            })
            return
        # reversal_from 与结论同事务落库（review Minor-2），不再单独写
        ok = db.finish_session(sid, args.status, summary, args.package,
                               reversal_from=_rev_from)
        # ★ 评审 E2（2026-12-27，AC-07.2）：非 --judge 的执行段直接落终态
        #   （FAIL / BLOCKED / ERROR）—— 本次结论不是判官判的：把 check 写的
        #   草稿（provisional）统一摘章为 agent，report 的 source_counts 才显示
        #   这是一条落地结论而不是永远挂着的「草稿」。只改 provisional 行；
        #   已是 judge/auto 的留痕不动。判定段 finish --judge 走自己的分支（盖章
        #   judge），不经过本行。
        try:
            db.mark_provisional_findings(sid, "agent")
        except Exception as _e2:  # noqa: BLE001  结论已落库，盖章失败不挡收尾
            _cl_err = _cl_err or f"verdict_source 盖章失败：{_e2}"
        # 终态收尾（停录屏 → 导 steps → 异常标注 → 计数 → self_check → emit）
        # 统一走 _finalize_and_emit（2026-12-26 B-4：判定段三条终态路径与
        # 正常 finish 收敛成同一条收尾链）。
        _finalize_and_emit(
            db, sid, args.status, summary,
            reversal_from=_rev_from or None, ack_crash=bool(args.ack_crash),
            extra={"checklist_note": (("⚠️ 清单解析失败，未对账：" + _cl_err)
                                      if _cl_err else None)},
        )
        drop_pointer_value(sid)
        # ★ 会话收尾 -> 会话号已解绑：收尾之后任何还带这个 handle 的调用
        #   都会被工具就地拒绝，落不进这次运行。

    elif args.cmd == "abandon":
        sid = args.id if getattr(args, "id", None) else current_session()
        if not sid:
            raise SystemExit(
                "没有进行中的会话可放弃。\n"
                "  想作废历史记录里某条：session.py abandon --id <会话id> --reason \"...\"\n"
                "  看有哪些：session.py list")
        row = db.get_session(sid) or {}
        if not row:
            raise SystemExit(f"会话 #{sid} 不存在")
        status = str(row.get("status"))
        if status not in INTERIM:
            # 已经有结论了：绝不覆盖人写过的判定，只把会话号解绑。
            drop_pointer_value(sid)
            emit(True, {"session_id": sid, "status": status,
                        "stale_run_id": run_dir_missing(row.get("run_id")),
                        "note": f"会话 #{sid} 已是结论态（{status}），"
                                f"abandon 不覆盖已写的结论；本次只解绑了指针"})
            raise SystemExit(0)
        reason = (maybe_file(args.reason) or "").strip()
        if not reason:
            raise SystemExit(
                f'abandon 需要原因：session.py abandon --id {sid} --reason "为什么作废"\n'
                "  原因会写进 summary —— 不然半年后没人知道这条为什么没结论。")
        # 崩溃终止过的会话只能落 FAIL（终态只由被测/关联包崩溃写入，
        # db.finish_session 写死；其它进程崩溃不置终态），这里跟着走，
        # 别让人卡在一个想不通的 ValueError 上。
        final = "FAIL" if row.get("terminated") else "ERROR"
        _run_id = row.get("run_id")
        _stale_run = bool(_run_id) and run_dir_missing(_run_id)
        _video_dir = None if _stale_run else run_dir_path(_run_id)
        _video_result = stop_video_recording(_video_dir) if _video_dir else {
            "stopped": False,
            "reason": ("运行目录已不存在（stale run_id）" if _stale_run
                       else "当前会话没有 run_id")}
        db.finish_session(sid, final, f"作废：{reason}")
        # ★ E2：abandon 收尾同样把草稿 provisional 摘成 agent（只改 provisional）。
        try:
            db.mark_provisional_findings(sid, "agent")
        except Exception:  # noqa: BLE001  结论已落库，盖章失败不挡收尾
            pass
        # ★ AC-06：判定段里被 abandon 的会话 —— 收尾后 stage 复位 execute、事实包
        #   解封、findings 不再挂 judge 章（草稿都不是判官判的）。admin 收尾不重跑
        #   判官，标记复位到 agent（原来没盖过 judge 的保持原采样）。
        _was_judge = _facts_stage(db, sid) == "judge"
        if _was_judge:
            try:
                db.unseal_facts(sid)
                db.set_session_stage(sid, "execute")
                db.mark_findings_verdict_source(sid, "agent")
            except Exception as _re_err:  # noqa: BLE001  结论已落库，复位失败不挡收尾
                _video_result = dict(_video_result or {})
                _video_result["reset_warning"] = f"阶段复位失败：{_re_err}"
        drop_pointer_value(sid)
        emit(True, {"session_id": sid, "status": final, "reason": reason,
                    "stale_run_id": _stale_run,
                    "video_recording": _video_result,
                    "was_judge_stage": _was_judge,
                    "stage": "execute", "facts_sealed": False,
                    "note": (("该会话曾被崩溃终止，按规矩落 FAIL（进失败率）；"
                              if final == "FAIL" else
                              "已作废收尾，不计入用例通过率；进 ERROR 桶；")
                             + ("判定段被作废：已复位回执行段（stage=execute、解封、"
                                "findings 不再挂 judge 章）；" if _was_judge else "")
                             + "证据目录保留不动")})
    elif args.cmd == "reap":
        # 回收僵尸会话：running 但长时间无新事件。
        #
        # ⚠️ 落 ERROR 而不是 BLOCKED：BLOCKED 在产品口径里是
        #    「用例的前置不成立、没机会验证」，是缺陷线索；僵尸会话是
        #    「这条根本没跑完，而且没人管了」，与 abandon 同桶。
        #    summary 前缀「自动回收：」让记录自解释 —— 半年后能分清
        #    这是人作废的还是机器收的。
        stale = db.stale_sessions(max_idle_min=args.idle_min)
        if getattr(args, "id", None):
            stale = [s for s in stale if s["id"] == args.id]
        if not stale:
            emit(True, {"reaped": [], "note":
                        f"没有僵尸会话（阈值 {args.idle_min:g} 分钟内无新事件的 running 会话）"})
            raise SystemExit(0)
        if getattr(args, "dry_run", False):
            emit(True, {"dry_run": True, "would_reap": stale,
                        "note": f"{len(stale)} 个会话会被回收（--dry-run，未动库）"})
            raise SystemExit(0)
        done, failed = [], []
        for s in stale:
            reason = (f"自动回收：{s['idle_min']:g} 分钟无新事件"
                      f"（阈值 {args.idle_min:g} 分钟），最后活动 {s['last_activity']}，"
                      f"已记 {s['events']} 个事件")
            try:
                # 崩溃终止过的只能落 FAIL（终态=被测/关联包崩溃，finish_session 写死）
                final = "FAIL" if s["terminated"] else "ERROR"
                _run_id = (db.get_session(s["id"]) or {}).get("run_id")
                db.finish_session(s["id"], final, reason)
                # ★ E2：reap 收尾同样把草稿 provisional 摘成 agent（只改 provisional）。
                try:
                    db.mark_provisional_findings(s["id"], "agent")
                except Exception:  # noqa: BLE001  结论已落库，盖章失败不挡收尾
                    pass
                # ★ AC-06：判定段里被 reap 的会话 —— 收尾后复位（同 abandon）。
                _was_judge = _facts_stage(db, s["id"]) == "judge"
                _reset = False
                if _was_judge:
                    db.unseal_facts(s["id"])
                    db.set_session_stage(s["id"], "execute")
                    db.mark_findings_verdict_source(s["id"], "agent")
                    _reset = True
                # 录屏收尾放结论之后，且用短超时：reap 是设备卡死时的救命命令，
                # 批量回收 N 个会话不能每个都等满默认 timeout。视频是辅助证据，
                # 收不干净也不该拖住回收本身。
                _video_dir = (None if run_dir_missing(_run_id)
                              else run_dir_path(_run_id))
                _video_result = (stop_video_recording(_video_dir, timeout=5)
                                 if _video_dir else {"stopped": False,
                                                     "reason": ("运行目录已不存在（stale run_id）"
                                                                if _run_id else "run_id 不存在")})
            except (ValueError, sqlite3.Error, OSError) as e:  # noqa: PERF203
                failed.append({"id": s["id"], "error": str(e)})
                continue
            drop_pointer_value(s["id"])
            done.append({"id": s["id"], "status": final,
                         "stale_run_id": bool(_run_id) and run_dir_missing(_run_id),
                         "was_judge_stage": _was_judge, "reset": _reset,
                         "stage": "execute", "facts_sealed": False,
                         "video_recording": _video_result,
                         "idle_min": s["idle_min"], "events": s["events"]})
        emit(not failed, {"reaped": done, "failed": failed,
                          "note": (f"回收 {len(done)} 个僵尸会话，进 ERROR 桶，"
                                   f"不计入用例通过率；证据目录保留不动")
                                  + (f"；{len(failed)} 个失败" if failed else "")})
    elif args.cmd == "perm-intent":
        sid = args.id if getattr(args, "id", None) else current_session()
        if not sid:
            raise SystemExit("没有进行中的会话（或用 --id 指定）")
        # ⚠️ --id 指向不存在的会话时必须报错，不能 ok:true（旧版会）。
        #    被人拿来确认"意图已声明"时，ok:true 会造成完全错误的印象。
        if not db.get_session(sid):
            emit(False, {"session_id": sid, "error": "会话不存在",
                         "hint": "用 session.py list 查看有效会话号"})
            raise SystemExit(1)
        if args.clear:
            db.clear_perm_intent(sid)
            # ★ 2026-11-27：两阶段的「这一类已经拒过」也要一起清 ——
            #   换分支（测完拒绝再测同意）或从头重测时，残留的 denied 键会让
            #   下一个同类权限框直接被翻成「允许」，拒绝分支就再也测不到了。
            db.clear_perm_denied(sid)
            db.log_event(sid, "perm", "perm-intent",
                         "权限意图已清除，并重置两阶段状态（已拒过的权限类清零）")
            print(json.dumps({"ok": True, "session_id": sid, "intent": None,
                              "denied_keys": [],
                              "note": "权限意图与两阶段状态均已清除：此后遇到权限弹窗"
                                      "回到【默认同意】，且同类权限会重新从「拒绝」开始"},
                              ensure_ascii=False))
        elif args.show or not args.action:
            cur = db.get_perm_intent(sid)
            # ★ 两阶段状态也要看得见：只报意图不报 denied 键，运维会以为
            #   「声明了 deny 就一定会点拒绝」，而第二次同类框其实点的是允许。
            _denied = sorted(db.perm_denied_keys(sid))
            if cur:
                # 过期也照样报出来，并说清"这步会怎么执行"
                out = {"ok": True, "session_id": sid, "intent": cur,
                       "denied_keys": _denied,
                       "hint": ("声明仍有效：后续 act 遇到权限弹窗自动点"
                                f"【{'同意' if cur['action'] == 'grant' else '拒绝'}】"
                                + ("；⚠️ 已过期，但仍按此声明执行，动作日志会标 ⚠️"
                                   if cur["expired"] else ""))}
            else:
                # 旧提示写的是"只会记录、不会点击"——与实际相反（默认会点同意）。
                out = {"ok": True, "session_id": sid, "intent": None,
                       "denied_keys": _denied,
                       "hint": "当前未声明意图：遇到权限弹窗会按【默认同意】自动点击；"
                               "同类媒体权限第一次仍会先点「拒绝」（两阶段固定规则），"
                               "第二次才点「允许」。要强制走拒绝分支，"
                               "先 perm-intent --action deny 声明。",
                       "default_action": "grant"}
            print(json.dumps(out, ensure_ascii=False))
        else:
            ok = db.set_perm_intent(sid, args.action, args.perm)
            db.log_event(sid, "perm", "perm-intent",
                         f"权限意图: {args.action}"
                         + (f"（{args.perm}）" if args.perm else ""))
            print(json.dumps({"ok": ok, "session_id": sid,
                              "intent": {"action": args.action, "permission": args.perm,
                                         "expires_in_s": db.PERM_INTENT_TTL_S},
                              "hint": (f"后续 act/observe 遇到权限弹窗将自动点"
                                       f"【{'同意' if args.action == 'grant' else '拒绝'}】"
                                       f"；有效期 {db.PERM_INTENT_TTL_S:.0f} 秒，"
                                       f"超过后仍按此声明执行但动作日志会标 ⚠️；"
                                       f"声明 deny 时同类权限只拒一次 —— "
                                       f"第二次出现会自动改点「允许」（两阶段固定规则）；"
                                       f"分支测完请 perm-intent --clear")},
                             ensure_ascii=False))
    elif args.cmd == "doctor":
        # ★ 派发前对账（2026-12-03，#367 事故）。事故里三层「自觉」（主 Agent
        #   派发纪律 / 执行者见异常停手 / 验收复核）全被穿透 —— 结论：对账必须
        #   代码化。主 Agent 每批派发前跑一次，rc=0 才派；rc=2 先按 blocking
        #   里的指引清理（reap/abandon），rc=1 看告警自行判断。
        import guard
        import sqlite3 as _sqlite3
        from datetime import datetime as _dt
        blocking, warnings, infos = [], [], []
        # ★ 2026-12-03 review（O8）：doctor 声称"只读探测"，就不能走 SessionDB
        #   （首次 _conn() 会 PRAGMA WAL + 补列迁移 + commit，等于写库；活跃会话
        #   正在写库时还可能撞 BEGIN IMMEDIATE 抢锁）。改用 sqlite3 只读 URI。
        if DB_FILE.is_file():
            conn = _sqlite3.connect(
                "file:%s?mode=ro" % str(DB_FILE).replace("\\", "/"),
                uri=True, timeout=10)
        else:
            # 空库（全新环境）：只读 URI 打不开不存在的文件；建个内存库
            # 读不到任何会话，等同于"无 running 会话"。
            conn = _sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE sessions(id INTEGER, title TEXT, "
                         "started_at TEXT, kind TEXT, status TEXT, device TEXT)")
            conn.execute("CREATE TABLE events(session_id INTEGER, created_at TEXT)")
        conn.row_factory = _sqlite3.Row
        now = _dt.now()
        _doc_serial = getattr(args, "serial", None)
        if _doc_serial:
            # 多设备对账：只看绑本机的 running 会话；老会话 device=NULL 无法判定
            # 属于谁，降级为 warning 而不是 blocking（见下方），避免误拦别的机。
            rows = conn.execute(
                "SELECT id, title, started_at, kind, device FROM sessions "
                "WHERE status='running' AND (device=? OR device IS NULL) ORDER BY id",
                (_doc_serial,)).fetchall()
            _null_device = [r for r in rows if r["device"] is None]
            rows = [r for r in rows if r["device"] is not None]
            for r in _null_device:
                warnings.append(
                    f"running 会话 #{r['id']}「{r['title']}」未绑定设备（老会话）→ "
                    "无法判定是否属于本机，请人工确认或 abandon --id "
                    f"{r['id']}；本机对账不把它算成硬拦截")
        else:
            rows = conn.execute(
                "SELECT id, title, started_at, kind, device FROM sessions "
                "WHERE status='running' ORDER BY id").fetchall()
        for r in rows:
            last = conn.execute(
                "SELECT MAX(created_at) AS c FROM events WHERE session_id=?",
                (r["id"],)).fetchone()
            last_c = (last["c"] if last else None) or r["started_at"]
            age = ""
            try:
                mins = (now - _dt.fromisoformat(str(last_c)[:19])).total_seconds() / 60
                age = (f"，已 {mins:.0f} 分钟无新事件"
                       + ("（疑似残留，reap 可回收）" if mins >= 20 else ""))
            except (ValueError, TypeError):
                pass
            blocking.append(
                f"running 会话 #{r['id']}「{r['title']}」（kind={r['kind']}，"
                f"始于 {str(r['started_at'])[:19]}{age}）"
                f" → 在跑就等它结束；残留就 session.py reap 或 abandon --id {r['id']}")
        if not rows:
            infos.append("无 running 会话")
        # ★ 全局占用表对账（2026-12-10 用户裁决）：doctor --serial 只看本机时，
        #   别的设备（尤其**已离线**设备）的 running 残留也要报出来 —— start
        #   会因它们硬拦，主 Agent 必须知道拦在哪。离线残留升 blocking；
        #   在线其他设备的正常占用降 info（那是合法并行，不是残留）。
        try:
            _occ = db.running_occupancy()
        except Exception:  # noqa: BLE001
            _occ = []
        from common import online_serials as _doc_online_serials
        _doc_online = _doc_online_serials()
        for o in _occ:
            if not o["device"]:
                continue   # device=NULL 老会话：上面按 _doc_serial 口径已处理
            if _doc_serial and o["device"] == _doc_serial:
                continue   # 本机 running 已在上面的 rows 里报过
            _idle = (f"，已 {o['idle_min']:.0f} 分钟无新事件"
                     if o["idle_min"] is not None else "")
            if o["device"] not in _doc_online:
                blocking.append(
                    f"running 会话 #{o['id']}「{o['title']}」占用已离线设备 "
                    f"{o['device']}（始于 {o['started_at']}{_idle}）→ 设备都不在"
                    f"了还在 running，必是残留；确认后 session.py reap 或 "
                    f"abandon --id {o['id']}（start 会因它硬拦）")
            else:
                infos.append(
                    f"另一台在线设备 {o['device']} 由会话 #{o['id']} 占用"
                    f"（{o['kind']}，始于 {o['started_at']}{_idle}）→ 合法并行，"
                    "不要往它派第二个执行者")
        _cur = current_session(_doc_serial)
        if _cur:
            try:
                _st = (db.get_session(_cur) or {}).get("status")
            except Exception:  # noqa: BLE001
                _st = None
            if _st != "running":
                warnings.append(
                    f"current 指针指向 #{_cur}（status={_st}）而非 running —— "
                    "设备工具会拒绝执行；start 会覆盖它，通常无害")
        # ★ 2026-12-03 review（O4）：不能拿 probe 的"拿到锁"当"可派发"的结论 ——
        #   执行者的两个工具调用之间（AI 决策 1~15 秒）锁本来就是空的，probe 会
        #   假阴性说"空闲"。改判据：**近期有持有记录 + 那个 pid 还活着**才算有人。
        #   probe 只用来补一条"此刻确实被占"的硬证据。
        h = guard.read_holder(_doc_serial) or {}
        _h_pid = h.get("pid")
        _h_alive = False
        if isinstance(_h_pid, int) and _h_pid > 0:
            try:
                os.kill(_h_pid, 0)
                _h_alive = True
            except (OSError, PermissionError):
                _h_alive = False
        _h_fresh = False
        try:
            _h_ts = _dt.fromisoformat(str(h.get("ts") or "")[:26]).timestamp()
            _h_fresh = (now.timestamp() - _h_ts) <= 1800
        except (ValueError, TypeError):
            pass
        probe = guard.probe_lock(_doc_serial)
        if probe["state"] == "held":
            blocking.append(
                f"设备锁此刻被另一进程持有（tool={h.get('tool')} session={h.get('session')} "
                f"pid={_h_pid}）→ 疑似另一执行者正在操作设备，不要再派第二个执行者")
        elif _h_alive and _h_fresh:
            # 锁此刻空着，但持有者进程还活着且是近 30 分钟内的 —— 它在两次工具
            # 调用之间，不能当成"没人用"。
            blocking.append(
                f"设备锁虽空闲，但持有者进程 pid={_h_pid}（tool={h.get('tool')} "
                f"session={h.get('session')}）仍存活且 {str(h.get('ts'))[:19]} 起持过锁"
                " → 大概率是另一个执行者在两次工具调用之间，不要并行派发")
        else:
            _h_note = ""
            if h and not _h_alive:
                _h_note = (f"（device.lock.info 里的 pid={_h_pid} tool={h.get('tool')} "
                           "已退出 → 过期记录，可忽略）")
            infos.append("设备锁空闲，无活跃持有者" + _h_note)
        rej = guard.recent_rejections(30, serial=_doc_serial)
        if rej:
            warnings.append(
                f"近 30 分钟有 {len(rej)} 次设备操作被守卫拒绝，最近：{rej[-1]}")
        verdict = ("⛔ 不可派发" if blocking
                   else ("⚠️ 可派发，但先看告警" if warnings else "✅ 可派发"))
        print(json.dumps({"verdict": verdict, "serial": _doc_serial,
                          "blocking": blocking, "warnings": warnings, "info": infos},
                         ensure_ascii=False, indent=2))
        raise SystemExit(2 if blocking else (1 if warnings else 0))
    elif args.cmd == "devices":
        def _len_or(lst: list) -> str:
            return str(len(lst))

        def _summarize_occ(lst: list[dict]) -> str:
            parts = []
            for o in lst:
                idle = (f"，空闲 {o['idle_min']:.0f} 分钟"
                        if o.get("idle_min") is not None else "")
                parts.append(f"#{o['id']}→{o['device']}{idle}")
            return "、".join(parts)

        # 多设备开工第一步：列在线设备（SN/型号/Android 版本/设备名称）+ 绑定状态
        # （2026-12-10 用户要求：点名设备要有型号等信息；已占用要明说哪台被占）。
        # 占用判定走全局占用表 running_occupancy()（2026-12-10 用户裁决：占用状态
        # 记库里）—— 与 start / doctor 同一张表。离线设备的残留占用单列
        # `offline_running`，别把它混进"在线设备占用"，那正是 12-10 漏派发的根因。
        from common import device_info, online_serials
        _online = online_serials()
        try:
            _occ = db.running_occupancy()
        except Exception:  # noqa: BLE001
            _occ = []
        _bound: dict[str, int | None] = {o["device"]: o["id"]
                                         for o in _occ if o["device"]}
        _infos = [device_info(sn) for sn in _online]
        for _d in _infos:
            _sid = _bound.get(_d["serial"])
            if _sid:
                _o = next(o for o in _occ if o["id"] == _sid)
                _d["bound_session"] = _sid
                _d["bound_idle_min"] = _o["idle_min"]
                _d["available"] = False
            else:
                _d["available"] = True
        _free = [d["serial"] for d in _infos if d["available"]]
        _busy = [d for d in _infos if not d["available"]]
        # 绑离线设备的 running（残留）：设备不在了占用还在 —— 必是没人收尾
        _offline_running = [o for o in _occ
                            if o["device"] and o["device"] not in _online]
        # device=None 的老会话：无法判定属于哪台，只提醒
        _null_running = [o for o in _occ if not o["device"]]
        if not _online:
            _advice = "没有在线设备：`adb devices` 确认连接"
            if _offline_running:
                _advice += ("；另有 running 会话占着已离线的设备（见 offline_running）"
                            "—— 疑似残留，reap/abandon 清掉再派发")
        elif _offline_running:
            _advice = (f"有 {_len_or(_offline_running)} 条 running 会话占用【已离线】"
                       f"设备（{_summarize_occ(_offline_running)}）—— 疑似残留，"
                       "先人工确认再 reap/abandon，清理前 start 会被硬拦")
        elif _busy and _free:
            _advice = (f"可派发 {_free[0]}（{'、'.join(d['model'] or d['serial'] for d in _infos if d['available'])}）；"
                       f"{_busy[0]['serial']}（{_busy[0]['model'] or ''}）已被会话 #{_busy[0]['bound_session']} 占用，"
                       "不要再往它派第二个执行者")
        elif _busy:
            _advice = ("全部设备已被占用（" +
                       "、".join(f"{d['serial']} → 会话 #{d['bound_session']}"
                                 for d in _busy) +
                       "）：等会话 finish 释放后再派发，或换设备")
        elif len(_online) == 1:
            _advice = "单台可直接 start"
        else:
            _advice = ("多台空闲：每次 start 指定 --device <SN>，设备工具传 --serial <SN>；"
                       "未指定且会话未绑定设备时连接会被拒绝，不会挑错设备")
        print(json.dumps({
            "online": _online, "count": len(_online),
            "devices": _infos,
            "running_bound": _bound,
            "offline_running": [
                {k: o[k] for k in ("id", "title", "device", "started_at",
                                   "idle_min", "events")}
                for o in _offline_running],
            "null_device_running": [o["id"] for o in _null_running],
            "advice": _advice,
            "hint": ("单台可直接 start；多台必须每次 start --device <SN>，"
                     "设备工具传 --serial <SN>；绑离线设备的 running 会话"
                     "会硬拦 start"),
        }, ensure_ascii=False, indent=2))
    elif args.cmd == "list":
        # 有过滤条件时必须在全量里筛，否则「最近 20 条里没有」会被当成「没跑过」。
        _filtered = bool(args.status or args.title_contains)
        _explicit = args.limit is not None
        _cap = (args.limit if _explicit else (0 if _filtered else 20))
        _lim = 10**9 if (_cap == 0 or _filtered) else max(1, _cap)
        _rows = db.list_sessions(_lim)
        if args.status:
            _rows = [r for r in _rows if r.get("status") == args.status]
        if args.title_contains:
            _rows = [r for r in _rows if args.title_contains in str(r.get("title") or "")]
        if _cap:
            _rows = _rows[:max(1, _cap)]
        print(json.dumps(_rows, ensure_ascii=False, indent=2))
    elif args.cmd == "stats":
        from datetime import datetime as _dt
        out = {"as_of": _dt.now().isoformat(timespec="seconds"), "db": str(DB_FILE)}
        if args.efficiency is not None:
            out["efficiency"] = db.efficiency_stats(args.efficiency)
        elif args.flaky:
            out["flaky_expects"] = db.flaky_expects(min_runs=args.min_runs)
        else:
            out["session_stats"] = db.session_stats()
            out["note"] = "通过率分母只算 PASS / FAIL / BLOCKED；diag、abandon/reap 的 ERROR 不进分母"
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "current":
        print(json.dumps({"session_id": current_session()}, ensure_ascii=False))
    elif args.cmd == "report":
        from datetime import datetime as _dt

        def _one(sid: int) -> dict:
            row = db.get_session(sid) or {}
            fs = db.findings_of(sid)
            # ★ 两段式（只增不改）：每条结论带 note / verdict_source；
            #   会话项带 facts 与 coverage。旧数据这些列/表为空 → 给空值不崩。
            rows = [{"finding_id": f.get("id"), "expect_id": f.get("expect_id"),
                     "expect_label": f.get("expect_label"),
                     "expect": f.get("expect") or "", "status": f.get("status"),
                     "actual": f.get("actual") or "",
                     "note": f.get("note") or "",
                     "verdict_source": f.get("verdict_source") or "agent"}
                    for f in fs]
            # FAIL/BLOCKED 预期置顶：偏差不可能再藏，它就在眼前
            rows.sort(key=lambda r: 0 if r["status"] in ("FAIL", "BLOCKED")
                      else (1 if r["status"] == "PASS" else 2))
            # 覆盖摘要：优先按该会话的清单算（老数据没清单 → 只按已落 facts 算）。
            try:
                _items_r = _checklist(db, sid)
            except Exception:  # noqa: BLE001  老会话解析不出清单也要能报
                _items_r = []
            _facts_r = db.facts_of(sid)
            _cov_r = db.coverage_of(sid, _items_r if _items_r else None)
            return {"session_id": sid, "title": row.get("title"),
                    "status": row.get("status"), "case": row.get("case_ref"),
                    "device": row.get("device"), "started_at": row.get("started_at"),
                    "n": len(rows),
                    "fail": sum(1 for r in rows if r["status"] == "FAIL"),
                    "blocked": sum(1 for r in rows if r["status"] == "BLOCKED"),
                    "pass": sum(1 for r in rows if r["status"] == "PASS"),
                    "source_counts": {
                        src: sum(1 for r in rows if r["verdict_source"] == src)
                        for src in ("agent", "provisional", "judge", "auto", "derived")
                        if any(r["verdict_source"] == src for r in rows)},
                    "facts": _facts_r,
                    "coverage": _cov_r,
                    "findings": rows}

        if args.id is not None:
            out = {"as_of": _dt.now().isoformat(timespec="seconds"),
                   "db": str(DB_FILE), "session": _one(args.id)}
        else:
            sids = [r["id"] for r in db.list_sessions(limit=100000, kind="test")
                    if r.get("status") in ("PASS", "FAIL", "BLOCKED")]
            sess = [_one(s) for s in sids]
            sess.sort(key=lambda s: (0 if s["status"] == "FAIL" else
                                     (1 if s["status"] == "BLOCKED" else 2),
                                     -(s["session_id"] or 0)))
            out = {"as_of": _dt.now().isoformat(timespec="seconds"),
                   "db": str(DB_FILE), "note": "FAIL/BLOCKED 会话置顶；"
                   "每条预期都是 expect｜actual｜status 对照，报告读观察不读 summary",
                   "sessions": sess}
        print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, ValueError, OSError) as error:
        emit(False, {"error": str(error), "stage": "session",
                     "rejected": isinstance(error, ValueError),
                     "hint": "Correct the input or storage issue; rejected finish does not commit."})
        raise SystemExit(1)
