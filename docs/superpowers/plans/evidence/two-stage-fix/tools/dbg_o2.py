# -*- coding: utf-8 -*-
"""DBG: O2 finish 带缺口 rc=1 空输出复现（f88960a）。"""
import subprocess, sys, os
import via_lib as V

V.kill_running()
sid, h, _ = V.start_case("OBS01dbg带缺口", V.CASE_A)
HH = ["--handle", h]
V.frame(sid, "s1")
V.cli("facts", *HH, "--expect-id", "1", "--point", "第1步",
      "--observed", "看到「清除该课表信息」入口")
V.cli("facts", *HH, "--expect-id", "2", "--point", "第2步",
      "--observed", "弹窗出现，当时没来得及确认", "--missing")
r = V.cli("finish", *HH, "--status", "PASS", "--summary", "带缺口封包（应拒收）")
print("rc=", r["rc"])
print("STDOUT-RAW:", repr(r["out"][:2000]))
print("parsed keys:", sorted(r["j"].keys()))
# 对照：不带中文括号的 summary
r2 = V.cli("finish", *HH, "--status", "PASS", "--summary", "gap seal attempt")
print("rc2=", r2["rc"])
print("OUT2:", repr(r2["out"][:600]))
