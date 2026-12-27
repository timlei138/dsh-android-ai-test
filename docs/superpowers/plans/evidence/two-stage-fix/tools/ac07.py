# -*- coding: utf-8 -*-
"""AC-07 旧流程与旧数据兼容。

07.1 无清单会话 finish --status PASS 直接收尾（不进判定段）
07.2 非判定路径 FAIL 收尾 findings verdict_source —— 计划 C-5 要求 'agent'
     （实测：实现保留 provisional 草稿章，见 result.json 与 REPORT）
07.3 无 facts 行会话 report/list/stats 不崩；历史会话 report 抽查
"""
import json

import via_lib as V

LOG = V.Log("AC-07")
res = []
V.kill_running()

# ---- 07.1 无预期清单：ad-hoc finding + finish PASS 直接收尾 ----
NOEXP = "# AC-07 无清单用例\n\n## 步骤\n1. 打开页面看看\n"
sid1, h1, _ = V.start_case("AC-07无清单", NOEXP)
HH1 = ["--handle", h1]
V.frame(sid1, "s1")
ev1 = V.q("SELECT id FROM events WHERE session_id=? ORDER BY id DESC LIMIT 1",
          sid1)[0]["id"]
rf = V.cli("finding", *HH1, "--status", "PASS",
           "--expect", "页面打开正常", "--actual", "页面打开正常（无清单，ad-hoc）",
           "--event-id", str(ev1))
LOG.step("1a", "无清单 ad-hoc finding", rf, keys=("ok", "finding_id"))
r = V.cli("finish", *HH1, "--status", "PASS",
          "--summary", "无用例清单：按现行口径直接收尾")
LOG.step(1, "无清单 finish PASS", r, keys=("ok", "status", "stage", "sealed"))
st1 = V.q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid1)[0]
judge_stage = st1["stage"] == "judge" or st1["facts_sealed"] == 1
res.append({"no": "07.1", "name": "无清单直接终态 PASS（不进判定段）",
            "ok": (r["j"].get("status") == "PASS" and st1["status"] == "PASS"
                   and not judge_stage and rf["rc"] == 0),
            "actual": dict(st1),
            "note": "零 findings 时 finish PASS 拒收（PASS requires all findings "
                    "PASS）为 base 口径（4af800d 起，git -S 实证），行为不变"})

# ---- 07.2 有清单 + check FAIL 草稿 → finish FAIL：verdict_source 实测 ----
sid2, h2, _ = V.start_case("AC-07非判定FAIL", V.CASE_A)
HH2 = ["--handle", h2]
V.frame(sid2, "s1")
V.cli("check", *HH2, "--expect-id", "1",
      "--status", "FAIL", "--actual", "页面上没有该入口")
V.frame(sid2, "s2")
V.cli("check", *HH2, "--expect-id", "2",
      "--status", "PASS", "--actual", "没有广告弹窗")
r = V.cli("finish", *HH2, "--status", "FAIL",
          "--summary", "入口缺失，用例不通过（AC-07.2 探针）")
LOG.step(2, "执行段 finish FAIL", r, keys=("ok", "status", "stage"))
st2 = V.q("SELECT status, stage FROM sessions WHERE id=?", sid2)[0]
srcs = sorted({f["verdict_source"] for f in V.q(
    "SELECT verdict_source FROM findings WHERE session_id=?", sid2)})
# 计划 C-5 / 验收标准 AC-07.2：非判定路径收尾 findings 应为 'agent'
ok2 = srcs == ["agent"]
res.append({"no": "07.2", "name": "非判定 FAIL 收尾 findings verdict_source（判据：agent）",
            "ok": ok2, "actual": {"status": st2["status"], "stage": st2["stage"],
                                  "verdict_sources": srcs,
                                  "plan": "C-5/AC-07.2 要求 agent",
                                  "impl": "保留 provisional（草稿章）"}})

# ---- 07.3 无 facts 行 + 历史 verdict_source：report / list / stats 不崩 ----
rr = V.cli("report", "--id", str(sid2))
LOG.step("3a", "report（无 facts 行会话）", rr, keys=("ok", "session_id", "status"))
rl = V.cli("list")
rs_ = V.cli("stats")
LOG.step("3b", "list/stats", {"list_rc": rl["rc"], "stats_rc": rs_["rc"]})
sc = (rr["j"].get("report") or {}).get("source_counts") or rr["j"].get("source_counts")
rep_status = (rr["j"].get("session") or {}).get("status")
ok3 = (rr["rc"] == 0 and rl["rc"] == 0 and rs_["rc"] == 0 and rep_status == "FAIL")
res.append({"no": "07.3", "name": "无 facts 行会话 report/list/stats 不崩",
            "ok": ok3, "actual": {"report_rc": rr["rc"], "list_rc": rl["rc"],
                                  "stats_rc": rs_["rc"],
                                  "report_status": rep_status,
                                  "source_counts": sc}})

# 旧库历史会话（升级前数据）report 不崩：抽查两条最早的非临时会话
old_ids = [r2["id"] for r2 in V.q(
    "SELECT id FROM sessions WHERE id < ? ORDER BY id LIMIT 2", sid1 - 50)]
legacy_ok = True
legacy_note = []
for oid in old_ids:
    rx = V.cli("report", "--id", str(oid))
    legacy_ok = legacy_ok and rx["rc"] == 0
    legacy_note.append({"id": oid, "rc": rx["rc"], "err": rx["out"][:100]})
LOG.step("3c", "历史会话 report 抽查", {"legacy": legacy_note})
res.append({"no": "07.3b", "name": "历史（无 facts）会话 report 抽查不崩",
            "ok": legacy_ok, "actual": legacy_note})

n_fail = sum(1 for x in res if not x["ok"])
out = {"ok": n_fail == 0, "fail": n_fail, "results": res}
(V.EVID / "AC-07").mkdir(exist_ok=True)
(V.EVID / "AC-07" / "result.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1)[:4200])
