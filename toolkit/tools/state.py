"""state：通过命令查询系统状态，并提供用例所需的状态预置。

input_method_status：查看系统输入法、软键盘的整体状态。
权限预置：测"已授权/已拒绝"路径时用 grant/revoke 预置状态，
弹窗根本不出现；只有测弹窗交互本身（用户点允许/拒绝那一刻的行为）才需要
act --watch 的弹窗内点击。全部操作自动记入当前会话事件流。

用法：
  python state.py input_method_status           # 查询当前输入法及软键盘显示状态
  python state.py grant  --package com.app --perm android.permission.CAMERA
  python state.py revoke --package com.app --perm android.permission.CAMERA
  python state.py clear  --package com.app        # ⚠️ 清空应用全部数据
  python state.py start  --package com.app [--activity .MainActivity]
  python state.py stop   --package com.app
"""
from __future__ import annotations

import argparse
import calendar
import re
import sys
import time as _time
import xml.etree.ElementTree as ET

from common import (_BOUNDS_RE, _adb, _dump_with_timeout,
                    add_common_args_all_subcommands, apply_stdin_args, connect,
                    emit, fail, guard_terminated, log_auto, resolve_serial)
from perm import PERMS, resolve_perm
from runtime import execution, stage


# ★ UTF-8 兜底：Windows 控制台默认 GBK，print 一个 ⚠️/✅ 就崩。
#   必须在任何输出之前调用（含 argparse 的报错输出）。
try:
    from common import ensure_utf8_stdio
    ensure_utf8_stdio()
except Exception:  # noqa: BLE001  common 不可用时不要因此崩掉
    pass

# PERMS / resolve_perm 现在由 perm.py 提供（perm_tool.py 共用同一份）。
# 旧版这里只有 `PERMS.get(v, v)`：短名大小写不对就直接当全名用，
# 传 `CAMERA` 会拼出 `pm grant <pkg> CAMERA` 这种无效命令。


# ── 系统时间改 / 恢复（2026-12-28）─────────────────────────────────────
# 等待时间过长的验证（定时提醒、跨天、倒计时）用改时间等效替代，不必干等。
# 方法与恢复口径见知识卡 _system.md「修改平板系统日期/时间」：userdebug 走
# 命令直设，user 版本没 root 只能走设置页；恢复靠 auto_time 0→1 触发网络同步。
#
# ⚠️ 这是设备级共享状态：改前原值会记进事件流，跑完必须 restore_datetime。


def _device_epoch(d) -> int:
    """设备当前 epoch（秒）。epoch 与时区无关，校验用它最稳。"""
    return int(float((d.shell("date +%s").output or "").strip()))


def _device_tz_offset_s(d) -> int:
    """设备本地时区偏移秒数（如 +0800 → 28800）。绝对时间换 epoch 要用它。"""
    import datetime as _dt
    raw = (d.shell("date +%z").output or "").strip()
    try:
        sign = 1 if raw[0] == "+" else -1
        return sign * (int(raw[1:3]) * 3600 + int(raw[3:5]) * 60)
    except (ValueError, IndexError):
        raise RuntimeError(f"读不到设备时区偏移（date +%z → {raw!r}）")


def _root_prefix(d, serial: str | None = None) -> str | None:
    """拿到能写系统时间的 shell 前缀：""（已是 root）/ "su 0 " / None（拿不到）。"""
    def _uid(cmd: str) -> int:
        try:
            out = (d.shell(cmd).output or "").strip()
            return int(out.splitlines()[-1]) if out else -1
        except (ValueError, OSError):
            return -1

    if _uid("id -u") == 0:
        return ""
    if _uid("su 0 id -u") == 0:
        return "su 0 "
    # su 不在（部分 userdebug 只有 adb root 这一条路）：重启 adbd 为 root。
    # adbd 重启后 adbutils 每次调用都新开连接，server 会自动重挂设备，
    # 已有的 d 句柄不用重连；给 1.5s 让 daemon 稳一下。
    adb_args = (["-s", serial] if serial else []) + ["root"]
    code, out = _adb(*adb_args, timeout=15.0)
    _time.sleep(1.5)
    if code == 0 and _uid("id -u") == 0:
        return ""
    return None


