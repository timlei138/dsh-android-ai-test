# -*- coding: utf-8 -*-
"""两段式修复版独立复验驱动（真机）。

场景对应 Lead 2026-12-25 20:17 指令：
  S-b  AC-04a 主路径：覆盖齐全 → finish --judge --status PASS → 终态 PASS / judge
  S-c  AC-06 自动封包：缺口 → finish --judge --status PASS → auto:true BLOCKED
  S-d  AC-04d 自动收尾：判定段不带 --judge 再 finish → 派生结论收尾
  S-e  AC-07 显式 --back：解封回执行段 → 重新封包 → --judge 收尾
全部走真实 CLI 子进程 + 真实设备 HA24ELYE + 真实库 share_v2/toolkit/storage。
"""
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
import os

HERE = Path(__file__).resolve().parent          # evidence/two-stage-acceptance/rerun
TOOLS = Path(r"D:\dsh\share_v2\toolkit\tools")
PY = str(TOOLS.parent / ".venv" / "Scripts" / "python.exe")   # toolkit 自带 venv（含 uiautomator2）
DB = TOOLS.parent / "storage" / "test.db"
LOG = HERE / "rerun-driver.log"
# 关键：显式指定真库，避免 runtime 按子进程 cwd 解析到 toolkit\tools\storage（杂散库陷阱）
ENV = dict(os.environ)
ENV["ANDROID_TEST_STORAGE"] = str(TOOLS.parent / "storage")
ENV["PYTHONIOENCODING"] = "utf-8"

RESULTS = []
_lines = []


def log(msg):
    _lines.append(str(msg))
    print(msg, flush=True)


def run(args, timeout=180):
    t0 = time.time()
    p = subprocess.run([PY] + args, cwd=str(TOOLS),
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=ENV)
    dt = time.time() - t0
    out = (p.stdout or "").strip()
    log("  $ python %s   [rc=%s %.1fs]" % (" ".join(a for a in args if a != "--handle"), p.returncode, dt))
    for ln in out.splitlines()[:14]:
        log("    | " + ln[:220])
    if p.returncode not in (0, 3) and p.stderr:
        for ln in (p.stderr or "").strip().splitlines()[:6]:
            log("    ! " + ln[:220])
    return p, out


def parse(out):
    """CLI 输出取最后一个 JSON 对象（{}）。"""
    i = out.rfind("\n{")
    if i >= 0:
        try:
            return json.loads(out[i + 1:])
        except Exception:
            pass
    try:
        return json.loads(out)
    except Exception:
        return {"_raw": out[:800]}


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    log("  [%s] %s %s" % ("PASS" if cond else "FAIL", name, ("- " + str(detail)[:260]) if not cond else ""))


def dbrow(sid):
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix().replace(":", "%3A", 1), uri=True)
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT status, stage, facts_sealed, summary FROM sessions WHERE id=?", (sid,)).fetchone()
    ev = con.execute(
        "SELECT id, kind, detail FROM events WHERE session_id=? AND kind='judge' ORDER BY id", (sid,)).fetchall()
    fs = con.execute("SELECT expect_id, status, verdict_source FROM findings WHERE session_id=? ORDER BY expect_id", (sid,)).fetchall()
    con.close()
    return dict(r) if r else {}, [dict(e) for e in ev], [dict(f) for f in fs]


CASE = (
    "用例编号：两段式验收-冒烟\n用例名称：日历首页冒烟\n\n"
    "【测试步骤】\n1. 打开联想日历，停在首页\n\n"
    "【预期结果】\n1. 日历首页正常打开，可以看到日历主视图\n"
    "2. 首页无全屏广告或遮挡性弹窗\n"
)


def new_session(tag):
    p, out = run(["session.py", "start",
                  "--title", "两段式验收%s-日历首页冒烟" % tag,
                  "--input", CASE,
                  "--package", "com.zui.calendar",
                  "--device", "HA24ELYE"])
    j = parse(out)
    check("%s.start ok" % tag, j.get("ok") is True and j.get("session_id"), j.get("error") or out[:200])
    return j.get("session_id"), j


