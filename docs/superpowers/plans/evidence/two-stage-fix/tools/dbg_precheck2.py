# -*- coding: utf-8 -*-
"""DBG: 有 findings + 缺口卡时 finish PASS 的拒收形态（AC-02.2 口径）。"""
import via_lib as V

V.kill_running()
sid, h, _ = V.start_case("DBG缺口拒收2", V.CASE_A)
V.frame(sid, "d1")
V.cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
V.cli("facts", "--handle", h, "--expect-id", "2", "--missing", "--note", "没验到")
# 两条都勾上（草稿），让 checklist 闸门过、只留覆盖缺口
V.frame(sid, "d2")
V.cli("check", "--handle", h, "--expect-id", "1", "--status", "PASS", "--actual", "入口可见")
V.frame(sid, "d3")
V.cli("check", "--handle", h, "--expect-id", "2", "--status", "PASS", "--actual", "没有广告")
r = V.cli("finish", "--handle", h, "--status", "PASS")
print("finish rc:", r["rc"])
print("parsed keys:", sorted(r["j"].keys()))
print("need_evidence in resp:", "need_evidence" in r["j"])
print("RAW >>>"); print(r["out"][:1200]); print("<<< END")
V.cli("abandon", "--id", str(sid), "--reason", "DBG 收尾")
