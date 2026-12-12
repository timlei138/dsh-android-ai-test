# -*- coding: utf-8 -*-
"""`common.steps_hint`（start 返回的 last_steps）—— 清单 #10。

- 给全部步骤，不再只给前 8 步；
- 每步带 why；
- 读得回 export_steps 用 JSON 引号写的 why（含冒号、引号）；
- 上次 verdict 不是 PASS 时明确警告「不要照走」，且 trusted=False。
"""
import io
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

PKG = "com.zui.calendar"
STEM = f"{PKG}_新建课程表_176"
FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


def _yaml(verdict: str, n: int, why_fn=lambda i: f"步骤{i}") -> str:
    import json
    lines = [f"case: {STEM}", "source_run: r", "last_run: 2026-12-12 10:00:00",
             f"verdict: {verdict}", f"step_count: {n}",
             "start_from: activity=A", "steps:"]
    for i in range(1, n + 1):
        lines += [f"  - n: {i}", f"    why: {json.dumps(why_fn(i), ensure_ascii=False)}",
                  f"    via: rid=r{i}", f"    expect: activity=P{i}"]
    return "\n".join(lines) + "\n"


def _with_file(text: str):
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / PKG).mkdir()
    (root / PKG / f"{STEM}.md").write_text(f"# {STEM}\n预期结果：\n1. x\n", encoding="utf-8")
    (root / PKG / f"{STEM}_steps.yaml").write_text(text, encoding="utf-8")
    saved = common.CASES_DIR
    common.CASES_DIR = root
    return td, saved


def run():
    td, saved = _with_file(_yaml("PASS", 12, lambda i: f"造基线 {i}: 带冒号" if i < 9 else f"点已有事件 {i}"))
    try:
        h = common.steps_hint(PKG, STEM, None)
        check("12 步全部给出（不再截断到 8）", h and len(h["steps"]) == 12 and h["truncated"] is False,
              str(h and len(h["steps"])))
        check("第 9 步（真正的用例步骤）可见", h and h["steps"][8]["via"] == "rid=r9")
        check("每步带 why，含冒号也完整", h and h["steps"][0]["why"] == "造基线 1: 带冒号", str(h and h["steps"][0]))
        check("PASS 路线 trusted=True、无警告前缀", h and h["trusted"] is True and not h["tip"].startswith("⚠"))
    finally:
        common.CASES_DIR = saved
        td.cleanup()

    td, saved = _with_file(_yaml("FAIL", 3))
    try:
        h = common.steps_hint(PKG, STEM, None)
        check("FAIL 路线 trusted=False", h and h["trusted"] is False and h["verdict"] == "FAIL")
        check("FAIL 路线 tip 明说不是 PASS、不要照着走",
              h and "不是 PASS" in h["tip"] and "不要照着走" in h["tip"], str(h and h["tip"]))
    finally:
        common.CASES_DIR = saved
        td.cleanup()

    # 旧格式（why 未加引号）仍能读
    old = ("case: x\nverdict: PASS\nstep_count: 1\nstart_from: activity=A\nsteps:\n"
           "  - n: 1\n    why: 用例步骤2：点击\n    via: rid=a\n    expect: activity=B\n")
    td, saved = _with_file(old)
    try:
        h = common.steps_hint(PKG, STEM, None)
        check("旧格式（why 无引号）仍可读", h and h["steps"][0]["why"] == "用例步骤2：点击")
    finally:
        common.CASES_DIR = saved
        td.cleanup()


run()
print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
