# -*- coding: utf-8 -*-
"""AC-06 判定段回退复位：abandon / resume / reap 三路径。

判据（验收标准 AC-06.1/2/3）：判定段会话被 abandon/reap 收尾后
stage=execute、facts_sealed=0、findings 不再挂 judge 章；resume 退回执行段。
"""
import json

import via_lib as V

LOG = V.Log("AC-06")
res = []


def judge_session(title):
    """铺一个已封包的判定段会话（落卡 + 勾 PASS + finish PASS 封包）。"""
    sid, h, _ = V.start_case(title, V.CASE_A)
    HH = ["--handle", h]
    V.frame(sid, "s0")
    V.cli("facts", *HH, "--expect-id", "1", "--point", "第1步", "--observed", "看到入口")
    V.cli("facts", *HH, "--expect-id", "2", "--point", "第2步", "--observed", "没有广告")
    V.frame(sid, "s1")
    V.cli("check", *HH, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
    V.frame(sid, "s2")
    V.cli("check", *HH, "--expect-id", "2", "--status", "PASS", "--actual", "没有广告")
    r = V.cli("finish", *HH, "--status", "PASS", "--summary", "铺垫封包")
    row = V.q("SELECT stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
    assert row["stage"] == "judge" and row["facts_sealed"] == 1, row
    return sid, h, r


def snap(sid):
    s = V.q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
    srcs = sorted({f["verdict_source"] for f in V.q(
        "SELECT verdict_source FROM findings WHERE session_id=?", sid)})
    return {"status": s["status"], "stage": s["stage"],
            "facts_sealed": s["facts_sealed"], "verdict_sources": srcs}


V.kill_running()

# ---- 06.1 abandon：判定段作废 → 复位执行段 + 解封 + findings 去 judge ----
sid1, _, _ = judge_session("AC-06abandon")
r = V.cli("abandon", "--id", str(sid1),
          "--reason", "AC-06.1 验收：判定段作废复位检查")
LOG.step(1, "abandon 判定段会话", r,
         keys=("ok", "session_id", "status", "was_judge_stage", "stage",
               "facts_sealed", "note"))
st = snap(sid1)
ok1 = (r["j"].get("was_judge_stage") is True and st["stage"] == "execute"
       and st["facts_sealed"] == 0 and "judge" not in st["verdict_sources"]
       and st["status"] == "ERROR")
res.append({"no": "06.1", "name": "abandon 判定段 → 复位 execute/解封/去 judge 章",
            "ok": ok1, "actual": st, "resp": r["j"].get("was_judge_stage")})

# ---- 06.2 resume：判定段恢复 → 退回执行段（不出现 running+judge+sealed）----
sid2, _, _ = judge_session("AC-06resume")
r = V.cli("resume", "--id", str(sid2), "--note",
          "AC-06.3 验收：判定段 resume 应回执行段")
LOG.step(2, "resume 判定段会话", r, keys=("ok", "session_id", "status", "stage"))
st = snap(sid2)
ok2 = (st["status"] == "running" and st["stage"] == "execute"
       and st["facts_sealed"] == 0)
res.append({"no": "06.2", "name": "resume 判定段 → running+execute+解封（无 running+judge+sealed 组合）",
            "ok": ok2, "actual": st})
V.cli("abandon", "--id", str(sid2), "--reason", "AC-06.2 验收会话收尾（避免残留 running）")

# ---- 06.3 reap：僵尸判定段会话自动回收 → 同样复位 ----
sid3, _, _ = judge_session("AC-06reap")
r = V.cli("reap", "--idle-min", "0")
LOG.step(3, "reap --idle-min 0", r, keys=("ok", "reaped", "note"))
st = snap(sid3)
reaped_ids = [x.get("id") for x in (r["j"].get("reaped") or [])]
ok3 = (sid3 in reaped_ids and st["status"] == "ERROR"
       and st["stage"] == "execute" and st["facts_sealed"] == 0)
res.append({"no": "06.3", "name": "reap 僵尸判定段 → 复位 execute/解封",
            "ok": ok3, "actual": st, "reaped": reaped_ids})

n_fail = sum(1 for x in res if not x["ok"])
out = {"ok": n_fail == 0, "fail": n_fail, "results": res}
(V.EVID / "AC-06").mkdir(exist_ok=True)
(V.EVID / "AC-06" / "result.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])
