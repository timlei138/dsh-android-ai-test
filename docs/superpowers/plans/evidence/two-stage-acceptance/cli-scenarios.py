# -*- coding: utf-8 -*-
"""两段式验收 — Via 独立 CLI 场景驱动（不依赖 Vector 的 test_facts_judge.py）。

隔离：ANDROID_TEST_STORAGE 指向 evidence 下的临时根（runtime.py:56 一等环境变量）。
setup（建库/建会话/落证据事件）走 db API；被测行为一律走真实 CLI `python session.py ...`。
输出：stdout 每步 PASS/FAIL 行 + 末尾汇总；exit 0 = 全过。
"""
import json
import os
import subprocess
import sys
import sqlite3
import tempfile
from pathlib import Path

TOOLS = Path(r"D:/dsh/share_v2/toolkit/tools")
HERE = Path(__file__).resolve().parent
ROOT = HERE / "cli-root"   # 独立临时存储根（就在证据目录里，便于复查）

CASES = []
def case(name):
    def deco(fn):
        CASES.append((name, fn)); return fn
    return deco

TEXT3 = ("# 测试用例 验收场景\n\n前置：已进入课程表首页\n\n## 预期结果\n"
         "1. 顶部显示「今日课程」标题\n"
         "2. 列表显示 3 节课\n"
         "3. 底部无「会员推广」横幅\n")
FREETEXT = "用户口述：随便看看页面，不做硬性要求。"


