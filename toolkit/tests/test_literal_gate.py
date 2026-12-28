# -*- coding: utf-8 -*-
"""具体值闸门 + 核查挂回原记录（2026-12-28）。

① 预期里写死的具体值（范围 / 数量 / 上下限 / 引号文案）由工具提取；
   `check --status PASS` 必须逐个 `--fact "<具体值>=<实测值>"`，对不上或没报就拒收 PASS。
   起因：#87 预期 4 写「1～24 周，根据课程表周数」，执行者看到 1～20 就自己解释成
   「自适应」判了 PASS —— 文档规则管不住，只能由工具比值。
② `--diag` 核查会话标题以「核查 #<原会话号>」开头时，`reviews_index` / `report`
   把它挂到原记录下，测试人员回看原记录时看得到。
"""
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import common  # noqa: E402
import db as dbm  # noqa: E402

FAILS = []
CASE = """# 课程周数
预期结果：
1. 弹出多选弹框，顶部有3个单选；下面为1～24周多选，根据课程表周数；点击"确定"关闭
2. 弹框关闭
"""


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


def test_extract_and_match():
    lits = common.expect_literals("下面为1～24周多选，顶部有3个单选，最多20字符；点击“确定”，8:00-8:50，2026-12-28，第1节")
    raws = [l["raw"] for l in lits]
    check("提取范围 / 数量 / 上限 / 引号文案", raws == ["1~24", "最多20", "3个", "确定"], str(raws))
    check("时间、日期、「第N节」不当成具体值", all(r not in raws for r in ("00~8", "12~28", "1节")), str(raws))
    check("中文引号写反（”删除“）也认", [l["raw"] for l in common.expect_literals("点击”删除“按钮")] == ["删除"])
    by = {l["raw"]: l for l in lits}
    check("范围：1~24 vs 1~20 → 不符", not common.literal_matches(by["1~24"], "1~20"))
    check("范围：1~24 vs 「1～24周」→ 符合（全角半角都认）", common.literal_matches(by["1~24"], "1～24周"))
    check("范围：只看第一个范围，不许后面补一句圆过去",
          not common.literal_matches(by["1~24"], "1~20（设成24周时应为1~24）"))
    check("数量：3个 vs 3 → 符合", common.literal_matches(by["3个"], "3"))
    check("上限：最多20 vs 18 → 不符", not common.literal_matches(by["最多20"], "18"))
    check("文案：确定 vs 「确定按钮」→ 符合", common.literal_matches(by["确定"], "确定按钮"))
    check("文案：确定 vs 完成 → 不符", not common.literal_matches(by["确定"], "完成"))
    extra = {l["raw"]: l for l in common.expect_literals(
        "顶部有3个单选-全部、单选、双选；点击“确定”后toast提示：请选择上课周数")}
    check("提取列举项 / 冒号后的提示文案", "全部/单选/双选" in extra and "请选择上课周数" in extra,
          str(list(extra)))
    check("列举项：全部、单选、双选 → 符合", common.literal_matches(extra["全部/单选/双选"], "全部、单选、双选"))
    check("列举项：全部、单周、双周 → 不符",
          not common.literal_matches(extra["全部/单选/双选"], "全部、单周、双周"))
    check("路径 storage/tmp 不当列举项",
          not [l for l in common.expect_literals("文件在storage/tmp下") if l["kind"] == "list"])
    try:
        common.parse_facts(["没有等号"])
        bad = False
    except ValueError:
        bad = True
    check("--fact 没有等号 → 报格式错", bad)


