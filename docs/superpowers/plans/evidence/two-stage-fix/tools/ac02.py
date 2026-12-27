"""AC-02 验收场景：missing 卡可撤销 + 封包预检（基线 1ffdea4）。

1. 同一预期先落 missing=1 卡 → finish --back 补 missing=0 卡 → 覆盖 ok=true；
   旧 missing 卡不静默洗白（missing_facts 仍点名）。
2. 覆盖不 ok 时 finish --status PASS 直接拒收（不进判定段、不落终态）。
3. 覆盖 ok 后 finish --status PASS 才进判定段。
"""
import json
from pathlib import Path

from via_lib import CASE_A, Log, STORE, cli, frame, kill_running, q, start_case

L = Log("AC-02")
R = {}


def chk(name, expect, actual):
    R[name] = {"expect": expect, "actual": actual, "ok": actual == expect}


# ── 场景一：missing 卡 → --back → 补卡 → 覆盖 ok ───────────────────
kill_running()
sid, h, r0 = start_case("两段式验收场景B", CASE_A)
HH = (["--handle", h] if h else [])
chk("start_ok", True, r0["rc"] == 0 and sid is not None)

# 只给条1 落正常卡；条2 落 missing 卡
frame(sid, "f1")
r = cli("facts", *HH, "--expect-id", "1", "--observed", "看到「清除该课表信息」入口")
L.step("1", "facts 条1 正常卡", r, ("ok", "coverage"))
r = cli("facts", *HH, "--expect-id", "2", "--missing",
        "--note", "弹窗被系统拦截，没验到")
L.step("2", "facts 条2 missing 卡", r, ("ok", "coverage", "blockers"))
cov_missing = r["j"].get("coverage") or {}
chk("missing_cov_not_ok", True, cov_missing.get("ok") is False)

# 两条都勾上草稿（frame 隔开），只留覆盖缺口 —— 73cbb80 起 checklist 闸门
# 在覆盖闸门之前：没有 findings 时先报「还有 N 条预期没有结论」（不带
# need_evidence）；有 findings 才轮到覆盖闸门（带 need_evidence，AC-02.2 口径）
frame(sid, "f1b")
r = cli("check", *HH, "--expect-id", "1", "--status", "PASS", "--actual", "入口可见")
frame(sid, "f1c")
r = cli("check", *HH, "--expect-id", "2", "--status", "PASS", "--actual", "没有广告弹窗")

# 覆盖不 ok 时 finish --status PASS → 拒收，不进判定段（AC-02.2）
r = cli("finish", *HH, "--status", "PASS")
L.step("3", "覆盖不 ok 时 finish --status PASS → 应拒收", r, ("ok", "error"))
chk("precheck_rejected", True, r["rc"] != 0)
out = r["out"]
chk("precheck_need_evidence", True, "need_evidence" in json.dumps(r["j"])
    or "need_evidence" in out)
