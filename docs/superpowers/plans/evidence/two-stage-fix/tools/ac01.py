"""AC-01 验收场景：判定段写入侧的一律拒收口径（基线 1ffdea4）。

链路（已探针验证）：
  start → [frame → facts --expect-id N → check --expect-id N]×2
        → finish --status PASS → 自动封包（stage=judge, sealed=true）
        → 判定段各类不带 --judge 的 finish / 写入命令 → 全部拒收
        → finish --judge --verdicts 合法判定 → 落终态
"""
import json
from pathlib import Path

from via_lib import CASE_A, Log, STORE, cli, frame, kill_running, q, start_case

L = Log("AC-01")
R = {}


def chk(name, expect, actual):
    R[name] = {"expect": expect, "actual": actual, "ok": actual == expect}


kill_running()
sid, h, r0 = start_case("两段式验收场景A", CASE_A)
HH = (["--handle", h] if h else [])
L.step("1", "start", r0, ("sid", "handle", "expect_items"))
chk("start_ok", True, r0["rc"] == 0 and sid is not None)

# ── 每条预期：frame → facts → check ──────────────────────────────
for n, (obs, act) in enumerate([
        ("看到「清除该课表信息」入口", "实测：设置页顶部有「清除该课表信息」入口"),
        ("页面无「广告」弹窗", "实测：全程无「广告」弹窗")], start=1):
    frame(sid, f"f{n}")
    r = cli("facts", *HH, "--expect-id", str(n), "--observed", obs)
    L.step(f"{n+1}", f"facts 卡{n}", r, ("ok", "fact_id", "coverage"))
    r = cli("check", *HH, "--status", "PASS", "--expect-id", str(n),
            "--actual", act)
    L.step(f"{n+3}", f"check 勾条{n}", r, ("ok", "finding_id", "remaining"))

fids = {int(x["expect_id"]): x["id"]
        for x in q("SELECT id, expect_id FROM facts WHERE session_id=?", sid)}
chk("facts_two_cards", True, len(fids) == 2)

# ── 封包：finish --status PASS → stage=judge, sealed ──────────────
r = cli("finish", *HH, "--status", "PASS")
L.step("6", "finish --status PASS（清单全勾+覆盖齐）→ 应封包进判定段", r,
       ("ok", "stage", "sealed", "status", "judge_pack_path"))
j = r["j"]
chk("seal_rc0", 0, r["rc"])
chk("seal_stage_judge", "judge", j.get("stage"))
chk("seal_sealed_true", True, j.get("sealed") is True)
chk("seal_not_terminal", "running",
    q("SELECT status FROM sessions WHERE id=?", sid)[0]["status"])
pack = Path(j.get("judge_pack_path") or "")
chk("seal_pack_on_disk", True, pack.is_file())

# ── 判定段：不带 --judge 的 finish 一律拒收（PASS/FAIL/BLOCKED/缺 status）──
for i, (argv, tag) in enumerate([
        (["finish", "--status", "PASS"], "不带 --judge 申报 PASS"),
        (["finish", "--status", "FAIL"], "不带 --judge 申报 FAIL"),
        (["finish", "--status", "BLOCKED"], "不带 --judge 申报 BLOCKED"),
        (["finish"], "不带 --judge 且不给 --status")], start=7):
    r = cli(*argv, *HH)
    L.step(str(i), f"判定段 {tag} → 应拒收", r, ("ok", "error"))
    row = q("SELECT status FROM sessions WHERE id=?", sid)[0]
    chk(f"reject_rc{i}", True, r["rc"] != 0)
    chk(f"reject_stage_keep{i}", "judge",
        q("SELECT stage FROM sessions WHERE id=?", sid)[0]["stage"])
    chk(f"reject_not_terminal{i}", "running", row["status"])

# ── 判定段：写命令一律拒（facts / facts-batch / check / finding / findings-batch）──
bad_batch = STORE / "bad_facts_batch.json"
bad_batch.write_text(json.dumps(
    [{"expect_id": 1, "observed": "补写"}], ensure_ascii=False), encoding="utf-8")
for i, (argv, tag) in enumerate([
        (["facts", "--expect-id", "1", "--observed", "补写"], "facts 写入"),
        (["facts-batch", "--file", str(bad_batch)], "facts-batch"),
        (["check", "--status", "PASS", "--expect-id", "1",
          "--actual", "补勾"], "check"),
        (["finding", "--status", "PASS", "--expect",
          "页面显示「清除该课表信息」入口", "--actual", "补 finding",
          "--event-id", "1"], "finding"),
        (["findings-batch", "--file", str(bad_batch)], "findings-batch")],
        start=11):
    r = cli(*argv, *HH)
    L.step(str(i), f"判定段 {tag} → 应拒收", r, ("ok", "error"))
    chk(f"write_rejected_{i}", True, r["rc"] != 0)
