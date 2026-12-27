# -*- coding: utf-8 -*-
"""DBG: 无清单会话的收尾口径（73cbb80）—— check 能否落 ad-hoc finding。"""
import via_lib as V

V.kill_running()
NOEXP = "# AC-07 无清单用例\n\n## 步骤\n1. 打开页面看看\n"
sid, h, _ = V.start_case("DBG无清单2", NOEXP)
V.frame(sid, "s1")
r = V.cli("check", "--handle", h, "--expect-id", "1",
          "--status", "PASS", "--actual", "页面打开正常（无清单，ad-hoc 结论）")
print("check rc:", r["rc"])
print("check out:", r["out"][:300])
r = V.cli("finding", "--handle", h, "--status", "PASS",
          "--expect", "页面打开正常", "--actual", "页面打开正常（无清单，ad-hoc）",
          "--event-id", str(V.q(
              "SELECT id FROM events WHERE session_id=? ORDER BY id DESC LIMIT 1",
              sid)[0]["id"]))
print("finding rc:", r["rc"])
print("finding out:", r["out"][:300])
rows = V.q("SELECT COUNT(*) n FROM findings WHERE session_id=?", sid)
print("findings:", rows)
r = V.cli("finish", "--handle", h, "--status", "PASS",
          "--summary", "无清单：按现行口径直接收尾")
print("finish rc:", r["rc"])
print("finish out:", r["out"][:400])
print("db:", V.q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid))
