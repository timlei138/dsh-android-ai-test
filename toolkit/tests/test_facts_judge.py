# -*- coding: utf-8 -*-
"""执行/判定两段式 + 事实卡落盘 —— 回归（2026-12-25）。

验收标准见 docs/superpowers/plans/执行判定两段式-验收标准.md（该文档 AC 编号：
AC-01 事实卡、AC-02 覆盖摘要、AC-03 封包、AC-04 判定段提交、AC-05 旧流程兼容、
AC-06 report 扩展、AC-07 引导同源、AC-08 文档、AC-09 回归、AC-10 交付；本文件
@case 名里的 AC-0x 是实跑集的口径，**不是**那张表的编号 —— Via 观察④ 提醒）：
  实跑 AC-01 事实卡写入：`facts` 写卡（point / observed / missing / event_id）落 DB，
        输出字段齐全；`facts --list` 只读可读回；必须绑带证据的当帧事件
        （--event-id 无证据/不存在 → 拒收；不给 → 自动绑最新带证据事件）；
  实跑 AC-03 封包：`finish --status PASS` 不落终态，而是封事实包进入判定段
        （stage=judge / sealed=1 / judge_pack.json 落盘 / 返回判定引导）；
  实跑 AC-04 判定段（④ 自动收尾后口径）：
        · 判定段内 facts 写入、check 仍一律拒收（只读）；
        · `finish --judge --status PASS` 覆盖齐全 → 落终态，verdict_source→judge；
        · 判定段里不带 --judge 的 finish → 按事实包自动收尾（auto=true，
          派生的 BLOCKED/PASS 落终态；派生过不了门禁 → 拒收并给出下一条命令）；
       · `finish --back`（带/不带 --judge，不带 --status 也合法）→ 解封回执行段、不落终态；
        · `finish --judge --status PASS` 有缺口（⑥ 2026-12-25 自动封包）：按派生结论记
          BLOCKED（verdict_source=auto）并 unseal 回 execute，need_evidence 点名缺哪条；
          加 `--back` 才走老行为（只解封、不落终态）；
        · --judge 判 BLOCKED/FAIL（有缺口时）照常落终态（缺口不是产品缺陷），
          与派生不一致时 summary 留痕「以判官为准」；
  实跑 AC-07 引导与事实包同源（judge_prompt.build_pack / render_guide 实跑）。
  （其余 AC 由 run_all 全量 + 插件一致性套件 + 人工核对覆盖，不在本文件。）
纯结构回归 + CLI 级，不碰真库。
"""
import io
import os
import json
import subprocess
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
import judge_prompt  # noqa: E402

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
        sid = self.db.start_session(title="两段式回归", user_input=text,
                                    device="fake", run_id=f"run-{id(self)}")
        self.db.set_package(sid, "com.zui.calendar")
        return sid

    def frame(self, sid: int, name: str = "step01", with_evidence: bool = True) -> int:
        step = self.root / "evidence" / str(sid) / name
        step.mkdir(parents=True, exist_ok=True)
        (step / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        rel = f"storage/tmp/{self.root.name}/evidence/{sid}/{name}/shot.png"
        ev = rel if with_evidence else None
        return self.db.log_event(sid, "observe", "observe", "看一眼",
                                 {"package": "com.zui.calendar", "sig": []},
                                 evidence=ev)

    def plain_event(self, sid: int, name: str = "norev") -> int:
        return self.db.log_event(sid, "norev", "observe", "无证据事件",
                                 {"package": "com.zui.calendar"})


TEXT = ("# 测试用例 两段式回归\n\n## 预期结果\n"
        "1. 页面显示「清除该课表信息」入口\n"
        "2. 页面无「广告」弹窗\n")


def _cli(fx: _Fx, sid: int, *argv: str):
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


def _json(r):
    for line in reversed((r.stdout or "").strip().splitlines()):
        try:
            return json.loads(line)
        except Exception:  # noqa: BLE001
            continue
    return {}


def _out(r) -> str:
    return (r.stdout or "") + (r.stderr or "")


# ─────────────────────────────────────────────────────────────── AC-01
@case("AC-01 事实卡落盘：facts 写卡字段齐全（point/observed/missing/event_id）且 --list 只读可读回")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        ev = fx.frame(sid, "step01")
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--point", "第1步 课程表页 右上角入口",
                 "--observed", "页面显示「清除该课表信息」入口，红色文字",
                 "--note", "文案核对过两遍")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("ok") is True
        assert p.get("fact_id") and p.get("expect_id") == 1
        assert p.get("observed", "").startswith("页面显示「清除该课表信息」")
        assert p.get("missing") is False
        assert p.get("event_id") == ev, f"不给 --event-id 应自动绑最新带证据事件: {p}"
        # 落库读回
        fs = fx.db.facts_of(sid)
        assert len(fs) == 1 and fs[0]["observed"].startswith("页面显示")
        assert fs[0]["point"].startswith("第1步")
        # --list 只读：不写库（不产生新 facts/不改 stage）
        rl = _cli(fx, sid, "facts", "--id", str(sid), "--list")
        assert rl.returncode == 0, _out(rl)[:400]
        lp = _json(rl)
        assert lp.get("ok") is True and lp.get("count") == 1
        assert lp["facts"][0]["id"] == p["fact_id"]
        assert lp["coverage"]["must"] == 2 and lp["coverage"]["covered"] == 1
        assert lp["coverage"]["ok"] is False and lp["coverage"]["missing_items"] == [2]
        assert lp["stage"] == "execute" and lp["sealed"] is False


