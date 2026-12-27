# -*- coding: utf-8 -*-
"""执行/判定两段式 + 事实卡落盘 —— 回归（2026-12-25 提案，2026-12-26 定稿口径）。

验收标准见 docs/superpowers/plans/执行判定两段式-验收标准.md。本文件覆盖
AC-01 ~ AC-06 的结构断言，用例名里的 AC-0x 与验收表编号一一对应：

  AC-01 事实卡落盘：`facts` 写卡（point/observed/missing/event_id）落 DB 且
        返回字段齐全；`facts --list` 只读可读回；同一预期多张卡记 superseded 审计。
  AC-02 强制绑证据：`--event-id` 指无证据事件/不存在事件 → 拒收；不给 → 自动绑
        最新带证据事件；`--missing` 可省 observed；observed 必填；expect_id 不合法拒。
  AC-03 封包：`finish --status PASS`（清单全勾）→ stage=judge / sealed=1 /
        judge_pack.json 落盘 / 返回 prompt，**会话尚未终态**；覆盖有缺口 → rc=3
        拒封包（不进判定段、stage 仍 execute）。
  AC-04 判定段只读：facts 写入 / check / finding / findings-batch 一律拒收；
        判定段里不带 --judge 的 finish（含申报 PASS）→ rc=3 拒收并保持判定段
        （不自动落地、不卡 running 口径）。
  AC-05 判定收尾：`finish --judge --format line --verdicts ...` PASS → 终态 PASS、
        findings.verdict_source=judge、同一预期不重复插行；`--status` 与派生不符拒收。
  AC-06 回退：判定段 `finish --back` → 解封回执行段（--back 有次数预算）；
        finish --judge PASS 但覆盖不全 → rc=3 拒收不落终态；上一轮 auto 旁路
        同包同结论 → 合并铁律拒收。
  附：report 含 facts/coverage/note/verdict_source；旧会话（无 facts）仍能 report；
      finish --status FAIL（非 judge）不走判定段、verdict_source=agent；
      判官 FAIL/BLOCKED 直接落终态（verdict_source=judge）；facts-batch 整批语义。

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
import session as session_mod  # noqa: E402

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

    def session(self, text: str, *, version: str = "") -> int:
        sid = self.db.start_session(title="两段式回归", user_input=text,
                                    device="fake", run_id=f"run-{id(self)}")
        self.db.set_package(sid, "com.zui.calendar")
        if version:
            self.db.set_app_version(sid, version)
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
    """从 CLI stdout 取 JSON：单行（emit）→ 取最后一个能解析的行；多行（report 的
    json.dumps(indent=2)）→ 整体解析。"""
    txt = (r.stdout or "").strip()
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except Exception:  # noqa: BLE001
        pass
    for line in reversed(txt.splitlines()):
        try:
            v = json.loads(line)
            if isinstance(v, dict):
                return v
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
                 "--observed", "页面显示「清除该课表信息」入口",
                 "--note", "执行段草稿备注")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("ok") is True and p.get("fact_id"), p
        assert p.get("expect_id") == 1 and p.get("event_id") == ev, p
        assert p.get("missing") is False, p
        row = [f for f in fx.db.facts_of(sid) if f["id"] == p["fact_id"]][0]
        assert row["point"] == "第1步 课程表页 右上角入口", row
        assert row["observed"] == "页面显示「清除该课表信息」入口", row
        assert int(row["missing"]) == 0 and row["note"] == "执行段草稿备注", row
        assert row["event_id"] == ev, row
        # --list 只读：能读回事实卡 + 覆盖摘要；不写库、不改变阶段
        rl = _cli(fx, sid, "facts", "--id", str(sid), "--list")
        assert rl.returncode == 0, _out(rl)[:400]
        pl = _json(rl)
        assert pl.get("stage") == "execute" and pl.get("sealed") is False, pl
        assert len(pl.get("facts") or []) == 1, pl
        assert pl["facts"][0]["id"] == p["fact_id"], pl
        assert pl.get("coverage", {}).get("ok") is False, pl
        assert pl.get("coverage", {}).get("must") == 2, pl
        assert pl.get("coverage", {}).get("covered") == 1, pl
        assert pl.get("coverage", {}).get("missing_items") == [2], pl
        # --expect-id 过滤只读
        rf = _cli(fx, sid, "facts", "--id", str(sid), "--list", "--expect-id", "2")
        assert rf.returncode == 0 and _json(rf).get("count") == 0, _out(rf)[:300]
        # 同一预期再落一张卡：旧卡不删、新卡取代其判定地位，写审计事件
        r2 = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                  "--observed", "复测：页面显示「清除该课表信息」入口", "--point", "重测第1步")
        assert r2.returncode == 0, _out(r2)[:300]
        p2 = _json(r2)
        assert p2.get("superseded_fact_ids") == [p["fact_id"]], p2
        facts = fx.db.facts_of(sid, 1)
        assert [f["id"] for f in facts] == [p["fact_id"], p2["fact_id"]], facts
        evs = [e for e in fx.db.list_events(sid) if e.get("kind") == "facts"]
        assert evs, "同一预期落新卡应记 facts 审计事件"
        # missing 卡：不写 observed 也能落（缺什么写 reason）
        rm = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                  "--missing", "--observed", "没进到广告弹窗所在页面")
        assert rm.returncode == 0, _out(rm)[:300]
        pm = _json(rm)
        assert pm.get("missing") is True and pm.get("expect_id") == 2, pm
        assert _json(_cli(fx, sid, "facts", "--id", str(sid), "--list")).get(
            "coverage", {}).get("ok") is False


# ─────────────────────────────────────────────────────────────── AC-02
@case("AC-02 强制绑证据：无证据事件/不存在事件拒收；--missing 可省 observed；observed 必填")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        # 尚无任何事件 → 拒绝
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "x")
        assert r.returncode != 0, _out(r)[:300]
        nev = fx.plain_event(sid)          # 无证据事件
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "x")
        assert r.returncode != 0, _out(r)[:300]
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "x", "--event-id", str(nev))
        assert r.returncode != 0, _out(r)[:300]
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "x", "--event-id", "999999")
        assert r.returncode != 0, _out(r)[:300]
        assert fx.db.facts_of(sid) == [], "拒收的卡不能落库"
        ev1 = fx.frame(sid, "step01")
        # 自动绑最新带证据事件
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "看到入口")
        assert r.returncode == 0 and _json(r).get("event_id") == ev1, _out(r)[:300]
        # observed 必填（非 missing）
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2")
        assert r.returncode != 0, _out(r)[:300]
        # expect_id 不合法（不在清单 / 0 / 负数）→ 拒
        for bad in ("0", "-1", "9"):
            r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", bad,
                     "--observed", "x")
            assert r.returncode != 0, (bad, _out(r)[:200])
        assert len(fx.db.facts_of(sid)) == 1, "不合法的 expect_id 不能落库"
        # --missing 可省 observed
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2", "--missing")
        assert r.returncode == 0, _out(r)[:300]
        assert _json(r).get("missing") is True
        assert len(fx.db.facts_of(sid)) == 2


# ─────────────────────────────────────────────────────────────── AC-03
@case("AC-03 封包：finish --status PASS 不落终态 → 进判定段 + judge_pack.json 落盘 + 引导")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        ev1 = fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        for eid, obs in ((1, "看到入口"), (2, "没有广告弹窗")):
            assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", str(eid),
                        "--observed", obs).returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        row0 = fx.db.get_session(sid) or {}
        assert fx.db.get_session_stage(sid) == "execute", "封包前还在执行段"
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "执行段验完了")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("ok") is True and p.get("stage") == "judge", p
        assert p.get("status") == "running" and p.get("sealed") is True, p
        assert p.get("prompt") and "判定段" in p["prompt"], (p.get("prompt") or "")[:200]
        assert p.get("judge_pack_path") == p.get("pack_path"), p
        assert p.get("verdicts_template") == {
            "1": {"v": "", "facts": [], "why": ""},
            "2": {"v": "", "facts": [], "why": ""}}, p.get("verdicts_template")
        # DB：stage=judge / facts_sealed=1 / 会话尚未终态
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running", row.get("status")
        assert row.get("stage") == "judge", row.get("stage")
        assert bool(row.get("facts_sealed")) is True, row.get("facts_sealed")
        assert row.get("facts_sealed_at"), row.get("facts_sealed_at")
        assert row.get("terminated") in (0, None), row.get("terminated")
        # judge_pack.json 落盘且内容完整
        pack_path = Path(p["judge_pack_path"])
        assert pack_path.is_file(), pack_path
        pack_txt = pack_path.read_text(encoding="utf-8")
        assert '"facts"' in pack_txt and "看到入口" in pack_txt, pack_txt[:200]
        assert "没有广告弹窗" in pack_txt, pack_txt[:200]
        pack = json.loads(pack_txt)
        assert [f["id"] for f in pack.get("facts") or []] == [f["id"] for f in fx.db.facts_of(sid)]
        assert pack.get("coverage", {}).get("ok") is True, pack.get("coverage")
        # 事实包含证据路径
        assert "shot.png" in pack_txt, "事实包应带证据路径"
        # 引导文本与 build_pack 同源（只写一处）
        assert judge_prompt.render_guide(pack) == p["prompt"]
        # 判定段里 facts --list 可读、sealed=True
        rl = _json(_cli(fx, sid, "facts", "--id", str(sid), "--list"))
        assert rl.get("stage") == "judge" and rl.get("sealed") is True, rl
        assert rl.get("count") == 2, rl


# ─────────────────────────────────────────────────────────────── AC-04
def _sealed_session(fx, *, missing_second=False, version: str = ""):
    """执行段跑通：落卡 → check（每条 check 前要有新带证据帧）→ finish PASS 封包。

    上一轮 FAIL 之后再 check PASS 会撞「翻转必须 --reversal-why」的勾选闸
    （_check_gate），所以「上次 FAIL → 本轮 PASS」的场景本夹具走不通；相关用例
    （D1b/D1d）用「上一轮非 FAIL/BLOCKED（首次 / 上次 PASS / 上次 ERROR）」。
    """
    sid = fx.session(TEXT, version=version)
    fx.frame(sid, "step01")
    assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                "--observed", "看到入口").returncode == 0
    c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
              "--status", "PASS", "--actual", "看到入口")
    assert c1.returncode == 0, _out(c1)[:400]
    fx.frame(sid, "step02")
    if missing_second:
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--missing", "--observed", "没进到广告页").returncode == 0
    else:
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
    c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
              "--status", "PASS", "--actual", "没有广告弹窗")
    assert c2.returncode == 0, _out(c2)[:400]
    r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
             "--summary", "封包")
    assert r.returncode == 0, _out(r)[:400]
    assert fx.db.get_session_stage(sid) == "judge"
    return sid


def _verdicts(**kw):
    out = {}
    for eid, (v, fid, why) in kw.items():
        out[str(eid)] = {"v": v, "facts": [fid] if fid else [], "why": why}
    return json.dumps(out, ensure_ascii=False)


@case("AC-04 判定段只读：facts 写入 / check 一律拒收；判定段里不带 --judge 的 finish 申报 PASS 一律拒收并保持判定段")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        # 判定段：写事实卡 → 拒
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                 "--observed", "再补一条")
        assert r.returncode != 0 and "判定段" in _out(r), _out(r)[:300]
        # 判定段：check 一律拒（含 FAIL/BLOCKED）
        for st in ("PASS", "FAIL", "BLOCKED"):
            r = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                     "--status", st, "--actual", "再勾一次")
            assert r.returncode != 0 and "判定段" in _out(r), (st, _out(r)[:300])
        # 判定段：finding 一律拒（PASS 也拒）
        ev = fx.frame(sid, "step03")
        r = _cli(fx, sid, "finding", "--id", str(sid), "--status", "FAIL",
                 "--expect", "x", "--actual", "y", "--event-id", str(ev))
        assert r.returncode != 0 and "判定段" in _out(r), _out(r)[:300]
        # 判定段：facts --list 只读仍可读、仍停在判定段
        rl = _cli(fx, sid, "facts", "--id", str(sid), "--list")
        assert rl.returncode == 0, _out(rl)[:300]
        assert _json(rl).get("stage") == "judge"
        # 判定段：finish 不带 --judge 申报 PASS → **rc=3 拒收**（C-2 统一封包）
        # 不落终态、保持阶段、不卡 running
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                 "--summary", "想直接落终态")
        assert r.returncode == 3, (r.returncode, _out(r)[:400])
        p = _json(r)
        assert p.get("ok") is False and p.get("rejected") is True, p
        assert p.get("auto") is False and p.get("stage") == "judge", p
        assert p.get("sealed") is True and p.get("status") == "running", p
        assert p.get("options") and p.get("need_evidence") is not None, p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running", row.get("status")
        assert fx.db.get_session_stage(sid) == "judge"
        assert bool(row.get("facts_sealed")) is True
        # 不带 --status 的裸 finish 同样拒收
        r = _cli(fx, sid, "finish", "--id", str(sid))
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        assert fx.db.get_session(sid).get("status") == "running"
        # verdict_source 仍是草稿 provisional（没被盖 judge 章）
        assert {f.get("verdict_source") for f in fx.db.findings_of(sid)} == {"provisional"}


@case("AC-04b 判定段：申报 FAIL/BLOCKED 的不带 --judge finish 同样拒收（C-2 无自动收尾旁路）")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        for st in ("FAIL", "BLOCKED", "ERROR"):
            r = _cli(fx, sid, "finish", "--id", str(sid), "--status", st,
                     "--summary", "想跳过判官")
            assert r.returncode == 3, (st, r.returncode, _out(r)[:300])
            p = _json(r)
            assert p.get("ok") is False and p.get("auto") is False, p
            assert fx.db.get_session_stage(sid) == "judge"
            assert (fx.db.get_session(sid) or {}).get("status") == "running"
        assert {f.get("verdict_source") for f in fx.db.findings_of(sid)} == {"provisional"}


@case("AC-04c 判定段：finish --judge --back 解封回执行段（不落终态），带 --judge 也认")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--back",
                 "--summary", "要看新界面")
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running" and row.get("stage") == "execute", row
        assert not row.get("facts_sealed"), row.get("facts_sealed")
        # 回执行段后可再写卡
        fx.frame(sid, "step03")
        r = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                 "--observed", "复测：弹出了广告弹窗")
        assert r.returncode == 0, _out(r)[:300]


@case("AC-04f 执行段裸 finish 缺 --status 被明确拒绝（非 argparse 误报，会话不受影响）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        r = _cli(fx, sid, "finish", "--id", str(sid))
        assert r.returncode != 0, _out(r)[:300]
        assert "status" in _out(r).lower(), _out(r)[:300]
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "running" and fx.db.get_session_stage(sid) == "execute"


# ─────────────────────────────────────────────────────────────── AC-05
@case("AC-05 判定收尾：finish --judge --status PASS 落终态，finding verdict_source→judge")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fids = [f["id"] for f in fx.db.findings_of(sid)]
        _ev = (
            '{"1": {"v":"PASS", "facts":[%d], "why":"页面有入口，与预期一致"}, '
            '"2": {"v":"PASS", "facts":[%d], "why":"无广告弹窗"}}'
            % tuple(f["id"] for f in fx.db.facts_of(sid)))
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                 "--verdicts", _ev, "--summary", "判官复核：两条都相符")
        assert r.returncode == 0, _out(r)[:600]
        p = _json(r)
        assert p.get("ok") is True, p
        assert p.get("status") == "PASS" and p.get("derived") == "PASS", p
        assert p.get("verdict_source") == "judge" and p.get("auto") is False, p
        assert p.get("stage") == "execute" and p.get("sealed") is False, p
        assert p.get("facts") and p.get("coverage", {}).get("ok") is True, p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "PASS", row.get("status")
        assert fx.db.get_session_stage(sid) == "execute"
        fs = fx.db.findings_of(sid)
        assert all(f.get("verdict_source") == "judge" for f in fs), fs
        assert all(f.get("status") == "PASS" for f in fs), fs
        # 同一预期不重复插行（只更新既有 finding）
        assert [f["id"] for f in fs] == fids, ([f["id"] for f in fs], fids)
        assert any("判官复核" in (f.get("note") or "") or "判定段" in (f.get("note") or "")
                   for f in fs), [f.get("note") for f in fs]
        assert "判定段逐条结论" in (row.get("summary") or ""), row.get("summary")
        assert "判官复核" in (row.get("summary") or ""), row.get("summary")


@case("AC-05b 判定收尾：--status 与逐条派生不符 / 缺条 / PASS 引 missing 卡 → 拒收不落终态；BLOCKED 带 why 落终态")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        # 1) 缺条（只交 1 条）→ 拒，仍判定段
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符")}))
        assert r.returncode == 3, (r.returncode, _out(r)[:400])
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        assert fx.db.get_session_stage(sid) == "judge"
        # 2) 派生 BLOCKED 但申报 PASS → 拒
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("BLOCKED", fid2, "没验到广告弹窗")}))
        assert r.returncode == 3, (r.returncode, _out(r)[:400])
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        assert fx.db.get_session_stage(sid) == "judge"
        # 3) 判 BLOCKED 带 why → 落终态 BLOCKED（缺口不是产品缺陷），judge 章
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "BLOCKED",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("BLOCKED", fid2, "没验到广告弹窗：页面没进去")}))
        assert r.returncode == 0, _out(r)[:600]
        p = _json(r)
        assert p.get("status") == "BLOCKED" and p.get("derived") == "BLOCKED", p
        assert p.get("verdict_source") == "judge", p
        assert (fx.db.get_session(sid) or {}).get("status") == "BLOCKED"
        assert all(f.get("verdict_source") == "judge" for f in fx.db.findings_of(sid))
    # 4) PASS 引 missing 卡 → 进不了判定段（封包预检挡）：只能 BLOCKED/FAIL
    with _Fx() as fx2:
        sid = fx2.session(TEXT)
        fx2.frame(sid, "step01")
        fx2.frame(sid, "step02")
        _cli(fx2, sid, "facts", "--id", str(sid), "--expect-id", "1", "--observed", "看到入口")
        _cli(fx2, sid, "facts", "--id", str(sid), "--expect-id", "2", "--missing",
             "--observed", "没进到广告页")
        for eid, st in ((1, "PASS"), (2, "BLOCKED")):
            c = _cli(fx2, sid, "check", "--id", str(sid), "--expect-id", str(eid),
                     "--status", st, "--actual", "x")
            assert c.returncode == 0, _out(c)[:300]
            if eid == 1:
                fx2.frame(sid, "step03")
        r = _cli(fx2, sid, "finish", "--id", str(sid), "--status", "BLOCKED",
                 "--summary", "预期2没验到")
        # 执行段 BLOCKED 不走判定段：直接落终态（agent）
        assert r.returncode == 0, _out(r)[:400]
        assert (fx2.db.get_session(sid) or {}).get("status") == "BLOCKED"
        assert fx2.db.get_session_stage(sid) == "execute"


@case("AC-05c 判定收尾：判官 FAIL 直接落终态（verdict_source=judge），FAIL 需引本条卡+why")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        # 跨条引用 + FAIL 缺 why → 拒（仍 running）
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("FAIL", fid1, "")}))
        assert r.returncode == 3, (r.returncode, _out(r)[:400])
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        # FAIL 带 why + 本条卡 → 落终态
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("FAIL", fid2, "弹出了广告弹窗，与预期不符")}))
        assert r.returncode == 0, _out(r)[:600]
        p = _json(r)
        assert p.get("status") == "FAIL" and p.get("verdict_source") == "judge", p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "FAIL", row.get("status")
        heads = [f for f in fx.db.findings_of(sid) if f.get("verdict_source") == "judge"]
        assert len(heads) == 2, heads
        assert any("广告弹窗" in (f.get("note") or "") for f in heads), heads


# ─────────────────────────────────────────────────────────────── AC-06
@case("AC-06 回退：--back 有次数预算；上一轮 auto 旁路同包同结论 → 合并铁律拒判官再落")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx)
        # ① --back 次数预算（MAX_BACKS）：每次 --back 留痕一条 judge 事件；
        # 重封后仍累计 —— 用满 MAX_BACKS 次后第 N+1 次 --back 拒收（rc=3），
        # 会话仍钉在判定段、仍封包、不落终态；之前每次回退不落终态。
        assert session_mod.MAX_BACKS >= 1, session_mod.MAX_BACKS
        n_budget = session_mod.MAX_BACKS
        for i in range(n_budget):
            r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--back",
                     "--summary", "第%d次回补卡" % (i + 1))
            assert r.returncode == 0, (i, _out(r)[:300])
            jj = _json(r)
            assert jj.get("stage") == "execute" and jj.get("sealed") is False, jj
            assert jj.get("back_n") == i + 1, jj
            assert (fx.db.get_session(sid) or {}).get("status") == "running"
            r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS",
                     "--summary", "重新封包")
            assert r.returncode == 0, (i, _out(r)[:400])
            assert fx.db.get_session_stage(sid) == "judge"
            assert fx.db.get_session(sid).get("facts_sealed") in (1, True),                 fx.db.get_session(sid).get("facts_sealed")
        # 超预算：不再解封
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--back",
                 "--summary", "超额回退")
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        je = _json(r)
        assert je.get("rejected") is True, je
        assert fx.db.get_session_stage(sid) == "judge"
        assert fx.db.get_session(sid).get("facts_sealed") in (1, True)
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        # 用判官 BLOCKED 收尾（带 why）
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "BLOCKED",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, ""),
                                             "2": ("BLOCKED", fid2, "反复回补卡仍进不去")}))
        assert r.returncode == 0, _out(r)[:500]

    # ② 合并铁律：上一轮 auto 旁路（快照）→ 本轮判官同包同结论 → 拒
    with _Fx() as fx:
        # 先造一条上一轮「auto 旁路」的终态会话（同一 title 匹配）
        prev = fx.session(TEXT)
        fx.frame(prev, "a01")
        _cli(fx, prev, "facts", "--id", str(prev), "--expect-id", "1",
             "--observed", "看到入口")
        _cli(fx, prev, "check", "--id", str(prev), "--expect-id", "1",
             "--status", "PASS", "--actual", "看到入口")
        fx.frame(prev, "a02")
        _cli(fx, prev, "facts", "--id", str(prev), "--expect-id", "2",
             "--observed", "没有广告弹窗")
        _cli(fx, prev, "check", "--id", str(prev), "--expect-id", "2",
             "--status", "PASS", "--actual", "没有广告弹窗")
        assert _cli(fx, prev, "finish", "--id", str(prev), "--status", "PASS",
                    "--summary", "旧流程").returncode == 0
        # 旧版 auto 旁路：模拟上一轮留痕（verdict_source=auto + auto_snapshot）
        fx.db._conn().execute(
            "UPDATE sessions SET status='BLOCKED', summary='自动收尾' WHERE id=?", (prev,))
        fx.db.mark_findings_verdict_source(prev, "auto")
        fx.db.save_auto_snapshot(
            prev, "", {"1": "PASS", "2": "PASS"}, "BLOCKED")   # 旧快照无包指纹
        # 本轮（同一 title）判官 PASS
        cur = fx.session(TEXT)
        fx.frame(cur, "b01")
        _cli(fx, cur, "facts", "--id", str(cur), "--expect-id", "1",
             "--observed", "看到入口")
        _cli(fx, cur, "check", "--id", str(cur), "--expect-id", "1",
             "--status", "PASS", "--actual", "看到入口")
        fx.frame(cur, "b02")
        _cli(fx, cur, "facts", "--id", str(cur), "--expect-id", "2",
             "--observed", "没有广告弹窗")
        _cli(fx, cur, "check", "--id", str(cur), "--expect-id", "2",
             "--status", "PASS", "--actual", "没有广告弹窗")
        assert _cli(fx, cur, "finish", "--id", str(cur), "--status", "PASS",
                    "--summary", "封包").returncode == 0
        fid1 = fx.db.facts_of(cur, 1)[0]["id"]
        fid2 = fx.db.facts_of(cur, 2)[0]["id"]
        r = _cli(fx, cur, "finish", "--id", str(cur), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("PASS", fid2, "相符")}))
        # 快照无包指纹 → 保守拒（铁律：同一用例上一轮已自动落终态，不得再判官改口）
        assert r.returncode != 0, (r.returncode, _out(r)[:400])
        assert (fx.db.get_session(cur) or {}).get("status") == "running"
        assert fx.db.get_session_stage(cur) == "judge"


@case("AC-06b 判定段 PASS 覆盖不全（缺卡/missing）→ 拒收不落终态；FAIL/BLOCKED 判官照常落终态")
def _():
    with _Fx() as fx:
        # 缺卡：只给预期1落卡，预期2无卡（但两条 check 都 PASS 才能 seal 吗？
        #  没法 seal：覆盖预检挡在封包前。这里直接把 facts 缺口写在会话里：
        #  封包时预检拒 → stage 仍 execute；所以缺卡不可能进判定段（结构性）。
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1", "--observed", "看到入口")
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2", "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        assert fx.db.get_session_stage(sid) == "execute"
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        # 补卡后封包 → 进判定段
        _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2", "--observed", "没有广告弹窗")
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
        assert r.returncode == 0, _out(r)[:400]
        assert fx.db.get_session_stage(sid) == "judge"
        # 判定段里判 PASS 覆盖齐 → 过（对照）
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        # 判官先判 FAIL：直接落终态，不受覆盖/回退影响
    with _Fx() as fx2:
        sid = _sealed_session(fx2)
        fid1 = fx2.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx2.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx2, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, ""),
                                             "2": ("FAIL", fid2, "与预期不符")}))
        assert r.returncode == 0, _out(r)[:400]
        assert (fx2.db.get_session(sid) or {}).get("status") == "FAIL"


@case("AC-06d missing 卡 → 补卡 → 重新封包成功（OBS-01：coverage.ok 与 db.coverage_of 同口径，历史 missing 只留 audit）")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "看到入口").returncode == 0
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "PASS", "--actual", "看到入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step02")
        # 预期2：先落一张 missing=1 的卡（没验到）
        rm = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                  "--missing", "--observed", "没进到广告页")
        assert rm.returncode == 0, _out(rm)[:400]
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没进到广告页")
        assert c2.returncode == 0, _out(c2)[:400]
        jm = _json(rm)
        miss_fid = jm.get("fact_id")
        assert miss_fid, _out(rm)[:400]
        # ① 缺口中：封包被拒（stage 仍 execute），响应 coverage.ok 与库口径一致
        r0 = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
        assert r0.returncode == 3, (r0.returncode, _out(r0)[:300])
        p0 = _json(r0)
        assert p0.get("rejected") is True and p0.get("stage") == "execute", p0
        assert (p0.get("coverage") or {}).get("ok") is False, p0.get("coverage")
        fids0 = (p0.get("coverage") or {}).get("missing_fact_ids") or []
        assert miss_fid in fids0, (miss_fid, fids0)
        assert fx.db.get_session_stage(sid) == "execute"
        # ② 补卡：同一预期再落一张 missing=0 的卡（重新观察后补写）
        fx.frame(sid, "step03")
        ra = _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                  "--observed", "这次进到广告页，没有广告弹窗")
        assert ra.returncode == 0, _out(ra)[:400]
        # ③ 补卡后：facts --list 响应 coverage.ok=True，missing_items=[]（旧卡不再是缺口）
        rl = _cli(fx, sid, "facts", "--id", str(sid), "--list")
        assert rl.returncode == 0, _out(rl)[:400]
        pl = _json(rl)
        cov_l = pl.get("coverage") or {}
        assert cov_l.get("ok") is True, cov_l
        assert cov_l.get("missing_items") == [], cov_l
        assert cov_l.get("missing_fact_ids") == [], cov_l
        # 旧 missing 卡不洗白：仍留在 missing_facts / missing_facts_total / audit 里
        assert cov_l.get("missing_facts_total") == 1, cov_l
        assert len(cov_l.get("missing_facts") or []) == 1, cov_l   # 旧卡不洗白
        # 与库口径同源（OBS-01）
        db_cov = fx.db.coverage_of(sid)
        assert db_cov.get("ok") is True, db_cov
        assert cov_l.get("ok") == db_cov.get("ok"), (cov_l.get("ok"), db_cov.get("ok"))
        assert len(db_cov.get("missing_facts") or []) == 1, db_cov
        # ④ 重新封包成功 → 进判定段；响应里 coverage.ok 仍为 True（不再 false 误导）
        fx.frame(sid, "step04")
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "补卡后封包")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("stage") == "judge", p
        assert (p.get("coverage") or {}).get("ok") is True, p.get("coverage")
        assert (p.get("coverage") or {}).get("missing_facts_total") == 1, p.get("coverage")
        # 封包响应不重复给 need_evidence/audit（与既有答复形状一致，只补 coverage 口径）——
        # 历史 missing 卡的可见性走 coverage.missing_facts / 判定包 items；审计视图在 rejects 里给。
        assert "need_evidence" not in p, list(p.keys())
        assert fx.db.get_session_stage(sid) == "judge"
        # ⑤ 判官 PASS 引用本条最新卡（新卡）→ 落终态；历史 missing 卡不挡
        latest = fx.db.facts_of(sid, 2)[-1]
        assert latest["id"] != miss_fid and not latest.get("missing"), latest
        rj = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                  "--verdicts", _verdicts(**{"1": ("PASS", fx.db.facts_of(sid, 1)[-1]["id"], "相符"),
                                              "2": ("PASS", latest["id"], "补卡后相符")}))
        assert rj.returncode == 0, _out(rj)[:500]
        assert (fx.db.get_session(sid) or {}).get("status") == "PASS"
        # ⑥ 若判官反引旧 missing 卡 → 结构校验拒收（最新卡口径，AC-05d 同源）
    with _Fx() as fx2:
        sid = fx2.session(TEXT)
        fx2.frame(sid, "s1")
        _cli(fx2, sid, "facts", "--id", str(sid), "--expect-id", "1", "--observed", "看到入口")
        _cli(fx2, sid, "check", "--id", str(sid), "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
        fx2.frame(sid, "s2")
        _cli(fx2, sid, "facts", "--id", str(sid), "--expect-id", "2", "--missing", "--observed", "没进到广告页")
        _cli(fx2, sid, "check", "--id", str(sid), "--expect-id", "2", "--status", "PASS", "--actual", "没进到广告页")
        old2 = fx2.db.facts_of(sid, 2)[0]["id"]
        fx2.frame(sid, "s3")
        _cli(fx2, sid, "facts", "--id", str(sid), "--expect-id", "2", "--observed", "这次进到广告页，没有广告弹窗")
        fx2.frame(sid, "s4")
        rr = _cli(fx2, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "补卡后封包")
        assert rr.returncode == 0, _out(rr)[:400]
        rj2 = _cli(fx2, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                   "--verdicts", _verdicts(**{"1": ("PASS", fx2.db.facts_of(sid, 1)[-1]["id"], "相符"),
                                               "2": ("PASS", old2, "引旧 missing 卡")}))
        assert rj2.returncode == 3, (rj2.returncode, _out(rj2)[:300])
        assert (fx2.db.get_session(sid) or {}).get("status") == "running"


# ─────────────────────────────────────────────────────────────── 附
@case("report 扩展：带 facts / coverage / note / verdict_source＋旧会话（无 facts）仍能 report")
def _():
    # 判官收尾后的新会话：report 带 facts / coverage / findings 的 note+verdict_source
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("PASS", fid2, "相符")}))
        assert r.returncode == 0, _out(r)[:400]
        rr = _cli(fx, sid, "report", "--id", str(sid))
        assert rr.returncode == 0, _out(rr)[:400]
        rep = _json(rr)
        s = rep.get("session") if isinstance(rep.get("session"), dict) else rep
        assert s.get("session_id") == sid and s.get("status") == "PASS", s
        assert len(s.get("facts") or []) == 2, s.get("facts")
        assert (s.get("coverage") or {}).get("ok") is True, s.get("coverage")
        fs = s.get("findings") or []
        assert fs and all("note" in f and "verdict_source" in f for f in fs), fs
        assert all(f["verdict_source"] == "judge" for f in fs), fs
        # report 无 --id → 汇总形态也带 facts/coverage
        rl = _cli(fx, sid, "report")
        assert rl.returncode == 0, _out(rl)[:300]
        dl = _json(rl)
        assert dl.get("sessions") and dl["sessions"][0].get("facts") is not None, dl
    # 老会话（facts 表空、没有 stage/facts_sealed 列值）能 report，不崩
    with _Fx() as fx2:
        old = fx2.db.start_session(title="老会话", user_input=TEXT,
                                   device="fake", run_id="old-run")
        ev = fx2.frame(old, "o1")
        fx2.db.add_finding(old, "PASS", "预期1", "看到入口", "旧口径",
                           event_ids=[ev], expect_id=1, expect_label="1")
        fx2.db.add_finding(old, "FAIL", "预期2", "有广告", "旧口径",
                           event_ids=[ev], expect_id=2, expect_label="2")
        rro = _cli(fx2, old, "report", "--id", str(old))
        assert rro.returncode == 0, _out(rro)[:400]
        so = _json(rro)
        so = so.get("session") if isinstance(so.get("session"), dict) else so
        assert so.get("session_id") == old, so
        assert so.get("facts") == [], so.get("facts")
        assert (so.get("coverage") or {}).get("ok") is False, so.get("coverage")
        assert all("verdict_source" in f and "note" in f
                   for f in so.get("findings") or []), so.get("findings")


@case("旧流程兼容：执行段 finish --status FAIL 不走判定段，status=FAIL，verdict_source=agent")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                  "--status", "FAIL", "--actual", "页面上没有该入口")
        assert c1.returncode == 0, _out(c1)[:400]
        fx.frame(sid, "step03")
        c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                  "--status", "PASS", "--actual", "没有广告弹窗")
        assert c2.returncode == 0, _out(c2)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "FAIL",
                 "--summary", "入口缺失，用例不通过")
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "FAIL", p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "FAIL", row.get("status")
        assert fx.db.get_session_stage(sid) == "execute"
        # 执行段 check 落的是草稿章 provisional；执行段自己 finish 落终态后统一摘章为
        # agent（E2 / AC-07.2，2026-12-27 改口径）：没走判定段、不是判官判的。
        assert {f.get("verdict_source") for f in fx.db.findings_of(sid)} == {"agent"}
        # 无 facts 也不崩
        assert fx.db.facts_of(sid) == []


@case("facts-batch：一次落多条；任一不合法整批不写；判官段拒写")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        bf = fx.root / "facts.json"
        bf.write_text(json.dumps([
            {"expect_id": 1, "observed": "看到入口", "point": "第1步"},
            {"expect_id": 2, "observed": "没有广告弹窗", "point": "第1步"}],
            ensure_ascii=False), encoding="utf-8")
        r = _cli(fx, sid, "facts-batch", "--id", str(sid), "--file", str(bf))
        assert r.returncode == 0, _out(r)[:400]
        p = _json(r)
        assert p.get("count") == 2 and p.get("coverage", {}).get("ok") is True, p
        assert len(fx.db.facts_of(sid)) == 2
        # 任一不合法 → 整批不写
        bad = fx.root / "bad.json"
        bad.write_text(json.dumps([
            {"expect_id": 1, "observed": "合法"},
            {"expect_id": 9, "observed": "expect 不在清单"}],
            ensure_ascii=False), encoding="utf-8")
        r = _cli(fx, sid, "facts-batch", "--id", str(sid), "--file", str(bad))
        assert r.returncode != 0, _out(r)[:300]
        assert len(fx.db.facts_of(sid)) == 2, "非法批次不得落任何一条"


# ─────────────────────────────────────────────────────────────── AC-01b（第二个应用/复测）
def _make_snap_session(fx, n_expected=2):
    """手工建一个「清单 3 条、落 3 张卡」的判定段会话夹具。"""
    sid = fx.session(TEXT)
    fx.frame(sid, "s01")
    for i in range(1, n_expected + 1):
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", str(i),
                    "--observed", "观察%d" % i,
                    "--point", "第%d步" % i).returncode == 0
    c = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
             "--status", "PASS", "--actual", "观察1")
    assert c.returncode == 0, _out(c)[:400]
    return sid


# ─────────────────────────────────────────────────────────────── AC-06c 旧 auto 旁路 → --back 后可落
@case("AC-06c 合并铁律：上一轮 auto 旁路（无包指纹）→ 本轮判官一律先被拒；--back 能回执行段补卡，"
      "但保守左倾下补卡改判仍不放行（Lead 裁决 P1：无快照的旧会话一律拒、保守左倾）")
def _():
    with _Fx() as fx:
        prev = fx.session(TEXT)
        fx.frame(prev, "a01")
        _cli(fx, prev, "facts", "--id", str(prev), "--expect-id", "1", "--observed", "看到入口")
        _cli(fx, prev, "check", "--id", str(prev), "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
        fx.frame(prev, "a02")
        _cli(fx, prev, "facts", "--id", str(prev), "--expect-id", "2", "--observed", "没有广告弹窗")
        _cli(fx, prev, "check", "--id", str(prev), "--expect-id", "2", "--status", "PASS", "--actual", "没有广告弹窗")
        assert _cli(fx, prev, "finish", "--id", str(prev), "--status", "PASS", "--summary", "旧").returncode == 0
        # 上一轮：先由判官落终态（保证是完整的一轮），再**改写留痕**成旧版 auto 旁路的样子：
        # verdict_source=auto + auto_snapshot 里记了逐条结论、但没有包指纹（pack_sha=''）。
        _fp = fx.db.facts_of(prev)
        _fid1p = [f["id"] for f in _fp if f["expect_id"] == 1][0]
        _fid2p = [f["id"] for f in _fp if f["expect_id"] == 2][0]
        rp = _cli(fx, prev, "finish", "--id", str(prev), "--judge", "--status", "PASS",
                  "--verdicts", _verdicts(**{"1": ("PASS", _fid1p, "相符"), "2": ("PASS", _fid2p, "相符")}))
        assert rp.returncode == 0, ("上一轮判官落终态必须成功", _out(rp)[:500])
        assert (fx.db.get_session(prev) or {}).get("status") == "PASS"
        # 旧版 auto 旁路的留痕：每条 finding 的 verdict_source 都是 auto，
        # auto_snapshot 记了逐条结论、但**没有包指纹**（pack_sha 列为空）。
        fx.db.mark_findings_verdict_source(prev, "auto")
        _c0 = fx.db._conn()
        _c0.execute("INSERT INTO auto_snapshot (session_id, pack_sha, verdicts,"
                    " auto_status, created_at) VALUES (?,?,?,?,?)"
                    " ON CONFLICT(session_id) DO UPDATE SET pack_sha=excluded.pack_sha,"
                    " verdicts=excluded.verdicts, auto_status=excluded.auto_status",
                    (prev, "", json.dumps({"1": "PASS", "2": "PASS"}), "PASS",
                     "2026-12-26T00:00:00"))
        _c0.commit()
        _row_snap = _c0.execute("SELECT pack_sha, verdicts FROM auto_snapshot WHERE session_id=?",
                                (prev,)).fetchone()
        assert _row_snap["pack_sha"] == "", dict(_row_snap)
        # 本轮同 title：判官 PASS
        cur = fx.session(TEXT)
        fx.frame(cur, "b01")
        _cli(fx, cur, "facts", "--id", str(cur), "--expect-id", "1", "--observed", "看到入口")
        _cli(fx, cur, "check", "--id", str(cur), "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
        fx.frame(cur, "b02")
        _cli(fx, cur, "facts", "--id", str(cur), "--expect-id", "2", "--observed", "没有广告弹窗")
        _cli(fx, cur, "check", "--id", str(cur), "--expect-id", "2", "--status", "PASS", "--actual", "没有广告弹窗")
        assert _cli(fx, cur, "finish", "--id", str(cur), "--status", "PASS", "--summary", "封包").returncode == 0
        fid1 = fx.db.facts_of(cur, 1)[0]["id"]
        fid2 = fx.db.facts_of(cur, 2)[0]["id"]
        r = _cli(fx, cur, "finish", "--id", str(cur), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"), "2": ("PASS", fid2, "相符")}))
        # 先被拒（合并铁律），会话仍判定段 running
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        p = _json(r)
        assert p.get("rejected") is True and p.get("stage") == "judge", p
        _err_txt = p.get("error") or ""
        assert ("auto 旁路" in _err_txt) or ("auto" in _err_txt and "旁路" in _err_txt), repr(_err_txt[:80])
        assert (fx.db.get_session(cur) or {}).get("status") == "running"
        assert fx.db.get_session_stage(cur) == "judge"
        # --back 仍能回执行段（合并铁律只挡落终态，不挡补卡通道）
        assert _cli(fx, cur, "finish", "--id", str(cur), "--judge", "--back",
                    "--summary", "补卡").returncode == 0
        assert fx.db.get_session_stage(cur) == "execute"
        # 补卡（改 observed / 多一张卡）→ 包指纹确实变了
        fx.frame(cur, "b03")
        assert _cli(fx, cur, "facts", "--id", str(cur), "--expect-id", "2",
                    "--observed", "复测：没有广告弹窗，确认无广告").returncode == 0
        assert _cli(fx, cur, "finish", "--id", str(cur), "--status", "PASS",
                    "--summary", "重新封包").returncode == 0
        fid2b = fx.db.facts_of(cur, 2)[-1]["id"]
        assert fid2b != fid2, "补卡必须落新卡"
        assert fx.db.get_session_stage(cur) == "judge"
        r = _cli(fx, cur, "finish", "--id", str(cur), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"), "2": ("PASS", fid2b, "复测相符")}))
        # 定稿口径（Lead 裁决 P1，保守左倾）：`_auto_merge_reject` 对「上一轮 auto
        # 旁路且**无包指纹**」一律拒 —— 补卡改了包也不放行，旧会话需人工/升版处理。
        # 所以这里断言：包指纹确实变了 + 仍被拒 + 判定段保持。
        assert r.returncode == 3, _out(r)[:400]
        p = _json(r)
        assert p.get("rejected") is True and p.get("stage") == "judge", p
        assert (fx.db.get_session(cur) or {}).get("status") == "running"
        assert fx.db.get_session_stage(cur) == "judge"
        assert fx.db.facts_of(cur, 2)[-1]["id"] == fid2b, "补的卡还在（--back 不删卡）"


@case("AC-05d 判官 PASS 必须引本条最新卡：最新卡 missing=1 时引旧卡(missing=0)判 PASS → 拒收并点名最新卡")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "step01")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "第一次看到入口").returncode == 0
        old_fid = fx.db.facts_of(sid, 1)[0]["id"]
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--missing", "--observed", "重测没进到页面").returncode == 0
        new_fid = fx.db.facts_of(sid, 1)[-1]["id"]
        assert new_fid != old_fid
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        f2 = fx.db.facts_of(sid, 2)[0]["id"]
        # 执行段草稿按第一次观察勾 PASS，并封包（封包预检看的是「最新卡」：
        # 最新卡 missing=1 → 缺口，封包被拒 —— 这正是覆盖闸的结构性行为）。
        c = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                 "--status", "PASS", "--actual", "第一次看到入口")
        assert c.returncode == 0, _out(c)[:400]
        fx.frame(sid, "step03")
        c = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                 "--status", "PASS", "--actual", "没有广告弹窗")
        assert c.returncode == 0, _out(c)[:400]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--summary", "封包")
        assert r.returncode == 3, (r.returncode, _out(r)[:400])
        assert "没验到" in _out(r) or "missing" in _out(r).lower() or "缺口" in _out(r), _out(r)[:400]
        # 进不去判定段：覆盖缺口结构性拦下（缺卡 / 最新卡 missing=1）
        assert fx.db.get_session_stage(sid) == "execute"
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        # 直接调 _derive_verdicts 的结构校验：同一预期两张卡，最新=missing，PASS 引旧卡 → 拒并点名最新卡
        items = [{"id": 1, "label": "1", "text": "页面显示「清除该课表信息」入口"},
                 {"id": 2, "label": "2", "text": "页面无「广告」弹窗"}]
        raw = {"1": {"v": "PASS", "facts": [old_fid], "why": "旧卡相符"},
               "2": {"v": "PASS", "facts": [f2], "why": "相符"}}
        verdicts, errs = session_mod._derive_verdicts(fx.db, sid, items, raw)
        assert errs, "PASS 引旧卡（非最新卡）必须拒收"
        assert any(str(new_fid) in str(e.get("why") or "") for e in errs), errs
        # 引最新卡（missing）判 PASS 同样拒
        raw["1"] = {"v": "PASS", "facts": [new_fid], "why": "最新卡相符"}
        verdicts, errs = session_mod._derive_verdicts(fx.db, sid, items, raw)
        assert errs and any("missing" in str(e.get("why") or "") for e in errs), errs
        # 改判 BLOCKED（引最新 missing 卡 + why）→ 通过结构校验
        raw["1"] = {"v": "BLOCKED", "facts": [new_fid], "why": "重测没进到页面"}
        verdicts, errs = session_mod._derive_verdicts(fx.db, sid, items, raw)
        assert not errs, errs
        assert verdicts[1]["v"] == "BLOCKED"


@case("AC-04d 判定段拒绝的提示文案与新口径一致：--verdicts / --back，不再有「自动收尾」「自动落终态」旧说法")
def _():
    import common as common_mod
    from judge_prompt import judge_stage_hint, _GUIDE
    h = judge_stage_hint(1)
    assert "--verdicts" in h or "--verdict-file" in h, h[:300]
    for bad in ("自动收尾", "自动打回", "自动落终态"):
        assert bad not in h, (bad, h[:300])
    ch = common_mod._judge_stage_hint(7)
    assert "判定段" in ch and "7" in ch, ch[:200]
    assert "--verdicts" in ch or "--verdict-file" in ch, ch[:300]
    assert "--back" in ch, ch[:300]
    for bad in ("自动收尾", "自动打回", "自动落终态", "自动解除封包"):
        assert bad not in ch, (bad, ch[:300])
    # 命令只有 --verdicts / --verdict-file 这一种提交形态（--status 只作核对）
    assert "session.py finish --handle" in ch and "--judge --verdict-file" in ch and "--verdicts" in ch, ch
    for bad in ("自动打回", "自动落终态"):
        assert bad not in _GUIDE, bad
    # 判定段里 finish --status BLOCKED 不带 --judge → rc=3 拒收，返回里给出 --verdicts / --back 下一步
    with _Fx() as fx:
        sid = _sealed_session(fx)
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "BLOCKED", "--summary", "x")
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        p = _json(r)
        assert p.get("auto") is False and p.get("stage") == "judge", p
        assert p.get("rejected") is True, p
        txt = json.dumps(p, ensure_ascii=False)
        assert "--verdicts" in txt or "--verdict-file" in txt, txt[:400]
        assert "--back" in txt, txt[:400]
        assert "自动收尾" not in txt and "自动落终态" not in txt, txt[:400]


@case("AC-04g 拒绝文案收敛：common._judge_stage_hint 与 guard 抛出的判定段拒绝文案都来自 judge_prompt.judge_stage_hint"
      "（含 --verdicts / --back，不含 --summary 判定结论 与「自动回 execute」）")
def _():
    import common as common_mod
    from judge_prompt import judge_stage_hint
    import guard as guard_mod
    ch = common_mod._judge_stage_hint(1)
    assert "--verdicts" in ch and "--back" in ch, ch[:300]
    for bad in ('--summary "判定结论"', "自动回 execute", "自动回执行段", "自动解除封包"):
        assert bad not in ch, (bad, ch[:300])
    for bad in ("自动收尾", "自动打回", "自动落终态"):
        assert bad not in ch, (bad, ch[:300])
    # judge_prompt 是命令串唯一出处：common 全文不含硬编码的 --verdicts 拷贝
    _csrc = common_mod.__file__
    _ctxt = open(_csrc, encoding="utf-8").read()
    assert _ctxt.count("--verdicts") <= 1, ("common 不应再硬编码一套 --verdicts 文案", _ctxt.count("--verdicts"))
    # guard 判定段拒绝：临时库 + 一个 stage=judge 的会话，让 guard 抛 SessionRequiredError
    fx = _Fx()
    fx.__enter__()
    try:
        sid = _sealed_session(fx)
        assert fx.db.get_session_stage(sid) == "judge", fx.db.get_session_stage(sid)
        _old_env = os.environ.get("ANDROID_TEST_SESSION_ID")
        os.environ["ANDROID_TEST_SESSION_ID"] = str(sid)
        import db as db_mod
        _old_db = db_mod._DB
        db_mod._DB = fx.db
        msg = ""
        try:
            guard_mod.session_stage_guard("act")
        except BaseException as e:  # noqa: BLE001  含 SystemExit/SessionRequiredError
            msg = str(e)
        finally:
            db_mod._DB = _old_db
            if _old_env is None:
                os.environ.pop("ANDROID_TEST_SESSION_ID", None)
            else:
                os.environ["ANDROID_TEST_SESSION_ID"] = _old_env
        assert msg, "判定段必须拒绝 act 写操作（guard.session_stage_guard 不得静默放行）"
        assert "--verdicts" in msg and "--back" in msg, msg[:400]
        for bad in ('--summary "判定结论"', "自动回 execute", "自动回执行段", "自动解除封包", "自动收尾"):
            assert bad not in msg, (bad, msg[:400])
    finally:
        fx.__exit__(None, None, None)


@case("AC-05e FAIL/BLOCKED 允许引本条任意旧卡（只需属本条 + why），PASS 必须引最新卡")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        fx.frame(sid, "s01")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--observed", "第一次看到入口").returncode == 0
        old_fid = fx.db.facts_of(sid, 1)[0]["id"]
        fx.frame(sid, "s02")
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                    "--missing", "--observed", "重测没进到页面").returncode == 0
        new_fid = fx.db.facts_of(sid, 1)[-1]["id"]
        assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                    "--observed", "没有广告弹窗").returncode == 0
        fid2 = fx.db.facts_of(sid, 2)[-1]["id"]
        items = [{"id": 1, "label": "1", "text": "页面显示「清除该课表信息」入口"},
                 {"id": 2, "label": "2", "text": "页面无「广告」弹窗"}]
        # 直接调 _derive_verdicts 的结构校验（判定段里才会用到；本用例不进判定段：
        # 预期1 的最新卡 missing=1，封包预检会结构性拦下）
        S = session_mod
        # FAIL 引**旧卡**（missing=0 的上一张）+ why → 允许（§2：FAIL 只要求引用本条卡 + why）
        v, errs = S._derive_verdicts(fx.db, sid, items, {
            "1": {"v": "FAIL", "facts": [old_fid], "why": "第二次没进到页面，产品不符"},
            "2": {"v": "PASS", "facts": [fid2]}})
        assert not errs, errs
        assert v[1]["v"] == "FAIL" and v[2]["v"] == "PASS", v
        # BLOCKED 引旧卡 + why → 允许
        v2, errs2 = S._derive_verdicts(fx.db, sid, items, {
            "1": {"v": "BLOCKED", "facts": [old_fid], "why": "重测进不去页面"},
            "2": {"v": "BLOCKED", "why": "缺前置"}})
        assert not errs2, errs2
        assert v2[1]["v"] == "BLOCKED" and v2[2]["v"] == "BLOCKED", v2
        # 对照：PASS 引旧卡 → 拒（最新卡 missing=1）
        v3, errs3 = S._derive_verdicts(fx.db, sid, items, {
            "1": {"v": "PASS", "facts": [old_fid], "why": "旧卡相符"},
            "2": {"v": "PASS", "facts": [fid2], "why": "相符"}})
        assert errs3 and any(str(new_fid) in str(e.get("why") or "") for e in errs3), errs3
        assert new_fid != old_fid


@case("AC-04e 执行段直接 finish --judge（未封包）被拒：给出「先 finish --status PASS 封包」的下一步")
def _():
    with _Fx() as fx:
        sid = fx.session(TEXT)
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--summary", "没封包就想判")
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        p = _json(r)
        assert p.get("rejected") is True and p.get("stage") == "execute", p
        assert "session.py finish --handle" in json.dumps(p, ensure_ascii=False) \
            and "--status PASS" in json.dumps(p, ensure_ascii=False), _out(r)[:400]
        assert (fx.db.get_session(sid) or {}).get("status") == "running"
        assert fx.db.get_session_stage(sid) == "execute"
        # 执行段带 --judge --status PASS（未封包）→ 按普通执行段 finish 同样拒收，不封包、不落终态
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS", "--summary", "x")
        row = fx.db.get_session(sid) or {}
        assert r.returncode == 3, (r.returncode, _out(r)[:300])
        assert row.get("status") == "running", (r.returncode, row.get("status"))
        assert fx.db.get_session_stage(sid) == "execute"


# ───────────────────────────────────────────── D1 / D2（2026-12-26 补）
def _blocked_session(fx, *, version: str):
    """同用例落一条终态 BLOCKED 会话（可作下一次 PASS 的翻转基准）。

    用 BLOCKED 而不是 FAIL 当基准：上一轮 FAIL 之后，这一轮的 check PASS 会撞
    「翻转必须 --reversal-why」的勾选闸，草稿根本出不来；BLOCKED 只是软提醒。
    """
    sid = fx.session(TEXT, version=version)
    fx.frame(sid, "step01")
    fx.frame(sid, "step02")
    assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "1",
                "--missing", "--observed", "进不去页面").returncode == 0
    fx.frame(sid, "step03")
    assert _cli(fx, sid, "facts", "--id", str(sid), "--expect-id", "2",
                "--missing", "--observed", "进不去页面").returncode == 0
    r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "BLOCKED",
             "--summary", "前置不成立，进不去页面")
    assert r.returncode == 0, _out(r)[:500]
    assert (fx.db.get_session(sid) or {}).get("status") == "BLOCKED"
    return sid


def _fail_session(fx, *, version: str):
    """同用例落一条终态 FAIL 会话。"""
    sid = fx.session(TEXT, version=version)
    fx.frame(sid, "step01")
    fx.frame(sid, "step02")
    c1 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
              "--status", "FAIL", "--actual", "页面上没有该入口")
    assert c1.returncode == 0, _out(c1)[:400]
    fx.frame(sid, "step03")
    # 第 2 条也判 FAIL（都 FAIL → 草稿派生 FAIL，finish 照旧直接落终态；
    # 判官那边「草稿 FAIL 改判 PASS」正是两段式允许的翻转场景）。
    c2 = _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
              "--status", "FAIL", "--actual", "还残留一条广告")
    assert c2.returncode == 0, _out(c2)[:400]
    r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "FAIL",
             "--summary", "入口缺失且有广告，用例不通过")
    assert r.returncode == 0, _out(r)[:500]
    assert (fx.db.get_session(sid) or {}).get("status") == "FAIL"
    return sid


def _judge_pass(fx, sid):
    fids = [f["id"] for f in fx.db.facts_of(sid)]
    return _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "PASS",
                "--verdicts", _verdicts(**{
                    "1": ("PASS", fids[0], "页面有入口，与预期一致"),
                    "2": ("PASS", fids[1], "无广告弹窗")}),
                "--summary", "判官复核：两条都相符")


@case("D1/AC-04.2 判定段判 PASS 相对上次 FAIL/BLOCKED 必须留翻转标记：reversal_from / 【反转说明】 / DB 同落"
      "（版本未变/版本已变/版本未知 三档）")
def _():
    # 上一轮都落成 BLOCKED（执行段终结，可无理由再进来）；判官 PASS 必须标反转。
    cases = [("1.0.0", "1.0.0", "版本未变"), ("1.0.0", "2.0.0", "版本已变"),
             ("", "1.0.0", "版本未知")]
    for prev_v, cur_v, tag in cases:
        with _Fx() as fx:
            sid_prev = _blocked_session(fx, version=prev_v)
            sid = _sealed_session(fx, version=cur_v)
            r = _judge_pass(fx, sid)
            assert r.returncode == 0, _out(r)[:600]
            p = _json(r)
            expect = f"BLOCKED(#{sid_prev})·{tag}"
            assert p.get("status") == "PASS" and p.get("derived") == "PASS", p
            assert p.get("reversal_from") == expect, (prev_v, cur_v, p.get("reversal_from"))
            row = fx.db.get_session(sid) or {}
            assert row.get("status") == "PASS", row.get("status")
            assert row.get("reversal_from") == expect, row.get("reversal_from")
            assert "【反转说明】" in (row.get("summary") or ""), (row.get("summary") or "")[-300:]
            assert f"由 {expect} 翻转为 PASS" in (row.get("summary") or ""), (row.get("summary") or "")[-300:]
            # 逐条结论照旧在（翻转说明是追加，不是替换）
            assert "判定段逐条结论" in (row.get("summary") or "")
            # 翻转判定仍由 verdict_source=judge 背书
            assert {f.get("verdict_source") for f in fx.db.findings_of(sid)} == {"judge"}
            # 终态清封包照旧
            assert row.get("facts_sealed") in (0, None), row.get("facts_sealed")
            assert row.get("stage") == "execute", row.get("stage")


@case("D1b 上一轮不是 FAIL/BLOCKED（首次 / 上次 PASS / 上次 ERROR）→ 判官 PASS 不误标反转；"
      "上一轮 BLOCKED + 草案 FAIL → 判官改判 PASS 留翻转")
def _():
    # ① 首次跑 → 无翻转
    with _Fx() as fx:
        s0 = _sealed_session(fx, version="1.0.0")
        r = _judge_pass(fx, s0)
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "PASS", p
        assert p.get("reversal_from") is None, p.get("reversal_from")
        row = fx.db.get_session(s0) or {}
        assert row.get("reversal_from") in (None, ""), row.get("reversal_from")
        assert "【反转说明】" not in (row.get("summary") or "")
    # ② 上一轮是判官 PASS → 本轮再 PASS 不算翻转
    with _Fx() as fx:
        s1 = _sealed_session(fx, version="1.0.0")
        assert _judge_pass(fx, s1).returncode == 0
        s2 = _sealed_session(fx, version="1.0.0")
        r = _judge_pass(fx, s2)
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "PASS" and p.get("reversal_from") is None, p
        assert (fx.db.get_session(s2) or {}).get("reversal_from") in (None, "")
    # ③ 上一轮只到 abandon（ERROR 不算结论，会被 previous_case_run 跳过）→ 本轮判官
    #    PASS：上一轮不是 FAIL/BLOCKED，不标翻转
    with _Fx() as fx:
        s3 = fx.session(TEXT, version="1.0.0")
        r = _cli(fx, s3, "abandon", "--id", str(s3), "--reason", "进不去页面")
        assert r.returncode == 0, _out(r)[:500]
        s4 = _sealed_session(fx, version="1.0.0")
        r = _judge_pass(fx, s4)
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "PASS" and p.get("reversal_from") is None, p
        assert (fx.db.get_session(s4) or {}).get("reversal_from") in (None, "")


@case("D1c 翻转上下文查库异常时判官 PASS 仍能落终态（终态路径不因查不到上次结论抛错）")
def _():
    with _Fx() as fx:
        sid = _sealed_session(fx, version="1.0.0")
        # 故意破坏「上次结论」查询：previous_case_run 抛错
        orig = fx.db.previous_case_run
        fx.db.previous_case_run = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("库坏了"))
        try:
            rev, summary = session_mod._compute_reversal(fx.db, sid, "PASS",
                                                         "判官复核", {"app_version": "1.0.0"})
        finally:
            fx.db.previous_case_run = orig
        assert rev == "", rev
        assert summary == "判官复核", summary
        # 非 PASS 不计算、不追加
        rev2, sm2 = session_mod._compute_reversal(fx.db, sid, "FAIL", "x", {})
        assert rev2 == "" and sm2 == "x", (rev2, sm2)


@case("D2/AC-01.6 终态清封包：判官落终态（PASS/FAIL/BLOCKED）后 DB facts_sealed=0、stage=execute，"
      "与响应 sealed=false、facts --list sealed=false 一致")
def _():
    # ① 判官 PASS
    with _Fx() as fx:
        sid = _sealed_session(fx)
        r = _judge_pass(fx, sid)
        assert r.returncode == 0, _out(r)[:600]
        p = _json(r)
        assert p.get("sealed") is False and p.get("stage") == "execute", p
        row = fx.db.get_session(sid) or {}
        assert row.get("facts_sealed") in (0, None), ("终态后 DB 仍封包", row.get("facts_sealed"))
        assert row.get("facts_sealed_at") in (None, ""), row.get("facts_sealed_at")
        assert row.get("stage") == "execute", row.get("stage")
        rl = _json(_cli(fx, sid, "facts", "--id", str(sid), "--list"))
        assert rl.get("sealed") is False and rl.get("stage") == "execute", rl
        assert rl.get("count") == 2, rl
    # ② 判官 FAIL
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("FAIL", fid2, "与预期不符")}))
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "FAIL" and p.get("sealed") is False, p
        row = fx.db.get_session(sid) or {}
        assert row.get("status") == "FAIL", row.get("status")
        assert row.get("facts_sealed") in (0, None), row.get("facts_sealed")
        assert fx.db.get_session_stage(sid) == "execute"
    # ③ 判官 BLOCKED
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "BLOCKED",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("BLOCKED", fid2, "环境不允许")}))
        assert r.returncode == 0, _out(r)[:500]
        p = _json(r)
        assert p.get("status") == "BLOCKED" and p.get("sealed") is False, p
        row = fx.db.get_session(sid) or {}
        assert row.get("facts_sealed") in (0, None), row.get("facts_sealed")
        assert fx.db.get_session_stage(sid) == "execute"
    # ④ 执行段直接落终态（FAIL）：无封包可解，仍应 stage=execute / sealed 0
    with _Fx() as fx:
        sid = _fail_session(fx, version="1.0.0")
        row = fx.db.get_session(sid) or {}
        assert row.get("facts_sealed") in (0, None), row.get("facts_sealed")
        assert row.get("stage") == "execute", row.get("stage")


@case("D2b 跨会话不串：已终态会话解封不影响另一条判定段会话；--back 后再封包/再终态标志正确")
def _():
    with _Fx() as fx:
        s1 = _sealed_session(fx)
        r = _judge_pass(fx, s1)
        assert r.returncode == 0, _out(r)[:500]
        assert (fx.db.get_session(s1) or {}).get("facts_sealed") in (0, None)
        s2 = _sealed_session(fx)
        assert (fx.db.get_session(s2) or {}).get("facts_sealed") == 1
        assert fx.db.get_session_stage(s2) == "judge"
        # s2 --back 回执行段：解封
        r = _cli(fx, s2, "finish", "--id", str(s2), "--judge", "--back",
                 "--summary", "要补卡")
        assert r.returncode == 0, _out(r)[:400]
        assert (fx.db.get_session(s2) or {}).get("facts_sealed") in (0, None)
        assert fx.db.get_session_stage(s2) == "execute"
        # 补卡重封包 → stage=judge / sealed=1
        fx.frame(s2, "step03")
        assert _cli(fx, s2, "facts", "--id", str(s2), "--expect-id", "2",
                    "--observed", "再确认没有广告弹窗").returncode == 0
        r = _cli(fx, s2, "finish", "--id", str(s2), "--status", "PASS", "--summary", "重封")
        assert r.returncode == 0, _out(r)[:500]
        assert (fx.db.get_session(s2) or {}).get("facts_sealed") == 1
        assert fx.db.get_session_stage(s2) == "judge"
        # 判官引最新卡 PASS → 终态且清封包
        fid1 = fx.db.facts_of(s2, 1)[-1]["id"]
        fid2 = fx.db.facts_of(s2, 2)[-1]["id"]
        r = _cli(fx, s2, "finish", "--id", str(s2), "--judge", "--status", "PASS",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("PASS", fid2, "复测相符")}))
        assert r.returncode == 0, _out(r)[:500]
        row = fx.db.get_session(s2) or {}
        assert row.get("status") == "PASS", row.get("status")
        assert row.get("facts_sealed") in (0, None), ("终态后 DB 仍封包", row.get("facts_sealed"))
        assert fx.db.get_session_stage(s2) == "execute"


@case("E2/AC-07.2 非判定 finish 落终态：findings.verdict_source 从 provisional 统一改 agent；"
      "判定段判官落终态仍 judge；report source_counts 对得上")
def _():
    # ① 执行段 finish --status FAIL → 草稿摘成 agent
    with _Fx() as fx:
        sid = _fail_session(fx, version="1.0.0")
        srcs = {(f.get("verdict_source") or "") for f in fx.db.findings_of(sid)}
        assert srcs == {"agent"}, ("执行段正式 FAIL 收尾后 findings 应全为 agent", srcs)
        assert len(fx.db.findings_of(sid)) >= 2
        r = _cli(fx, sid, "report", "--id", str(sid))
        assert r.returncode == 0, _out(r)[:400]
        rep = _json(r)
        one = (rep.get("sessions") or [_one_for(rep, sid)])[0]
        sc = one.get("source_counts") or {}
        assert sc.get("agent") == len(one.get("findings") or []), (sc, one.get("findings"))
        assert "provisional" not in sc, ("终态报告不应再显示草稿", sc)
    # ② 执行段 finish --status BLOCKED → 草稿摘成 agent（不进判定段）
    with _Fx() as fx:
        sid = fx.session(TEXT, version="1.0.0")
        fx.frame(sid, "step01")
        fx.frame(sid, "step02")
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "1",
                    "--status", "BLOCKED", "--actual", "进不去页面").returncode == 0
        fx.frame(sid, "step03")   # 两次勾选之间必须有新带证据帧
        assert _cli(fx, sid, "check", "--id", str(sid), "--expect-id", "2",
                    "--status", "BLOCKED", "--actual", "进不去页面").returncode == 0
        # 未 finish 之前还是草稿
        assert {(f.get("verdict_source") or "") for f in fx.db.findings_of(sid)} == {"provisional"}
        r = _cli(fx, sid, "finish", "--id", str(sid), "--status", "BLOCKED",
                 "--summary", "前置不成立，进不去页面")
        assert r.returncode == 0, _out(r)[:500]
        assert fx.db.get_session_stage(sid) == "execute"
        srcs = {(f.get("verdict_source") or "") for f in fx.db.findings_of(sid)}
        assert srcs == {"agent"}, ("执行段正式 BLOCKED 收尾后 findings 应全为 agent", srcs)
    # ③ 判定段判官落终态 FAIL → 仍 judge（不被 agent 覆盖）
    with _Fx() as fx:
        sid = _sealed_session(fx)
        fid1 = fx.db.facts_of(sid, 1)[0]["id"]
        fid2 = fx.db.facts_of(sid, 2)[0]["id"]
        r = _cli(fx, sid, "finish", "--id", str(sid), "--judge", "--status", "FAIL",
                 "--verdicts", _verdicts(**{"1": ("PASS", fid1, "相符"),
                                             "2": ("FAIL", fid2, "与预期不符")}))
        assert r.returncode == 0, _out(r)[:500]
        srcs = {(f.get("verdict_source") or "") for f in fx.db.findings_of(sid)}
        assert srcs == {"judge"}, ("判官落终态 findings 必须是 judge", srcs)
        r = _cli(fx, sid, "report", "--id", str(sid))
        assert r.returncode == 0, _out(r)[:400]
        one = (rep_one := _json(r).get("sessions") or [_one_for(_json(r), sid)])[0]
        sc = one.get("source_counts") or {}
        assert sc.get("judge") == len(one.get("findings") or []), sc
        assert "agent" not in sc and "provisional" not in sc, sc
    # ④ 只改 provisional：已是 judge 的行不被「执行段收尾」顺手改掉
    with _Fx() as fx:
        sid = fx.session(TEXT, version="1.0.0")
        ev = fx.frame(sid, "step01")
        f_judge = fx.db.add_finding(sid, "FAIL", "预", "x", "y", ev,
                                    expect_id=1, expect_label="1", verdict_source="judge")
        f_prov = fx.db.add_finding(sid, "FAIL", "预", "x", "y", ev,
                                   expect_id=2, expect_label="2",
                                   verdict_source="provisional")
        n = fx.db.mark_provisional_findings(sid, "agent")
        assert n == 1, ("只应改 provisional 行", n)
        by_id = {f["id"]: f for f in fx.db.findings_of(sid)}
        assert by_id[f_judge]["verdict_source"] == "judge"
        assert by_id[f_prov]["verdict_source"] == "agent"


def _one_for(rep: dict, sid: int) -> dict:
    """report --id 输出形态：{"session": {...}} 或 {"sessions": [...]} 都兼容。"""
    if isinstance(rep.get("session"), dict):
        return rep["session"]
    for s in rep.get("sessions") or []:
        if s.get("session_id") == sid or s.get("id") == sid:
            return s
    return (rep.get("sessions") or [{}])[0]


@case("E1 判定段只读放行：guard_terminated 不再拦 observe/read/vision（单一来源 guard.JUDGE_READ_ONLY_TOOLS）；"
      "act/gesture/system rotate/state start 仍 rc=3 拒收")
def _():
    import guard as guard_mod
    # ① 放行集合 = 计划 §9 那一句「observe / read / vision / facts --list / finish --judge / report」
    assert set(guard_mod.JUDGE_READ_ONLY_TOOLS) == {"observe", "read", "vision", "logcat"}, (
        "判定段只读放行集合被改了？只在 guard.JUDGE_READ_ONLY_TOOLS 一处定义", guard_mod.JUDGE_READ_ONLY_TOOLS)
    for t in ("observe", "read", "vision", "read --image"):
        assert guard_mod.judge_read_only(t), t
    for t in ("act tap", "gesture home", "system rotate", "state start", "session facts", ""):
        assert not guard_mod.judge_read_only(t), t
    with _Fx() as fx:
        sid = _sealed_session(fx)
        assert fx.db.get_session_stage(sid) == "judge", fx.db.get_session_stage(sid)
        # ② CLI 级：判定段跑只读工具，**不能**是「已在判定段，拒绝执行」那条分支
        #    （rc 别的原因失败没关系 —— 本机没有设备时 observe 会报设备错，那是依赖层）
        env = dict(os.environ)
        env["ANDROID_TEST_STORAGE"] = str(fx.root)
        env["ANDROID_TEST_RECORD"] = str(fx.root)
        env["PYTHONIOENCODING"] = "utf-8"
        env["ANDROID_TEST_SESSION_ID"] = str(sid)
        (fx.root / "current_session").write_text(str(sid), encoding="utf-8")
        for tool, sub in (("observe", ()), ("read", ()),
                          ("act", ("tap", "--x", "10", "--y", "10"))):
            r = subprocess.run([sys.executable, str(ROOT / "tools" / f"{tool}.py"), *sub],
                               env=env, capture_output=True, text=True,
                               encoding="utf-8", cwd=str(ROOT), timeout=120)
            txt = _out(r)
            said_judge_reject = "已在判定段" in txt or "判定段" in txt and "拒绝执行" in txt
            if tool in ("observe", "read"):
                assert not said_judge_reject, (
                    f"判定段 {tool} 被 guard_terminated 误拒（只读应放行）: {txt[:400]}")
            else:
                assert r.returncode == 3, (f"判定段 {tool} 写设备必须 rc=3", r.returncode, txt[:400])
                assert "判定段" in txt, txt[:400]
        # ③ 函数级：guard_terminated 入口本身（放行集合内直接 return，不 sys.exit）
        import common as common_mod
        import db as db_mod
        _old_db = db_mod._DB
        db_mod._DB = fx.db
        _old_env = os.environ.get("ANDROID_TEST_SESSION_ID")
        os.environ["ANDROID_TEST_SESSION_ID"] = str(sid)
        try:
            import runtime as runtime_mod
            _old_storage = runtime_mod.STORAGE_DIR
            runtime_mod.STORAGE_DIR = fx.root
            try:
                for tool in ("observe", "read", "vision"):
                    common_mod.guard_terminated(tool)   # 放行 → 不抛、不 exit
                for tool in ("act tap", "system rotate"):
                    raised = ""
                    try:
                        common_mod.guard_terminated(tool)
                    except BaseException as e:  # noqa: BLE001  含 SystemExit
                        raised = str(e)
                    assert raised, f"判定段 {tool} 必须被 guard_terminated 拒"
            finally:
                runtime_mod.STORAGE_DIR = _old_storage
        finally:
            db_mod._DB = _old_db
            if _old_env is None:
                os.environ.pop("ANDROID_TEST_SESSION_ID", None)
            else:
                os.environ["ANDROID_TEST_SESSION_ID"] = _old_env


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
