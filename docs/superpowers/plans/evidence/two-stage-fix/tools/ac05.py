# -*- coding: utf-8 -*-
"""AC-05 判定段只读（M7 / 验收标准 AC-05.1+05.2）。

计划 §9 L133 口径：judge 段只允许 observe / read / vision / facts --list /
finish --judge / report 只读动作；act 类写设备被拒。

实测矩阵（两轮）：
- 73cbb80：observe/read 现场被 guard_terminated 的判定段分支一刀切拒收（rc=3，
  先于 session_stage_guard(read_only=True)，后者成死代码）→ AC-05.1 FAIL。
- f88960a（E1 修复后复验）：guard.py JUDGE_READ_ONLY_TOOLS={"observe","read",
  "vision","logcat"} 单一出处 + judge_read_only()；判定段 observe/read/
  read --image/vision 四项只读全部放行（穿过后落到设备连接层），写类
  act/system/state 仍 rc=3 拒收 → AC-05.1 PASS。
"""
import json
import os
import subprocess
import sys

import via_lib as V

LOG = V.Log("AC-05")
res = []


def run_tool(script, *argv, sid):
    e = dict(os.environ)
    e["ANDROID_TEST_STORAGE"] = str(V.STORE)
    e["ANDROID_TEST_RECORD"] = str(V.STORE)
    e["PYTHONIOENCODING"] = "utf-8"
    e["ANDROID_TEST_SESSION_ID"] = str(sid)
    r = subprocess.run([sys.executable, str(V.SNAP / "tools" / script), *argv],
                       capture_output=True, text=True, encoding="utf-8",
                       env=e, cwd=str(V.SNAP), timeout=90)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def judge_session(title):
    """铺一个已封包的判定段会话（两条全落卡 + 勾 PASS + finish PASS 封包）。"""
    sid, h, _ = V.start_case(title, V.CASE_A)
    HH = ["--handle", h]
    V.frame(sid, "s0")
    V.cli("facts", *HH, "--expect-id", "1", "--point", "第1步",
          "--observed", "看到「清除该课表信息」入口")
    V.cli("facts", *HH, "--expect-id", "2", "--point", "第2步",
          "--observed", "页面无「广告」弹窗")
    V.frame(sid, "s1")
    V.cli("check", *HH, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
    V.frame(sid, "s2")
    V.cli("check", *HH, "--expect-id", "2", "--status", "PASS", "--actual", "没有广告")
    r = V.cli("finish", *HH, "--status", "PASS", "--summary", "两条全过，封包进判定段")
    row = V.q("SELECT stage, facts_sealed FROM sessions WHERE id=?", sid)[0]
    return sid, h, r, row


# ---- 铺垫：正常会话 → 落卡 + 勾两条 → finish PASS → 判定段 ----
V.kill_running()
sid, h, r, row = judge_session("AC-05判定段只读")
LOG.step(0, "封包 finish PASS", r, keys=("ok", "stage", "sealed"))
res.append({"no": "05.0", "name": "铺垫：封包进入判定段",
            "ok": row["stage"] == "judge" and row["facts_sealed"] == 1,
            "actual": dict(row)})

# ---- 05.1 计划 §9 要求放行的只读动作（observe / read / vision）----
img = str(V.STORE / "run_history")  # 任一存在的图片路径；取最近一张证据图
import glob as _g
imgs = _g.glob(str(V.STORE / "run_history" / "*" / "*" / "*.png"))
img1 = imgs[0] if imgs else "shot.png"
read_cases = [
    ("observe(现场)", "observe.py", ()),
    ("read(现场截图)", "read.py", ()),
    ("read --image(复核证据图)", "read.py", ("--image", img1)),
    ("vision(看图)", "vision.py", ("--image", img1, "--prompt", "图里有什么")),
]
for name, script, argv in read_cases:
    rc, out = run_tool(script, *argv, sid=sid)
    rejected_by_judge = "判定段" in out
    allowed_clean = (not rejected_by_judge) and rc in (0, 1)
    # 计划 §9：只读动作应放行 → 判定依据 = 未被判定段拒绝
    res.append({"no": "05.1", "name": "只读 %s：计划§9 应放行" % name,
                "ok": not rejected_by_judge,
                "actual": "rc=%s 判定段拒=%s head=%s" % (
                    rc, rejected_by_judge, out.strip()[:150])})
    LOG.step("05r", name, {"rc": rc, "out": out[:300]})

# ---- 05.2 写类：应被判定段 guard 拒收（在设备连接之前）----
writes = [
    ("act tap", "act.py", ("tap", "--x", "100", "--y", "100")),
    ("system rotate", "system.py", ("rotate",)),
    ("state clear", "state.py", ("clear", "--package", "com.example.via")),
]
for name, script, argv in writes:
    rc, out = run_tool(script, *argv, sid=sid)
    ok = rc != 0 and "判定段" in out
    res.append({"no": "05.2", "name": "写类 %s 被判定段拒收" % name,
                "ok": ok, "actual": "rc=%s head=%s" % (rc, out.strip()[:160])})
    LOG.step("05w", name, {"rc": rc, "out": out[:300]})

# ---- 对照：同命令在执行段会话上不再报判定段（走到设备连接层才失败）----
V.cli("abandon", "--id", str(sid), "--reason", "AC-05 判定段探针完成，先收尾再铺对照会话")
sid2, h2, r2x = V.start_case_plain("AC-05执行段对照")
V.frame(sid2, "c1")
rc, out = run_tool("act.py", "tap", "--x", "1", "--y", "1", sid=sid2)
no_judge_word = "判定段" not in out and sid2 is not None
res.append({"no": "05.3", "name": "对照：执行段会话上写类不再报判定段（到设备连接层）",
            "ok": no_judge_word, "actual": "rc=%s head=%s" % (rc, out.strip()[:160])})
LOG.step("05c", "执行段对照 act tap", {"rc": rc, "out": out[:300]})

# ---- 清理 ----
V.cli("abandon", "--id", str(sid2), "--reason", "AC-05 验收收尾清理（对照会话）")

n_fail = sum(1 for x in res if not x["ok"])
out_doc = {
    "ok": n_fail == 0, "fail": n_fail, "results": res,
    "note": ("05.1 判定依据=计划§9 L133『judge 段只允许 observe/read/vision/"
             "facts --list/finish --judge/report 只读动作』。两轮实测："
             "73cbb80 FAIL（observe/read 现场被 common.guard_terminated 的判定段"
             "分支一刀切 rc=3 拒收，session_stage_guard(read_only=True) 成死代码）；"
             "f88960a（E1）复验 PASS —— guard.JUDGE_READ_ONLY_TOOLS/"
             "judge_read_only 单一出处放行 observe/read/read --image/vision，"
             "写类 act/system/state 仍 rc=3 拒收。")}
(V.EVID / "AC-05").mkdir(exist_ok=True)
(V.EVID / "AC-05" / "result.json").write_text(
    json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out_doc, ensure_ascii=False, indent=1)[:4200])
