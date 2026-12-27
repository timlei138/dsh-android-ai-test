# -*- coding: utf-8 -*-
"""DBG: obs01 前两步 facts 原始输出。"""
import via_lib as V

V.kill_running()
sid, h, _ = V.start_case("OBS01最新卡口径", V.CASE_A)
print("sid=", sid, "handle=", h)
print("frame:", V.frame(sid, "s1"))
r = V.cli("facts", "--id", str(sid), "--expect-id", "1",
          "--point", "第1步", "--observed", "看到「清除该课表信息」入口")
print("e1 rc:", r["rc"])
print(r["out"][:800])
r = V.cli("facts", "--id", str(sid), "--expect-id", "2",
          "--point", "第2步", "--observed", "弹窗出现，当时没来得及确认", "--missing")
print("e2 rc:", r["rc"])
print(r["out"][:800])
