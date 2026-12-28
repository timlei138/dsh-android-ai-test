# -*- coding: utf-8 -*-
"""一个会话只能操作它自己的那台设备（2026-12-28）。

  ① 带属主校验的会话（start 新开的都是）：设备操作不带 handle → 拒绝。
     不带 handle 会退回「这台设备当前的会话指针」—— 已结束的旧执行者继续点，
     动作会记进新会话、设备也会被它操作。
  ② 带 handle 时，要操作的 serial 必须等于会话绑定的设备。
  ③ perm_tool 走的 guard.require_active_session 同样要求 handle。
  老会话（owner_token 为空）行为不变。
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="device_binding_"))
os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
os.environ.pop("ANDROID_TEST_SESSION_ID", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import common  # noqa: E402
import db as dbm  # noqa: E402
import guard  # noqa: E402

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


class FakeDb:
    def __init__(self, token, device="SN-A", status="running"):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE sessions (id INTEGER, status TEXT, owner_token TEXT, device TEXT)")
        self.conn.execute("INSERT INTO sessions VALUES (7, ?, ?, ?)", (status, token, device))

    def _conn(self):
        return self.conn

    def get_termination(self, sid):
        return None

    def get_session_row(self, sid):
        row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None

    def get_session_device(self, sid):
        return (self.get_session_row(sid) or {}).get("device")


def run_guard(fake, handle_env):
    saved = (dbm.current_session, dbm.get_db, common.recording_issues, common.emit)
    emitted = []
    dbm.current_session = lambda serial=None: 7
    dbm.get_db = lambda: fake
    common.recording_issues = lambda *a, **k: []
    common.emit = lambda ok, payload: emitted.append((ok, payload))
    if handle_env:
        os.environ["ANDROID_TEST_SESSION_ID"] = "7"
    try:
        common.guard_terminated("act tap")
        code = 0
    except SystemExit as e:
        code = e.code
    finally:
        dbm.current_session, dbm.get_db, common.recording_issues, common.emit = saved
        os.environ.pop("ANDROID_TEST_SESSION_ID", None)
    return code, emitted


def test_guard_requires_handle():
    code, emitted = run_guard(FakeDb("tok"), handle_env=False)
    check("属主会话 + 不带 handle → 拒绝", code == 3, str(emitted))
    check("报错点明要带 handle", emitted and "必须带 handle" in emitted[0][1].get("error", ""), str(emitted))
    code, emitted = run_guard(FakeDb("tok"), handle_env=True)
    check("属主会话 + 带 handle → 放行", code == 0, str(emitted))
    code, emitted = run_guard(FakeDb(None), handle_env=False)
    check("老会话（无 token）+ 不带 handle → 照旧放行", code == 0, str(emitted))
    code, emitted = run_guard(FakeDb("tok", status="PASS"), handle_env=True)
    check("会话已收尾 → 仍然拒绝", code == 3, str(emitted))


def test_serial_must_match_bound_device():
    saved = dbm.get_db
    dbm.get_db = lambda: FakeDb("tok", device="SN-A")
    try:
        os.environ["ANDROID_TEST_SESSION_ID"] = "7"
        check("带 handle + 操作别的设备 → 拒绝", bool(common._bound_device_mismatch("SN-B")))
        check("带 handle + 操作自己的设备 → 放行", common._bound_device_mismatch("SN-A") is None)
        os.environ.pop("ANDROID_TEST_SESSION_ID", None)
        check("不带 handle → 不比（归属走这台设备自己的指针）", common._bound_device_mismatch("SN-B") is None)
    finally:
        dbm.get_db = saved
        os.environ.pop("ANDROID_TEST_SESSION_ID", None)
    # connect() 在拿设备锁之前就拦下
    saved = (common.resolve_serial, common._bound_device_mismatch, common.fail, guard.acquire_device_lock)
    calls = []
    common.resolve_serial = lambda s: s
    common._bound_device_mismatch = lambda s: "不是本会话的设备"

    def fake_fail(msg, **k):
        calls.append(("fail", msg))
        raise SystemExit(1)
    common.fail = fake_fail
    guard.acquire_device_lock = lambda *a, **k: calls.append(("lock",))
    try:
        try:
            common.connect("SN-B")
        except SystemExit:
            pass
    finally:
        common.resolve_serial, common._bound_device_mismatch, common.fail, guard.acquire_device_lock = saved
    check("connect：设备不对时在拿锁之前就拒绝", calls == [("fail", "不是本会话的设备")], str(calls))


def test_perm_path_requires_handle():
    saved = dbm.current_session
    dbm.current_session = lambda serial=None: 7
    try:
        try:
            guard.require_active_session("perm", db=FakeDb("tok"), serial="SN-A")
            rejected = False
        except guard.SessionRequiredError:
            rejected = True
        check("perm：属主会话 + 不带 handle → 拒绝", rejected)
        os.environ["ANDROID_TEST_SESSION_ID"] = "7"
        check("perm：属主会话 + 带 handle → 放行",
              guard.require_active_session("perm", db=FakeDb("tok"), serial="SN-A") == 7)
        os.environ.pop("ANDROID_TEST_SESSION_ID", None)
        check("perm：老会话 + 不带 handle → 照旧放行",
              guard.require_active_session("perm", db=FakeDb(None), serial="SN-A") == 7)
    finally:
        dbm.current_session = saved
        os.environ.pop("ANDROID_TEST_SESSION_ID", None)


if __name__ == "__main__":
    test_guard_requires_handle()
    test_serial_must_match_bound_device()
    test_perm_path_requires_handle()
    print("\n" + ("全部通过" if not FAILS else f"{len(FAILS)} 项失败：{FAILS}"))
    sys.exit(1 if FAILS else 0)
