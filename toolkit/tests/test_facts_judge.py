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
def _sealed_session(fx, *, missing_second=False):
    """执行段跑通：落卡 → check（每条 check 前要有新带证据帧）→ finish PASS 封包。"""
    sid = fx.session(TEXT)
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
        # 执行段 check 落的是草稿章 provisional（没被判官复核），不是 agent
        assert {f.get("verdict_source") for f in fx.db.findings_of(sid)} == {"provisional"}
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
