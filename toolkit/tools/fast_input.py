"""快速输入原语：走 `adb shell input`，不走 uiautomator2 的同步注入。

为什么要绕开 u2 的点击 / 滑动接口：
  u2 的 `click` / `swipe` / `pressKey` 等最终调用
  `UiAutomation.injectInputEvent(event, sync=true)`。设备上启用第三方无障碍服务时，
  这个同步调用可能在每次事件后阻塞数秒（实测约 5s/事件）：动作本身要 10s+，
  且动作触发的系统权限弹窗（约 6s 自动消失）会在工具接手前就超时/错过。

  `adb shell input` 走 InputManager 注入，命令百毫秒级返回，事件立即送达，
  不等待无障碍服务的同步确认。

`tap` 用同坐标的 `input swipe ... <hold_ms>` 实现：
  · 既保留按住时长（有些自定义控件对按住 100~300ms 的点击不响应，30ms 才响应），
    又避免同步注入阻塞；
  · `longclick` 用同一原语、按住 500ms。
`swipe` 用 `input swipe`；按键用 `input keyevent`。
"""
from __future__ import annotations

TAP_HOLD_MS = 30
LONGCLICK_HOLD_MS = 500

KEY_BACK = 4
KEY_HOME = 3
KEY_RECENTS = 187


def _run(device, args: list[str]) -> None:
    response = device.shell(["input", *args])
    code = getattr(response, "exit_code", 0)
    if code not in (0, None):
        output = getattr(response, "output", response)
        raise RuntimeError(f"设备 input 命令失败（exit={code}）: {args} -> {output!r}")


def tap(device, x: int, y: int, hold_ms: int = TAP_HOLD_MS) -> None:
    _run(device, ["swipe", str(int(x)), str(int(y)),
                  str(int(x)), str(int(y)), str(int(hold_ms))])


def longclick(device, x: int, y: int, hold_ms: int = LONGCLICK_HOLD_MS) -> None:
    tap(device, x, y, hold_ms)


def swipe(device, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
    _run(device, ["swipe", str(int(x1)), str(int(y1)),
                  str(int(x2)), str(int(y2)), str(int(duration_ms))])


def key(device, code: int) -> None:
    _run(device, ["keyevent", str(int(code))])