class Env:
    def __init__(self):
        if ROOT.exists():
            import shutil; shutil.rmtree(ROOT)
        ROOT.mkdir(parents=True)
        sys.path.insert(0, str(TOOLS))
        import db as dbm
        self.dbm = dbm
        self.db = dbm.SessionDB(ROOT / "test.db")

    def cli(self, *argv, sid=None):
        env = dict(os.environ)
        env["ANDROID_TEST_STORAGE"] = str(ROOT)
        env["ANDROID_TEST_RECORD"] = str(ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("ANDROID_TEST_SESSION_ID", None)
        if sid is not None:
            (ROOT / "current_session").write_text(str(sid), encoding="utf-8")
        r = subprocess.run([sys.executable, str(TOOLS / "session.py"), *argv],
                           env=env, capture_output=True, text=True,
                           encoding="utf-8", cwd=str(TOOLS), timeout=120)
        return r

    def session(self, text, device="fake"):
        sid = self.db.start_session(title="验收-两段式", user_input=text,
                                    device=device, run_id=f"via-{id(self)%99999}")
        self.db.set_package(sid, "com.zui.calendar")
        return sid

    def frame(self, sid, name="step01"):
        step = ROOT / "evidence" / str(sid) / name
        step.mkdir(parents=True, exist_ok=True)
        (step / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        # 绝对路径：db._validate_evidence 对绝对路径直接 is_file() 校验；
        # 相对路径会按 toolkit 根（db.ROOT）解析，这里临时根不在 toolkit 下，故用绝对。
        rel = str(step / "shot.png")
        return self.db.log_event(sid, "observe", "observe", "看一眼",
                                 {"package": "com.zui.calendar", "sig": []},
                                 evidence=rel)

    def plain(self, sid):
        return self.db.log_event(sid, "norev", "observe", "无证据事件",
                                 {"package": "com.zui.calendar"})


def out(r):
    return (r.stdout or "") + (r.stderr or "")

def jlast(r):
    """CLI 输出两种形态：单行 JSON（facts/check/finish）或多行 pretty JSON（report）。
    先整段 parse，再退回逐行找最后一条可解析 JSON。"""
    text = (r.stdout or "").strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    for line in reversed(text.splitlines()):
        try:
            return json.loads(line)
        except Exception:
            continue
    return {}

RESULTS = []
def check(label, cond, detail=""):
    RESULTS.append((label, bool(cond), detail[:300]))
    print(("  PASS " if cond else "  FAIL ") + label + (f"  | {detail[:200]}" if (detail and not cond) else ""))

def section(name):
    print(f"\n=== {name} ===")


# ────────────────────────────────────────────── AC-01 正向 + --list
@case("AC-01 事实卡落库字段 + --list 覆盖摘要 + --expect-id 过滤")
def ac01(env):
    sid = env.session(TEXT3)
    ev1 = env.frame(sid, "s1")
    r = env.cli("facts", "--id", str(sid), "--expect-id", "1",
                "--point", "步骤1 课程表首页顶部",
                "--observed", "顶部显示「今日课程」标题，黑色加粗",
                "--note", "两次刷新都稳定")
    p = jlast(r)
    check("AC01.1 facts 写卡 ok:true 且 rc=0", r.returncode == 0 and p.get("ok") is True, out(r))
    check("AC01.2 返回带 expect_id/point/observed/missing/event_id",
          p.get("expect_id") == 1 and p.get("point") == "步骤1 课程表首页顶部"
          and p.get("missing") is False and p.get("event_id") == ev1, json.dumps(p, ensure_ascii=False)[:300])
    row = [f for f in env.db.facts_of(sid) if f.get("expect_id") == 1]
    check("AC01.3 DB 行齐字段：observed/point 原样落库、missing=0、event_id 自动绑最新带证据事件",
          row and row[0]["observed"] == "顶部显示「今日课程」标题，黑色加粗"
          and row[0]["point"] == "步骤1 课程表首页顶部"
          and row[0]["missing"] in (0, False) and row[0]["event_id"] == ev1,
          json.dumps(row[:1], ensure_ascii=False)[:300])
    r = env.cli("facts", "--id", str(sid), "--list")
    p = jlast(r)
    check("AC01.4 facts --list ok:true 带 stage/sealed/facts/coverage/count",
          p.get("ok") is True and "facts" in p and "coverage" in p and "stage" in p and "sealed" in p,
          json.dumps(p, ensure_ascii=False)[:200])
    cov = p.get("coverage") or {}
    check("AC01.5 覆盖摘要：must=3 covered=1 ok=False，missing_items 含 2 和 3",
          cov.get("must") == 3 and cov.get("covered") == 1 and cov.get("ok") is False
          and {m for m in cov.get("missing_items", [])} >= {2, 3},
          json.dumps(cov, ensure_ascii=False)[:300])
    r = env.cli("facts", "--id", str(sid), "--list", "--expect-id", "1")
    p = jlast(r)
    check("AC01.6 --list --expect-id 1 只返回 1 条（过滤生效）",
          p.get("count") == 1 and all(f.get("expect_id") == 1 for f in p.get("facts", [])),
          json.dumps(p, ensure_ascii=False)[:200])
    return sid


# ────────────────────────────────────────────── AC-01 拒绝分支
@case("AC-01 拒绝分支：非法 expect_id / 无带证据事件 / 缺 observed / --missing 免 observed")
def ac01n(env):
    # a) 非法 expect_id（不在清单）
    sid = env.session(TEXT3)
    env.frame(sid, "s1")
    r = env.cli("facts", "--id", str(sid), "--expect-id", "9", "--observed", "x")
    check("AC01n.1 非法 expect_id → rc!=0 且 ok!=true", r.returncode != 0 or jlast(r).get("ok") is False, out(r)[:200])
    check("AC01n.2 提示点名「清单里没有第 9 条」", "第 9 条" in out(r), out(r)[:200])
    # b) 无带证据事件
    sid2 = env.session(TEXT3)
    env.plain(sid2)
    r = env.cli("facts", "--id", str(sid2), "--expect-id", "1", "--observed", "看到了")
    check("AC01n.3 只有无证据事件 → 拒绝落卡（rc!=0）", r.returncode != 0, out(r)[:300])
    check("AC01n.4 拒因提示先带证据（observe/act）", ("证据" in out(r)), out(r)[:300])
    check("AC01n.5 库里确实没落卡", not env.db.facts_of(sid2), "")
    # c) 缺 observed 且不带 --missing
    sid3 = env.session(TEXT3)
    env.frame(sid3, "s1")
    r = env.cli("facts", "--id", str(sid3), "--expect-id", "1")
    check("AC01n.6 无 observed 无 --missing → 拒绝", r.returncode != 0, out(r)[:200])
    # d) --missing 允许 observed 为空/写原因
    r = env.cli("facts", "--id", str(sid3), "--expect-id", "2", "--missing",
                "--note", "进不到那个页面，没验到")
    p = jlast(r)
    check("AC01n.7 --missing 落卡 ok:true 且 missing=true", r.returncode == 0 and p.get("missing") is True,
          out(r)[:200])
    rows = [f for f in env.db.facts_of(sid3) if f.get("expect_id") == 2]
    check("AC01n.8 DB missing=1", rows and rows[0]["missing"] in (1, True),
          json.dumps(rows[:1], ensure_ascii=False)[:200])
    return sid3


# ────────────────────────────────────────────── AC-02 覆盖三态 + 无语义正则
@case("AC-02 coverage 三态：齐全 ok / 缺卡 missing_items / missing 卡 missing_facts / 无语义正则")
def ac02(env):
    # coverage 一律走 CLI 面（facts --list）：清单由 CLI 传入；
    # db.coverage_of(sid, items=None) 是「facts 自洽」口径，不传清单会拿已落卡当清单（docstring 明示）。

    def cli_cov(sid_):
        return jlast(env.cli("facts", "--id", str(sid_), "--list")).get("coverage") or {}

    # A 态：三条全有非 missing 卡
    sA = env.session(TEXT3)
    for i, nm in enumerate(("a1", "a2", "a3"), 1):
        env.frame(sA, nm)
        r = env.cli("facts", "--id", str(sA), "--expect-id", str(i),
                    "--observed", f"预期{i} 实测正常")
        assert r.returncode == 0, out(r)
    cov = cli_cov(sA)
    check("AC02.1 齐全 → must=3 covered=3 ok=True",
          cov.get("ok") is True and cov.get("must") == 3 and cov.get("covered") == 3,
          json.dumps(cov, ensure_ascii=False)[:200])
    # B 态：缺第 3 条卡
    sB = env.session(TEXT3)
    for i, nm in enumerate(("b1", "b2"), 1):
        env.frame(sB, nm)
        env.cli("facts", "--id", str(sB), "--expect-id", str(i), "--observed", f"预期{i} 实测正常")
    cov = cli_cov(sB)
    check("AC02.2 缺卡 → ok=False 且 missing_items 含 expect_id 3",
          cov.get("ok") is False and 3 in cov.get("missing_items", []),
          json.dumps(cov, ensure_ascii=False)[:300])
    # C 态：第 3 条只有 missing 卡
    sC = env.session(TEXT3)
    for i, nm in enumerate(("c1", "c2"), 1):
        env.frame(sC, nm)
        env.cli("facts", "--id", str(sC), "--expect-id", str(i), "--observed", f"预期{i} 实测正常")
    env.frame(sC, "c3")
    env.cli("facts", "--id", str(sC), "--expect-id", "3", "--missing")
    cov = cli_cov(sC)
    check("AC02.3 存在 missing 卡 → ok=False 且 missing_facts 指到 expect_id 3",
          cov.get("ok") is False and any(m.get("expect_id") == 3 for m in cov.get("missing_facts", [])),
          json.dumps(cov, ensure_ascii=False)[:300])
    # 语义正则：observed 写「未实测/没看到」但 missing=0 → 不影响 ok（结构事实）
    sD = env.session(TEXT3)
    for i, nm in enumerate(("d1", "d2", "d3"), 1):
        env.frame(sD, nm)
        obs = "未实测，没看到" if i == 2 else f"预期{i} 正常"
        r = env.cli("facts", "--id", str(sD), "--expect-id", str(i), "--observed", obs)
        assert r.returncode == 0, out(r)
    cov = cli_cov(sD)
    check("AC02.4 observed 写「未实测/没看到」但非 missing → ok 仍 True（不跑语义正则）",
          cov.get("ok") is True, json.dumps(cov, ensure_ascii=False)[:200])
    return sD


# ────────────────────────────────────────────── AC-03 封包进判定段
@case("AC-03 finish PASS 封包进判定段（不落终态）+ 判定段只读 + pending 拦截")
def ac03(env):
    sid = env.session(TEXT3)
    for i, nm in enumerate(("f1", "f2", "f3"), 1):
        env.frame(sid, nm)
        env.cli("facts", "--id", str(sid), "--expect-id", str(i),
                 "--point", f"步骤{i}", "--observed", f"预期{i} 实测正常")
    for i, nm in enumerate(("g1", "g2", "g3"), 1):
        env.frame(sid, nm)   # 两次勾选之间要有新动作
        r = env.cli("check", "--id", str(sid), "--expect-id", str(i),
                    "--status", "PASS", "--actual", f"预期{i} 实测与原文一致")
        assert r.returncode == 0, out(r)
        p = jlast(r)
        if i == 1:
            check("AC03.0 check 草稿 verdict_source=provisional（执行段可用）",
                  p.get("verdict_source") == "provisional", json.dumps(p, ensure_ascii=False)[:200])
    r = env.cli("finish", "--id", str(sid), "--status", "PASS", "--summary", "执行段三条全过")
    p = jlast(r)
    check("AC03.1 finish PASS ok:true 且 stage=judge/sealed/status=running（不落终态）",
          r.returncode == 0 and p.get("ok") is True and p.get("stage") == "judge"
          and p.get("sealed") is True and p.get("status") == "running",
          json.dumps(p, ensure_ascii=False)[:300])
    check("AC03.2 返回含 prompt（判定引导）与 next（finish --judge 指引）",
          "prompt" in p and "finish --judge" in str(p.get("next", "")),
          str(p.get("next"))[:150])
    row = env.db.get_session(sid)
    check("AC03.3 DB：stage='judge' facts_sealed=1 status='running'",
          row.get("stage") == "judge" and row.get("facts_sealed") in (1, True)
          and row.get("status") == "running",
          json.dumps({k: row.get(k) for k in ("stage", "facts_sealed", "status")}, ensure_ascii=False))
    # 判定包文件
    pack_path = None
    rd = ROOT / "run_history" / (row.get("run_id") or "")
    for cand in (rd / "judge_pack.json", ROOT / "sessions" / str(sid) / "judge_pack.json"):
        if cand.exists():
            pack_path = cand
            break
    check("AC03.4 判定包文件落盘（run 目录或会话目录）", pack_path is not None, str(rd))
    if pack_path:
        pack = json.loads(pack_path.read_text(encoding="utf-8"))
        check("AC03.5 包含 items(3) 且每条含 text/execution_status",
              len(pack.get("items", [])) == 3
              and all(it.get("text") and it.get("execution_status") for it in pack["items"]),
              json.dumps(pack.get("items", []), ensure_ascii=False)[:200])
        # L33 口径：items[].facts[] 每条卡带 point/observed/missing/event_id/证据路径
        #（pack["facts"] 是原始 DB 行、不带 evidence；带 evidence 的是按预期归位的卡）
        f1 = (pack["items"][0]["facts"] or [{}])[0]
        check("AC03.6 事实卡含 point/observed/missing/event_id/证据路径",
              f1.get("point") and f1.get("observed") and "missing" in f1
              and f1.get("event_id") and f1.get("evidence"),
              json.dumps(f1, ensure_ascii=False)[:250])
        check("AC03.6b 顶层 evidence 映射 {event_id: {evidence, seq}}",
              isinstance(pack.get("evidence"), dict) and pack["evidence"],
              json.dumps(pack.get("evidence"), ensure_ascii=False)[:150])
        check("AC03.7 包含 coverage 与 conclusions（执行段草稿）",
              "coverage" in pack and any("execution_status" in c for it in pack.get("items", []) for c in [it]),
              json.dumps(pack.get("coverage", {}), ensure_ascii=False)[:150])
    # 判定段只读
    r = env.cli("facts", "--id", str(sid), "--expect-id", "1", "--observed", "再写一张")
    check("AC03.8 判定段 facts 写 → 拒绝（rc!=0）", r.returncode != 0, out(r)[:200])
    check("AC03.9 拒因提示只读/判定段", "判定段" in out(r), out(r)[:200])
    r = env.cli("check", "--id", str(sid), "--expect-id", "1", "--status", "PASS", "--actual", "x")
    check("AC03.10 判定段 check 写 → 拒绝", r.returncode != 0, out(r)[:200])
    r = env.cli("facts", "--id", str(sid), "--list")
    check("AC03.11 判定段 facts --list 只读 → 放行", r.returncode == 0 and jlast(r).get("ok") is True,
          out(r)[:200])
    r = env.cli("finish", "--id", str(sid), "--status", "FAIL", "--summary", "判定段试非judge收尾")
    check("AC03.12 判定段 finish 非 --judge → 拒绝", r.returncode != 0, out(r)[:200])
    # pending 拦截（新会话勾 2/3 条 → finish PASS 被现行门禁拒）
    sid2 = env.session(TEXT3)
    for i, nm in enumerate(("h1", "h2"), 1):
        env.frame(sid2, nm)
        env.cli("check", "--id", str(sid2), "--expect-id", str(i), "--status", "PASS",
                "--actual", f"预期{i} 一致")
    r = env.cli("finish", "--id", str(sid2), "--status", "PASS", "--summary", "还差一条")
    row2 = env.db.get_session(sid2)
    check("AC03.13 清单 pending 时 finish PASS 仍被现行门禁拒（不进判定段）",
          r.returncode != 0 and row2.get("stage") == "execute" and row2.get("status") == "running",
          out(r)[:200])
    return sid


# ────────────────────────────────────────────── AC-04a 判定段提交（齐全 → PASS）
@case("AC-04a finish --judge PASS：落终态、findings 全 judge、stage 复位、report 可读")
def ac04a(env):
    # 复用 ac03 留下的已封包会话（stage=judge，三条全卡全勾）
    ac03_sid = SE["AC-03"]
    r = env.cli("finish", "--id", str(ac03_sid), "--judge", "--status", "PASS",
                "--summary", "判定：三条事实卡与预期逐条对照一致，判 PASS")
    p = jlast(r)
    check("AC04a.1 finish --judge PASS ok:true", r.returncode == 0 and p.get("ok") is True, out(r)[:300])
    row = env.db.get_session(ac03_sid)
    # 口径（验收标准 L39「stage 复位/终结」、实现计划 L60「stage 复位（终态）」）：
    # 只钉 stage 复位 + 终态。facts_sealed 保留 1 是历史封包标记（验收/计划均未要求终态解封；
    # emit 返回 sealed:False 与 DB 列并存，报告记为观察项）。
    check("AC04a.2 落终态：status=PASS、stage 复位 execute",
          row.get("status") == "PASS" and row.get("stage") == "execute",
          json.dumps({k: row.get(k) for k in ("status", "stage", "facts_sealed")}, ensure_ascii=False))
    fs = env.db.findings_of(ac03_sid)
    check("AC04a.3 所有 findings verdict_source='judge'",
          fs and all(f.get("verdict_source") == "judge" for f in fs),
          json.dumps([{f.get("expect_id"): f.get("verdict_source")} for f in fs], ensure_ascii=False)[:200])
    r = env.cli("report", "--id", str(ac03_sid))
    p = jlast(r)
    sess = (p.get("session") or {})
    check("AC04a.4 report --id 可读：findings 带 verdict_source=judge + note",
          all(f.get("verdict_source") == "judge" and "note" in f for f in sess.get("findings", [])),
          json.dumps(sess.get("findings", [])[:1], ensure_ascii=False)[:250])
    check("AC04a.5 report 会话项带 facts/coverage/source_counts",
          "facts" in sess and "coverage" in sess and sess.get("source_counts", {}).get("judge") == 3,
          json.dumps(sess.get("source_counts"), ensure_ascii=False))
    # 终态后不能重复 judge
    r = env.cli("finish", "--id", str(ac03_sid), "--judge", "--status", "PASS", "--summary", "x")
    check("AC04a.6 终态后再 finish --judge → 拒绝（未封包/非判定段）", r.returncode != 0, out(r)[:200])


# ────────────────────────────────────────────── AC-04b 缺口拒收 + 回滚重封 + BLOCKED 改判
@case("AC-04b 缺卡 judge PASS 拒收 → 回执行段补卡 → 重封 → judge BLOCKED 定案（裁决点①）")
def ac04b(env):
    # 缺第 3 条卡；三条全勾
    sid = env.session(TEXT3)
    for i, nm in enumerate(("k1", "k2"), 1):
        env.frame(sid, nm)
        env.cli("facts", "--id", str(sid), "--expect-id", str(i), "--observed", f"预期{i} 正常")
    for i, nm in enumerate(("m1", "m2", "m3"), 1):
        env.frame(sid, nm)
        env.cli("check", "--id", str(sid), "--expect-id", str(i), "--status", "PASS",
                "--actual", f"预期{i} 一致")
    r = env.cli("finish", "--id", str(sid), "--status", "PASS", "--summary", "执行段三条全过")
    check("AC04b.1 缺卡也能封包进判定段（缺口在 judge 处拦）",
          jlast(r).get("stage") == "judge", out(r)[:200])
    r = env.cli("finish", "--id", str(sid), "--judge", "--status", "PASS", "--summary", "想判 PASS")
    p = jlast(r)
    check("AC04b.2 judge PASS 缺卡 → 拒收 rc!=0 ok:false", r.returncode != 0 and p.get("ok") is False,
          out(r)[:200])
    ne = p.get("need_evidence") or []
    check("AC04b.3 need_evidence 逐条点名 expect_id=3 缺什么",
          any(e.get("expect_id") == 3 for e in ne), json.dumps(ne, ensure_ascii=False)[:300])
    row = env.db.get_session(sid)
    check("AC04b.4 拒收后：unseal + stage 回 execute + 仍 running",
          not row.get("facts_sealed") and row.get("stage") == "execute" and row.get("status") == "running",
          json.dumps({k: row.get(k) for k in ("stage", "facts_sealed", "status")}, ensure_ascii=False))
    # 回执行段补卡（证明 seal 已解除、可再写）
    env.frame(sid, "k3")
    r = env.cli("facts", "--id", str(sid), "--expect-id", "3", "--observed", "预期3 正常")
    check("AC04b.5 拒收后可补卡（execute 段 facts 写入放行）", r.returncode == 0, out(r)[:200])
    r = env.cli("finish", "--id", str(sid), "--status", "PASS", "--summary", "补齐重封")
    check("AC04b.6 重新 finish PASS → 再次封包进判定段", jlast(r).get("stage") == "judge", out(r)[:200])
    # 裁决点①：草稿全 PASS，判定段按事实判 BLOCKED（执行段申报一致性闸门不拦 --judge）
    r = env.cli("finish", "--id", str(sid), "--judge", "--status", "BLOCKED",
                "--summary", "预期2 事实卡 observed 与预期原文不符——判 BLOCKED 收尾")
    p = jlast(r)
    check("AC04b.7 草稿全 PASS → judge BLOCKED 落终态（裁决点①：允许改判）",
          r.returncode == 0 and p.get("ok") is True, out(r)[:300])
    row = env.db.get_session(sid)
    fs = env.db.findings_of(sid)
    check("AC04b.8 终态 BLOCKED + findings 全 judge + stage 复位",
          row.get("status") == "BLOCKED" and all(f.get("verdict_source") == "judge" for f in fs)
          and row.get("stage") == "execute",
          json.dumps({k: row.get(k) for k in ("status", "stage")}, ensure_ascii=False))
    return sid


# ────────────────────────────────────────────── AC-04c judge PASS 但 findings 非全 PASS → finish_session 拒
@case("AC-04c judge PASS + findings 非全 PASS → 沿用 finish_session 口径拒绝")
def ac04c(env):
    # 直接构造：封包后由 API 塞一条 FAIL finding（模拟绕过 CLI 闸门的脏数据），
    # 再 finish --judge PASS —— 期望被 db.finish_session 的 PASS 口径拒绝，会话留在判定段。
    sid = env.session(TEXT3)
    for i, nm in enumerate(("n1", "n2", "n3"), 1):
        env.frame(sid, nm)
        env.cli("facts", "--id", str(sid), "--expect-id", str(i), "--observed", f"预期{i} 正常")
        env.frame(sid, "o%d" % i)
        env.cli("check", "--id", str(sid), "--expect-id", str(i), "--status", "PASS", "--actual", "一致")
    env.cli("finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
    # API 侧模拟：把第 2 条 finding 篡改为 FAIL（judge 段只读挡的是 CLI，此处是测试注入）
    conn = sqlite3.connect(ROOT / "test.db")
    conn.execute("UPDATE findings SET status='FAIL' WHERE session_id=? AND expect_id=2", (sid,))
    conn.commit(); conn.close()
    r = env.cli("finish", "--id", str(sid), "--judge", "--status", "PASS", "--summary", "硬判 PASS")
    row = env.db.get_session(sid)
    check("AC-04c judge PASS 但 findings 非全 PASS → 拒绝（finish_session 口径），会话留在判定段",
          r.returncode != 0 and row.get("status") == "running" and row.get("stage") == "judge",
          out(r)[:250])
    return sid


# ────────────────────────────────────────────── AC-05 旧流程兼容
@case("AC-05 旧流程兼容：空清单直接终态(agent) / FAIL 直接终态 / 旧数据 report-list-stats 不崩 / check 草稿 provisional")
def ac05(env):
    # a) 自由文本（无清单）→ finding + finish PASS 直接终态，不进判定段
    s1 = env.session(FREETEXT)
    ev = env.frame(s1, "s1")
    r = env.cli("finding", "--id", str(s1), "--status", "PASS",
                "--expect", "自由结论：页面能打开", "--actual", "页面打开了",
                "--event-id", str(ev))
    check("AC05.1 无清单会话 finding PASS 可用", r.returncode == 0, out(r)[:200])
    r = env.cli("finish", "--id", str(s1), "--status", "PASS", "--summary", "自由文本直接收尾")
    p = jlast(r)
    row = env.db.get_session(s1)
    check("AC05.2 空清单 finish PASS 直接落终态（不进判定段）",
          row.get("status") == "PASS" and row.get("stage") == "execute" and not row.get("facts_sealed"),
          json.dumps(p, ensure_ascii=False)[:200])
    fs = env.db.findings_of(s1)
    check("AC05.3 verdict_source 保持 agent（未走两段式）",
          fs and all(f.get("verdict_source") == "agent" for f in fs),
          json.dumps([{f.get("expect_id"): f.get("verdict_source")} for f in fs], ensure_ascii=False))
    # b) 有清单会话：FAIL 那条用 finding 直判（agent）、其余 PASS 走 check（草稿）
    #    → finish FAIL 直接终态。口径（验收标准 L46 + 实现计划 L70 定稿）：
    #    非 judge 流程落终态 = agent 语义；check 草稿保持 provisional（L48/L132），不串 judge。
    s2 = env.session(TEXT3)
    for i, nm in enumerate(("p1", "p3"), 1):
        idx = 1 if i == 1 else 3
        env.frame(s2, nm)
        env.cli("check", "--id", str(s2), "--expect-id", str(idx), "--status", "PASS",
                "--actual", f"预期{idx} 一致")
    ev_fail = env.frame(s2, "p2")
    r = env.cli("finding", "--id", str(s2), "--status", "FAIL",
                "--expect", "列表显示 3 节课", "--actual", "实测只有 2 节",
                "--event-id", str(ev_fail))
    check("AC05.4a finding 直判 FAIL 可用（agent 语义）", r.returncode == 0, out(r)[:250])
    r = env.cli("finish", "--id", str(s2), "--status", "FAIL", "--summary", "第2条不符，判 FAIL")
    row = env.db.get_session(s2)
    fs = env.db.findings_of(s2)
    bysrc = {f.get("verdict_source") for f in fs}
    check("AC05.4 finish FAIL（非 judge）直接终态：agent 直判落 agent、无 judge 串写",
          row.get("status") == "FAIL" and row.get("stage") == "execute"
          and not row.get("facts_sealed")
          and any(f.get("status") == "FAIL" and f.get("verdict_source") == "agent" for f in fs)
          and "judge" not in bysrc,
          json.dumps({"row": {k: row.get(k) for k in ("status", "stage")},
                     "sources": sorted(str(x) for x in bysrc)}, ensure_ascii=False))
    # c) BLOCKED 直接收尾（无 findings 也行，只要 summary 有理由）
    s3 = env.session(TEXT3)
    env.frame(s3, "q1")
    r = env.cli("finish", "--id", str(s3), "--status", "BLOCKED", "--summary", "进不去页面，无法验证")
    row = env.db.get_session(s3)
    check("AC05.5 finish BLOCKED（非 judge）直接终态 agent", r.returncode == 0 and row.get("status") == "BLOCKED",
          out(r)[:200])
    # d) 旧数据形态：verdict_source 为 NULL、无 facts 行、无 stage 值（ALTER 默认）→ report/list/stats 不崩
    #    手工把 s2 会话做成「旧形态」：verdict_source 置 NULL、删 facts 表行、stage 置 NULL
    conn = sqlite3.connect(ROOT / "test.db")
    conn.execute("UPDATE findings SET verdict_source=NULL WHERE session_id=?", (s2,))
    # 旧形态会话：stage 列 NOT NULL（迁移 ALTER 时带 DEFAULT 'execute'），
    # 旧数据语义就是「execute / 未封包」，verdict_source=NULL 是可空列、真正的新旧分界。
    conn.execute("UPDATE sessions SET stage='execute', facts_sealed=0, facts_sealed_at=NULL WHERE id=?", (s2,))
    conn.execute("DELETE FROM facts WHERE session_id=?", (s2,))
    conn.commit(); conn.close()
    r = env.cli("report", "--id", str(s2))
    p = jlast(r)
    sess = (p.get("session") or {}) if isinstance(p, dict) else {}
    check("AC05.6 旧形态会话 report 不崩，verdict_source 缺省显示 agent",
          r.returncode == 0 and bool(sess)
          and all(f.get("verdict_source") == "agent" for f in sess.get("findings", [])),
          out(r)[:250])
    check("AC05.7 旧形态会话 facts/coverage 为空不崩",
          sess.get("facts") in ([], None) and "coverage" in sess,
          json.dumps({"facts": sess.get("facts"), "cov": sess.get("coverage")}, ensure_ascii=False)[:200])
    r = env.cli("list")
    check("AC05.8 list 不崩（rc=0 且输出可解析 JSON）",
          r.returncode == 0 and isinstance(jlast(r), (list, dict)), out(r)[:200])
    r = env.cli("stats")
    check("AC05.9 stats 不崩（rc=0）", r.returncode == 0, out(r)[:200])
    # e) 执行段 check 草稿不被「缺事实卡」拦（s4：先 check 后 facts）
    s4 = env.session(TEXT3)
    env.frame(s4, "r1")
    r = env.cli("check", "--id", str(s4), "--expect-id", "1", "--status", "PASS", "--actual", "一致")
    p = jlast(r)
    check("AC05.10 执行段 check 不因缺事实卡被拒，verdict_source=provisional",
          r.returncode == 0 and p.get("verdict_source") == "provisional",
          json.dumps(p, ensure_ascii=False)[:200])


# ────────────────────────────────────────────── AC-06 report 扩展
@case("AC-06 report 扩展：findings 带 note/verdict_source；会话项带 facts/coverage/verdict 汇总；list 同形")
def ac06(env):
    # 完整两段式会话：facts + check（草稿带 note）→ 封包 → judge PASS 定案
    sid = env.session(TEXT3)
    for i, nm in enumerate(("x1", "x2", "x3"), 1):
        env.frame(sid, nm)
        env.cli("facts", "--id", str(sid), "--expect-id", str(i),
                "--point", f"观察点{i}", "--observed", f"预期{i} 实测正常")
        env.cli("check", "--id", str(sid), "--expect-id", str(i), "--status", "PASS",
                "--actual", f"预期{i} 一致", "--note", f"草稿备注{i}")
    env.cli("finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
    r = env.cli("finish", "--id", str(sid), "--judge", "--status", "PASS", "--summary", "判定通过")
    assert r.returncode == 0, out(r)
    # report --id：findings 项带 note、verdict_source=judge
    p = jlast(env.cli("report", "--id", str(sid)))
    sess = p.get("session") or {}
    fs = sess.get("findings") or []
    check("AC06.1 report --id findings 项带 note 且 verdict_source=judge",
          len(fs) == 3 and all(f.get("note") == f"草稿备注{f.get('expect_id')}"
                               and f.get("verdict_source") == "judge" for f in fs),
          json.dumps(fs, ensure_ascii=False)[:250])
    # 会话项带 facts（含 point/observed/missing/event_id）+ coverage + verdict 汇总
    facts = sess.get("facts") or []
    f1 = facts[0] if facts else {}
    check("AC06.2 会话项 facts 含 id/expect_id/point/observed/missing/event_id",
          len(facts) == 3 and all(k in f1 for k in ("id", "expect_id", "point", "observed",
                                                   "missing", "event_id")),
          json.dumps(f1, ensure_ascii=False)[:250])
    cov = sess.get("coverage") or {}
    check("AC06.3 会话项覆盖摘要 must=3 covered=3 ok=True",
          cov.get("must") == 3 and cov.get("covered") == 3 and cov.get("ok") is True,
          json.dumps(cov, ensure_ascii=False)[:200])
    check("AC06.4 会话项 verdict 汇总（source_counts.judge=3）",
          ((sess.get("source_counts") or {}).get("judge") == 3)
          or ((sess.get("verdict") or {}).get("judge") == 3),
          json.dumps(sess.get("source_counts") or sess.get("verdict"), ensure_ascii=False)[:200])
    # report（list 形式，不带 --id）：同一会话条目也带 facts/coverage + findings note/verdict_source
    lst = jlast(env.cli("report"))
    rows = lst if isinstance(lst, list) else (lst.get("sessions") or lst.get("items") or [])
    mine = next((s for s in rows if s.get("session_id") == sid or s.get("id") == sid), {})
    lfs = mine.get("findings") or []
    check("AC06.5 report list 形式：findings 带 note/verdict_source、会话带 facts/coverage",
          bool(mine) and len(lfs) == 3
          and all("note" in f and f.get("verdict_source") == "judge" for f in lfs)
          and "facts" in mine and "coverage" in mine,
          json.dumps({k: mine.get(k) for k in ("session_id", "facts", "coverage")},
                     ensure_ascii=False, default=str)[:250])
    # 既有字段不删改：report 会话项仍带基础字段（session_id/status/fail 计数）
    check("AC06.6 既有字段保留（session_id/status 仍在）",
          "session_id" in sess and "status" in sess,
          json.dumps({k: sess.get(k) for k in ("session_id", "status", "n", "fail", "pass")},
                     ensure_ascii=False)[:200])


SE = {}
def main():
    env = Env()
    for name, fn in CASES:
        section(name)
        try:
            ret = fn(env)
            if isinstance(ret, int):
                SE[name.split(" ")[0]] = ret
        except Exception as exc:
            import traceback
            check(f"{name} (driver crash)", False, traceback.format_exc()[-400:])
    n_ok = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n===== 汇总：{n_ok}/{len(RESULTS)} PASS =====")
    for label, ok, detail in RESULTS:
        if not ok:
            print(f"  FAIL {label} | {detail}")
    sys.exit(0 if n_ok == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
