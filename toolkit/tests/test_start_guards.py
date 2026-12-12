# -*- coding: utf-8 -*-
"""`session.py start` 的两处闸门与回报（清单 #5 / #15 / #11）。

  #5  「已有 running 会话」检查要在**拿到设备锁之后**再做一次。
      并发场景：A、B 同时 start，都通过了锁前的检查；A 先拿到锁建了会话、
      退出释放锁；B 随后拿到锁——若不重查，同一台设备上就有两个 running。
      这里用「替换 acquire_device_lock」来模拟 B 在等锁期间 A 建好了会话。
  #15 同设备已有 running 时的报错不教执行者 reap/abandon，而是让它停下、
      原样报给主 Agent（占用裁决归主 Agent）。
  #11 start 的返回里有结构化的 `cold_start`：没传 --package 时明说没冷启动。
  #28 会话建好之后 start 中途抛异常：会话按 ERROR 作废、指针摘掉，不留 running 僵尸；
      finish 提交结论后的步骤抛异常：指针已经摘掉（不留僵尸指针）。

不碰真库/adb：SessionDB 走临时目录，online_serials / 设备锁 / try_connect
全部 monkeypatch（同 test_running_occupancy.py）。
"""
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="start_guard_"))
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
    _TMP = Path(tempfile.mkdtemp(prefix="start_guard_"))
    os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
    for mod in ("runtime", "db", "session", "common", "guard"):
        sys.modules.pop(mod, None)
    import db, common, guard, session  # noqa: F401
    d = db.SessionDB(_TMP / "test.db")
    # session.get_db() 也要指到这份临时库
    session.get_db = lambda: d
    common.online_serials = lambda: ["SN_A"]
    common.try_connect = lambda serial=None: None
    session.new_record_dir = lambda: (_TMP / "rec")
    session.set_current = lambda sid, serial=None: None
    session.current_session = lambda serial=None: None
    return d, common, guard, session


def _run_start(session, *extra, device="SN_A"):
    old = sys.argv
    sys.argv = ["session.py", "start", "--title", "probe", "--input", "x",
                *(["--device", device] if device else []), *extra]
    buf = io.StringIO()
    raised, msg = False, ""
    try:
        with redirect_stdout(buf):
            session.main()
    except SystemExit as e:
        raised, msg = bool(e.code), str(e)
    finally:
        sys.argv = old
    return raised, msg, buf.getvalue()


def test_recheck_after_lock():
    d, common, guard, session = _fresh()
    order = []

    def fake_lock(*a, **k):
        # B 在等锁：这期间 A 在同一台设备上建好了会话
        order.append("lock")
        d.start_session("A 的会话", "x", device="SN_A")

    guard.acquire_device_lock = fake_lock
    raised, msg, _ = _run_start(session, "--package", "p")
    check("锁之后重查：已有 running → 拒绝", raised and "已有运行中" in msg, msg)
    check("确实走过加锁", order == ["lock"])
    check("只有一个 running 会话（B 没建成）", len(d.running_occupancy()) == 1,
          str(d.running_occupancy()))


def test_no_lock_race_creates_session():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    raised, msg, out = _run_start(session, "--package", "p")
    check("无冲突时 start 正常建会话", len(d.running_occupancy()) == 1, msg)


def test_message_does_not_teach_executor():
    d, common, guard, session = _fresh()
    d.start_session("占着", "x", device="SN_A")
    guard.acquire_device_lock = lambda *a, **k: None
    raised, msg, _ = _run_start(session, "--package", "p")
    check("同设备 running → 拒绝", raised and "已有运行中" in msg)
    check("文案让执行者停下并报给主 Agent", "你该做的" in msg and "主 Agent" in msg, msg)
    check("文案不再教执行者 reap/abandon/finish",
          "session.py reap" not in msg and "session.py abandon" not in msg
          and "session.py finish" not in msg and "直接用现有会话" not in msg, msg)


def test_null_device_legacy_does_not_block():
    """#5 残余：device=NULL 的遗留 running 不挡没指定设备的新会话，也不挡指定设备的。"""
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    d.start_session("遗留", "x", device=None)
    raised, msg, _ = _run_start(session, "--package", "p", device=None)
    check("遗留 NULL 设备 running 不挡无设备 start", not raised and "已有运行中" not in msg, msg)
    d2, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    d2.start_session("遗留", "x", device=None)
    raised, msg, _ = _run_start(session, "--package", "p")
    check("遗留 NULL 设备 running 不挡指定设备 start", not raised and "已有运行中" not in msg, msg)


def test_real_conflicts_still_blocked():
    """#5 残余：收窄后真冲突照拦（同设备；无设备时被机器级指针指到的 running）。"""
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    d.start_session("占着", "x", device="SN_A")
    raised, msg, _ = _run_start(session, "--package", "p")
    check("同设备 running → 仍拒绝", raised and "已有运行中" in msg, msg)
    raised, msg, _ = _run_start(session, "--package", "p", device="SN_B")
    check("别的设备不受影响", not raised, msg)
    d2, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    sid = d2.start_session("无设备在跑", "x", device=None)
    session.current_session = lambda serial=None: sid if serial is None else None
    raised, msg, _ = _run_start(session, "--package", "p", device=None)
    check("无设备且指针指向 running → 仍拒绝", raised and "已有运行中" in msg, msg)


