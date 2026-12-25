"""多设备批次队列（主 Agent 用，子 Agent 不知道它存在）。

脚本在 `tools/case_queue.py`（纳入版本管理；不能叫 queue.py——同名会遮
stdlib 的 queue 模块）；数据外置到 `storage/queue/{SN}_query.txt`
（storage 整目录 gitignore，纯本地运行产物，不进 git）。
一文件 = 一台设备 = 一条道 = 一个会话：
行格式（`_` 分隔，文件名里不含 `_` 之外的分隔符）：
    todo  <编号> <文件名>                 ← 待派发
    doing <编号> <文件名> <epoch秒>        ← 已派发、执行中（mark doing 时写）
    done  <编号> <文件名> <状态> <#会话号> ← 执行完（mark done 时写，状态 PASS/FAIL/...）
    hold  <编号> <文件名> <原因>           ← 暂停（人工）

设计原则（2026-12-09，用户确认）：
  · 状态外置到磁盘，**不依赖主 Agent 的上下文记忆**（防压缩后忘记派发/空转）。
  · 只做朴素文件操作 + 与 `storage/test.db` 的 sessions.device 做对账，**不搞复杂模式**。
  · 「PASS 必须永远是真的 PASS」：done 的状态只能由主 Agent 在子 Agent 确实
    完成后、拿着真实会话号和结果来写；本脚本**不猜、不自动判定**。

用法：
  build  --serial SN --pkg PKG --cases 89,92,167   # 建道（文件或追加，跳过已存在的编号）
  next   --serial SN                              # 下一条可派发编号 + 该道余量
  mark   --serial SN 89 doing                     # 派发前标记
  mark   --serial SN 89 done PASS #550            # 执行完，带真实会话号与结果
  verify --serial SN                              # 与 test.db 对账：会话号、设备、结论（须等于 sessions.status）
  devices                                        # 各道的 doing/todo/hold/done 计数

路径固定取本文件所在 toolkit 的上一层（`_TOOLKIT`）；`--root` 曾出现在
早期草稿里但从未实现，不需要它（测试经 python -c 注入模块常量）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

_TOOLKIT = Path(__file__).resolve().parents[1]  # tools/queue.py -> toolkit/
STORAGE = _TOOLKIT / "storage"
QUEUE_DIR = STORAGE / "queue"
DB = STORAGE / "test.db"


def _safe_serial(serial: str) -> str:
    """serial 作文件名，拒绝路径穿越/分隔符。"""
    if not serial or any(ch in serial for ch in "\\/:*?\"<>|") or serial in (".", ".."):
        raise ValueError(f"非法 serial（不能作文件名）：{serial!r}")
    return serial


def path_for(serial: str) -> Path:
    return QUEUE_DIR / f"{_safe_serial(serial)}_query.txt"


def _read_rows(serial: str) -> list[list[str]]:
    p = path_for(serial)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 3:
            out.append(parts)
    return out


def _write_rows(serial: str, rows: list[list[str]]) -> None:
    p = path_for(serial)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(" ".join(r) for r in rows) + ("\n" if rows else "")
    # ★ 原子写（清单 #31）：先写同目录临时文件再 os.replace。原来直接
    #   write_text，写到一半被杀/并发读会读到半截队列，丢掉后面的 todo 行。
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _existing_ids(serial: str) -> set[str]:
    return {r[1] for r in _read_rows(serial)}


def cmd_build(args: argparse.Namespace) -> int:
    serial = _safe_serial(args.serial)
    # ★ A3-#7 修（2026-12-25）：按逗号**或空白**拆分 —— 原来只按逗号拆，
    #   调用方传空格分隔串（paste -sd' '）时整串被当成一个巨型编号，
    #   115 条全变 "(未在 … 找到 …)" 占位行，且占位串里的空格撑坏
    #   队列文件的空格分列格式（_read_rows 按 split() 读）。
    cases = [c.strip() for c in re.split(r"[,\s]+", args.cases) if c.strip()]
    if not cases:
        raise ValueError("--cases 为空")
    # 找到每个编号对应的用例文件名（<pkg>_<中文名>_<编号>.md）
    case_dir = _TOOLKIT / "assets" / "cases" / args.pkg
    lookup: dict[str, str] = {}
    if case_dir.is_dir():
        for p in case_dir.glob("*.md"):
            parts = p.stem.rsplit("_", 1)
            if len(parts) == 2:
                lookup[parts[1]] = p.name
    rows = _read_rows(serial)
    have = _existing_ids(serial)
    added = []
    for cid in cases:
        if cid in have:
            continue
        # 占位文件名**不能含空格**：队列行按空格分列（todo <cid> <fname>）。
        fname = lookup.get(cid, f"(未在{args.pkg}找到{cid})")
        fname = "_".join(fname.split())
        rows.append(["todo", cid, fname])
        have.add(cid)
        added.append(cid)
    _write_rows(serial, rows)
    print(json.dumps({"serial": serial, "added": added, "total": len(rows)}, ensure_ascii=False))
    return 0


def _db_lookup_stale(serial: str, fname: str, epoch: int) -> dict | None:
    """给一条疑似卡住的 doing 行找它在 test.db 里的会话（最近一条同名同设备、
    不早于派发时刻的）。查不到返回 None。**只读**，不改任何东西。

    2026-12-15：185 两次执行者静默死亡都卡在 doing 行 —— next 只知道
    「派发多久了」，不知道库里那条会话的死活，主 Agent 拿不到决策信息。
    标题匹配 `fname` 去掉 .md（session.py start --case 写库的 title 就是
    md 首行 `# <stem>` 拆掉 # 后的 stem）。
    """
    stem = fname[:-3] if fname.endswith(".md") else fname
    if stem.startswith("(未在"):
        return None
    try:
        con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        ref = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch - 120))
        row = con.execute(
            "SELECT id, status, started_at FROM sessions "
            "WHERE title = ? AND (device IS NULL OR device = ?) "
            "AND started_at >= ? ORDER BY id DESC LIMIT 1",
            (stem, serial, ref)).fetchone()
        con.close()
        return dict(row) if row else None
    except Exception:  # noqa: BLE001  库缺失/坏了不能把 next 拖崩
        return None


def cmd_next(args: argparse.Namespace) -> int:
    serial = _safe_serial(args.serial)
    rows = _read_rows(serial)
    todo = [r for r in rows if r[0] == "todo"]
    doing = [r for r in rows if r[0] == "doing"]
    hold = [r for r in rows if r[0] == "hold"]
    now = time.time()
    stale = []
    for r in doing:
        try:
            mins = int((now - int(r[3])) // 60)
        except (ValueError, IndexError):
            mins = -1
        if mins > 20:
            item = {"id": r[1], "file": r[2], "minutes": mins}
            s = _db_lookup_stale(serial, r[2], int(r[3]) if len(r) > 3 and r[3].isdigit() else 0)
            if s is None:
                item["db"] = None
                item["action"] = (f"库里找不到这条派发后的会话（执行者可能连 "
                                  f"start 都没开成）→ 可 `mark --serial {serial} "
                                  f"{r[1]} todo` 回炉重派")
            elif s["status"] == "running":
                item["db"] = s
                item["action"] = (f"库里 #{s['id']} 仍 running —— 若 watchdog/自动回收"
                                  f"未收（空闲不足 30 分钟），等它收；**不要**手动动它")
            else:
                item["db"] = s
                item["action"] = (f"库里 #{s['id']} 已终态 {s['status']}，队列行没闭"
                                  f" → `mark --serial {serial} {r[1]} done "
                                  f"{s['status']} #{s['id']}`（照抄，别改成 PASS）")
            stale.append(item)
    head = todo[0] if todo else None
    print(json.dumps({
        "serial": serial,
        "todo": len(todo),
        "doing": len(doing),
        "hold": len(hold),
        "done": sum(1 for r in rows if r[0] == "done"),
        "next": {"id": head[1], "file": head[2]} if head else None,
        "stale_doing": stale,
        "hint": (f"本道还剩 {len(todo)} 条。下一条：{head[1]} {head[2]}。"
                 "先跑 `session.py doctor --serial <SN>`，✅ 才 mark doing 并派发；"
                 "派发之后结束本回合，等子 Agent 的完成通知，不要轮询、不要再查。"
                 + (f" ⚠️ 有 {len(stale)} 条派发超 20 分钟未闭，先按 stale_doing[].action "
                    "逐条处理再派发，别当没看见。" if stale else "")
                 if head else "本道无待派发条目。"),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_mark(args: argparse.Namespace) -> int:
    serial = _safe_serial(args.serial)
    cid, state = args.case_id, args.state
    rows = _read_rows(serial)
    hit = None
    for i, r in enumerate(rows):
        if r[1] == cid:
            hit = i
            break
    if hit is None:
        raise ValueError(f"{serial} 队列里没有编号 {cid}")
    fname = rows[hit][2]
    if state == "doing":
        rows[hit] = ["doing", cid, fname, str(int(time.time()))]
    elif state == "done":
        status = (args.status or "UNKNOWN").upper()
        sid_raw = args.session or "-"
        sid_num = sid_raw.lstrip("#")
        # ★ A3 核库（2026-12-24）：done 的三样东西必须与库里对上 ——
        #   会话号真实存在、归属本设备、结论等于 sessions.status。
        #   起因：#983 双写事故里，一条**假回报**被照单 mark done（当时会话才
        #   建 14 秒、findings=0），队列从此与事实脱钩。mark 是队列唯一写入口，
        #   在这里挡住，比每个调用方自觉可靠。
        #   有意差异（如会话被看门狗收成 ERROR、用例结论以 findings 为准）走
        #   --override "<理由>"：理由写进行尾留痕（verify 仍会如实列 mismatch）。
        problems = []
        if not sid_num.isdigit():
            problems.append(f"会话号「{sid_raw}」不是数字：done 必须带执行者回报的真实会话号")
        else:
            dbrow = None
            db_err = None
            if DB.exists():
                con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
                con.row_factory = sqlite3.Row
                try:
                    # 列探测后按需拼 SELECT：异形库缺 status/device 列时只跳过
                    # 对应核对（verify 会如实报「无法核对」），mark 自己不崩。
                    cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
                    if {"id"} <= cols:
                        sel = ("id" + (",status" if "status" in cols else "")
                               + (",device" if "device" in cols else ""))
                        dbrow = con.execute(
                            f"SELECT {sel} FROM sessions WHERE id=?",
                            (int(sid_num),)).fetchone()
                    else:
                        db_err = "库里没有可用的 sessions 表，无法核库"
                except sqlite3.Error as e:
                    db_err = f"核库失败：{e}"
                finally:
                    con.close()
            else:
                problems.append(f"数据库不存在：{DB}，无法核库")
            if db_err:
                problems.append(db_err)
            elif DB.exists() and dbrow is None:
                problems.append(f"会话 #{sid_num} 不在库里：done 的会话号必须真实存在")
            elif dbrow is not None:
                if "device" in dbrow.keys() and dbrow["device"] not in (None, "", serial):
                    problems.append(f"会话 #{sid_num} 归属设备 {dbrow['device']} ≠ 本道 {serial}")
                if "status" in dbrow.keys() and dbrow["status"] != status:
                    problems.append(f"结论不一致：mark 的是 {status}，库里 #{sid_num} 是 {dbrow['status']}")
        if problems and not args.override:
            print(json.dumps({
                "serial": serial, "case": cid, "state": "done", "ok": False,
                "problems": problems,
                "hint": ("mark done 现在核库：会话号须真实存在、归属本设备、结论等于库里 "
                         "sessions.status。确认差异是有意的，加 --override \"<理由>\" 重发；"
                         "理由会写进队列行留痕。")}, ensure_ascii=False, indent=2))
            return 1
        newrow = ["done", cid, fname, status, "#" + sid_num if sid_num.isdigit() else sid_raw]
        if problems:
            why = "_".join(str(args.override).split()) or "override未给理由"
            newrow.append("override:" + why)
        rows[hit] = newrow
    elif state == "hold":
        rows[hit] = ["hold", cid, fname, args.status or "held"]
    elif state == "todo":
        rows[hit] = ["todo", cid, fname]
    else:
        raise ValueError(f"未知状态 {state!r}（todo/doing/done/hold）")
    _write_rows(serial, rows)
    print(json.dumps({"serial": serial, "case": cid, "state": state, "row": rows[hit]},
                     ensure_ascii=False))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """与 test.db 对账：done 行的会话号必须在库里、设备归属一致、结论等于 sessions.status。"""
    serial = _safe_serial(args.serial)
    rows = _read_rows(serial)
    done = [r for r in rows if r[0] == "done" and len(r) >= 5]
    if not done:
        print(json.dumps({"serial": serial, "checked": 0, "mismatch": []}, ensure_ascii=False))
        return 0
    if not DB.exists():
        # 库不在 → 所有 done 行都无法对账，如实报 mismatch（不静默当成通过）。
        print(json.dumps({
            "serial": serial, "checked": len(done),
            "mismatch": [{"id": r[1], "session": r[4] if len(r) >= 5 else "-",
                          "why": f"数据库不存在：{DB}"} for r in done],
        }, ensure_ascii=False, indent=2))
        return 0
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    mismatch = []
    for r in done:
        cid, fname, status, sid = r[1], r[2], r[3], r[4]
        sid_num = sid.lstrip("#") if sid.startswith("#") else sid
        title_hint = fname[:-3] if fname.endswith(".md") else fname
        # 会话号必须是数字且存在于库里，且 device 属于该 serial（或空）
        row = None
        if sid_num.isdigit():
            cols = {c[1] for c in con.execute("PRAGMA table_info(sessions)")}
            sel = "id,device,title" + (",status" if "status" in cols else "")
            row = con.execute(
                f"SELECT {sel} FROM sessions WHERE id=?", (int(sid_num),)
            ).fetchone()
        if row is None:
            mismatch.append({"id": cid, "session": sid, "why": "会话号不在库中"})
            continue
        if row["device"] not in (None, "", serial):
            mismatch.append({"id": cid, "session": sid,
                             "why": f"会话设备 {row['device']} ≠ 队列 {serial}"})
            continue
        # 结论对照：队列行里的结论必须等于该会话在库里的 status（大小写不敏感）。
        if "status" not in row.keys():
            mismatch.append({"id": cid, "session": sid,
                             "why": "库里 sessions 表没有 status 列，无法核对结论"})
            continue
        if str(row["status"] or "").strip().upper() != str(status).strip().upper():
            mismatch.append({"id": cid, "session": sid,
                             "why": f"结论不一致：队列 {status} ≠ 库里 {row['status']}"})
    con.close()
    print(json.dumps({"serial": serial, "checked": len(done), "mismatch": mismatch},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_devices(args: argparse.Namespace) -> int:
    out = []
    if QUEUE_DIR.is_dir():
        for p in sorted(QUEUE_DIR.glob("*_query.txt")):
            serial = p.name[: -len("_query.txt")]
            rows = _read_rows(serial)
            counts = {s: sum(1 for r in rows if r[0] == s)
                      for s in ("todo", "doing", "done", "hold")}
            out.append({"serial": serial, **counts})
    # 在线设备从 adb 拿（失败就只报队列道，不因此崩）
    online = []
    try:
        from common import online_serials
        online = online_serials()
    except Exception:  # noqa: BLE001
        pass
    print(json.dumps({"online": online, "queues": out}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    # Windows 控制台默认 GBK，遇到 ✅/⛔/中文会 encode 失败（实测 next 崩过）。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="多设备批次队列（一设备一道）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build")
    b.add_argument("--serial", required=True)
    b.add_argument("--pkg", required=True)
    b.add_argument("--cases", required=True, help="逗号分隔的编号，如 89,92,167")
    b.set_defaults(func=cmd_build)

    n = sub.add_parser("next")
    n.add_argument("--serial", required=True)
    n.set_defaults(func=cmd_next)

    m = sub.add_parser("mark")
    m.add_argument("--serial", required=True)
    m.add_argument("case_id")
    m.add_argument("state", choices=("todo", "doing", "done", "hold"))
    m.add_argument("status", nargs="?", default=None, help="done: PASS/FAIL；hold: 原因")
    m.add_argument("session", nargs="?", default=None, help="done: #会话号")
    m.add_argument("--override", default=None,
                   help="done 核库不过但确认是有意差异时给理由（写进行尾留痕）")
    m.set_defaults(func=cmd_mark)

    v = sub.add_parser("verify")
    v.add_argument("--serial", required=True)
    v.set_defaults(func=cmd_verify)

    sub.add_parser("devices").set_defaults(func=cmd_devices)

    args = ap.parse_args()
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
