# -*- coding: utf-8 -*-
"""OBS-01 复核（f88960a 重构版）：missing 卡最新卡口径 —— 判定只看最新卡，历史 missing 只留 audit。

初版假设「带最新卡缺口仍可封包（缺口留给判官）」——与定稿 C-1/AC-02.2 矛盾：
封包门在覆盖不 ok 时直接拒收（rc=3 + need_evidence JSON），不进判定段。
另注意门序：finish PASS 先查清单草稿（未勾全 rc=1 stderr），再查覆盖（rc=3 JSON）；
场景里先勾全草稿才能打到覆盖门（dbg_o2.py 实证）。
本版按验收标准 AC-02 定稿口径重排 6 检查：
  O1 missing 卡在场 coverage.ok=False 且指向最新卡缺口
  O2 勾全草稿后带缺口 finish PASS → rc=3 拒收 + need_evidence JSON（AC-02.2）
  O3 补 missing=0 新卡 → coverage.ok=True、missing_facts_total 保留历史=1
  O4 覆盖 ok 后 finish PASS → 进判定段（AC-02.3）
  O5 判官 PASS 引旧 missing 卡 → 拒收 + need_evidence 指向最新卡（AC-05d 口径）
  O6 判官 PASS 引两条最新卡 → 落终态 + audit 旧卡 superseded=True
"""
import json

import via_lib as V

LOG = V.Log("OBS-01")
res = []
V.kill_running()

sid, h, _ = V.start_case("OBS01最新卡口径", V.CASE_A)
HH = ["--handle", h]

# e1 正常卡；e2 先落一张 missing 卡（--missing：当时没验到）
V.frame(sid, "s1")
V.cli("facts", *HH, "--expect-id", "1",
      "--point", "第1步", "--observed", "看到「清除该课表信息」入口")
V.cli("facts", *HH, "--expect-id", "2",
      "--point", "第2步", "--observed", "弹窗出现，当时没来得及确认",
      "--missing")

r = V.cli("facts", *HH, "--list")
LOG.step(1, "facts --list（missing 卡在场）", r, keys=("coverage",))
lst = r["j"]
cov = lst.get("coverage") or {}
res.append({"no": "O1", "name": "missing 卡时 coverage.ok=False 且指向最新卡缺口",
            "ok": cov.get("ok") is False and bool(cov.get("missing_fact_ids")),
            "actual": cov})

# 勾全两条草稿（否则 finish PASS 先撞清单门 rc=1，打不到覆盖门）
V.frame(sid, "s2")
V.cli("check", *HH, "--expect-id", "1", "--status", "PASS", "--actual", "入口可见")
V.frame(sid, "s3")
V.cli("check", *HH, "--expect-id", "2", "--status", "PASS", "--actual", "没有广告弹窗")

# ---- O2 勾全草稿后带缺口封包 → 覆盖门拒收（AC-02.2）----
r = V.cli("finish", *HH, "--status", "PASS",
          "--summary", "带缺口封包（应拒收）")
LOG.step(2, "finish PASS（带缺口，草稿已勾全）", r, keys=("ok", "stage", "need_evidence"))
ne = r["j"].get("need_evidence") or []
st = V.q("SELECT stage, status FROM sessions WHERE id=?", sid)[0]
res.append({"no": "O2", "name": "带最新卡缺口 finish PASS → 拒收+need_evidence（AC-02.2）",
            "ok": r["rc"] != 0 and bool(ne) and st["stage"] == "execute"
                  and r["j"].get("stage") != "judge",
            "actual": {"rc": r["rc"], "need_evidence": ne,
                       "stage": st["stage"], "error": (r["j"].get("error") or "")[:120]}})

# ---- O3 补卡（仍在执行段，不需要 --back）----
V.frame(sid, "s4")
r = V.cli("facts", *HH, "--expect-id", "2",
          "--point", "第2步补测", "--observed", "确认没有广告弹窗")
LOG.step(3, "e2 补卡（新最新卡）", r, keys=("ok", "coverage"))
r = V.cli("facts", *HH, "--list")
cov_after = r["j"].get("coverage") or {}
LOG.step(4, "facts --list（补卡后）", r, keys=("coverage",))
res.append({"no": "O3", "name": "补卡后 coverage.ok=True 且 missing_facts_total 保留历史计数",
            "ok": cov_after.get("ok") is True
                  and (cov_after.get("missing_facts_total") == 1),
            "actual": cov_after})