class _Fx:
    def __enter__(self):
        parent = ROOT / "storage" / "tmp"
        parent.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=str(parent))
        self.root = Path(self._tmp.name)
        self.db = dbm.SessionDB(self.root / "test.db")
        self.env = dict(os.environ, ANDROID_TEST_STORAGE=str(self.root), ANDROID_TEST_RECORD=str(self.root))
        self.env.pop("ANDROID_TEST_SESSION_ID", None)
        return self

    def __exit__(self, *exc):
        conn = getattr(self.db._local, "conn", None)
        if conn is not None:
            conn.close()
            self.db._local.conn = None
        self._tmp.cleanup()
        return False

    def frame(self, sid, name):
        step = self.root / "evidence" / str(sid) / name
        step.mkdir(parents=True, exist_ok=True)
        (step / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        rel = f"storage/tmp/{self.root.name}/evidence/{sid}/{name}/shot.png"
        self.db.log_event(sid, "observe", "observe", "看一眼", {"sig": []}, evidence=rel)

    def run(self, *argv):
        p = subprocess.run([sys.executable, str(ROOT / "tools" / "session.py"), *argv],
                           capture_output=True, text=True, encoding="utf-8", env=self.env, cwd=str(ROOT))
        return p.returncode, (p.stdout or "") + (p.stderr or "")


def test_check_gate_cli():
    with _Fx() as fx:
        sid = fx.db.start_session(title="课程周数", user_input=CASE, device="fake", run_id="run-gate")
        (fx.root / "current_session").write_text(str(sid), encoding="utf-8")
        import session as sess
        items = sess._checklist(fx.db, sid)
        check("清单每条带 literals（start 返回 expect_items 的来源）",
              items and items[0]["literals"] == ["1~24", "3个", "确定"], str(items[:1]))
        fx.frame(sid, "s1")
        rc, out = fx.run("check", "--status", "PASS", "--expect-id", "1", "--actual", "看到了")
        check("PASS 不报具体值 → 拒收", rc != 0 and "不能判 PASS" in out and "1~24：没报实测值" in out, out[-400:])
        rc, out = fx.run("check", "--status", "PASS", "--expect-id", "1", "--actual", "1~20，自适应",
                         "--fact", "1~24=1~20", "--fact", "3个=3", "--fact", "确定=确定")
        check("PASS 但 1~24 实测 1~20 → 拒收", rc != 0 and "预期写的是 1~24，实测是 1~20" in out, out[-400:])
        rc, out = fx.run("check", "--status", "PASS", "--expect-id", "1", "--actual", "x", "--fact", "5周=5周")
        check("--fact 写了预期里没有的值 → 报错并列出该报的值", rc != 0 and "不是第 1 条预期里的具体值" in out, out[-400:])
        rc, out = fx.run("check", "--status", "FAIL", "--expect-id", "1", "--actual", "只有1~20周",
                         "--fact", "1～24=1~20")
        check("FAIL 照收（对不上本来就该 FAIL）", rc == 0, out[-400:])
        f = [x for x in fx.db.findings_of(sid) if x.get("expect_id") == 1]
        check("finding note 留下具体值比对",
              f and "【具体值】预期写的是 1~24，实测是 1~20（不符）" in (f[0].get("note") or ""), str(f))
        fx.frame(sid, "s2")
        rc, out = fx.run("check", "--status", "PASS", "--expect-id", "2", "--actual", "关了")
        check("没有具体值的预期，PASS 不需要 --fact", rc == 0, out[-400:])


def test_reviews_linked():
    with _Fx() as fx:
        a = fx.db.start_session(title="原用例", user_input=CASE, device="fake", run_id="run-a")
        fx.db.start_session(title=f"核查 #{a}：周数置灰条件", user_input="核查", device="fake", run_id="run-r", kind="diag")
        fx.db.start_session(title=f"核查 #{a}0：别的会话", user_input="核查", device="fake", run_id="run-x", kind="diag")
        fx.db.start_session(title=f"核查 #{a}：但不是 diag", user_input="x", device="fake", run_id="run-t")
        idx = fx.db.reviews_index()
        check("「核查 #N」的 diag 会话挂到 N 下", [r["title"] for r in idx.get(a, [])] == [f"核查 #{a}：周数置灰条件"], str(idx))
        check("#N0 不会误挂到 #N", f"核查 #{a}0：别的会话" not in [r["title"] for r in idx.get(a, [])])
        rc, out = fx.run("report", "--id", str(a))
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
        rv = (data.get("session") or {}).get("reviews") or []
        check("report --id 带上核查", rc == 0 and len(rv) == 1 and rv[0]["title"].startswith(f"核查 #{a}"), out[-400:])


if __name__ == "__main__":
    test_extract_and_match()
    test_check_gate_cli()
    test_reviews_linked()
    print("\n" + ("全部通过" if not FAILS else f"{len(FAILS)} 项失败：{FAILS}"))
    sys.exit(1 if FAILS else 0)