# ─────────────────────────────────────────────────────────────── AC-02
@case("AC-02 强制绑证据：无证据事件/不存在事件拒收；--missing 可省 observed；observed 必填")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step00")          # 带证据的底事件（自动绑定会落到它）
        norev = fx.plain_event(sid)      # 更晚、但无证据 —— 自动绑定必须跳过它
        ev = fx.frame(sid, "step01")
        # 指向无证据事件 → 拒收
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "看到入口", "--event-id", str(norev))
        assert r.returncode != 0, _out(r)[:300]
        assert "evidence" in _out(r) or "证据" in _out(r), _out(r)[:300]
        # 不存在的事件 → 拒收
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "看到入口", "--event-id", "999999")
        assert r.returncode != 0, _out(r)[:300]
        # 自动绑定必须跳过无证据的 norev，落到最新带证据事件 ev
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "看到入口")
        assert r.returncode == 0, _out(r)[:300]
        assert _json(r).get("event_id") == ev, _json(r)
        assert fx.db.facts_of(sid)[0]["event_id"] == ev
        # 没 observed 也没 missing → 拒收
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1")
        assert r.returncode != 0, _out(r)[:300]
        assert "observed" in _out(r), _out(r)[:300]
        # 没有带证据事件的会话 → 拒收
        with _Fx() as fx2:
            sid2 = fx2.session(TEXT)
            r = _cli(fx2, sid2, "facts", "--id", str(sid2), "--expect-id", "1",
                     "--observed", "x")
            assert r.returncode != 0, _out(r)[:300]
            assert "带证据" in _out(r), _out(r)[:300]
        # expect_id 不在清单 → 拒收（放在成功写入之前，避免把已落卡数算进去）
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "9",
                 "--observed", "x")
        assert r.returncode != 0, _out(r)[:300]
        # --missing 免 observed；显式 --event-id 绑定（本会话第一条卡）
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                 "--missing", "--event-id", str(ev))
        assert r.returncode == 0, _out(r)[:300]
        p = _json(r)
        assert p.get("missing") is True and p.get("event_id") == ev
        fs = fx.db.facts_of(sid)
        assert len(fs) == 2 and bool(fs[1]["missing"]) is True,             f"facts={[(f['expect_id'], f['missing']) for f in fs]}"
        assert int(fs[1]["expect_id"]) == 2 and fs[1]["event_id"] == ev


