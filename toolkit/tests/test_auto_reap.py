# -*- coding: utf-8 -*-
"""僵尸会话自动回收（2026-12-15 用户裁决：「状态改成 Error 我也可以接受。
但一定不能让他停止了」）。

事故：执行者模型静默停止（畸形闭合标签，session 773/774 两次）→ running
永挂 → 下一次 start 被硬拦 → 批次停摆直到人工发现。裁决要求机器保证不停：
running 空闲 ≥30 分钟一律在 start 路上就地回收（ERROR 桶），不足阈值仍是
真冲突、维持硬拦（2026-12-03「不提供 --force」裁决的本意不破）。

覆盖：
  1. 僵尸（started_at 拨回 2 小时前，无事件 → stale 用 started_at 兜底）
     → start 不拦、僵尸落 ERROR、summary 有审计语、stderr 有「已自动回收」。
  2. 新鲜 running（空闲 0）→ 照旧硬拦，一字不变。
  3. 离线设备硬拦路径：僵尸占离线设备 → 回收放行；新鲜占离线设备 → 仍拦。
  4. case_queue next 的 stale_doing 对账：库里终态 → action 给照抄的 mark
     命令；库里仍 running → 等回收别手动；库里查无 → 可回炉。

不碰真库/adb：同 test_start_guards.py 的临时目录 + monkeypatch 路数。
"""
import io
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="auto_reap_"))
os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
os.environ.pop("ANDROID_TEST_SESSION_ID", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


def _fresh():
    global _TMP
    _TMP = Path(tempfile.mkdtemp(prefix="auto_reap_"))
    os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
    for mod in ("runtime", "db", "session", "common", "guard"):
        sys.modules.pop(mod, None)
    import db, common, guard, session  # noqa: F401
    d = db.SessionDB(_TMP / "test.db")
    session.get_db = lambda: d
    common.online_serials = lambda: ["SN_A"]
    common.try_connect = lambda serial=None: None
    session.new_record_dir = lambda: (_TMP / "rec")
    session.set_current = lambda sid, serial=None: None
    session.current_session = lambda serial=None: None
    return d, common, guard, session


def _backdate(d, sid, minutes):
    ts = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    d._conn().execute("UPDATE sessions SET started_at=? WHERE id=?", (ts, sid))
    d._conn().commit()


def _run_start(session, *extra, device="SN_A"):
    old = sys.argv
    sys.argv = ["session.py", "start", "--title", "probe", "--input", "x",
                *(["--device", device] if device else []), *extra]
    out, err = io.StringIO(), io.StringIO()
    raised, msg = False, ""
    try:
        with redirect_stdout(out), redirect_stderr(err):
            session.main()
    except SystemExit as e:
        raised, msg = bool(e.code), str(e)
    finally:
        sys.argv = old
    return raised, msg, out.getvalue(), err.getvalue()


def test_stale_reaped_and_start_proceeds():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    sid = d.start_session("占着的死者", "x", device="SN_A")
    _backdate(d, sid, 120)  # 空闲 2 小时 ≥ 30 分钟阈值
    raised, msg, _, err = _run_start(session, "--package", "p")
    row = d.get_session(sid)
    check("僵尸不再硬拦 start", not raised, msg)
    check("stderr 报告已自动回收", "已自动回收僵尸会话" in err, err)
    check("僵尸落 ERROR 桶", str(row.get("status")) == "ERROR", str(row.get("status")))
    check("回收理由进 summary（审计可查）",
          "自动回收（start 遇到）" in str(row.get("summary") or ""), str(row.get("summary")))


def test_fresh_running_still_blocked():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    d.start_session("活人", "x", device="SN_A")  # 空闲 0 → 不是僵尸
    raised, msg, _, _ = _run_start(session, "--package", "p")
    check("新鲜 running 仍硬拦（12-03 裁决本意不破）", raised and "已有运行中" in msg, msg)


def test_offline_device_stale_reaped():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    common.online_serials = lambda: ["SN_A"]  # SN_OFF 已拔线
    sid = d.start_session("离线死者", "x", device="SN_OFF")
    _backdate(d, sid, 45)
    raised, msg, _, err = _run_start(session, "--package", "p")
    check("僵尸占离线设备 → 回收放行", not raised, msg)
    check("离线回收也有 stderr 报告", "已自动回收僵尸会话" in err, err)
    d2, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    common.online_serials = lambda: ["SN_A"]
    d2.start_session("离线活人", "x", device="SN_OFF")  # 空闲 0
    raised, msg, _, _ = _run_start(session, "--package", "p")
    check("新鲜 running 占离线设备 → 仍硬拦", raised, msg)


def test_queue_next_reconciles_stale():
    import case_queue
    tmp = Path(tempfile.mkdtemp(prefix="auto_reap_q_"))
    (tmp / "queue").mkdir()
    import db as _db
    qdb = _db.SessionDB(tmp / "test.db")
    old_db, old_dir = case_queue.DB, case_queue.QUEUE_DIR
    case_queue.DB, case_queue.QUEUE_DIR = tmp / "test.db", tmp / "queue"
    try:
        sid = qdb.start_session("case_x", "x", device="SN_Q")
        qdb.finish_session(sid, "ERROR", "回收测试")
        # doing 行：30 分钟前派发，文件 stem = case_x
        ts = int(time.time()) - 1800
        (case_queue.QUEUE_DIR / "SN_Q_query.txt").write_text(
            f"doing 777 case_x.md {ts}\ntodo 778 case_y.md\n", encoding="utf-8")
        buf = io.StringIO()
        argv = sys.argv
        sys.argv = ["case_queue.py", "next", "--serial", "SN_Q"]
        try:
            with redirect_stdout(buf):
                case_queue.main()
        finally:
            sys.argv = argv
        import json
        j = json.loads(buf.getvalue())
        s0 = j["stale_doing"][0]
        check("next 对账命中库内终态", s0["db"]["id"] == sid and s0["db"]["status"] == "ERROR", str(s0))
        check("action 给照抄的 mark 命令", "done ERROR" in s0["action"] and "别改成 PASS" in s0["action"], s0["action"])
        # 库里仍 running 的 doing → 让人等回收，别手动
        sid2 = qdb.start_session("case_z", "x", device="SN_Q")
        (case_queue.QUEUE_DIR / "SN_Q_query.txt").write_text(
            f"doing 779 case_z.md {ts}\n", encoding="utf-8")
        buf = io.StringIO()
        sys.argv = ["case_queue.py", "next", "--serial", "SN_Q"]
        try:
            with redirect_stdout(buf):
                case_queue.main()
        finally:
            sys.argv = argv
        s0 = json.loads(buf.getvalue())["stale_doing"][0]
        check("库里仍 running → 提示等回收勿手动", "仍 running" in s0["action"] and "不要" in s0["action"], s0["action"])
        # 库里查无此人 → 可回炉
        (case_queue.QUEUE_DIR / "SN_Q_query.txt").write_text(
            f"doing 780 case_ghost.md {ts}\n", encoding="utf-8")
        buf = io.StringIO()
        sys.argv = ["case_queue.py", "next", "--serial", "SN_Q"]
        try:
            with redirect_stdout(buf):
                case_queue.main()
        finally:
            sys.argv = argv
        s0 = json.loads(buf.getvalue())["stale_doing"][0]
        check("库里查无 → action 回炉 todo", s0["db"] is None and "回炉" in s0["action"], s0["action"])
    finally:
        case_queue.DB, case_queue.QUEUE_DIR = old_db, old_dir


import time  # noqa: E402  (test_queue_next_reconciles_stale 用)


if __name__ == "__main__":
    for fn in [test_stale_reaped_and_start_proceeds, test_fresh_running_still_blocked,
               test_offline_device_stale_reaped, test_queue_next_reconciles_stale]:
        print(f"── {fn.__name__}")
        fn()
    print("FAILS:", FAILS if FAILS else "none")
    sys.exit(1 if FAILS else 0)