def _set_device_epoch(d, prefix: str, target: int,
                      tz_offset_s: int = 0) -> tuple[bool, str]:
    """把设备时间写到 target（epoch）。@epoch 形式失败再退 wall-clock 格式。

    每种写法**写完立即回读 epoch 验证**，不靠命令退出码猜成败。
    """
    import datetime as _dt
    wall = _dt.datetime.fromtimestamp(target + tz_offset_s, _dt.timezone.utc)
    candidates = [
        f"{prefix}date -s @{target}",                       # toybox 支持 @epoch
        f"{prefix}date -s {wall.strftime('%Y%m%d.%H%M%S')}",  # 旧 toolbox 格式（设备本地墙钟）
    ]
    last = ""
    for cmd in candidates:
        try:
            last = (d.shell(cmd).output or "").strip()
        except Exception as error:  # noqa: BLE001
            last = str(error)
        try:
            if abs(_device_epoch(d) - target) <= 2:
                return True, cmd
        except (ValueError, OSError):
            pass
    return False, f"{candidates[0]}（末次输出：{last[:120]}）"


def _auto_time(d, value: int) -> None:
    d.shell(f"settings put global auto_time {value}")


def start_intent(d, intent: str) -> dict:
    """发一个 intent action（不装包名）。user 版本改时间走设置页的入口就靠它。

    `am start` 的输出里没有 "Error" 才算发成功；起没起来页面另看前台。
    """
    out = (d.shell(f"am start -a {intent}").output or "").strip()
    ok = "Error" not in out and "Exception" not in out
    log_auto("state", "state start intent", f"am start -a {intent} → {out[:80]}",
             {"ok": ok, "intent": intent})
    hint = ("系统页面入口已发出；确认起没起来用 android_observe 看前台，"
            "不要凭返回猜" if ok else f"⚠️ am start 失败：{out[:200]}")
    return {"ok": ok, "started": f"intent:{intent}", "output": out[:300],
            "hint": hint}


def set_datetime(d, date_str: str | None, time_str: str | None,
                 shift_min: int | None, serial: str | None = None) -> dict:
    """改设备系统时间。shift_min 相对快慢进（±N 分钟）；date/time 为设备本地墙钟。

    优先 shift_min：等「N 分钟后才发生」的提醒直接 +N 即可，不用算绝对时刻。
    """
    build = (d.shell("getprop ro.build.type").output or "").strip()
    before_epoch = _device_epoch(d)
    before_text = (d.shell("date").output or "").strip()

    if build == "user":
        return {"ok": False, "build_type": build, "before": before_text,
                "hint": ("user 版本没有 root，命令行改不了系统时间。改走设置页（工具能自动做，不需要人）："
                         "① android_state(action=\"start\", intent=\"android.settings.DATE_SETTINGS\")"
                         " 打开【日期和时间】页；② 点掉「自动设置日期和时间」开关；"
                         "③ 点日期/时间文本，按 _system.md「时间/日期滚轮选择器操作规范」调整并读屏核对；"
                         "④ 跑完 android_state(action=\"restore_datetime\") 恢复（user 版本可用）")}

    prefix = _root_prefix(d, serial)
    if prefix is None:
        return {"ok": False, "build_type": build, "before": before_text,
                "hint": ("userdebug 但拿不到 root（su 缺失且 adb root 失败）。"
                         "兜底走设置页：android_state(action=\"start\", "
                         "intent=\"android.settings.DATE_SETTINGS\") → 关自动开关 → "
                         "按 _system.md 滚轮规范调整；跑完 restore_datetime")}

    if shift_min is not None:
        target = before_epoch + int(shift_min) * 60
        target_desc = f"{shift_min:+d} 分钟（相对改前时间）"
    else:
        if not time_str:
            return {"ok": False, "build_type": build, "before": before_text,
                    "hint": "绝对方式必须给 --time HH:MM[:SS]；只微调等待用 --shift-min 更简单"}
        import datetime as _dt
        wall = f"{date_str or ''} {time_str}".strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
            try:
                parsed = _dt.datetime.strptime(wall, fmt)
                break
            except ValueError:
                parsed = None
        if parsed is None:
            return {"ok": False, "build_type": build, "before": before_text,
                    "hint": f"--date/--time 解析不了（收到 date={date_str!r} time={time_str!r}）"}
        if date_str is None:                       # 只给时刻 → 用设备今天的日期
            today = _dt.datetime.fromtimestamp(before_epoch + _device_tz_offset_s(d),
                                               _dt.timezone.utc)
            parsed = parsed.replace(year=today.year, month=today.month, day=today.day)
        offset = _device_tz_offset_s(d)
        target = calendar.timegm(parsed.timetuple()) - offset
        target_desc = parsed.strftime("%Y-%m-%d %H:%M:%S") + "（设备本地时间）"

    _auto_time(d, 0)                               # 关自动同步，防 NITZ 拉回去
    offset = _device_tz_offset_s(d)
    ok, used = _set_device_epoch(d, prefix, target, offset)
    after_epoch = _device_epoch(d)
    after_text = (d.shell("date").output or "").strip()
    hint = ("恢复：android_state(action=\"restore_datetime\")；"
            "改前时间已记录在本次事件 detail 里，跑完必须恢复，summary 写明改过时间")
    if not ok:
        _auto_time(d, 1)
        hint = f"⚠️ 写入未生效（试过 {used}），auto_time 已恢复开启，设备时间未变"
    log_auto("state", "state set_datetime",
             f"系统时间 {before_text!r} → {after_text!r}（目标 {target_desc}）",
             {"ok": ok, "build_type": build, "before_epoch": before_epoch,
              "after_epoch": after_epoch, "target_epoch": target,
              "cmd": used, "auto_time_off": ok})
    return {"ok": ok, "build_type": build, "before": before_text,
            "before_epoch": before_epoch, "after": after_text,
            "after_epoch": after_epoch, "target": target_desc,
            "target_epoch": target,
            "cmd": used, "hint": hint}