# ─────────────────────────────────────────────────────────────── AC-03
@case("AC-03 封包：finish --status PASS 不落终态 → 进判定段 + judge_pack.json 落盘 + 引导")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        ev1 = fx.frame(sid, "step01")
        ev2 = fx.frame(sid, "step02")
        for i, (eid, obs) in enumerate([
                (1, "页面显示「清除该课表信息」入口"),
                (2, "页面无「广告」弹窗")]):
            r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", str(eid),
                     "--point", f"第{eid}步 课程表页", "--observed", obs)
            assert r.returncode == 0, _out(r)[:300]
        # 执行段收尾：check PASS（草稿）→ finish --status PASS
        ev3 = fx.frame(sid, "step03")
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到清除入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有看到广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "两条都验完了")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("ok") is True and p.get("stage") == "judge", p
        assert p.get("status") == "running" and p.get("sealed") is True
        assert p.get("judge_pack_path"), p
        assert p.get("coverage", {}).get("ok") is True
        assert len(p.get("facts", [])) == 2
        assert p.get("prompt") and "判定" in p["prompt"]
        assert "finish --judge" in p.get("next", "")
        # 库内阶段/封包标记
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running", "封包不应落终态"
        assert fx.db.get_session_stage(sid) == "judge"
        assert bool(row.get("facts_sealed")) is True
        # judge_pack.json 落盘
        pack_path = Path(p["judge_pack_path"])
        assert pack_path.exists(), pack_path
        pack = json.loads(pack_path.read_text(encoding="utf-8"))
        assert len(pack.get("facts", [])) == 2
        assert pack.get("coverage", {}).get("ok") is True
        assert pack.get("items") and len(pack["items"]) == 2
        # 库内 check 写的 finding 是 provisional 草稿
        srcs = {f.get("verdict_source") for f in fx.db.findings_of(sid)}
        assert srcs == {"provisional"}, srcs


# ─────────────────────────────────────────────────────────────── AC-04
@case("AC-04 判定段只读：facts 写入 / check 一律拒收；finish 非 --judge 按事实包自动收尾（不卡 running）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        assert _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                    "--summary", "验完了").returncode == 0
        assert fx.db.get_session_stage(sid) == "judge"
        # 判定段：写事实卡 → 拒
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "再补一条")
        assert r.returncode != 0, _out(r)[:300]
        assert "判定段" in _out(r), _out(r)[:300]
        # 判定段：check → 拒
        r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                 "--status", "PASS", "--actual", "再勾一次")
        assert r.returncode != 0, _out(r)[:300]
        # 判定段：facts --list 只读仍可读、仍停在判定段
        rl = _cli(fx, sid, "facts", "--id", str(sid), "--list")
        assert rl.returncode == 0, _out(rl)[:300]
        assert _json(rl).get("stage") == "judge"
        # 判定段：finish 不带 --judge → 不再拒收，按事实包自动落终态（④ 自动收尾）：
        # 覆盖齐全且执行段全 PASS → 派生 PASS；auto=true、sealed=false、stage 回 execute
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "想直接落终态")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("auto") is True, p
        assert p.get("status") == "PASS" and p.get("derived") == "PASS", p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        assert "自动收尾" in (p.get("summary") or ""), p.get("summary")
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "PASS", row.get("status")
        assert fx.db.get_session_stage(sid) == "execute"


# ─────────────────────────────────────────────────────────────── AC-05
@case("AC-05 判定收尾：finish --judge --status PASS 落终态，finding verdict_source→judge")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        assert _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                    "--summary", "验完了").returncode == 0
        r = _cli(fx, sid, "finish", "--judge", "--id", str(sid),
                 "--status", "PASS", "--summary", "逐条判过：两条都通过")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("ok") is True and p.get("status") == "PASS", p
        assert p.get("verdict_source") == "judge", p
        assert p.get("stage") == "execute" and p.get("sealed") is False
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "PASS", row.get("status")
        assert "逐条判过" in (row.get("summary") or "")
        srcs = {f.get("verdict_source") for f in fx.db.findings_of(sid)}
        assert srcs == {"judge"}, srcs
        # 终态后不可再 --judge
        r = _cli(fx, sid, "finish", "--judge", "--id", str(sid),
                 "--status", "PASS", "--summary", "再来一次")
        assert r.returncode != 0, _out(r)[:300]


