# -*- coding: utf-8 -*-
"""`session.py list --limit/--status/--title-contains` 与 `session.py stats`（清单 #36）。

persona 的统计表原来写的是 `db.session_stats()` 这类 Python 方法，主 Agent 没有对应
命令可跑；`list` 又只返回最近 20 条，「某条用例跑过几次」在 20 条之外就查不到。
真 CLI + 临时库。
"""
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

TMP = Path(tempfile.mkdtemp(prefix="stats_cli_"))
os.environ["ANDROID_TEST_STORAGE"] = str(TMP)
import db as dbm  # noqa: E402
from common import ensure_utf8_stdio  # noqa: E402

ensure_utf8_stdio()  # GBK 控制台单独运行时，下面的 emoji 才不会 UnicodeEncodeError

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


d = dbm.SessionDB(TMP / "test.db")
# 30 条：25 条 PASS（标题 case_N），3 条 FAIL，2 条 BLOCKED；最早那条 FAIL 在 20 条窗口之外
ids = []
for i in range(30):
    sid = d.start_session(f"case_{i}", "x", device="SN")
    st = "FAIL" if i in (0, 5, 6) else "BLOCKED" if i in (1, 2) else "PASS"
    c = d._conn()
    c.execute("UPDATE sessions SET status=? WHERE id=?", (st, sid))
    c.commit()
    ids.append(sid)


def cli(*argv):
    env = dict(os.environ)
    env["ANDROID_TEST_STORAGE"] = str(TMP)
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "session.py"), *argv],
                       capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(ROOT))
    return r.returncode, r.stdout, r.stderr


rc, out, err = cli("list")
check("list 默认 20 条（行为不变）", rc == 0 and len(json.loads(out)) == 20, err[-300:])
rc, out, err = cli("list", "--limit", "0")
check("list --limit 0 = 全部 30 条", rc == 0 and len(json.loads(out)) == 30, err[-300:])
rc, out, err = cli("list", "--status", "FAIL")
rows = json.loads(out)
check("--status FAIL 在全量里筛：能看到 20 条窗口之外的那条", rc == 0 and len(rows) == 3, str([r["title"] for r in rows]))
rc, out, err = cli("list", "--title-contains", "case_0")
check("--title-contains 在全量里筛", rc == 0 and [r["title"] for r in json.loads(out)] == ["case_0"], out[:200])
rc, out, err = cli("list", "--title-contains", "case_")
check("P3 过滤结果 >20 条且没传 --limit：全部 30 条返回，不截断",
      rc == 0 and len(json.loads(out)) == 30, out[:100] + err[-200:])
rc, out, err = cli("list", "--status", "PASS")
check("P3 --status PASS（25 条 >20）没传 --limit：全部返回",
      rc == 0 and len(json.loads(out)) == 25, err[-200:])
rc, out, err = cli("list", "--title-contains", "case_", "--limit", "5")
check("P3 显式 --limit 5：过滤后按它截断", rc == 0 and len(json.loads(out)) == 5, err[-200:])
rc, out, err = cli("stats")
j = json.loads(out)
st = j.get("session_stats", {})
check("stats 给出总体统计 + 截止时间 + 库路径",
      rc == 0 and st.get("total") == 30 and st.get("pass_n") == 25 and st.get("fail_n") == 3
      and st.get("blocked_n") == 2 and j.get("as_of") and j.get("db"), out[:300])
rc, out, err = cli("stats", "--flaky")
check("stats --flaky 返回 flaky_expects", rc == 0 and "flaky_expects" in json.loads(out), err[-300:])
rc, out, err = cli("stats", "--efficiency", str(ids[3]))
check("stats --efficiency <sid> 返回开销", rc == 0 and "act" in json.loads(out).get("efficiency", {}), out[:300] + err[-200:])

print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
