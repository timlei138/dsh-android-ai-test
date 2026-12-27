# -*- coding: utf-8 -*-
"""两段式状态机的不变量回归。

不按单个缺陷写用例，按「整类」写：
  · 阶段 × finish 参数组合 → 唯一裁决（非法组合一律拒收、状态不动）；
  · 任何终态路径 → stage=execute、事实包解封、没有 provisional 草稿；
  · 用户给的文件，不管哪种常见编码都读得进；
  · 阶段切换只能走 db 层的转移方法。
"""
import json
import re
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_facts_judge as t  # noqa: E402  复用夹具与 CLI 驱动（它顺带把 stdout 设成 utf-8）

CASES = []


def case(name):
    def decorate(fn):
        CASES.append((name, fn))
        return fn
    return decorate


def _draft(fx, statuses=("PASS", "PASS")):
    """执行段：每条预期一张卡 + 一条草稿。返回 (sid, {expect_id: fact_id})。"""
    sid = fx.session(t.TEXT)
    fids = {}
    for eid, st in enumerate(statuses, 1):
        fx.frame(sid, f"s{eid}")
        r = t._cli(fx, sid, "facts", "--id", str(sid), "--expect-id", str(eid),
                   "--observed", "seen")
        fids[eid] = t._json(r)["fact_id"]
        r = t._cli(fx, sid, "check", "--id", str(sid), "--expect-id", str(eid),
                   "--status", st, "--actual", "seen")
        assert r.returncode == 0, t._out(r)[:300]
    return sid, fids


def _sealed(fx):
    sid, fids = _draft(fx)
    r = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS")
    assert t._json(r).get("stage") == "judge", t._out(r)[:300]
    return sid, fids


def _verdicts(fids, v="PASS"):
    return json.dumps({str(e): {"v": v, "facts": [f], "why": "说明"}
                       for e, f in fids.items()}, ensure_ascii=False)


def _state(fx, sid):
    row = fx.db.get_session(sid)
    return (row["status"], row.get("stage"), int(row.get("facts_sealed") or 0))


def _age(fx, sid):
    conn = fx.db._conn()
    for table, key in (("events", "session_id"), ("sessions", "id")):
        cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
        for col in ("created_at", "started_at", "ts"):
            if col in cols:
                conn.execute(f"UPDATE {table} SET {col}='2020-01-01T00:00:00' WHERE {key}=?",
                             (sid,))
    conn.commit()


# ── 阶段 × 参数 ────────────────────────────────────────────────
@case("执行段：--judge / --verdicts / --verdict-file / --back 一律拒收，状态不动")
def _():
    for extra in (["--status", "PASS", "--judge"], ["--status", "FAIL", "--judge"],
                  ["--status", "PASS", "--verdicts", "{}"],
                  ["--status", "PASS", "--verdict-file", "x.json"],
                  ["--status", "PASS", "--back"], ["--back"], ["--judge", "--back"]):
        with t._Fx() as fx:
            sid, _f = _draft(fx, ("PASS", "FAIL"))
            r = t._cli(fx, sid, "finish", "--id", str(sid), *extra)
            assert r.returncode != 0, (extra, t._out(r)[:200])
            assert _state(fx, sid) == ("running", "execute", 0), (extra, _state(fx, sid))


@case("草稿有 FAIL 时，任何参数组合都进不了判定段、落不成 PASS")
def _():
    for extra in ([], ["--judge"]):
        with t._Fx() as fx:
            sid, _f = _draft(fx, ("PASS", "FAIL"))
            r = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", *extra)
            assert r.returncode != 0, (extra, t._out(r)[:200])
            assert _state(fx, sid) == ("running", "execute", 0), _state(fx, sid)


@case("判定段：--back 与 --verdicts 同给 → 拒收（不静默丢弃结论）")
def _():
    with t._Fx() as fx:
        sid, fids = _sealed(fx)
        r = t._cli(fx, sid, "finish", "--id", str(sid), "--back", "--verdicts", _verdicts(fids))
        assert r.returncode != 0, t._out(r)[:200]
        assert _state(fx, sid) == ("running", "judge", 1)


@case("--back 上限 5 次：裸 --back 与 --judge --back 共用同一预算")
def _():
    with t._Fx() as fx:
        sid, _f = _sealed(fx)
        for i, extra in enumerate((["--back"], ["--judge", "--back"]) * 2 + (["--back"],)):
            r = t._cli(fx, sid, "finish", "--id", str(sid), *extra)
            assert r.returncode == 0 and t._json(r).get("back_n") == i + 1, t._out(r)[:200]
            r = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS")
            assert t._json(r).get("stage") == "judge", t._out(r)[:200]
        for extra in (["--back"], ["--judge", "--back"]):
            r = t._cli(fx, sid, "finish", "--id", str(sid), *extra)
            assert r.returncode == 3, (extra, t._out(r)[:200])
            assert _state(fx, sid) == ("running", "judge", 1)


