# -*- coding: utf-8 -*-
"""owner_token 卫生（A1 收尾，2026-12-25）：

token 是执行者私有句柄的一半，设计承诺「只经 start 的 stdout 流向执行者」。
但 db.list_sessions / get_session / sessions_of_run 与 webui 列表原先都是
SELECT *（或 s.*），把 owner_token 原样泄给 session.py list / webui API ——
主 Agent 例行跑 list 就能拿到所有会话的 token，防线形同虚设。

修复：展示读路径一律剥掉 owner_token；需要 token 的属主校验走
get_session_row（轻量原始行）。本文件锁两件事：
  1) 读路径不再泄 token（list / get_session / sessions_of_run / webui 列表）；
  2) 剥掉之后属主校验依然有效（裸 sid 拒、错 token 拒、对 token 放行）。

跑法：python tests/test_token_hygiene.py（或 tests/run_all.py 自动收录）。
"""
import io
import json
import os
import sys
import tempfile
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tok_hyg_"))
os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
os.environ.pop("ANDROID_TEST_SESSION_ID", None)
os.environ.pop("ANDROID_TEST_HANDLE", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


for mod in ("runtime", "db", "session", "common", "guard"):
    sys.modules.pop(mod, None)
import db, common, session  # noqa: E402

d = db.SessionDB(_TMP / "test.db")
session.get_db = lambda: d
common.get_db = lambda: d
common.online_serials = lambda: []
common.try_connect = lambda serial=None: None
def _fake_record_dir():
    # run_dir_path 把 run_id 解析到 storage/run_history/<run_id>，照真样子建
    rec = _TMP / "run_history" / uuid.uuid4().hex[:12]
    rec.mkdir(parents=True, exist_ok=True)
    return rec


session.new_record_dir = _fake_record_dir
session.set_current = lambda sid, serial=None: None
session.current_session = lambda serial=None: None

CASE = "步骤：\n1. 打开日历应用\n预期结果：\n- 页面顶部显示今天日期"


def _start(title="hyg"):
    old = sys.argv
    sys.argv = ["session.py", "start", "--title", title, "--input", CASE,
                "--device", "SN_A"]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            session.main()
    finally:
        sys.argv = old
    sid = handle = token = None
    for line in buf.getvalue().splitlines():
        try:
            j = json.loads(line)
        except Exception:
            continue
        if "sid" in j:
            sid, handle, token = j["sid"], j["handle"], j["owner_token"]
    return sid, handle, token


def _cli(mod, argv):
    """跑一个子命令，抓 stdout+stderr 文本（拒绝类信息走 SystemExit→stderr）。"""
    old = sys.argv
    sys.argv = list(argv)  # argv[0] 是程序名，argv[1] 是子命令
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            mod.main()
    except SystemExit as ex:
        if ex.code:  # 拒绝类信息以 SystemExit(文案) 抛出，捕住别让它消失
            print(ex, file=err)
    finally:
        sys.argv = old
    return out.getvalue() + err.getvalue()


sid, handle, token = _start()
check("start 返回 sid/handle/token", bool(sid and handle and token))
check("handle 形如 sid:token", handle == f"{sid}:{token}")

# ── 1) 展示读路径不泄 token ──
out = _cli(session, ["session.py", "list"])
check("session.py list 不含 token", token not in out, out[:120])
row = d.get_session(sid)
check("get_session 剥掉 owner_token", "owner_token" not in row)
check("get_session_row 保留 owner_token（校验用）",
      d.get_session_row(sid).get("owner_token") == token)
rows = d.sessions_of_run(d.get_session_row(sid)["run_id"])
check("sessions_of_run 剥掉 owner_token",
      rows and all("owner_token" not in r for r in rows))
# webui 列表 SQL 与 db.list_sessions 同构：直接核 db.list_sessions
lst = d.list_sessions()
check("list_sessions 剥掉 owner_token",
      all("owner_token" not in r for r in lst))

# ── 2) 剥离后属主校验依然有效 ──
# 裸 sid（无 handle）写 check：必须拒绝
rc = _cli(session, ["session.py", "check", "--id", str(sid),
                    "--expect", "页面顶部显示今天日期",
                    "--status", "BLOCKED", "--note", "裸", "--actual", "x"])
check("裸 sid 写 check 被拒（属主校验在）", "属主" in rc, rc[:120])
# 错 token：必须拒绝
bad = _cli(session, ["session.py", "check", "--id", str(sid), "--handle",
                     f"{sid}:{'0' * len(token)}",
                     "--expect", "页面顶部显示今天日期",
                     "--status", "BLOCKED", "--note", "坏", "--actual", "x"])
check("错 token 写 check 被拒", "属主" in bad, bad[:120])
# 对 token：走到属主之后的闸（无事件 → 「先 observe」），说明 token 闸放行
good = _cli(session, ["session.py", "check", "--id", str(sid), "--handle", handle,
                      "--expect", "页面顶部显示今天日期",
                      "--status", "BLOCKED", "--note", "好", "--actual", "x"])
check("对 token 过属主闸（拦在「无事件」这道后续闸）",
      "先 observe" in good or "没有任何事件" in good, good[:120])

# ── 2b) 两段式 facts 子命令同样认整串句柄（2026-12-26 回归：--handle 仍是 type=int 的漏改） ──
import argparse  # noqa: E402
# facts --handle 必须是字符串型（sid:owner_token 整串），不是 int N
_old_argv = sys.argv
sys.argv = ["session.py", "facts", "--handle", handle, "--expect-id", "1",
            "--point", "x", "--observed", "y"]
_parse_err = None
try:
    import contextlib as _cl
    with _cl.redirect_stderr(io.StringIO()), _cl.redirect_stdout(io.StringIO()):
        session.main()
except SystemExit as ex:
    _parse_err = str(ex)
except Exception as ex:  # noqa: BLE001
    _parse_err = f"{type(ex).__name__}: {ex}"
finally:
    sys.argv = _old_argv
check("facts 子命令接受整串 handle（不报 invalid int value）",
      _parse_err is None or "invalid int value" not in _parse_err, _parse_err or "")
_rc_facts_bad = _cli(session, ["session.py", "facts", "--id", str(sid), "--handle",
                               f"{sid}:{'0' * len(token)}", "--expect-id", "1",
                               "--point", "x", "--observed", "y"])
check("facts 错 token 被属主校验拒", "属主" in _rc_facts_bad, _rc_facts_bad[:120])
_rc_facts_bare = _cli(session, ["session.py", "facts", "--id", str(sid), "--handle", str(sid),
                                "--expect-id", "1", "--point", "x", "--observed", "y"])
check("facts 只给裸 sid（无 token）被属主校验拒", "属主" in _rc_facts_bare, _rc_facts_bare[:120])
_rc_facts_list = _cli(session, ["session.py", "facts", "--list", "--handle", handle])
check("facts --list 带整串 handle 只读可读（不报属主/invalid int）",
      "属主" not in _rc_facts_list and "invalid int" not in _rc_facts_list
      and '"ok":true' in _rc_facts_list, _rc_facts_list[:160])

# ── 3) 设备调用侧（common._set_handle_env）同样不受剥离影响 ──
err = None
try:
    common._set_handle_env(handle)
    ok_env = os.environ.get("ANDROID_TEST_SESSION_ID") == str(sid)
except SystemExit as e:
    err = str(e)
    ok_env = False
check("设备调用侧对 token 放行", ok_env, (err or "")[:120])
os.environ.pop("ANDROID_TEST_SESSION_ID", None)
try:
    common._set_handle_env(f"{sid}:{'f' * len(token)}")
    ok_bad = False
except SystemExit:
    ok_bad = True
check("设备调用侧错 token 拒绝", ok_bad)

if FAILS:
    print(f"\nFAILED: {len(FAILS)} 项 -> {FAILS}")
    sys.exit(1)
print("\n全部通过。")
