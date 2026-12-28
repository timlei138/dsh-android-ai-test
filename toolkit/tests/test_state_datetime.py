# -*- coding: utf-8 -*-
"""`tools/state.py` 的系统时间改/恢复（set_datetime / restore_datetime）单测。

全部用假设备跑，不碰真机：
  · shift 相对快进 → `date -s @<epoch>`，auto_time 先关；
  · 绝对 date/time → 按设备时区偏移换 epoch；
  · user 版本 → 拒绝并提示走设置页；
  · 拿不到 root（无 su、adb root 失败）→ 拒绝；
  · 恢复 → auto_time 0→1 触发网络同步；离线则强制写回本机时钟。
"""
import calendar
import io
import sys
from types import SimpleNamespace

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import state as S  # noqa: E402

S.log_auto = lambda *a, **k: None      # 测试进程没有会话，落库调用直接短路
S._time.sleep = lambda *_: None        # 恢复路径的 2s 等待与 adb root 后 1.5s 等待

CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


class FakeDevice:
    """按命令前缀回话的假设备。epoch 自持，`date -s` 会真的改它。"""

    def __init__(self, build="userdebug", epoch=1_710_000_000, tz="+0800",
                 uid=2000, su_uid=0):
        self.build = build
        self.epoch = epoch
        self.tz = tz
        self.uid = uid
        self.su_uid = su_uid
        self.commands = []
        self.auto_time = None

    def shell(self, cmd):
        cmd = str(cmd)
        self.commands.append(cmd)
        if cmd.startswith("settings put global auto_time"):
            self.auto_time = int(cmd.rsplit(" ", 1)[1])
            return SimpleNamespace(output="", exit_code=0)
        if cmd == "date +%s":
            return SimpleNamespace(output=str(self.epoch), exit_code=0)
        if cmd == "date +%z":
            return SimpleNamespace(output=self.tz, exit_code=0)
        if cmd == "date":
            return SimpleNamespace(output="Thu Jan  1 00:00:00 UTC 2026", exit_code=0)
        if cmd == "getprop ro.build.type":
            return SimpleNamespace(output=self.build, exit_code=0)
        if cmd == "id -u":
            return SimpleNamespace(output=str(self.uid), exit_code=0)
        if cmd == "su 0 id -u":
            return SimpleNamespace(output=str(self.su_uid), exit_code=0)
        for prefix in ("su 0 date -s @", "date -s @"):
            if cmd.startswith(prefix):
                self.epoch = int(cmd[len(prefix):])
                return SimpleNamespace(output="", exit_code=0)
        return SimpleNamespace(output="", exit_code=0)


@case("shift_min：auto_time 先关、按 @epoch 快进、回读验证")
def _():
    dev = FakeDevice(epoch=1_710_000_000)
    r = S.set_datetime(dev, None, None, 90)
    assert r["ok"] is True, r
    assert r["target_epoch"] == 1_710_000_000 + 90 * 60
    assert dev.auto_time == 0, "改时间前必须先关 auto_time"
    assert "su 0 date -s @1710005400" in dev.commands, dev.commands[-3:]
    assert r["after_epoch"] == 1_710_000_000 + 90 * 60


@case("绝对 date+time：按设备时区偏移换算 epoch")
def _():
    dev = FakeDevice(epoch=1_710_000_000)
    r = S.set_datetime(dev, "2026-01-05", "10:30:00", None)
    assert r["ok"] is True, r
    expect = calendar.timegm((2026, 1, 5, 10, 30, 0)) - 8 * 3600
    assert r["target_epoch"] == expect, (r["target_epoch"], expect)


@case("只给 time：日期取设备当天")
def _():
    # 设备 epoch=2026-01-05 08:00 UTC、+0800 → 设备当天 2026-01-05
    dev = FakeDevice(epoch=calendar.timegm((2026, 1, 5, 8, 0, 0)))
    r = S.set_datetime(dev, None, "09:30", None)
    assert r["ok"] is True, r
    expect = calendar.timegm((2026, 1, 5, 9, 30, 0)) - 8 * 3600
    assert r["target_epoch"] == expect, (r["target_epoch"], expect)


