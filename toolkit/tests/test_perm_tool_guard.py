# -*- coding: utf-8 -*-
"""perm_tool 授/撤权限的闸门要按设备走（清单 #4）。

原来 `guard.acquire_device_lock("perm")` 拿的是不带 serial 的旧全局锁，
和 act 的 `device.<SN>.lock` 是两把锁，互不排斥；`require_active_session("perm")`
读默认指针，多设备下还会抛 traceback。现在：解析出 serial 后，会话检查和设备锁
都带 serial；`--handle` 与 act/observe 一致。

不碰 adb：resolve_serial / guard / apply / runtime_permissions 全部 monkeypatch。
"""
import io
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

os.environ["ANDROID_TEST_STORAGE"] = tempfile.mkdtemp(prefix="perm_guard_")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import guard  # noqa: E402
import perm_tool as pt  # noqa: E402

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


calls = []
guard.require_active_session = lambda tool, db=None, serial=None: calls.append(("session", tool, serial)) or 1
guard.acquire_device_lock = lambda tool, timeout=8.0, serial=None: calls.append(("lock", tool, serial))
pt.apply = lambda serial, package, grant, revoke: calls.append(("apply", serial)) or {
    "granted_via_adb": grant, "revoked_via_adb": revoke, "failed": []}
pt.runtime_permissions = lambda serial, package: {"ok": True, "perms": {}}


def run(argv, resolve):
    calls.clear()
    pt.resolve_serial = resolve
    old = sys.argv
    sys.argv = ["perm_tool.py", *argv]
    out = io.StringIO()
    code = 0
    try:
        with redirect_stdout(out):
            pt.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    finally:
        sys.argv = old
    return code, out.getvalue()


# 多设备：调用方给了 --serial → 会话检查与锁都带它
code, _ = run(["--package", "p", "--grant", "CAMERA", "--serial", "SN_B", "--json"],
              lambda s: s)
check("会话检查带 serial", ("session", "perm", "SN_B") in calls, str(calls))
check("设备锁带 serial（和 act 的按设备锁是同一把）", ("lock", "perm", "SN_B") in calls, str(calls))
check("apply 用同一个 serial", ("apply", "SN_B") in calls, str(calls))

# 没给 --serial、单设备：自动解析出那一台，锁仍按设备
code, _ = run(["--package", "p", "--revoke", "CAMERA", "--json"], lambda s: "SN_ONLY")
check("单设备自动解析后按设备加锁", ("lock", "perm", "SN_ONLY") in calls, str(calls))
check("不再拿不带 serial 的旧全局锁", ("lock", "perm", None) not in calls, str(calls))

# 多设备且没指定：先过会话检查（无会话仍报「没有活跃会话」），再明确拒绝，不抛 traceback、不拿锁
def ambiguous(s):
    raise RuntimeError("必须显式指定 serial：当前在线设备 ['A', 'B']")
code, out = run(["--package", "p", "--grant", "CAMERA", "--json"], ambiguous)
check("多设备未指定 → 非零退出", code not in (0, None), str(code))
check("多设备未指定 → 输出明确原因", "必须显式指定 serial" in out, out)
check("多设备未指定 → 没有碰设备锁 / apply",
      not any(c[0] in ("lock", "apply") for c in calls), str(calls))

# 纯查询：不要求会话、不加锁（主 Agent 派前查权限的合法路径）
code, _ = run(["--package", "p", "--json"], lambda s: s)
check("纯查询不过会话闸门也不加锁", calls == [], str(calls))

# 参数里有 --handle
old = sys.argv
sys.argv = ["perm_tool.py", "--help"]
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        pt.main()
except SystemExit:
    pass
sys.argv = old
check("--help 里有 --handle", "--handle" in buf.getvalue())

print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
