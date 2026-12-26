"""队列脚本单测：build/next/mark/verify/devices + 真 PASS 保护。

跑法：python tests/test_queue.py（或 tests/run_all.py 自动收录）。
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import case_queue as qmod  # noqa: E402


class TestQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.serial = "TESTSN"
        qmod.QUEUE_DIR = self.root / "queue"
        qmod.QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        qmod.DB = self.root / "test.db"
        # 预建带 sessions 表的库，让 mark done 的 verify 走「会话号不在库中」路径
        con = sqlite3.connect(qmod.DB)
        con.execute("CREATE TABLE sessions (id INTEGER, device TEXT, title TEXT, status TEXT)")
        con.commit()
        con.close()
        self.cases_dir = self.root / "assets" / "cases" / "com.demo"
        self.cases_dir.mkdir(parents=True)
        (self.cases_dir / "com.demo_标题_89.md").write_text("x", encoding="utf-8")
        (self.cases_dir / "com.demo_备注_92.md").write_text("x", encoding="utf-8")
        qmod._TOOLKIT = self.root

    def _run(self, *args):
        code = ("import sys;from pathlib import Path;"
                "sys.path.insert(0,%r);"
                "import case_queue as q;"
                "q.QUEUE_DIR=Path(%r);q.DB=Path(%r);q._TOOLKIT=Path(%r);"
                "sys.argv=%r;raise SystemExit(q.main())" % (
                    str(ROOT / "tools"), str(qmod.QUEUE_DIR), str(qmod.DB),
                    str(self.root), ["queue", *args]))
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise AssertionError(f"cmd={args} rc={r.returncode}\nSTDERR={r.stderr}\nSTDOUT={r.stdout}")
        return r

    def _run_raw(self, *args):
        """同 _run，但不因 rc!=0 抛错 —— 负向用例要看 rc 和输出原文。"""
        code = ("import sys;from pathlib import Path;"
                "sys.path.insert(0,%r);"
                "import case_queue as q;"
                "q.QUEUE_DIR=Path(%r);q.DB=Path(%r);q._TOOLKIT=Path(%r);"
                "sys.argv=%r;raise SystemExit(q.main())" % (
                    str(ROOT / "tools"), str(qmod.QUEUE_DIR), str(qmod.DB),
                    str(self.root), ["queue", *args]))
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def test_build_next_mark(self):
        r = self._run("build", "--serial", self.serial, "--pkg", "com.demo",
                      "--cases", "89,92")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = qmod._read_rows(self.serial)
        self.assertEqual([x[0] for x in rows], ["todo", "todo"])
        n = json.loads(self._run("next", "--serial", self.serial).stdout)
        self.assertEqual(n["next"]["id"], "89")
        self.assertEqual(n["todo"], 2)
        self._run("mark", "--serial", self.serial, "89", "doing")
        n = json.loads(self._run("next", "--serial", self.serial).stdout)
        self.assertEqual(n["next"]["id"], "92")
        self.assertEqual(n["doing"], 1)

    def test_mark_done_requires_real_session(self):
        """真 PASS：done 行必须带真实会话号。mark 现场核库（A3，2026-12-24）：
        不存在的会话号当场拒绝；--override 留痕后落行，verify 仍报 mismatch。"""
        self._run("build", "--serial", self.serial, "--pkg", "com.demo",
                  "--cases", "89")
        self._run("mark", "--serial", self.serial, "89", "doing")
        r = self._run_raw("mark", "--serial", self.serial, "89", "done",
                          "PASS", "#999")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("不在库里", r.stdout)
        r2 = self._run_raw("mark", "--serial", self.serial, "89", "done",
                           "PASS", "#999",
                           "--override", "watchdog收成ERROR，以findings为准")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        rows = qmod._read_rows(self.serial)
        self.assertIn("override:", rows[0][-1])
        v = json.loads(self._run("verify", "--serial", self.serial).stdout)
        self.assertIn("会话号不在库中", v["mismatch"][0]["why"])

    def test_verify_device_mismatch(self):
        """mark 当场核设备归属：≠ 直接拒绝；--override 留痕后 verify 仍报 ≠。"""
        con = sqlite3.connect(qmod.DB)
        con.execute("INSERT INTO sessions VALUES (1, 'OTHER', 'x', 'PASS')")
        con.commit()
        con.close()
        self._run("build", "--serial", self.serial, "--pkg", "com.demo",
                  "--cases", "89")
        self._run("mark", "--serial", self.serial, "89", "doing")
        r = self._run_raw("mark", "--serial", self.serial, "89", "done",
                          "PASS", "#1")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("≠", r.stdout)
        self._run_raw("mark", "--serial", self.serial, "89", "done", "PASS",
                      "#1", "--override", "有意改派")
        v = json.loads(self._run("verify", "--serial", self.serial).stdout)
        self.assertIn("≠", v["mismatch"][0]["why"])

    def _verify_with_session(self, db_status, queue_status, sid=1, override=None):
        con = sqlite3.connect(qmod.DB)
        con.execute("INSERT INTO sessions VALUES (?, ?, 'x', ?)", (sid, self.serial, db_status))
        con.commit()
        con.close()
        self._run("build", "--serial", self.serial, "--pkg", "com.demo", "--cases", "89")
        self._run("mark", "--serial", self.serial, "89", "doing")
        args = ["mark", "--serial", self.serial, "89", "done",
                queue_status, f"#{sid}"]
        # 先跑一次不带 --override 的：拿 mark 当场拒绝的证据（rc=1）。
        rej = self._run_raw(*args)
        if override:
            args += ["--override", override]
            self._run_raw(*args)
        v = json.loads(self._run("verify", "--serial", self.serial).stdout)
        return rej, v

    def test_verify_status_match(self):
        """#39：队列结论与 sessions.status 一致 → 无 mismatch（大小写不敏感）。"""
        r, v = self._verify_with_session("PASS", "pass")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(v["mismatch"], [])
        self.assertEqual(v["checked"], 1)

    def test_verify_status_mismatch(self):
        """#39：库里是 FAIL，队列却标 PASS —— mark 当场拒，override 后 verify 报。"""
        r, v = self._verify_with_session("FAIL", "PASS", override="有意")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("结论不一致", r.stdout)
        self.assertEqual(len(v["mismatch"]), 1)
        self.assertIn("结论不一致", v["mismatch"][0]["why"])
        self.assertIn("FAIL", v["mismatch"][0]["why"])

    def test_verify_default_unknown_status_mismatch(self):
        """#39：mark done 不带结论（默认 UNKNOWN）与库里的 PASS 不一致 ——
        mark 当场拒（UNKNOWN ≠ PASS），override 后 verify 仍报。"""
        r, v = self._verify_with_session("PASS", "UNKNOWN", override="补记")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(len(v["mismatch"]), 1)

    def test_verify_no_status_column(self):
        """#39：库里没有 status 列 —— mark 跳过结论核对不崩（容错），
        verify 如实报无法核对，不静默放过。"""
        con = sqlite3.connect(qmod.DB)
        con.execute("DROP TABLE sessions")
        con.execute("CREATE TABLE sessions (id INTEGER, device TEXT, title TEXT)")
        con.execute("INSERT INTO sessions VALUES (1, ?, 'x')", (self.serial,))
        con.commit()
        con.close()
        self._run("build", "--serial", self.serial, "--pkg", "com.demo", "--cases", "89")
        self._run("mark", "--serial", self.serial, "89", "doing")
        r = self._run_raw("mark", "--serial", self.serial, "89", "done",
                          "PASS", "#1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        v = json.loads(self._run("verify", "--serial", self.serial).stdout)
        self.assertIn("无法核对结论", v["mismatch"][0]["why"])

    def test_devices_count(self):
        self._run("build", "--serial", self.serial, "--pkg", "com.demo",
                  "--cases", "89,92")
        d = json.loads(self._run("devices").stdout)
        mine = next(x for x in d["queues"] if x["serial"] == self.serial)
        self.assertEqual(mine["todo"], 2)

    def test_next_hint_says_end_turn_after_dispatch(self):
        """#38：hint 原来写「不要结束回合」，与 persona「派完必须结束回合」相反，模型会空转查询。"""
        self._run("build", "--serial", self.serial, "--pkg", "com.demo", "--cases", "89")
        hint = json.loads(self._run("next", "--serial", self.serial).stdout)["hint"]
        self.assertNotIn("不要结束回合", hint)
        self.assertIn("派发之后结束本回合", hint)
        self.assertIn("不要轮询", hint)

    def test_write_is_atomic_no_tmp_left(self):
        """#31：队列写盘走 tmp + replace，正常写完不留 .tmp。"""
        self._run("build", "--serial", self.serial, "--pkg", "com.demo", "--cases", "89,92")
        self._run("mark", "--serial", self.serial, "89", "doing")
        left = [p.name for p in qmod.QUEUE_DIR.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