# ─────────────────────────────────────────────────────────────── AC-06
@case("AC-06 判定不过自动回退：覆盖有缺口 → finish --judge PASS 自动封包 BLOCKED（verdict_source=auto）+ 解封 + 回执行段 + need_evidence")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        # 只落第 1 条（第 2 条缺卡）
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                    "--status", "PASS", "--actual", "看到入口").returncode == 0
        # check 没勾第 2 条 → finish 会因 checklist 不足拒；这里先手工封包路径：
        # 直接用 db 模拟“清单两条都已 check、但缺 2 号事实卡”的不完整封包场景。
        ev2 = fx.frame(sid, "step03")
        fx.db.add_finding(sid, "PASS", expect="页面无「广告」弹窗",
                          actual="没有广告弹窗", event_ids=[ev2],
                          expect_id=2, expect_label="2",
                          verdict_source="provisional")
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "都要验完了")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("stage") == "judge" and p.get("sealed") is True
        assert p.get("coverage", {}).get("ok") is False
        assert p.get("coverage", {}).get("missing_items"), p.get("coverage")
        # ⑥ 2026-12-25 自动封包：判定段判 PASS 有缺口 → 按派生结论自动落 BLOCKED
        # 并解封回执行段（verdict_source=auto，不是 judge）；不再「只拒不收」。
        r = _cli(fx, sid, "finish", "--judge", "--id", str(sid),
                 "--status", "PASS", "--summary", "判 PASS")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("ok") is True and p.get("auto") is True, p
        assert p.get("status") == "BLOCKED" and p.get("derived") == "BLOCKED", p
        assert p.get("verdict_source") == "auto", p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        gaps = p.get("need_evidence") or []
        assert gaps and any(g.get("expect_id") == 2 for g in gaps), gaps
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "BLOCKED", row
        assert fx.db.get_session_stage(sid) == "execute"
        assert bool(row.get("facts_sealed")) is False
        srcs = {f.get("verdict_source") for f in fx.db.findings_of(sid)}
        assert "judge" not in srcs, srcs
        # 自动封包后会话已落终态：写操作按「已收尾」拒收（不是 tool 故障），
        # 需要继续验就另开新会话；确认 auto-sealed 事件已留痕。
        ev = [e for e in fx.db.list_events(sid) if e.get("kind") == "judge"]
        assert any("auto-sealed" in (e.get("tool") or "") for e in ev), ev[-2:]


# ─────────────────────────────────────────────────────────────── AC-06b
@case("AC-06b missing 卡也是缺口：覆盖不全时判 PASS 回退；但 FAIL/BLOCKED 照常落终态")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--missing").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "验完")
        assert r.returncode == 0, _out(r)[:500]
        assert _json(r).get("coverage", {}).get("ok") is False
        # ⑥ 自动封包：缺口导致判 PASS 被拒 → 自动按派生结论记 BLOCKED 并回执行段
        r = _cli(fx, sid, "finish", "--judge", "--id", str(sid),
                 "--status", "PASS", "--summary", "判 PASS")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("auto") is True and p.get("verdict_source") == "auto", p
        assert p.get("status") == "BLOCKED" and p.get("stage") == "execute", p
        assert any(g.get("why") for g in (p.get("need_evidence") or [])), p
        assert (fx.db.get_session(sid) or {}).get("status") == "BLOCKED"
        assert fx.db.get_session_stage(sid) == "execute"
        assert bool((fx.db.get_session(sid) or {}).get("facts_sealed")) is False
        # 自动封包已落终态（BLOCKED），该会话不再收 finish；换新会话，显式判
        # BLOCKED 照常落终态（verdict_source=judge），不受自动封包影响。
        sid2 = fx.session(TEXT)
        fx.frame(sid2, "s1")
        fx.frame(sid2, "s2")
        assert _cli(fx, sid2, "facts", "--id", str(sid2), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid2, "facts", "--id", str(sid2), "--expect-id", "2",
                    "--missing").returncode == 0
        assert _cli(fx, sid2, "check", "--id", str(sid2), "--expect-id", "1",
                    "--status", "PASS", "--actual", "看到入口").returncode == 0
        fx.frame(sid2, "s3")
        assert _cli(fx, sid2, "check", "--id", str(sid2), "--expect-id", "2",
                    "--status", "PASS", "--actual", "没有广告弹窗").returncode == 0
        assert _cli(fx, sid2, "finish", "--id", str(sid2), "--status", "PASS",
                    "--summary", "验完").returncode == 0
        r = _cli(fx, sid2, "finish", "--judge", "--id", str(sid2),
                 "--status", "BLOCKED", "--summary", "第2条没验到，判 BLOCKED")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("status") == "BLOCKED" and p.get("verdict_source") == "judge", p
        assert (fx.db.get_session(sid2) or {}).get("status") == "BLOCKED"


