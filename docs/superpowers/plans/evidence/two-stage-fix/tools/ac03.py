# -*- coding: utf-8 -*-
"""AC-03：--back 唯一回退入口 + 每会话预算 5 次 + 超额拒收。"""
import json
from pathlib import Path

import via_lib
from via_lib import CASE_A, Log, cli, frame, kill_running, q, start_case

L = Log("AC-03")
R = {}


def chk(name, expect, actual):
    R[name] = {"expect": expect, "actual": actual, "ok": actual == expect}


kill_running()
sid, h, r0 = start_case("AC-03 回退预算", CASE_A)
HH = (["--handle", h] if h else [])
chk("start_ok", True, r0["rc"] == 0 and sid is not None)

frame(sid, "f1")
cli("facts", *HH, "--expect-id", "1", "--observed", "看到入口")
frame(sid, "f2")
cli("facts", *HH, "--expect-id", "2", "--observed", "无广告")
cli("check", *HH, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
frame(sid, "f3")
cli("check", *HH, "--expect-id", "2", "--status", "PASS", "--actual", "无广告")
r = cli("finish", *HH, "--status", "PASS", "--summary", "封包")
L.step("1", "finish --status PASS 封包", r, ("ok", "stage", "sealed"))
chk("seal_ok", True, r["rc"] == 0 and r["j"].get("stage") == "judge")

# 5 次 --back（每次回退后重新封包，模拟补卡循环）
back_ns = []
for i in range(5):
    rb = cli("finish", *HH, "--judge", "--back", "--summary", "第%d次回补" % (i + 1))
    L.step("2.%d" % (i + 1), "finish --judge --back（第%d次）" % (i + 1), rb,
           ("ok", "stage", "sealed", "back_n"))
    chk("back_%d_ok" % (i + 1), True,
        rb["rc"] == 0 and rb["j"].get("stage") == "execute" and rb["j"].get("sealed") is False)
    back_ns.append(rb["j"].get("back_n") if rb["rc"] == 0 else None)
    rr = cli("finish", *HH, "--status", "PASS", "--summary", "重新封包%d" % (i + 1))
    L.step("2.%d" % (i + 1), "重新封包（第%d轮）" % (i + 1), rr, ("ok", "stage", "sealed"))
    chk("re_seal_%d_ok" % (i + 1), True,
        rr["rc"] == 0 and rr["j"].get("stage") == "judge")

chk("back_n_seq", True, back_ns == [1, 2, 3, 4, 5])

# 第 6 次 --back → 超额拒收
r6 = cli("finish", *HH, "--judge", "--back", "--summary", "超额回退")
L.step("3", "第6次 --back 超额 → 应 rc=3 拒收", r6,
       ("ok", "rejected", "stage", "sealed", "status"))
j6 = r6["j"]
chk("over_rc3", True, r6["rc"] == 3)
chk("over_rejected", True, j6.get("rejected") is True)
chk("over_stage_judge", "judge", j6.get("stage"))
chk("over_sealed_kept", True, j6.get("sealed") is True)
chk("over_not_terminal", "running", j6.get("status"))
row = q("SELECT stage, facts_sealed, status FROM sessions WHERE id=?", sid)[0]
chk("over_db_stage", "judge", row["stage"])
chk("over_db_sealed", 1, row["facts_sealed"])
chk("over_db_status", "running", row["status"])

# 收尾：合法判官 BLOCKED 关掉会话（避免留 running）
fids = {int(x["expect_id"]): x["id"]
        for x in q("SELECT id, expect_id FROM facts WHERE session_id=?", sid)}
V = {"1": {"v": "PASS", "facts": [fids[1]], "why": "一致"},
     "2": {"v": "BLOCKED", "facts": [fids[2]], "why": "回退预算验收用例"}}
rc = cli("finish", *HH, "--judge", "--verdicts", json.dumps(V),
         "--status", "BLOCKED", "--summary", "验收收尾")
chk("close_ok", True, rc["rc"] == 0)

fails = [k for k, v in R.items() if not v["ok"]]
out = Path(via_lib.EVID / "AC-03" / "result.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: v["ok"] for k, v in R.items()}, ensure_ascii=False))
print("AC-03 total=%d fail=%d" % (len(R), len(fails)))