@case("user 版本：拒绝命令行改时间，提示走设置页，不动任何状态")
def _():
    dev = FakeDevice(build="user")
    r = S.set_datetime(dev, None, None, 30)
    assert r["ok"] is False and "设置页" in r["hint"], r
    assert dev.auto_time is None, "user 版本不该动 auto_time"
    assert not any("date -s" in c for c in dev.commands)


@case("userdebug 但 su / adb root 都拿不到：拒绝")
def _():
    dev = FakeDevice(su_uid=2000)
    S._adb = lambda *a, **k: (-1, "adb 不在 PATH")
    r = S.set_datetime(dev, None, None, 30)
    assert r["ok"] is False and "root" in r["hint"], r
    assert r["ok"] is False and dev.epoch == 1_710_000_000, "设备时间不该被改动"
    assert dev.auto_time is None, "拿不到 root 就不该关 auto_time"


@case("写不进去：auto_time 恢复开启、设备时间未变、报错带试过的命令")
def _():
    dev = FakeDevice(epoch=1_710_000_000)
    dev.shell = _ignoring_setter(dev)      # date -s 不生效
    r = S.set_datetime(dev, None, None, 60)
    assert r["ok"] is False, r
    assert dev.auto_time == 1, "失败后必须把 auto_time 还原"
    assert dev.epoch == 1_710_000_000


def _ignoring_setter(dev):
    real = dev.shell

    def shell(cmd):
        if "date -s @" in cmd:
            dev.commands.append(cmd)
            return SimpleNamespace(output="", exit_code=0)
        return real(cmd)

    return shell


@case("restore：网络同步路径 auto_time 0→1，回读在容差内")
def _():
    import time as t
    dev = FakeDevice(epoch=int(t.time()))
    r = S.restore_datetime(dev)
    assert r["ok"] is True and r["synced"] is True, r
    assert dev.auto_time == 1, "恢复完 auto_time 必须是开"
    assert "settings put global auto_time 0" in dev.commands


@case("restore：离线同步不了 → 强制写回本机时钟")
def _():
    import time as t
    dev = FakeDevice(epoch=calendar.timegm((2020, 1, 1, 0, 0, 0)))
    r = S.restore_datetime(dev)
    assert r["ok"] is True and r["synced"] is False, r
    assert abs(dev.epoch - int(t.time())) <= 2, (dev.epoch, int(t.time()))


@case("start_intent：am start 正常输出算成功，报 Error 算失败")
def _():
    dev = FakeDevice()
    dev.shell = lambda cmd: (dev.commands.append(cmd),
                             SimpleNamespace(output="Starting: Intent { act=android.settings.DATE_SETTINGS }",
                                             exit_code=0))[1]
    r = S.start_intent(dev, "android.settings.DATE_SETTINGS")
    assert r["ok"] is True and dev.commands == ["am start -a android.settings.DATE_SETTINGS"], r

    dev2 = FakeDevice()
    dev2.shell = lambda cmd: SimpleNamespace(output="Error: android.app.PackageManager$NameNotFoundException",
                                             exit_code=0)
    r2 = S.start_intent(dev2, "bad.intent.X")
    assert r2["ok"] is False and "失败" in r2["hint"], r2


def main():
    failed = []
    for name, fn in CASES:
        try:
            fn()
        except Exception as error:  # noqa: BLE001
            failed.append(name)
            print(f"ERROR {name}\n      {type(error).__name__}: {error}")
        else:
            print(f"PASS  {name}")
    if failed:
        print(f"\n❌ {len(failed)}/{len(CASES)} 条失败")
        return 1
    print(f"\n✅ 全部通过（{len(CASES)} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