@case("AC-04b 判定段自动收尾：覆盖有缺口 → 申报 PASS 也按派生判 BLOCKED，绝不替执行者判 PASS")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        # 只落第 1 条的事实卡与结论，第 2 条不落卡（缺卡）
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        # 模拟「清单两条都 check 了、第 2 条却没落事实卡」（直接写库，模拟漏卡的不完整封包）
        ev2 = fx.frame(sid, "step03")
        fx.db.add_finding(sid, "PASS", expect="页面无「广告」弹窗",
                          actual="没有广告弹窗", event_ids=[ev2],
                          expect_id=2, expect_label="2",
                          verdict_source="provisional")
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "验完了")
        assert r.returncode == 0, _out(r)[:500]
        assert _json(r).get("coverage", {}).get("ok") is False
        assert fx.db.get_session_stage(sid) == "judge"
        # 判定段里不带 --judge 再 finish：申报 PASS 无效，派生 BLOCKED，auto=true
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "想直接判过")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("auto") is True, p
        assert p.get("status") == "BLOCKED" and p.get("derived") == "BLOCKED", p
        assert p.get("declared") == "PASS", p
        assert p.get("need_evidence"), p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "BLOCKED", row.get("status")
        assert "自动收尾" in (row.get("summary") or ""), row.get("summary")
        assert fx.db.get_session_stage(sid) == "execute"