chk("writes_keep_judge", "judge",
    q("SELECT stage FROM sessions WHERE id=?", sid)[0]["stage"])

# ── 判定段只读：facts --list 放行 ──────────────────────────────────
r = cli("facts", *HH, "--list")
L.step("16", "判定段 facts --list（只读）应放行", r, ("ok", "sealed"))
chk("list_ok_judge", True, r["rc"] == 0 and r["j"].get("ok") is True)
chk("list_sealed_true", True, r["j"].get("sealed") is True)

# ── 判官校验矩阵：6 类坏 verdicts 全拒 ─────────────────────────────
V = {"1": {"v": "PASS", "facts": [fids[1]], "why": "实测与预期一致"},
     "2": {"v": "PASS", "facts": [fids[2]], "why": "实测与预期一致"}}
cases = [
    ("缺条（只判第1条）", {"1": V["1"]}),
    ("PASS 不引卡", {"1": V["1"], "2": {"v": "PASS", "facts": [], "why": ""}}),
    ("FAIL 缺 why", {"1": V["1"], "2": {"v": "FAIL", "facts": [fids[2]]}}),
    ("跨条引用（卡1拿去判条2）",
     {"1": V["1"], "2": {"v": "PASS", "facts": [fids[1]], "why": "x"}}),
    ("清单外 id=99", dict(V, **{"99": {"v": "PASS", "facts": [fids[1]],
                                        "why": "x"}})),
    ("非法 v 值", {"1": {"v": "MAYBE", "facts": [fids[1]], "why": "x"},
                   "2": V["2"]}),
]
for i, (tag, ver) in enumerate(cases, start=17):
    r = cli("finish", *HH, "--judge", "--verdicts", json.dumps(ver),
            "--status", "PASS")
    L.step(str(i), f"判官 {tag} → 应拒收", r, ("ok", "error"))
    chk(f"verdict_reject_{i}", True, r["rc"] != 0)
chk("verdict_matrix_keeps_judge",
    ["running", "judge"],
    [q("SELECT status FROM sessions WHERE id=?", sid)[0]["status"],
     q("SELECT stage FROM sessions WHERE id=?", sid)[0]["stage"]])

# ── --status 与算出的结论不符 → 拒 ─────────────────────────────────
r = cli("finish", *HH, "--judge",
        "--verdicts", json.dumps(V), "--status", "FAIL")
L.step("23", "判官全 PASS 但 --status FAIL → 应拒收", r, ("ok", "error"))
chk("status_mismatch_rejected", True, r["rc"] != 0)

# ── 坏 JSON → 拒 ───────────────────────────────────────────────────
r = cli("finish", *HH, "--judge", "--verdicts", "{not-json", "--status", "PASS")
L.step("24", "判官坏 JSON → 应拒收", r, ("ok", "error"))
chk("bad_json_rejected", True, r["rc"] != 0)

# ── 合法判官 PASS → 落终态 ──────────────────────────────────────────
r = cli("finish", *HH, "--judge", "--verdicts", json.dumps(V),
        "--status", "PASS", "--summary", "两条预期均实测通过")
L.step("25", "判官合法 PASS → 应落终态", r,
       ("ok", "status", "verdict_source", "stage"))
j = r["j"]
chk("judge_land_rc0", 0, r["rc"])
chk("judge_land_status_pass", "PASS", j.get("status"))
chk("judge_land_vs_judge", "judge", j.get("verdict_source"))
row = q("SELECT status FROM sessions WHERE id=?", sid)[0]
chk("judge_land_db_pass", "PASS", row["status"])

# findings 每条 verdict_source=judge 且引最新卡
rows = q("SELECT expect_id, verdict_source, status FROM findings WHERE session_id=? ORDER BY expect_id", sid)
chk("findings_judge_source", True,
    len(rows) == 2 and all(x["verdict_source"] == "judge" for x in rows))
# D2（73cbb80）终态清封包：落终态后 DB facts_sealed=0，与响应 sealed:false 一致
chk("sealed_consistent_d2", False,
    bool(q("SELECT facts_sealed FROM sessions WHERE id=?",
           sid)[0]["facts_sealed"]))
chk("judge_land_resp_sealed_false", True,
    "sealed" in j and j["sealed"] is False)

# ── report 含 judge 来源计数 ──────────────────────────────────────
r = cli("report", "--id", str(sid))
L.step("26", "report 只读", r, ("ok",))
rep = json.dumps(r["j"], ensure_ascii=False)
chk("report_has_judge_count", True, '"judge"' in rep)
chk("report_rc0", 0, r["rc"])

fails = [k for k, v in R.items() if not v["ok"]]
out = Path(__import__("via_lib").EVID / "AC-01" / "result.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: v["ok"] for k, v in R.items()}, ensure_ascii=False))
print(f"AC-01 total={len(R)} fail={len(fails)}")