def restore_datetime(d, serial: str | None = None) -> dict:
    """恢复正确时间：先试 auto_time 0→1 触发网络同步；设备离线则强制写回真实时间。

    真实时间取**本机（跑工具的电脑）时钟** —— 两边 epoch 直接比，与各自时区无关。
    """
    pc_now = int(_time.time())
    _auto_time(d, 0)
    _auto_time(d, 1)
    _time.sleep(2.0)
    before_text = (d.shell("date").output or "").strip()
    try:
        synced = abs(_device_epoch(d) - int(_time.time())) <= 120
    except (ValueError, OSError):
        synced = False
    if synced:
        log_auto("state", "state restore_datetime",
                 f"auto_time 0→1 网络同步成功，设备时间 {before_text!r}", {"ok": True})
        return {"ok": True, "synced": True, "after": before_text,
                "hint": "设备时间已联网同步回正确时间"}

    prefix = _root_prefix(d, serial)
    if prefix is None:
        return {"ok": False, "synced": False, "after": before_text,
                "hint": ("⚠️ 网络没同步且拿不到 root：请确认设备联网，或走设置页把时间改回"
                         f"（改前的原值在 set_datetime 那步的事件 detail 里）")}
    ok, used = _set_device_epoch(d, prefix, int(_time.time()),
                                 _device_tz_offset_s(d))
    after_text = (d.shell("date").output or "").strip()
    drift = abs(_device_epoch(d) - int(_time.time())) if ok else None
    hint = ("设备离线，auto_time 同步不了，已强制写回本机时钟" + (f"（误差 {drift}s 内）" if drift is not None else "")
            if ok else "⚠️ 强制写回也失败，请人工核对设备时间（原值见 set_datetime 事件 detail）")
    log_auto("state", "state restore_datetime",
             f"离线强制恢复：{before_text!r} → {after_text!r}（{used}）", {"ok": ok})
    return {"ok": ok, "synced": False, "after": after_text,
            "drift_s": drift, "cmd": used, "hint": hint}