# ---- O4 覆盖 ok 后封包 → 进判定段（AC-02.3）----
r = V.cli("finish", *HH, "--status", "PASS", "--summary", "补卡后封包")
LOG.step(5, "重新封包", r, keys=("ok", "stage", "coverage"))
res.append({"no": "O4", "name": "覆盖 ok 时才进判定段（AC-02.3）",
            "ok": r["rc"] == 0 and r["j"].get("stage") == "judge",
            "actual": {"rc": r["rc"], "stage": r["j"].get("stage")}})

# ---- O5 判官 PASS 引旧 missing 卡 → 拒收，need_evidence 指向最新卡 ----
f1 = V.q("SELECT id FROM facts WHERE session_id=? AND expect_id=1", sid)[0]["id"]
f2old = V.q("SELECT id FROM facts WHERE session_id=? AND expect_id=2"
            " AND missing=1", sid)[0]["id"]
verdicts_old = json.dumps({"1": {"v": "PASS", "facts": [f1]},
                           "2": {"v": "PASS", "facts": [f2old]}},
                          ensure_ascii=False)
r = V.cli("finish", *HH, "--judge", "--verdicts", verdicts_old)
LOG.step(6, "判官 PASS 引旧 missing 卡", r, keys=("ok", "need_evidence"))
ne5 = r["j"].get("need_evidence") or []
st5 = V.q("SELECT stage, status FROM sessions WHERE id=?", sid)[0]
res.append({"no": "O5", "name": "判官引 missing 旧卡判 PASS → 拒收 + need_evidence 最新卡口径",
            "ok": r["rc"] != 0 and bool(ne5)
                  and st5["stage"] == "judge" and st5["status"] == "running",
            "actual": {"rc": r["rc"], "need_evidence": ne5,
                       "stage": st5["stage"], "status": st5["status"]}})

# ---- O6 判官 PASS 引两条最新卡 → 落终态 + audit ----
fids2 = {e: [f["id"] for f in V.q(
    "SELECT id FROM facts WHERE session_id=? AND expect_id=?", sid, e)][-1:]
    for e in (1, 2)}
verdicts = json.dumps({"1": {"v": "PASS", "facts": fids2[1]},
                       "2": {"v": "PASS", "facts": fids2[2]}},
                      ensure_ascii=False)
r = V.cli("finish", *HH, "--judge", "--verdicts", verdicts)
LOG.step(7, "判官 PASS（引两条最新卡）", r,
         keys=("ok", "status", "verdict_source", "need_evidence_audit"))
st6 = V.q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
audit = r["j"].get("need_evidence_audit") or []
res.append({"no": "O6", "name": "补卡后判官 PASS 落终态 + audit 历史缺口可见",
            "ok": r["rc"] == 0 and st6["status"] == "PASS"
                  and st6["stage"] == "execute" and st6["facts_sealed"] == 0
                  and bool(audit) and audit[0].get("superseded") is True,
            "actual": {"status": st6["status"], "stage": st6["stage"],
                       "sealed": st6["facts_sealed"],
                       "resp_status": r["j"].get("status"),
                       "audit": audit},
            "note": "D2：终态后 stage 复位 execute、解封（ac01 已证同口径）"})

n_fail = sum(1 for x in res if not x["ok"])
out = {"ok": n_fail == 0, "fail": n_fail, "results": res,
       "note": ("OBS-01 初版（2026-12-26）假设『带最新卡缺口仍可封包』，与定稿 "
                "C-1/AC-02.2 矛盾（封包门拒收缺口）；f88960a 重构为 6 检查全按 "
                "验收标准 AC-02/AC-05d 口径。门序实证（dbg_o2.py）：finish PASS "
                "先清单草稿门（未勾全 rc=1 stderr）再覆盖门（rc=3 JSON）。"
                "前轮 73cbb80 的 O2/O3/O4 FAIL 均为场景假设错误，非产品缺陷。")}
(V.EVID / "OBS-01").mkdir(exist_ok=True)
(V.EVID / "OBS-01" / "result.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1)[:4200])