row = q("SELECT status, stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
chk("precheck_not_judge", "execute", row["stage"])
chk("precheck_sealed_false", 0, row["facts_sealed"])
chk("precheck_not_terminal", "running", row["status"])

# ── 旧流程兼容子场景：missing 卡 + finish BLOCKED 直接落（库内单 running 会话
#    限制，放到主会话收尾之后跑）
def legacy_blocked():
    sid2, h2, r2 = start_case("两段式验收场景B2", CASE_A)
    HH2 = (["--handle", h2] if h2 else [])
    frame(sid2, "g1")
    cli("facts", *HH2, "--expect-id", "1", "--observed", "看到入口")
    r = cli("facts", *HH2, "--expect-id", "2", "--missing", "--note", "没验到")
    L.step("4", "facts 条2 missing 卡（B2）", r, ("ok", "coverage"))
    chk("legacy_missing_cov_not_ok", True,
        (r["j"].get("coverage") or {}).get("ok") is False)
    r = cli("finish", *HH2, "--status", "BLOCKED",
            "--summary", "条2 被系统弹窗拦住，无法验证")
    L.step("5", "旧流程 finish BLOCKED（兼容路径）", r, ("ok", "status"))
    row = q("SELECT status FROM sessions WHERE id=?", sid2)[0]
    chk("blocked_lands", "BLOCKED", row["status"])


legacy_blocked_marker = True

# ── 场景二：--back 补卡后覆盖 ok（AC-02.1）─────────────────────────
# 先让 sid 进判定段：条1 check；条2 用 BLOCKED 草稿？——
# 覆盖不 ok 时封不了包，所以先补一张正常卡把覆盖做 ok，进判定段，
# 再从判定段 --back 回执行段，把条2 的卡换成 missing（模拟判官发现缺口），
# 再补 missing=0 卡，验证覆盖重新 ok 且旧 missing 卡不洗白。
frame(sid, "f2")
r = cli("facts", *HH, "--expect-id", "2", "--observed", "页面无「广告」弹窗")
L.step("5", "facts 条2 补正常卡（覆盖做齐）", r, ("ok", "coverage"))
chk("cov_ok_after_fill", True, (r["j"].get("coverage") or {}).get("ok") is True)

# check 两条 → finish --status PASS 封包进判定段
r = cli("check", *HH, "--status", "PASS", "--expect-id", "1",
        "--actual", "实测：设置页顶部有「清除该课表信息」入口")
L.step("6", "check 条1", r, ("ok",))
frame(sid, "f3")
r = cli("check", *HH, "--status", "PASS", "--expect-id", "2",
        "--actual", "实测：全程无「广告」弹窗")
L.step("7", "check 条2", r, ("ok",))
r = cli("finish", *HH, "--status", "PASS")
L.step("8", "finish --status PASS → 封包进判定段", r, ("ok", "stage", "sealed"))
chk("seal_ok", True, r["rc"] == 0 and r["j"].get("stage") == "judge")

# 判定段 --back 回执行段（唯一入口，详见 AC-03；这里只为补卡链路）
r = cli("finish", *HH, "--back")
L.step("9", "finish --back 解封回执行段", r, ("ok", "stage", "sealed"))
chk("back_ok", True, r["rc"] == 0)
row = q("SELECT stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
chk("back_stage_execute", "execute", row["stage"])
chk("back_sealed0", 0, row["facts_sealed"])

# 回执行段后：条2 再落一张 missing=1 卡（模拟「其实没验到」的自我更正）
frame(sid, "f4")
r = cli("facts", *HH, "--expect-id", "2", "--missing",
        "--note", "更正：那条弹窗结论其实没验证到")
L.step("10", "条2 落 missing 更正卡", r, ("ok", "coverage"))
cov = r["j"].get("coverage") or {}
chk("recorr_cov_not_ok", True, cov.get("ok") is False)
chk("recorr_missing_facts_named", True,
    (cov.get("missing_facts_total") or 0) >= 1
    or len(cov.get("missing_fact_ids") or []) >= 1
    or "没验到" in out)

# 覆盖不 ok → finish --status PASS 再次拒收（missing 卡不因存在旧好卡而洗白）
r = cli("finish", *HH, "--status", "PASS")
L.step("11", "最新卡 missing → finish PASS 拒收", r, ("ok", "error"))
chk("latest_missing_blocks", True, r["rc"] != 0)
row = q("SELECT stage FROM sessions WHERE id=?", sid)[0]
chk("latest_missing_stage_execute", "execute", row["stage"])

# 补 missing=0 卡 → 覆盖恢复 ok
frame(sid, "f5")
r = cli("facts", *HH, "--expect-id", "2", "--observed",
        "复验完成：全程无「广告」弹窗（录屏可查）")
L.step("12", "条2 补 missing=0 复验卡", r, ("ok", "coverage"))
cov = r["j"].get("coverage") or {}
chk("refill_cov_ok", True, cov.get("ok") is True)
chk("refill_latest_ids", True,
    (cov.get("latest_ids") or {}).get("2") is not None)

# 覆盖 ok → 重新封包成功（AC-02.3）
r = cli("finish", *HH, "--status", "PASS")
L.step("13", "补齐后重新封包", r, ("ok", "stage", "sealed"))
chk("re_seal_ok", True, r["rc"] == 0 and r["j"].get("stage") == "judge")
row = q("SELECT stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
chk("re_seal_sealed", 1, row["facts_sealed"])

# 合法判官收尾（避免留 running 会话影响后续 AC）
fids = {int(x["expect_id"]): x["id"]
        for x in q("SELECT id, expect_id FROM facts WHERE session_id=?", sid)}
V = {str(k): {"v": "PASS", "facts": [v], "why": "实测与预期一致"}
     for k, v in fids.items()}
r = cli("finish", *HH, "--judge", "--verdicts", json.dumps(V),
        "--status", "PASS", "--summary", "复验后两条均过")
chk("judge_close_ok", True, r["rc"] == 0 and r["j"].get("status") == "PASS")

legacy_blocked()

fails = [k for k, v in R.items() if not v["ok"]]
out = Path(__import__("via_lib").EVID / "AC-02" / "result.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: v["ok"] for k, v in R.items()}, ensure_ascii=False))
print(f"AC-02 total={len(R)} fail={len(fails)}")
