# -*- coding: utf-8 -*-
"""探针：R2 flow 里 check(2) 为何没落。"""
import via_lib
from via_lib import Log, cli, q

L = Log("AC-04")
via_lib.kill_running()
CASE = ("# AC04基线场景\n\n## 预期结果\n"
        "1. 页面显示「清除该课表信息」入口\n"
        "2. 页面无「广告」弹窗\n")
sid, h, r = via_lib.start_case("AC04基线场景", CASE)
print("start rc", r["rc"], "sid", sid)
via_lib.frame(sid, "f1")
r = cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
print("facts1 rc", r["rc"])
via_lib.frame(sid, "f2")
r = cli("facts", "--handle", h, "--expect-id", "2", "--observed", "无广告")
print("facts2 rc", r["rc"])
r = cli("check", "--handle", h, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
print("check1 rc", r["rc"], (r["out"] or "")[:200])
via_lib.frame(sid, "f3")
r = cli("check", "--handle", h, "--expect-id", "2", "--status", "PASS", "--actual", "无广告")
print("check2 rc", r["rc"], (r["out"] or "")[:300])
r = cli("finish", "--handle", h, "--status", "PASS", "--summary", "执行完毕")
print("finish rc", r["rc"], (r["out"] or "")[:200])