def _focused_input_view(d) -> dict | None:
    """从原始视图树中查找具有输入焦点的文字输入框。"""
    with stage("ui_dump"):
        xml_text = _dump_with_timeout(d, timeout=20.0)
    # observe 的节点摘要不保留 focused，直接检查原始属性。
    for node in ET.fromstring(xml_text).iter("node"):
        attrs = node.attrib
        if attrs.get("focused") != "true":
            continue
        cls = attrs.get("class", "")
        if attrs.get("editable") != "true" and not cls.endswith(("EditText", "AutoCompleteTextView")):
            continue
        view = {
            "class": cls,
            "rid": attrs.get("resource-id", ""),
            "text": attrs.get("text", ""),
            "desc": attrs.get("content-desc", ""),
        }
        bounds = _BOUNDS_RE.search(attrs.get("bounds", ""))
        if bounds:
            x1, y1, x2, y2 = map(int, bounds.groups())
            view["bounds"] = [x1, y1, x2, y2]
            view["center"] = [(x1 + x2) // 2, (y1 + y2) // 2]
        return view
    return None


def _input_method_status(d) -> dict:
    """查询软键盘显示状态、当前输入法及具有焦点的输入框。"""
    response = d.shell("dumpsys input_method", timeout=10)
    raw = response.output or ""
    output = "\n".join(line.strip() for line in raw.splitlines() if "mInputShown" in line)
    # 缺失、非布尔值或多个窗口/用户的结果冲突都不能当成键盘已收起。
    values = set(re.findall(r"\bmInputShown[ \t]*=[ \t]*([^\s]*)", output))
    shown = None
    if response.exit_code == 0:
        if values == {"true"}:
            shown = True
        elif values == {"false"}:
            shown = False
    ime_response = d.shell("settings get secure default_input_method", timeout=10)
    current_input_method = (ime_response.output or "").strip()
    if ime_response.exit_code != 0 or current_input_method in ("", "null"):
        current_input_method = None
    hint = (("输入法已弹出。" if shown else "输入法未弹出。")
            if shown is not None else "无法判断输入法是否弹出，请通过当前截图判断。")
    if current_input_method is None:
        hint += "无法获取当前系统输入法。"
    return {
        "input_method_shown": shown,
        "current_input_method": current_input_method,
        "focused_view": _focused_input_view(d),
        "hint": hint,
    }

def _perm_granted(d, pkg: str, perm: str) -> bool:
    """回读 dumpsys 判断权限是否 granted（pm grant/revoke 成功不一定有输出，
    用空输出判成功会谎报——设备抖动时 output 可能为空）。

    dumpsys 全文取回本地解析：设备端 grep 在部分 ROM 上不存在或 -w 行为不一。
    """
    out = (d.shell(f"dumpsys package {pkg}").output or "")
    for line in out.splitlines():
        line = line.strip()
        if line.startswith(perm) and "granted=" in line:
            return "granted=true" in line
    return False


def _emit_result(ok: bool, payload: dict) -> None:
    """输出结果；**失败必须以非零退出码结束**。

    `emit()` 只往 stdout 写 `ok:false`，退出码仍是 0 —— 调用方（插件层、
    批量脚本）看到 0 就当成功，于是「撤销权限没生效」「清数据没成功」
    这类前置失败会被静默吞掉，后面的判定全建在没铺好的状态上。
    这里把失败接成 rc=1，业务细节原样留在 JSON 里。
    """
    emit(ok, payload)
    if not ok:
        sys.exit(1)


def main() -> None:
    p = argparse.ArgumentParser(description="state：通过命令查询或设定系统状态")
    p.add_argument("--serial", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("input_method_status", help="查看系统输入法、软键盘的整体状态")
    # ★ B2 修（2026-12-25）：输入法状态是系统级、与包名无关；但本文件其他
    #   子命令都收 --package，调用方习惯性带上会 unrecognized argument 报错。
    #   收下并忽略，帮助文案写明。
    s.add_argument("--package", default=None,
                   help="可选；输入法状态是系统级的与包名无关，此参数收下即忽略"
                        "（仅为调用口径统一）")

    for name in ("grant", "revoke"):
        s = sub.add_parser(name)
        s.add_argument("--package", required=True)
        s.add_argument("--perm", required=True, help=f"短名或全名，短名: {', '.join(PERMS)}")

    s = sub.add_parser("clear")
    s.add_argument("--package", required=True)

    s = sub.add_parser("start")
    s.add_argument("--package", default=None,
                   help="要启动的应用包名；与 --intent 二选一")
    s.add_argument("--activity", default=None, help="可选，相对 activity 名")
    s.add_argument("--intent", default=None,
                   help="要发的 intent action（如 android.settings.DATE_SETTINGS 打开"
                        "日期时间设置页）；与 --package 二选一。user 版本改时间的设置页入口")

    s = sub.add_parser("stop")
    s.add_argument("--package", required=True)

    s = sub.add_parser("set_datetime",
                       help="改设备系统时间（等待过长的验证用改时间等效替代）")
    s.add_argument("--date", default=None, help="可选，YYYY-MM-DD；不给则用设备今天")
    s.add_argument("--time", default=None, help="设备本地时刻 HH:MM[:SS]；--date 不给时必填")
    s.add_argument("--shift-min", dest="shift_min", type=int, default=None,
                   help="相对改前时间快进/回拨 N 分钟（优先用这个，如 +90 等待 90 分钟后的提醒）")

    s = sub.add_parser("restore_datetime", help="恢复正确时间（先网络同步，离线则强制写回）")

    # --serial 写在子命令前后都能解析（与其他工具一致）
    add_common_args_all_subcommands(p)
    apply_stdin_args()
    args = p.parse_args()
    guard_terminated(f"state {args.cmd}")
    try:
        d = connect(args.serial)
    except Exception as e:  # noqa: BLE001
        fail(f"设备连接失败: {e}")

    execution("may_have_executed")
    try:
        if args.cmd == "input_method_status":
            result = _input_method_status(d)
            execution("executed")
            ok = (result["input_method_shown"] is not None and result["current_input_method"] is not None)
            log_auto("state", "state input_method_status", "dumpsys input_method + settings get secure default_input_method + 焦点输入框", {"ok": ok, **result})
            _emit_result(ok, result)
            return
        elif args.cmd in ("grant", "revoke"):
            perm = resolve_perm(args.perm)
            out = (d.shell(f"pm {args.cmd} {args.package} {perm}").output or "").strip()
            granted = _perm_granted(d, args.package, perm)
            ok = granted if args.cmd == "grant" else not granted
            detail = f"pm {args.cmd} {args.package} {perm} → {'granted' if granted else 'not granted'}"
            execution("executed")
            log_auto("state", f"state {args.cmd}", detail,
                     {"perm": perm, "ok": ok, "verified": True})
            if ok:
                hint = "预置状态成功，触发该权限的操作不会再弹窗"
            elif "Exception" in out or "Error" in out:
                # 结构化返回而非 sys.exit：AI 拿到 JSON 自行决策（弹窗路径/换权限）
                hint = f"⚠️ pm {args.cmd} 被拒绝: {out[:200]}；改走弹窗路径（act --watch）"
            else:
                hint = ("⚠️ 回读校验未达预期（granted=" + str(granted) + "）——预置未生效，"
                        "该权限可能不是 runtime 权限或设备策略限制；"
                        "改走弹窗路径（act --watch），不要对未预置的状态做判定")
            _emit_result(ok, {"cmd": args.cmd, "perm": perm, "output": out,
                              "granted": granted, "verified": True, "hint": hint})
            return
        elif args.cmd == "clear":
            out = (d.shell(f"pm clear {args.package}").output or "").strip()
            ok = "Success" in out
            execution("executed")
            log_auto("state", "state clear", f"pm clear {args.package}", {"ok": ok})
            # hint 必须跟着 ok 走：原来不论成败都说「已回到首次使用态」，
            # 失败的 clear 会被当成前置已铺好，后面的判定全建在沙子上。
            hint = ("应用已回到首次使用态（含外部 Android/data）" if ok
                    else f"⚠️ pm clear 未成功（输出：{out[:200] or '(空)'}）——"
                         "应用数据可能没被清掉，不要假定已回到首次使用态")
            _emit_result(ok, {"output": out, "hint": hint})
        elif args.cmd == "start":
            if args.intent:
                result = start_intent(d, args.intent)
                execution("executed")
                _emit_result(bool(result["ok"]), result)
                return
            if not args.package:
                fail("state start 需要 --package <包名> 或 --intent <action>，两者都没给")
            comp = f"{args.package}/{args.activity}" if args.activity else args.package
            d.app_start(args.package, args.activity) if args.activity else d.app_start(args.package)
            execution("executed")
            log_auto("state", "state start", f"启动 {comp}", {"ok": True})
            emit(True, {"started": comp, "hint": "冷启动后旋转锁定可能被解锁，注意 rotation"})
        elif args.cmd == "stop":
            d.app_stop(args.package)
            execution("executed")
            log_auto("state", "state stop", f"force-stop {args.package}", {"ok": True})
            emit(True, {"stopped": args.package})
        elif args.cmd == "set_datetime":
            result = set_datetime(d, args.date, args.time, args.shift_min,
                                  serial=resolve_serial(args.serial))
            execution("executed")
            _emit_result(bool(result["ok"]), result)
            return
        elif args.cmd == "restore_datetime":
            result = restore_datetime(d, serial=resolve_serial(args.serial))
            execution("executed")
            _emit_result(bool(result["ok"]), result)
            return
    except Exception as e:  # noqa: BLE001
        fail(f"state {args.cmd} 失败: {e}")


if __name__ == "__main__":
    main()