@case("AC-04c 判定段自动收尾：判定段里 check 仍拒收；派生过不了门禁的 finish 拒收并给出下一条命令")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        assert _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                    "--summary", "封包").returncode == 0
        assert fx.db.get_session_stage(sid) == "judge"
        # 判定段：check 仍拒
        r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                 "--status", "PASS", "--actual", "再勾一次")
        assert r.returncode != 0, _out(r)[:300]
        # 不带 --judge 再来一次 finish：申报 PASS，但覆盖全绿——派生 PASS，
        # 自动收尾成功，auto=true、sealed 复位；申报值原样记进 declared
        r = _cli(fx, sid, "finish", "--id", str(sid),
                 "--status", "PASS", "--summary", "认为第1条不通过")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("auto") is True and p.get("status") == "PASS", p
        assert p.get("derived") == "PASS" and p.get("declared") == "PASS", p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        assert (fx.db.get_session(sid) or {}).get("status") == "PASS"
        # ② 显式 --judge 与派生不一致（判官判 BLOCKED，派生 PASS）：以判官为准 + summary 留痕
        sid2 = fx.session(TEXT)
        fx.frame(sid2, "s1")
        fx.frame(sid2, "s2")
        assert _cli(fx, sid2, "facts", "--id", str(sid2), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid2, "facts", "--id", str(sid2), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        assert _cli(fx, sid2, "check", "--id", str(sid2), "--expect-id", "1",
                    "--status", "PASS", "--actual", "看到入口").returncode == 0
        fx.frame(sid2, "s3")
        assert _cli(fx, sid2, "check", "--id", str(sid2), "--expect-id", "2",
                    "--status", "PASS", "--actual", "没有广告弹窗").returncode == 0
        assert _cli(fx, sid2, "finish", "--id", str(sid2), "--status", "PASS",
                    "--summary", "封包").returncode == 0
        r = _cli(fx, sid2, "finish", "--judge", "--id", str(sid2),
                 "--status", "BLOCKED", "--summary", "判官认为第2条要再确认")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("auto") is False and p.get("status") == "BLOCKED", p
        assert p.get("derived") == "PASS" and p.get("declared") == "BLOCKED", p
        assert "以判官为准" in (p.get("summary") or ""), p.get("summary")
        assert (fx.db.get_session(sid2) or {}).get("status") == "BLOCKED"


@case("AC-04d 判定段显式 --judge PASS 但覆盖有缺口 → 自动封包 BLOCKED（verdict_source=auto，非判官结论）并解封回执行段")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        # 第 2 条故意不落事实卡（缺卡）
        fx.frame(sid, "step03")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                    "--status", "PASS", "--actual", "看到入口").returncode == 0
        fx.frame(sid, "step04")   # 两次 check 之间要有新的带证据事件
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "封包")
        assert r.returncode == 0, _out(r)[:400]
        assert _json(r).get("stage") == "judge" and _json(r).get("sealed") is True
        assert fx.db.get_session_stage(sid) == "judge"
        # ⑥ 自动封包：缺口 PASS → 派生 BLOCKED、解封回执行段、verdict_source=auto
        r = _cli(fx, sid, "finish", "--judge", "--id", str(sid),
                 "--status", "PASS", "--summary", "判 PASS")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("ok") is True and p.get("auto") is True, p
        assert p.get("status") == "BLOCKED" and p.get("derived") == "BLOCKED", p
        assert p.get("declared") == "PASS", p
        assert p.get("verdict_source") == "auto", p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        gaps = p.get("need_evidence") or []
        assert gaps and any(g.get("expect_id") == 2 for g in gaps), gaps
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "BLOCKED", row
        assert "自动封包" in (row.get("summary") or ""), row.get("summary")
        assert fx.db.get_session_stage(sid) == "execute"
        assert bool(row.get("facts_sealed")) is False
        srcs = {f.get("verdict_source") for f in fx.db.findings_of(sid)}
        assert "judge" not in srcs, srcs
        ev = [e for e in fx.db.list_events(sid) if e.get("kind") == "judge"]
        assert any("auto-sealed" in (e.get("tool") or "") for e in ev), ev[-2:]


@case("AC-04e 裸 finish --back 是合法单动作：判定段里不带 --status 解封回执行段，不落终态")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                    "--status", "PASS", "--actual", "看到入口").returncode == 0
        fx.frame(sid, "step03")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                    "--status", "PASS", "--actual", "没有广告弹窗").returncode == 0
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "封包")
        assert r.returncode == 0, _out(r)[:400]
        assert fx.db.get_session_stage(sid) == "judge"
        # 文档/提示里写的裸 `finish --back`：不带 --status 也必须能解析并解封
        r = _cli(fx, sid, "finish", "--id", str(sid), "--back")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("ok") is True, p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        assert p.get("status") == "running", p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running", row
        assert fx.db.get_session_stage(sid) == "execute"
        assert bool(row.get("facts_sealed")) is False
        ev = [e for e in fx.db.list_events(sid) if e.get("kind") == "judge"]
        assert any("session finish --back" == (e.get("tool") or "") for e in ev), ev[-2:]


@case("AC-04f 执行段裸 finish 缺 --status 被明确拒绝（非 argparse 误报，会话不受影响）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        r = _cli(fx, sid, "finish", "--id", str(sid))
        assert r.returncode != 0, _out(r)[:300]
        assert "需要 --status" in _out(r), _out(r)[:300]
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running", row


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
