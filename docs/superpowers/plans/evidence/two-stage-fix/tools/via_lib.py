# -*- coding: utf-8 -*-
"""Via 独立验收 —— CLI 场景公共件。

代码被测体：git worktree 快照 D:/dsh/tmp-via-ae2f2c（HEAD ae2fd2c，detached）
临时库：ANDROID_TEST_STORAGE=D:/dsh/tmp-via-store（绝不写 toolkit/storage）
证据根：docs/superpowers/plans/evidence/two-stage-fix/

脚手架说明：`frame()` 用 db.log_event 造带证据的观察事件（与 toolkit 官方
回归 test_facts_judge.py 的 _Fx.frame 同一手法），只服务于场景铺垫；
被验行为（facts/check/finish/判定段闸门）全部走真实 CLI。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

SNAP = Path("D:/dsh/tmp-via-ae2f2c/toolkit")
STORE = Path("D:/dsh/tmp-via-store")
EVID = Path("D:/dsh/share_v2/docs/superpowers/plans/evidence/two-stage-fix")

os.environ["ANDROID_TEST_STORAGE"] = str(STORE)
os.environ["ANDROID_TEST_RECORD"] = str(STORE)
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ.pop("ANDROID_TEST_SESSION_ID", None)
sys.path.insert(0, str(SNAP / "tools"))
sys.path.insert(0, str(Path(__file__).parent))

CASE_A = ("# 两段式验收场景A\n\n## 预期结果\n"
          "1. 页面显示「清除该课表信息」入口\n"
          "2. 页面无「广告」弹窗\n")


def _env():
    e = dict(os.environ)
    e["ANDROID_TEST_STORAGE"] = str(STORE)
    e["ANDROID_TEST_RECORD"] = str(STORE)
    e["PYTHONIOENCODING"] = "utf-8"
    e.pop("ANDROID_TEST_SESSION_ID", None)
    return e


def cli(*argv, timeout=120):
    """跑一条快照 CLI，返回 {rc, j(解析出的 JSON), out}。"""
    argv = [a for a in argv if a is not None]
    r = subprocess.run([sys.executable, str(SNAP / "tools" / "session.py"), *argv],
                       capture_output=True, text=True, encoding="utf-8",
                       env=_env(), cwd=str(SNAP), timeout=timeout)
    txt = (r.stdout or "").strip()
    # start 会打多行 JSON（record_dir → sid/handle/owner_token → 大对象），
    # 全部收集后按顺序合并：后面的键覆盖前面的，sid/handle/ok 都能拿到。
    j = {}
    try:
        v = json.loads(txt)
        if isinstance(v, dict):
            j = v
    except Exception:
        for line in txt.splitlines():
            try:
                v = json.loads(line)
                if isinstance(v, dict):
                    j.update(v)
            except Exception:
                pass
    return {"rc": r.returncode, "j": j,
            "out": txt + (("\n[stderr] " + r.stderr.strip()) if r.stderr.strip() else "")}


def frame(sid, name="step01"):
    """脚手架：造一条带证据的观察事件（绝对路径证据，不碰快照树）。"""
    import db as dbm
    d = STORE / "evidence" / str(sid) / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    db_ = dbm.SessionDB()
    return db_.log_event(sid, "observe", "observe", "验收脚手架帧 " + name,
                         {"package": "com.example.via"}, evidence=str(d / "shot.png"))


def kill_running():
    """作废临时库里所有 RUNNING 会话（脚本断点残留自动清理）。"""
    for row in q("SELECT id FROM sessions WHERE status='running'"):
        cli("abandon", "--id", str(row["id"]),
            "--reason", "验收脚手架自动清理：上一轮断点残留")


def start_case(title, text, device="VIAFAKE"):
    """CLI 开一个会话（自定义用例文本走 --input @file）。返回 (sid, handle)。"""
    f = STORE / "casefiles" / (title + ".md")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    r = cli("start", "--title", title, "--input", "@" + str(f),
            "--package", "com.example.via", "--device", device, "--no-restart")
    j = r["j"]
    sid = j.get("sid") or j.get("session_id")
    return sid, j.get("handle"), r


def start_case_plain(title, device="VIAFAKE"):
    """无清单会话（--input 一个无预期结果的文本），铺执行段对照用。"""
    f = STORE / "casefiles" / (title + ".md")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("# %s\n\n## 步骤\n1. 打开页面看看\n" % title, encoding="utf-8")
    r = cli("start", "--title", title, "--input", "@" + str(f),
            "--package", "com.example.via", "--device", device, "--no-restart")
    j = r["j"]
    sid = j.get("sid") or j.get("session_id")
    return sid, j.get("handle"), r


def q(sql, *args):
    """只读查临时库。"""
    import sqlite3
    conn = sqlite3.connect(STORE / "test.db")
    conn.row_factory = sqlite3.Row
    try:
        return [dict(x) for x in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


class Log:
    def __init__(self, ac):
        self.p = EVID / ac / "cli-log.txt"
        self.p.parent.mkdir(parents=True, exist_ok=True)
        with open(self.p, "a", encoding="utf-8") as f:
            f.write("\n===== %s =====\n" % (__import__("datetime").datetime.now()))

    def step(self, no, title, r, keys=(), checks=None):
        """记一步：命令、rc、关键键、检查结论。checks: [(名, 期望, 实际, ok)]"""
        with open(self.p, "a", encoding="utf-8") as f:
            f.write("\n--- 步骤%s %s\n" % (no, title))
            if isinstance(r, dict):
                f.write("rc=%s\n" % r.get("rc"))
                j = r.get("j") or {}
                if keys:
                    f.write("key: " + json.dumps(
                        {k: j.get(k) for k in keys}, ensure_ascii=False) + "\n")
                f.write("json: " + json.dumps(j, ensure_ascii=False)[:1600] + "\n")
            else:
                f.write(str(r) + "\n")
            if checks:
                for name, exp, act, ok in checks:
                    f.write("  [%s] %s: 期望=%r 实际=%r\n" % (
                        "PASS" if ok else "FAIL", name, exp, act))
        return r