# ── 终态不变量 ─────────────────────────────────────────────────
def _end_judge(fx, sid, fids):
    return t._cli(fx, sid, "finish", "--id", str(sid), "--judge", "--verdicts", _verdicts(fids))


def _end_abandon(fx, sid, fids):
    return t._cli(fx, sid, "abandon", "--id", str(sid), "--reason", "回归")


def _end_reap(fx, sid, fids):
    _age(fx, sid)
    return t._cli(fx, sid, "reap")


def _end_start_reap(fx, sid, fids):
    _age(fx, sid)
    # 只给 --device、不给用例：start 在回收僵尸之后因缺 --case 退出，正好只测回收
    return t._cli(fx, sid, "start", "--device", "fake")


@case("任何终态路径收尾后：stage=execute、已解封、没有 provisional 草稿")
def _():
    for end in (_end_judge, _end_abandon, _end_reap, _end_start_reap):
        with t._Fx() as fx:
            sid, fids = _sealed(fx)
            r = end(fx, sid, fids)
            status, stage, sealed = _state(fx, sid)
            assert status != "running", (end.__name__, t._out(r)[:300])
            assert (stage, sealed) == ("execute", 0), (end.__name__, stage, sealed)
            srcs = {f["verdict_source"] for f in fx.db.findings_of(sid)}
            assert "provisional" not in srcs, (end.__name__, srcs)
            if end is not _end_judge:
                assert "judge" not in srcs, (end.__name__, srcs)


@case("db.finish_session 自身就保证终态不变量（新增终态路径无需记得复位）")
def _():
    with t._Fx() as fx:
        sid, _f = _sealed(fx)
        fx.db.finish_session(sid, "ERROR", "直接调用")
        assert _state(fx, sid) == ("ERROR", "execute", 0), _state(fx, sid)
        assert {f["verdict_source"] for f in fx.db.findings_of(sid)} == {"agent"}


@case("判官落终态是一个事务：终态门禁不过时 findings 一行都不改")
def _():
    with t._Fx() as fx:
        sid, fids = _sealed(fx)
        before = [(f["status"], f["verdict_source"]) for f in fx.db.findings_of(sid)]
        fx.db._conn().execute("UPDATE sessions SET terminated=1 WHERE id=?", (sid,))
        fx.db._conn().commit()
        r = _end_judge(fx, sid, fids)          # 崩溃终态只收 FAIL → 全 PASS 必被拒
        assert r.returncode != 0, t._out(r)[:200]
        after = [(f["status"], f["verdict_source"]) for f in fx.db.findings_of(sid)]
        assert after == before, (before, after)
        assert _state(fx, sid) == ("running", "judge", 1)


# ── 文件输入 ───────────────────────────────────────────────────
@case("--verdict-file / --verdicts @文件 接受 UTF-8、UTF-8 BOM、UTF-16")
def _():
    for enc in ("utf-8", "utf-8-sig", "utf-16"):
        for flag in ("--verdict-file", "--verdicts"):
            with t._Fx() as fx:
                sid, fids = _sealed(fx)
                p = fx.root / "v.json"
                p.write_text(_verdicts(fids), encoding=enc)
                val = str(p) if flag == "--verdict-file" else "@" + str(p)
                r = t._cli(fx, sid, "finish", "--id", str(sid), "--judge", flag, val)
                assert r.returncode == 0, (enc, flag, t._out(r)[:300])
                assert fx.db.get_session(sid)["status"] == "PASS"


@case("内联 JSON 被 shell 剥掉引号时，拒收信息指向 --verdict-file")
def _():
    with t._Fx() as fx:
        sid, _f = _sealed(fx)
        r = t._cli(fx, sid, "finish", "--id", str(sid), "--judge", "--verdicts", "{1:{v:PASS}}")
        assert r.returncode == 3 and "--verdict-file" in t._out(r), t._out(r)[:300]


# ── 提示可照抄 ─────────────────────────────────────────────────
@case("判定段返回给执行者的命令都带 --handle")
def _():
    with t._Fx() as fx:
        sid, _f = _draft(fx)
        seal = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS")
        bare = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS")
        for r in (seal, bare):
            payload = t._json(r)
            text = "\n".join(str(payload.get(k) or "") for k in ("prompt", "next", "hint", "options"))
            cmds = re.findall(r"session\.py (?:finish|facts|check)[^`\n'\"]*", text)
            assert cmds, text[:300]
            missing = [c for c in cmds if "--handle" not in c]
            assert not missing, missing