def observe(sid, tag):
    if not sid:
        return {}
    p, out = run(["observe.py", "--handle", str(sid), "--name", "two-stage-rerun/%s%d/home" % (tag, sid)])
    j = parse(out)
    check("%s.observe ok(evidence)" % tag, j.get("ok") is True, out[:200])
    return j


def cover(sid, tag, expect_id, point, observed, actual, with_fact=True):
    """每条预期：先取新帧，再落事实卡（可选），再打勾 —— 适配「不能连着打勾」门禁。"""
    p, out = run(["observe.py", "--handle", str(sid),
                  "--name", "two-stage-rerun/%s%d/e%s" % (tag, sid, expect_id)])
    check("%s.observe exp%s ok" % (tag, expect_id), parse(out).get("ok") is True, out[:200])
    if with_fact:
        facts(sid, tag, expect_id, point, observed)
    checkmark(sid, tag, expect_id, actual)


def facts(sid, tag, expect_id, point, observed):
    if not sid:
        return {}
    p, out = run(["session.py", "facts", "--id", str(sid),
                  "--expect-id", str(expect_id), "--point", point, "--observed", observed])
    j = parse(out)
    check("%s.facts exp%s ok" % (tag, expect_id), j.get("ok") is True, out[:200])
    return j


def checkmark(sid, tag, expect_id, actual):
    if not sid:
        return {}
    p, out = run(["session.py", "check", "--id", str(sid),
                  "--status", "PASS", "--expect-id", str(expect_id), "--actual", actual])
    j = parse(out)
    check("%s.check exp%s ok" % (tag, expect_id), j.get("ok") is True, out[:200])
    return j


def finish(sid, tag, extra, name, timeout=180):
    if not sid:
        return {}, -1, ""
    p, out = run(["session.py", "finish", "--id", str(sid)] + extra, timeout=timeout)
    j = parse(out)
    return j, p.returncode, out


