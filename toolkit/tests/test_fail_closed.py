# -*- coding: utf-8 -*-
"""出错时「放行」改成「拒绝」/「不覆盖」的几处（清单 #25 #27 #30 #31 #32）。

  #25 guard_terminated：读不到会话状态 → 拒绝（原来当成「没收尾」放行）。
  #27 case_expectations(strict=True)：解析抛错 → ExpectationParseError，
      而不是和「没有预期段」一样变成空清单让 finish 对账整条跳过。
  #30 evidence_paths：重复 --name 不覆盖已有证据，换 `_2`、`_3`。
  #31 case_queue._write_rows：原子写，写失败不破坏原文件、不留 tmp。
  #32 read_file._resolve：--path 只放行 assets/ 和 docs/（storage/vision.json、.venv 一律拒绝）。
"""
import io
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="fail_closed_"))
os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
os.environ.pop("ANDROID_TEST_SESSION_ID", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import common  # noqa: E402
import db as dbm  # noqa: E402
import case_queue as q  # noqa: E402
import read_file as rf  # noqa: E402

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


# ── #25
def test_guard_fails_closed():
    class BadConn:
        def execute(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    class FakeDb:
        def get_termination(self, sid):
            return None          # 没终止标记

        def _conn(self):
            return BadConn()      # 但读 status 时库出错

    saved = (dbm.current_session, dbm.get_db, common.recording_issues, common.emit)
    emitted = []
    dbm.current_session = lambda serial=None: 7
    dbm.get_db = lambda: FakeDb()
    common.recording_issues = lambda *a, **k: []
    common.emit = lambda ok, payload: emitted.append((ok, payload))
    try:
        try:
            common.guard_terminated("android_act")
            rejected = False
        except SystemExit as e:
            rejected = bool(e.code)
    finally:
        dbm.current_session, dbm.get_db, common.recording_issues, common.emit = saved
    check("读不到会话 status → 拒绝（不放行）", rejected)
    check("拒绝原因点明无法校验", emitted and "Cannot verify" in emitted[0][1].get("error", ""),
          str(emitted))


# ── #27
def test_expectations_strict():
    import re
    saved = common.split_case_expectations

    def boom(text):
        raise re.error("bad pattern")
    common.split_case_expectations = boom
    try:
        lenient = common.case_expectations("预期结果：\n1. x")
        try:
            common.case_expectations("预期结果：\n1. x", strict=True)
            strict_raised = False
        except common.ExpectationParseError as e:
            strict_raised = "解析失败" in str(e)
    finally:
        common.split_case_expectations = saved
    check("宽容模式仍返回 []（兼容）", lenient == [])
    check("strict 模式解析抛错 → ExpectationParseError", strict_raised)
    check("strict 模式：没有预期段 → [] 不抛",
          common.case_expectations("随便点点", strict=True) == [])
    check("ExpectationParseError 是 ValueError（session 入口会当被拒输入报出）",
          issubclass(common.ExpectationParseError, ValueError))


# ── #30
def test_evidence_no_overwrite():
    base = _TMP / "ev"
    p1 = common.evidence_paths(str(base), "final_state")
    p1[0].write_bytes(b"first")
    p2 = common.evidence_paths(str(base), "final_state")
    check("重名 → 换目录", p2[0].parent != p1[0].parent, str(p2[0].parent))
    check("原证据字节不变", p1[0].read_bytes() == b"first")
    p2[0].write_bytes(b"second")
    p3 = common.evidence_paths(str(base), "final_state")
    check("第三次继续换名且互不相同",
          len({p1[0].parent, p2[0].parent, p3[0].parent}) == 3)
    check("名字带 _2 / _3 后缀",
          p2[0].parent.name == "final_state_2" and p3[0].parent.name == "final_state_3",
          f"{p2[0].parent.name} {p3[0].parent.name}")
    p4 = common.evidence_paths(str(base), "other")
    check("不重名照旧用原名", p4[0].parent.name == "other")


# ── #31
def test_queue_atomic():
    qdir = _TMP / "queue"
    q.QUEUE_DIR = qdir
    q._write_rows("SN1", [["todo", "1", "a.md"], ["todo", "2", "b.md"]])
    before = q.path_for("SN1").read_text(encoding="utf-8")
    real_replace = os.replace

    def bad_replace(src, dst):
        raise OSError("disk full")
    os.replace = bad_replace
    try:
        try:
            q._write_rows("SN1", [["todo", "9", "z.md"]])
            raised = False
        except OSError:
            raised = True
    finally:
        os.replace = real_replace
    check("替换失败时抛出", raised)
    check("原队列文件完好（没被截断成半截）",
          q.path_for("SN1").read_text(encoding="utf-8") == before)
    check("不留 tmp 文件", [p.name for p in qdir.iterdir() if p.name.endswith(".tmp")] == [])
    q._write_rows("SN1", [["todo", "3", "c.md"]])
    check("正常写入生效", "3 c.md" in q.path_for("SN1").read_text(encoding="utf-8"))
    check("正常写入后也不留 tmp", [p.name for p in qdir.iterdir() if p.name.endswith(".tmp")] == [])


# ── #32
def test_read_file_root():
    ok_rel = rf._resolve("assets/knowledge/com.zui.calendar.md")
    check("assets 内相对路径放行", str(ok_rel).startswith(str((ROOT / "assets").resolve())))
    check("docs 内相对路径放行",
          str(rf._resolve("docs/环境与工具.md")).startswith(str((ROOT / "docs").resolve())))
    vision = _TMP / "vision.json"
    vision.write_text('{"api_key": "secret"}', encoding="utf-8")
    venv = ROOT / ".venv" / "pyvenv.cfg"
    bad_list = ["/etc/hosts", "../../../../etc/hosts", "assets/../../outside.txt",
                str(Path.home() / ".ssh" / "id_rsa"),
                str(vision), "storage/vision.json", "../storage/vision.json",
                ".venv/pyvenv.cfg", str(venv), "assets/../.venv/pyvenv.cfg",
                "assets/../storage/vision.json", "tools/common.py", "storage", ".."]
    for bad in bad_list:
        try:
            rf._resolve(bad)
            blocked = False
        except rf.PathOutsideRoot:
            blocked = True
        check(f"越界被拒：{bad}", blocked)
    # 符号链接指向 assets 外 → 拒绝
    link = ROOT / "assets" / "_link_test"
    try:
        link.symlink_to(vision)
        try:
            rf._resolve("assets/_link_test")
            blocked = False
        except rf.PathOutsideRoot:
            blocked = True
        check("assets 内指向外部的符号链接被拒", blocked)
    except OSError:
        pass
    finally:
        if link.is_symlink():
            link.unlink()


for fn in (test_guard_fails_closed, test_expectations_strict, test_evidence_no_overwrite,
           test_queue_atomic, test_read_file_root):
    print(f"--- {fn.__name__}")
    fn()

print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