def test_cold_start_reported():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    raised, msg, out = _run_start(session)  # 没传 --package
    last = None
    for ln in out.splitlines():
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        if isinstance(j, dict) and "cold_start" in j:
            last = j
    check("start 返回带 cold_start", last is not None, out[-400:] + msg)
    if last:
        check("没传 --package → cold_start.done=False 且原因点名 --package",
              last["cold_start"]["done"] is False and "--package" in last["cold_start"]["reason"],
              str(last["cold_start"]))
        check("没传 --package → warnings 提示", any("--package" in w for w in last.get("warnings", [])),
              str(last.get("warnings")))

def test_start_midway_failure_aborts_session():
    d, common, guard, session = _fresh()
    guard.acquire_device_lock = lambda *a, **k: None
    dropped = []
    session.drop_pointer_value = lambda sid: dropped.append(sid) or 1

    def boom(serial=None):
        raise RuntimeError("adb boom")
    common.try_connect = boom
    raised = False
    old = sys.argv
    sys.argv = ["session.py", "start", "--title", "probe", "--input", "x",
                "--device", "SN_A", "--package", "p"]
    try:
        with redirect_stdout(io.StringIO()):
            session.main()
    except RuntimeError:
        raised = True
    except SystemExit:
        pass
    finally:
        sys.argv = old
    check("中途异常原样抛出", raised)
    check("不留 running 会话", d.running_occupancy() == [], str(d.running_occupancy()))
    rows = d._conn().execute("SELECT id, status, summary FROM sessions").fetchall()
    check("会话被按 ERROR 作废并写明原因",
          len(rows) == 1 and rows[0]["status"] == "ERROR" and "adb boom" in rows[0]["summary"],
          str([dict(r) for r in rows]))
    check("指针被摘掉", dropped == [rows[0]["id"]] if rows else False, str(dropped))


def test_finish_drops_pointer_before_later_steps():
    d, common, guard, session = _fresh()
    import db as dbm
    session.set_current = dbm.set_current
    session.current_session = dbm.current_session
    session.drop_pointer_value = dbm.drop_pointer_value
    sid = d.start_session("t", "x", device=None, run_id="run-x")
    dbm.set_current(sid)
    check("前置：指针存在", dbm.current_session() == sid)
    # 提交之后的步骤（录屏收尾）抛异常
    session.run_dir_missing = lambda r: False
    session.run_dir_path = lambda r: _TMP
    session.stop_video_recording = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("late boom"))
    old = sys.argv
    sys.argv = ["session.py", "finish", "--status", "BLOCKED", "--summary", "收尾",
                "--id", str(sid)]
    out = io.StringIO()
    err = None
    try:
        with redirect_stdout(out):
            session.main()
    except BaseException as e:  # noqa: BLE001
        err = e
    finally:
        sys.argv = old
    check("录屏收尾失败不挡收尾输出（finish 正常返回）",
          err is None or (isinstance(err, SystemExit) and not err.code), repr(err))
    check("结论已落库", d.get_session(sid)["status"] == "BLOCKED")
    check("指针已摘（没有僵尸指针）", dbm.current_session() is None, str(dbm.current_session()))


def test_finish_refuses_pass_when_checklist_unparsable():
    """清单 #27：预期清单解析失败时，finish 判 PASS 必须拒绝；其它结论可以收尾并提示。"""
    import re as _re
    d, common, guard, session = _fresh()
    import db as dbm
    session.set_current = dbm.set_current
    session.current_session = dbm.current_session
    session.drop_pointer_value = dbm.drop_pointer_value

    def boom(text):
        raise _re.error("bad pattern")
    common.split_case_expectations = boom

    def run_finish(status):
        sid = d.start_session("t27", "预期结果：\n1. 能打开", device=None, run_id="run-27")
        dbm.set_current(sid)
        session.run_dir_missing = lambda r: True       # 不碰录屏
        old = sys.argv
        sys.argv = ["session.py", "finish", "--status", status, "--summary", "原因：测试", "--id", str(sid)]
        out, err = io.StringIO(), None
        try:
            with redirect_stdout(out):
                session.main()
        except BaseException as e:  # noqa: BLE001
            err = e
        finally:
            sys.argv = old
        return sid, out.getvalue(), err

    sid, out, err = run_finish("PASS")
    check("清单解析失败 + 判 PASS → 拒绝（ExpectationParseError）",
          isinstance(err, common.ExpectationParseError), repr(err))
    check("被拒后会话仍是 running（没落 PASS）", d.get_session(sid)["status"] == "running")
    sid2, out2, err2 = run_finish("BLOCKED")
    check("清单解析失败 + 判 BLOCKED → 允许收尾", d.get_session(sid2)["status"] == "BLOCKED", repr(err2))
    check("收尾输出提示没有做对账", "预期清单解析失败" in out2, out2[-300:])


for fn in (test_recheck_after_lock, test_no_lock_race_creates_session,
           test_null_device_legacy_does_not_block, test_real_conflicts_still_blocked,
           test_message_does_not_teach_executor, test_cold_start_reported,
           test_start_midway_failure_aborts_session,
           test_finish_drops_pointer_before_later_steps,
           test_finish_refuses_pass_when_checklist_unparsable):
    print(f"--- {fn.__name__}")
    fn()

print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