def main():
    log("== 两段式修复版复验 %s | db=%s ==" % (time.strftime("%F %T"), DB))

    # ---------- S-b：AC-04a 主路径 ----------
    log("\n[S-b] AC-04a 主路径：覆盖齐全 → --judge PASS")
    sid, j = new_session("A")
    cover(sid, "A", 1, "第1步 日历首页", "日历主视图正常打开，月份网格可见", "activity=AllInOneActivity；月视图网格可见")
    cover(sid, "A", 2, "第1步 日历首页", "无全屏广告与遮挡性弹窗，直达主视图", "无广告弹窗；无遮挡全屏引导层")
    jf, rc, _ = finish(sid, "A", ["--status", "PASS", "--summary", "执行段完成，请求封包"], "A.seal")
    check("A.seal ok(进判定段)", jf.get("ok") is True and jf.get("stage") == "judge" and jf.get("sealed") is True, jf)
    check("A.seal 返回 prompt+coverage", bool(jf.get("prompt")) and jf.get("coverage", {}).get("ok") is True, jf.get("coverage"))
    jj, rc, _ = finish(sid, "A", ["--judge", "--status", "PASS", "--summary", "判定段：两条预期均有事实卡支撑，判 PASS"], "A.judge")
    check("A.judge ok:true status=PASS vs=judge", jj.get("ok") is True and jj.get("status") == "PASS"
          and jj.get("verdict_source") == "judge" and jj.get("auto") is False, jj)
    check("A.judge stage=execute sealed=false", jj.get("stage") == "execute" and jj.get("sealed") is False, jj)
    row, ev, fs = dbrow(sid)
    check("A.db status=PASS stage=execute", row.get("status") == "PASS" and row.get("stage") == "execute", row)
    check("A.db findings 全 verdict_source=judge", all(f["verdict_source"] == "judge" for f in fs), fs)
    check("A.db judge 事件留痕", any("判定段落终态" in (e["detail"] or "") for e in ev), ev)

    # ---------- S-c：AC-06 缺口自动封包 ----------
    log("\n[S-c] AC-06 缺口 → finish --judge --status PASS → 自动封包 BLOCKED")
    sid, _ = new_session("B")
    cover(sid, "B", 1, "第1步 日历首页", "日历主视图正常打开", "activity=AllInOneActivity；月视图网格可见")
    # 预期2 故意不落事实卡（缺口）
    cover(sid, "B", 2, "第1步 日历首页", "（故意不落卡）", "首页无广告弹窗（无事实卡）", with_fact=False)
    jf, rc, _ = finish(sid, "B", ["--status", "PASS", "--summary", "执行段完成，请求封包"], "B.seal")
    check("B.seal ok(缺口也封包)", jf.get("ok") is True and jf.get("stage") == "judge", jf)
    check("B.seal coverage.ok=false", jf.get("coverage", {}).get("ok") is False, jf.get("coverage"))
    jj, rc, _ = finish(sid, "B", ["--judge", "--status", "PASS", "--summary", "判 PASS"], "B.judgePASS")
    check("B.auto ok:true auto:true", jj.get("ok") is True and jj.get("auto") is True, jj)
    check("B.auto status=BLOCKED vs=auto derived=BLOCKED declared=PASS",
          jj.get("status") == "BLOCKED" and jj.get("verdict_source") == "auto"
          and jj.get("derived") == "BLOCKED" and jj.get("declared") == "PASS", jj)
    check("B.auto stage=execute sealed=false", jj.get("stage") == "execute" and jj.get("sealed") is False, jj)
    ne = jj.get("need_evidence") or []
    check("B.auto need_evidence 点名预期2", any(str(g.get("expect_id")) == "2" for g in ne), ne)
    row, ev, fs = dbrow(sid)
    check("B.db status=BLOCKED facts_sealed=0 stage=execute",
          row.get("status") == "BLOCKED" and row.get("facts_sealed") == 0 and row.get("stage") == "execute", row)
    check("B.db summary 含「自动封包」", "自动封包" in (row.get("summary") or ""), (row.get("summary") or "")[:160])
    check("B.db findings verdict_source=auto(无 judge)", all(f["verdict_source"] == "auto" for f in fs), fs)
    check("B.db judge 事件 自动封包留痕",
           any("自动封包" in (e["detail"] or "") for e in ev), ev)

    # ---------- S-d：AC-04d 判定段不带 --judge → 自动收尾 ----------
    log("\n[S-d] AC-04d 判定段不带 --judge 再 finish → 自动收尾")
    sid, _ = new_session("C")
    cover(sid, "C", 1, "第1步 日历首页", "日历主视图正常打开", "activity=AllInOneActivity；月视图网格可见")
    cover(sid, "C", 2, "第1步 日历首页", "无全屏广告与遮挡性弹窗", "无广告弹窗；无遮挡全屏引导层")
    jf, rc, _ = finish(sid, "C", ["--status", "PASS", "--summary", "执行段完成，请求封包"], "C.seal")
    check("C.seal ok(进判定段)", jf.get("ok") is True and jf.get("stage") == "judge", jf)
    # 判定段只读：check / facts 写拒
    p, out = run(["session.py", "check", "--id", str(sid), "--status", "PASS",
                  "--expect-id", "1", "--actual", "判定段再写"])
    check("C.judge段 check 写拒", p.returncode != 0
          and ("判定段" in out or "判定段" in (p.stderr or "")), out[:160])
    p, out = run(["session.py", "facts", "--id", str(sid), "--expect-id", "1",
                  "--point", "x", "--observed", "判定段再写"])
    check("C.judge段 facts 写拒", p.returncode != 0
          and ("判定段" in out or "判定段" in (p.stderr or "")), out[:160])
    # 不带 --judge 再 finish → 自动收尾
    ja, rc, _ = finish(sid, "C", ["--status", "PASS", "--summary", "忘了带 --judge"], "C.autofinish")
    check("C.auto ok:true auto:true status=PASS", ja.get("ok") is True and ja.get("auto") is True
          and ja.get("status") == "PASS", ja)
    check("C.auto derived=PASS declared=PASS stage=execute sealed=false",
          ja.get("derived") == "PASS" and ja.get("declared") == "PASS"
          and ja.get("stage") == "execute" and ja.get("sealed") is False, ja)
    row, ev, fs = dbrow(sid)
    check("C.db status=PASS(终态)", row.get("status") == "PASS", row)
    check("C.db summary 含「自动收尾」", "自动收尾" in (row.get("summary") or ""), (row.get("summary") or "")[:160])
    check("C.db judge 事件 --auto 留痕", any("--auto" in (e["detail"] or "") or "自动收尾" in (e["detail"] or "") for e in ev), ev)
    check("C.db findings verdict_source=%s" % (fs[0]["verdict_source"] if fs else "?"),
          bool(fs), fs)

    # ---------- S-e：AC-07 显式 --back ----------
    log("\n[S-e] AC-07 显式 --back：解封回执行段 → 重新封包 → --judge 收尾")
    sid, _ = new_session("D")
    cover(sid, "D", 1, "第1步 日历首页", "日历主视图正常打开", "activity=AllInOneActivity；月视图网格可见")
    cover(sid, "D", 2, "第1步 日历首页", "无全屏广告与遮挡性弹窗", "无广告弹窗；无遮挡全屏引导层")
    jf, rc, _ = finish(sid, "D", ["--status", "PASS", "--summary", "执行段完成，请求封包"], "D.seal")
    check("D.seal ok(进判定段)", jf.get("ok") is True and jf.get("stage") == "judge", jf)
    # 注：CLI 的 --status 是必填项，单独 `finish --back` 会被 argparse 拦下（rc=2），
    # 官方提示文案「session.py finish --back」与之矛盾 —— 该缺口记入报告，此处带 --status 走通功能路径。
    jb, rc, _ = finish(sid, "D", ["--status", "PASS", "--back"], "D.back")
    check("D.back ok:true stage=execute sealed=false status=running",
          jb.get("ok") is True and jb.get("stage") == "execute"
          and jb.get("sealed") is False and jb.get("status") == "running", jb)
    row, ev, fs = dbrow(sid)
    check("D.db facts_sealed=0 stage=execute status=running",
          row.get("facts_sealed") == 0 and row.get("stage") == "execute"
          and row.get("status") == "running", row)
    # 重新封包 + --judge 收尾
    jf2, rc, _ = finish(sid, "D", ["--status", "PASS", "--summary", "补卡后重新封包"], "D.reseal")
    check("D.reseal ok(再次进判定段)", jf2.get("ok") is True and jf2.get("stage") == "judge", jf2)
    jj, rc, _ = finish(sid, "D", ["--judge", "--status", "PASS", "--summary", "判定段：两条预期均有事实卡支撑，判 PASS"], "D.judge")
    check("D.judge ok status=PASS vs=judge", jj.get("ok") is True and jj.get("status") == "PASS"
          and jj.get("verdict_source") == "judge", jj)
    row, ev, fs = dbrow(sid)
    check("D.db 终态 PASS", row.get("status") == "PASS" and row.get("stage") == "execute", row)
    check("D.db back 事件留痕", any("--back" in (e["detail"] or "") for e in ev), ev)

    # ---------- 汇总 ----------
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    log("\n== 汇总：%d/%d PASS ==" % (n_pass, len(RESULTS)))
    if n_fail:
        log("FAIL 清单：")
        for name, ok, detail in RESULTS:
            if not ok:
                log("  FAIL %s :: %s" % (name, detail))
    LOG.write_text("\n".join(_lines), encoding="utf-8")
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
