# -*- coding: utf-8 -*-
"""快速输入路径单测：

1. `fast_input` 把 tap / longclick / swipe / key 映射成 `adb shell input` 命令；
2. `act._run_action` 的**非点击动作**（如 back）也会走权限弹窗自动处理；
3. `watch_and_click` 命中瞬态弹窗时走快速点击，不走会被阻塞的 u2 同步注入。
"""
import io
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import fast_input as F  # noqa: E402
import act  # noqa: E402
import perm  # noqa: E402

CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


class FakeDevice:
    def __init__(self, exit_code=0, output=""):
        self.commands = []
        self.exit_code = exit_code
        self.output = output

    def shell(self, command):
        self.commands.append(list(command))
        return SimpleNamespace(exit_code=self.exit_code, output=self.output)


@case("tap 用同坐标 input swipe 按住 30ms")
def _():
    dev = FakeDevice()
    F.tap(dev, 100, 200)
    assert dev.commands == [["input", "swipe", "100", "200", "100", "200", "30"]], dev.commands


@case("longclick 用同坐标 input swipe 按住 500ms")
def _():
    dev = FakeDevice()
    F.longclick(dev, 100, 200)
    assert dev.commands == [["input", "swipe", "100", "200", "100", "200", "500"]], dev.commands


@case("swipe 用 input swipe 带时长")
def _():
    dev = FakeDevice()
    F.swipe(dev, 10, 20, 30, 40, 300)
    assert dev.commands == [["input", "swipe", "10", "20", "30", "40", "300"]], dev.commands


@case("key 用 input keyevent，back/home/recents 键码正确")
def _():
    dev = FakeDevice()
    F.key(dev, F.KEY_BACK)
    F.key(dev, F.KEY_HOME)
    F.key(dev, F.KEY_RECENTS)
    assert dev.commands == [
        ["input", "keyevent", "4"],
        ["input", "keyevent", "3"],
        ["input", "keyevent", "187"],
    ], dev.commands


@case("input 命令非零退出码要抛错")
def _():
    dev = FakeDevice(exit_code=1, output="boom")
    try:
        F.tap(dev, 1, 2)
    except RuntimeError as error:
        assert "boom" in str(error), error
    else:
        raise AssertionError("非零退出码应抛 RuntimeError")


@case("watch_and_click 命中弹窗后走 shell input 快速点击")
def _():
    dev = FakeDevice()

    class Obj:
        exists = True

        def center(self):
            return 100, 200

    dev.__call__ = None
    class CallableDevice(FakeDevice):
        def __call__(self, **sel):
            return Obj()

    dev = CallableDevice()
    result = act.watch_and_click(dev, [["text=允许"]], timeout_ms=1000)
    assert len(result["clicked"]) == 1, result
    assert dev.commands == [["input", "swipe", "100", "200", "100", "200", "30"]], dev.commands


@case("★ act back 后也会检测并处理权限弹窗，且按键走快速输入")
def _():
    import tempfile

    class FakeDb:
        def get_perm_intent(self, sid):
            return None

        def perm_denied_keys(self, sid):
            return set()

    perm_calls = []

    def fake_handle(d, action=None, shot=None, on_dialog=None, settle_s=0.3,
                    denied_keys=None, on_denied=None):
        perm_calls.append({"action": action, "denied_keys": denied_keys})
        shot()
        return {"detected": False, "handled": False, "clicks": [],
                "dialog_count": 0, "buttons": [], "prompts": [], "phases": []}

    def fake_capture(d, png, xml, meta, extra=None):
        xml.write_text("<hierarchy rotation='0'></hierarchy>", encoding="utf-8")
        meta.write_text("{}", encoding="utf-8")
        return {"package": "com.t.test", "activity": "Main", "rotation": 0,
                "size": [100, 100], "ts": "2026-12-28T00:00:00"}

    args = SimpleNamespace(action="back", settle=0, watch=None, watch_timeout=8000,
                           full=False, no_filter=False, expect=None)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        paths = (tmp / "step01.png", tmp / "step01.xml", tmp / "step01.meta.json")
        dev = FakeDevice()
        with mock.patch.object(act, "capture", fake_capture), \
             mock.patch.object(act, "log_auto", lambda *a, **k: None), \
             mock.patch.object(act, "log_crash_event", lambda *a, **k: None), \
             mock.patch.object(act, "read_toast", lambda *a, **k: ""), \
             mock.patch.object(act, "check_crash", lambda *a, **k: None), \
             mock.patch.object(perm, "handle", fake_handle), \
             mock.patch("db.current_session", return_value=None), \
             mock.patch("db.get_db", return_value=FakeDb()):
            payload = act._run_action(args, dev, None, None, None, None, paths,
                                      int(time.time() * 1000), None, time.perf_counter())
    assert len(perm_calls) == 1, "back 也必须调用权限弹窗处理"
    assert dev.commands == [["input", "keyevent", "4"]], dev.commands
    assert payload["action"] == {"type": "back"}, payload["action"]


def main():
    failed = []
    for name, fn in CASES:
        try:
            fn()
        except Exception as error:  # noqa: BLE001
            failed.append((name, f"{type(error).__name__}: {error}"))
            print(f"ERROR {name}\n      {type(error).__name__}: {error}")
        else:
            print(f"PASS  {name}")
    total = len(CASES)
    if failed:
        print(f"\n❌ {len(failed)}/{total} 条失败")
        return 1
    print(f"\n✅ 全部通过（{total} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
