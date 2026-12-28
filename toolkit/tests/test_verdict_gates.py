# -*- coding: utf-8 -*-
"""判定一次定案：语义闸全部删除后的回归（2026-12-21 用户裁决定稿）。

背景 = 9a074c8 review + #43 事故（2026-12-17）：
  预期要「清除该课表信息」，actual 明写「全页未出现「清除该课表信息」字样，
  实际文案为「删除课程表」」，却以「功能入口存在，仅文案不同」勾 PASS。
用户裁决（2026-12-21）：AI 手上已有 case 预期原文 + 当帧现实，判断本身就够了。
正则词表（否定词/字面量）永远补不完：误拒逼执行者改写 actual 绕闸（恰是三条律
要禁的圆话），漏拦给虚假安全感。故 check 的语义闸（_pass_hard_conflict /
_pass_missing_literal / _PASS_* 正则）全部删除，判定纪律归 SKILL 文字。

本文件钉住两件事：
  ① 语义闸确已删干净（函数/正则不存在，check 不再做语义匹配）；
  ② 结构性约束不受影响：证据绑当帧、连着勾被拒、finish 派生闸照旧。
纯结构回归 + CLI 级 check，不碰真库。
"""
import io
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))

import db as dbm  # noqa: E402
import session as sess  # noqa: E402

CASES = []


def case(name):
    def decorate(fn):
        CASES.append((name, fn))
        return fn
    return decorate


def _tmp_parent() -> str:
    p = ROOT / "storage" / "tmp"
    try:
        p.mkdir(parents=True, exist_ok=True)
        return str(p)
    except OSError:
        return tempfile.gettempdir()


class _Fx:
    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory(dir=_tmp_parent())
        self.root = Path(self._tmp.name)
        self.db = dbm.SessionDB(self.root / "test.db")
        return self

    def __exit__(self, *exc):
        conn = getattr(self.db._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            self.db._local.conn = None
        self._tmp.cleanup()
        return False

    def session(self, text: str) -> int:
        sid = self.db.start_session(title="判定闸", user_input=text,
                                    device="fake", run_id="run-verdict-gate")
        self.db.set_package(sid, "com.zui.calendar")
        return sid

    def frame(self, sid: int, name: str = "step01") -> int:
        step = self.root / "evidence" / str(sid) / name
        step.mkdir(parents=True, exist_ok=True)
        (step / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        rel = f"storage/tmp/{self.root.name}/evidence/{sid}/{name}/shot.png"
        return self.db.log_event(sid, "observe", "observe", "看一眼",
                                 {"package": "com.zui.calendar", "sig": []},
                                 evidence=rel)


TEXT = ("# 测试用例 判定闸回归\n\n## 预期结果\n"
        "1. 页面显示「清除该课表信息」入口\n"
        "2. 页面无「广告」弹窗\n")


def _cli(fx: _Fx, sid: int, *argv: str):
    import os
    import subprocess
    env = dict(os.environ)
    env["ANDROID_TEST_STORAGE"] = str(fx.root)
    env["ANDROID_TEST_RECORD"] = str(fx.root)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("ANDROID_TEST_SESSION_ID", None)
    (fx.root / "current_session").write_text(str(sid), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "session.py"), *argv],
        env=env, capture_output=True, text=True, encoding="utf-8",
        cwd=str(ROOT), timeout=120)


# ─────────────────────────────── ① 语义闸确已删干净
@case("★ 语义闸全部删除：函数与正则都不存在（判定归 AI + SKILL）")
def _():
    for name in ("_pass_hard_conflict", "_pass_missing_literal",
                 "_PASS_CONFLICT_NEG", "_PASS_TOK", "_PASS_NEGW"):
        assert not hasattr(sess, name), f"{name} 应已删除（2026-12-21 裁决）"


@case("★ check 不再做语义匹配：#43 式矛盾文本也能落库（纪律靠 SKILL，不靠正则）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid)
        r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                 "--status", "PASS",
                 "--actual", "全页未出现「清除该课表信息」，实际文案是「删除课程表」",
                 "--fact", "清除该课表信息=清除该课表信息")
        assert r.returncode == 0, \
            f"语义闸已删，不应再拦：{r.stdout[:300]} {r.stderr[:300]}"
        rows = fx.db.findings_of(sid)
        assert len(rows) == 1 and rows[0]["status"] == "PASS", rows


@case("★ 否定式预期合法 PASS 不误拒（旧 _PASS_NEGW 漏词场景，现已无闸）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid)
        r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                 "--status", "PASS", "--actual", "页面未出现「广告」弹窗",
                 "--fact", "广告=广告")
        assert r.returncode == 0, f"{r.stdout[:300]} {r.stderr[:300]}"


# ─────────────────────────────── ② 结构性约束不受影响
@case("★ 连着勾仍被拒：两次 check 之间没有新证据事件")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid)
        r1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "入口存在，文案一致",
                  "--fact", "清除该课表信息=清除该课表信息")
        assert r1.returncode == 0, r1.stdout[:300] + r1.stderr[:300]
        r2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "无广告")
        assert r2.returncode != 0
        assert "连着打勾" in (r2.stdout + r2.stderr), r2.stdout[:300]


@case("★ --actual 仍必填")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid)
        r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                 "--status", "PASS")
        assert r.returncode != 0
        assert "--actual" in (r.stdout + r.stderr), r.stdout[:300]


@case("★ finish 派生闸照旧：有 FAIL finding 却申报 PASS → 拒收")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        ev1 = fx.frame(sid, "step01")
        fx.db.add_finding(sid, "FAIL", expect="预期1 页面显示「清除该课表信息」入口",
                          actual="实际文案是「删除课程表」", event_ids=[ev1],
                          expect_id=1, expect_label="1")
        ev2 = fx.frame(sid, "step02")
        fx.db.add_finding(sid, "PASS", expect="预期2 页面无「广告」弹窗",
                          actual="页面未出现「广告」弹窗", event_ids=[ev2],
                          expect_id=2, expect_label="2")
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "全部通过")
        assert r.returncode != 0, "派生闸应拦矛盾的整条申报"
        assert "不一致" in (r.stdout + r.stderr), r.stdout[:400]


def main() -> int:
    failed = []
    for name, fn in CASES:
        try:
            fn()
            print(f"ok   {name}")
        except Exception as exc:  # noqa: BLE001
            failed.append(name)
            print(f"FAIL {name}: {exc}")
    print(f"{len(CASES) - len(failed)}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
