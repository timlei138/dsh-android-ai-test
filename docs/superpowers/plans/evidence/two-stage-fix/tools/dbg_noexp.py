# -*- coding: utf-8 -*-
"""DBG: 无清单会话 finish --status PASS 的原始行为（73cbb80）。"""
import via_lib as V

V.kill_running()
NOEXP = "# AC-07 无清单用例\n\n## 步骤\n1. 打开页面看看\n"
sid, h, j = V.start_case("DBG无清单", NOEXP)
print("sid=", sid, "handle=", h)
print("start j:", j)
V.frame(sid, "s1")
r = V.cli("finish", "--handle", h, "--status", "PASS",
          "--summary", "无用例清单：按现行口径直接收尾")
print("finish rc:", r["rc"])
print("finish out:", r["out"][:900])
row = V.q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid)
print("db row:", row)