@case("判定段拒收文本不回显 owner_token（cli() 只回会话号）")
def _():
    with t._Fx() as fx:
        sid = fx.session(t.TEXT)
        tok = secrets.token_hex(8)
        conn = fx.db._conn()
        conn.execute("UPDATE sessions SET owner_token=? WHERE id=?", (tok, sid))
        conn.commit()
        h = f"{sid}:{tok}"
        # 同进程直调：cli / judge_stage_hint 无论拿到整串、裸 sid、占位都只回会话号
        jp = t.judge_prompt
        for given in (h, str(sid), None, "<N:owner_token>"):
            out = jp.cli("finish", given, "--back") + jp.judge_stage_hint(sid, handle=given)
            assert tok not in out, out
            if given in (h, str(sid)):
                assert f"--handle {sid}" in out, out
            else:
                assert "--handle <N:owner_token>" in out, out
        # 端到端：判定段用整串 handle 调用 facts 写入 → rc≠0，输出里不得出现 token
        fids = {}
        for eid in (1, 2):
            fx.frame(sid, f"s{eid}")
            r = t._cli(fx, sid, "facts", "--id", str(sid), "--expect-id", str(eid),
                       "--observed", "seen", "--handle", h)
            fids[eid] = t._json(r)["fact_id"]
            r = t._cli(fx, sid, "check", "--id", str(sid), "--expect-id", str(eid),
                       "--status", "PASS", "--actual", "seen", "--handle", h)
            assert r.returncode == 0, t._out(r)[:300]
        r = t._cli(fx, sid, "finish", "--id", str(sid), "--status", "PASS", "--handle", h)
        assert t._json(r).get("stage") == "judge", t._out(r)[:300]
        # 拒收的四类：facts 写 / 判定段不带 --judge 的 finish / 执行段直接 --judge 的组合错误
        for argv in (("facts", "--id", str(sid), "--expect-id", "1", "--observed", "x"),
                     ("finish", "--id", str(sid), "--status", "PASS"),
                     ("finish", "--id", str(sid), "--judge", "--status", "PASS", "--summary", "x")):
            r = t._cli(fx, sid, *argv, "--handle", h)
            assert r.returncode != 0, t._out(r)[:300]
            assert tok not in t._out(r), (argv, t._out(r)[:400])
            assert "--handle <N:owner_token>" not in t._out(r), (argv, t._out(r)[:400])
        # 真 token 仍能干活：合法逐条 JSON 判官 PASS 落终态
        vp = fx.root / "v.json"
        vp.write_text(_verdicts(fids), encoding="utf-8")
        r = t._cli(fx, sid, "finish", "--id", str(sid), "--judge", "--verdict-file", str(vp),
                   "--handle", h)
        assert r.returncode == 0 and fx.db.get_session(sid)["status"] == "PASS", t._out(r)[:300]


# ── 结构约束 ───────────────────────────────────────────────────
@case("session.py 不直接改阶段/封包位：只能走 db 的转移方法")
def _():
    src = (t.ROOT / "tools" / "session.py").read_text(encoding="utf-8")
    hits = re.findall(r"db\.(set_session_stage|seal_facts|unseal_facts)\(", src)
    assert not hits, hits


# ── 文档里的命令可照抄 ─────────────────────────────────────────
_DOCS = ([t.ROOT.parent / "skills" / "android-ai-test-skills" / "SKILL.md",
          t.ROOT.parent / "plugins" / "android-auto-test-preset" / "preset" / "cordis.patch.yml"]
         + sorted((t.ROOT / "docs").glob("*.md")))
_WRITE_CMD = re.compile(r"(session\.py[\"']?\s+|^\s*)(finish|facts|facts-batch|check|finding|findings-batch)\s+--")


@case("文档：session.py 写命令都带 --handle")
def _():
    bad = []
    for doc in _DOCS:
        for n, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            if _WRITE_CMD.search(line) and "--handle" not in line:
                bad.append(f"{doc.name}:{n}")
    assert not bad, bad


@case("文档：判定结论只教 --verdict-file（命令行内联 JSON 在 PowerShell 下会丢引号）")
def _():
    bad = [f"{doc.name}:{n}" for doc in _DOCS
           for n, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"--verdicts\s+[\"'<]", line)]
    assert not bad, bad


def main() -> int:
    failed = 0
    for name, fn in CASES:
        try:
            fn()
            print(f"  [PASS] {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  [FAIL] {name}\n         {type(e).__name__}: {str(e)[:400]}")
    print(f"\n{len(CASES) - failed}/{len(CASES)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
