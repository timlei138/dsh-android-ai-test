# -*- coding: utf-8 -*-
"""AC-04：判定段终态收尾完整（收尾总闸 / 真实 crash_n / 翻转标注 / last_steps 基线）。

场景（临时库 CLI，脚手架事件注入与 test_facts_judge.py 同手法）：
  R1 同用例判官 FAIL（带 --ack-crash）→ 终态 FAIL；
  R2 同用例判官 PASS（前一轮 FAIL ⇒ 命中翻转）→ 验 reversal_from /【反转说明】/
     anomalies（verdict_flip + 真实 crash_n=1）/ _steps.yaml 导出 / 停录屏；
  R3 同用例再 start → 验 steps_hint 基线回读。
"""
import json
from pathlib import Path

import via_lib
from via_lib import EVID, SNAP, STORE, Log, cli, kill_running, q

L = Log("AC-04")
R = {}


def chk(name, expect, actual):
    R[name] = {"expect": expect, "actual": actual, "ok": actual == expect}


def inj_act(sid):
    """注入一条 act 事件（锚点明确 + 落点可验），前置 observe 提供起始 activity。"""
    import db as dbm
    d = STORE / "evidence" / str(sid) / "act01"
    d.mkdir(parents=True, exist_ok=True)
    (d / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    db_ = dbm.SessionDB()
    db_.log_event(sid, "observe", "observe", "AC-04 基线页",
                  {"activity": "com.example.Home", "package": "com.example.via",
                   "sig": ["rid=testBtn"]},
                  evidence=str(d / "shot.png"))
    return db_.log_event(
        sid, "act", "act", "用例步骤1：点击设置入口",
        {"action": {"type": "tap", "via": "rid=testBtn",
                    "expect": "activity=com.example.Other",
                    "why": "用例步骤1：点击设置入口"},
         "activity": "com.example.Other",
         "sig": ["rid=testBtn", "text=设置"]},
        evidence=str(d / "shot.png"))


def inj_crash(sid):
    import db as dbm
    db_ = dbm.SessionDB()
    return db_.log_event(sid, "crash", "crash", "其它进程崩溃（scope=other）",
                         {"crash": {"scope": "other", "process": "com.example.other"}})


CASE = ("# AC04基线场景\n\n## 预期结果\n"
        "1. 页面显示「清除该课表信息」入口\n"
        "2. 页面无「广告」弹窗\n")
PKG_DIR = SNAP / "assets" / "cases" / "com.example.via"
PKG_DIR.mkdir(parents=True, exist_ok=True)
(PKG_DIR / "AC04基线场景.md").write_text(CASE, encoding="utf-8")
STEPS_YAML = PKG_DIR / "AC04基线场景_steps.yaml"
if STEPS_YAML.exists():
    STEPS_YAML.unlink()          # 干净起点（快照树内仅本验收注入的 fixture）

kill_running()


def flow(expect2="无广告", acts=True, rev2=False):
    sid, h, r = via_lib.start_case("AC04基线场景", CASE)
    assert r["rc"] == 0, r["out"]
    via_lib.frame(sid, "f1")
    cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
    via_lib.frame(sid, "f2")
    cli("facts", "--handle", h, "--expect-id", "2", "--observed", expect2)
    if acts:
        inj_act(sid)
    cli("check", "--handle", h, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
    via_lib.frame(sid, "f3")
    args = ["check", "--handle", h, "--expect-id", "2", "--status", "PASS",
            "--actual", expect2]
    if rev2:
        args += ["--reversal-why", "广告已移除，复测确认"]
    cli(*args)
    r = cli("finish", "--handle", h, "--status", "PASS", "--summary", "执行完毕")
    assert r["rc"] == 0, r["out"]
    fids = {int(x["expect_id"]): x["id"]
            for x in q("SELECT id, expect_id FROM facts WHERE session_id=?", sid)}
    return sid, h, fids


# ── R1：判官 FAIL（带 --ack-crash）──
# （库里已有本用例 expect2 的 FAIL 历史 → check PASS 需 --reversal-why 放行；
#   判官随后仍按证据把条2判 FAIL —— 真实场景：执行者乐观勾选，判官否决。）
s1, h1, f1 = flow(expect2="出现了广告弹窗", rev2=True)
V1 = {str(k): {"v": "FAIL" if k == 2 else "PASS", "facts": [v],
               "why": "出现了广告弹窗" if k == 2 else ""}
      for k, v in f1.items()}
r = cli("finish", "--handle", h1, "--judge", "--verdicts", json.dumps(V1),
        "--status", "FAIL", "--summary", "条2不符", "--ack-crash")
L.step("R1", "判官 FAIL 落终态（--ack-crash）", r, ("ok", "status", "reversal_from"))
chk("r1_fail_lands", True, r["rc"] == 0 and r["j"].get("status") == "FAIL")
chk("r1_verdict_source_judge", "judge",
    q("SELECT verdict_source FROM findings WHERE session_id=? AND expect_id=2", s1)[0]["verdict_source"])
an1 = json.loads(q("SELECT anomalies FROM sessions WHERE id=?", s1)[0]["anomalies"])
chk("r1_ack_override_anomaly", True,
    any(a.get("type") == "ack_override" for a in an1))
chk("r1_ack_event_logged", True,
    any(e["kind"] == "ack" and "ack_crash" in (e["data_json"] or "")
        for e in q("SELECT kind, data_json FROM events WHERE session_id=?", s1)))
chk("r1_reversal_from_null_first_round", True,
    q("SELECT reversal_from FROM sessions WHERE id=?", s1)[0]["reversal_from"] is None)

# ── R2：同用例判官 PASS（命中翻转 FAIL→PASS）──
s2, h2, f2 = flow(rev2=True)
inj_crash(s2)                      # scope=other：不拖结论，进异常标注
V2 = {str(k): {"v": "PASS", "facts": [v], "why": ""} for k, v in f2.items()}
r = cli("finish", "--handle", h2, "--judge", "--verdicts", json.dumps(V2),
        "--status", "PASS", "--summary", "两条均过")
L.step("R2", "判官 PASS（上一轮 FAIL ⇒ 翻转）+ 真实 crash_n + steps 导出", r,
       ("ok", "status", "reversal_from", "anomalies", "video_recording"))
j = r["j"]
chk("r2_pass_lands", True, r["rc"] == 0 and j.get("status") == "PASS")
# AC-04.2 核心断言：reversal_from 与【反转说明】应与正常 finish 路径一致
row2 = q("SELECT status, reversal_from, summary FROM sessions WHERE id=?", s2)[0]
chk("r2_reversal_from_set(AC-04.2)", True,
    bool(row2["reversal_from"]) and "FAIL(#%d)" % s1 in str(row2["reversal_from"]))
chk("r2_reversal_note(AC-04.2)", True, "【反转说明】" in str(row2["summary"]))
anoms = json.loads(q("SELECT anomalies FROM sessions WHERE id=?", s2)[0]["anomalies"])
chk("r2_verdict_flip_anomaly", True,
    any(a.get("type") == "verdict_flip" and a.get("from") == "FAIL"
        and a.get("to") == "PASS" for a in anoms))
# AC-04.1 真实 crash_n（非硬编码 0）：scope=other 崩溃 → n=1、进程名如实
chk("r2_real_crash_n(AC-04.1)", True,
    any(a.get("type") == "crash" and a.get("n") == 1
        and a.get("procs") == ["com.example.other"] for a in anoms))
chk("r2_crash_events_field", 1, j.get("crash_events"))
# 收尾总闸：停录屏尝试过（无录屏 → stopped:false + 原因），steps 导出
chk("r2_video_gate_ran", True,
    isinstance(j.get("video_recording"), dict) and j["video_recording"].get("stopped") is False)
chk("r2_steps_yaml_written(AC-04.1/04.3)", True, STEPS_YAML.is_file())
if STEPS_YAML.is_file():
    txt = STEPS_YAML.read_text(encoding="utf-8")
    chk("r2_steps_content", True,
        "rid=testBtn" in txt and "activity=com.example.Other" in txt
        and "verdict: PASS" in txt and f"source_run:" in txt)
    chk("r2_steps_reversal_note_field", True, "reversal_note:" in txt)
else:
    chk("r2_steps_content", True, False)
    chk("r2_steps_reversal_note_field", True, False)
chk("r2_steps_exported_path", True,
    str(j.get("steps_exported") or "").find("AC04基线场景_steps.yaml") >= 0)

# ── R3：同用例再 start → last_steps 基线回读 ──
_, _, r = via_lib.start_case("AC04基线场景", CASE)
L.step("R3", "同用例再 start（基线回读）", r, ())
j3 = r["j"]
hint = j3.get("last_steps") or {}
chk("r3_hint_present(AC-04.3)", True,
    bool(hint) and str(hint).find("rid=testBtn") >= 0)
chk("r3_hint_verdict_pass", True, "PASS" in json.dumps(hint, ensure_ascii=False))

kill_running()
fails = [k for k, v in R.items() if not v["ok"]]
out = Path(EVID / "AC-04" / "result.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(R, ensure_ascii=False, indent=1))
print("AC-04 total=%d fail=%d %s" % (len(R), len(fails), fails))
