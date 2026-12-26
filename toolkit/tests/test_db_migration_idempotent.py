# -*- coding: utf-8 -*-
"""DB 迁移幂等性 —— 回归（AC-09.2 第六项：评审 §1.5「DB 迁移幂等性」原本无测试）。

`db.SessionDB._conn()` 在首次连库时按老办法做迁移：`executescript(_SCHEMA)`
（CREATE TABLE IF NOT EXISTS）+ 一串 `ALTER TABLE … ADD COLUMN`（重复执行抛
`sqlite3.OperationalError: duplicate column name` 由 try/except 吞掉）+ 其后
两条 backfill（`stage='execute' WHERE stage IS NULL`、`verdict_source='agent'
WHERE verdict_source IS NULL`）。这段代码从 2026-10 起就在，但没有任何测试 ——
改一条 ALTER / 调一次 backfill 的先后，只会在真库上第一次启动时炸。

覆盖：
  MIG-01 构造**旧 schema 库**（缺 stage/facts_sealed/facts_sealed_at/verdict_source/
         auto_snapshot/facts 等全部两段式新增物，且已有旧数据）→ 首次连接后
         列补齐、facts/auto_snapshot 表建出、backfill 生效；**第二次连接不抛、
         结果与第一次一致**（幂等）。
  MIG-02 backfill 只补 NULL：已有 stage='judge' / verdict_source='judge' 的行
         二次迁移后**不被改回**执行段默认值。
  MIG-03 迁移在所有列都已存在的新库上重复跑 = no-op：列集合、表集合、
         行数据三样都不变，且不抛。
  MIG-04 迁移后老行仍是**不可用**的旧记录：不回填 facts（facts 表为 0 行）、
         不造 stage 以外的会话状态 —— 与用户裁决「旧数据不回填 facts」一致。

纯结构回归：只用临时目录里的真 sqlite 文件，不碰真库、不需要设备。
"""
import io
import sqlite3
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


# 两段式（2026-12-25/26）之前的一版库外形：`_SCHEMA` 的 CREATE TABLE IF NOT
# EXISTS 与 CREATE INDEX IF NOT EXISTS 里的列都有（kind/run_id/verdict_source/
# expect_id…），但那一版**没有** stage / facts_sealed / facts_sealed_at /
# owner_token / anomalies 这几列，也没有 facts / auto_snapshot 两张表 ——
# 正是这些「ALTER 补列 + 新表」要走幂等迁移。
_LEGACY_SQL = """
CREATE TABLE sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  title TEXT,
  user_input TEXT,
  package TEXT,
  related TEXT,
  device TEXT,
  case_id INTEGER,
  status TEXT DEFAULT 'running',
  kind TEXT DEFAULT 'test',
  terminated INTEGER DEFAULT 0,
  terminate_reason TEXT,
  perm_intent_action TEXT,
  perm_intent_perm TEXT,
  perm_intent_at TEXT,
  perm_denied_keys TEXT,
  knowledge_shown INTEGER DEFAULT 0,
  knowledge_hint_keys TEXT,
  app_version TEXT,
  reversal_from TEXT,
  summary TEXT,
  report_path TEXT,
  started_at TEXT,
  finished_at TEXT
);
CREATE TABLE events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  seq INTEGER,
  kind TEXT,
  tool TEXT,
  detail TEXT,
  data_json TEXT,
  evidence TEXT,
  duration_ms INTEGER,
  started_at TEXT,
  call_id TEXT,
  created_at TEXT
);
CREATE TABLE findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  event_id INTEGER,
  status TEXT,
  expect TEXT,
  expect_id INTEGER,
  expect_label TEXT,
  actual TEXT,
  note TEXT,
  verdict_source TEXT,
  created_at TEXT
);
CREATE TABLE finding_events(
  finding_id INTEGER NOT NULL,
  event_id INTEGER NOT NULL,
  PRIMARY KEY(finding_id, event_id)
);
CREATE INDEX idx_events_session ON events(session_id, seq);
CREATE INDEX idx_findings_session ON findings(session_id);
"""

# 两段式（2026-12-25/26）新增、迁移必须补上的东西（旧库里这几列/表确实没有）
_TWO_STAGE_SESSION_COLS = ("stage", "facts_sealed", "facts_sealed_at",
                           "owner_token", "anomalies")
_TWO_STAGE_TABLES = ("facts", "auto_snapshot")


def _cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def _make_legacy(path):
    """造一个旧 schema 库（含旧数据），返回 (sid, fid, eid)。"""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_LEGACY_SQL)
        conn.execute(
            "INSERT INTO sessions (title,user_input,package,device,status,"
            "started_at) VALUES (?,?,?,?,?,?)",
            ("旧会话", "旧输入", "com.zui.calendar", "fake", "PASS",
             "2026-10-01T10:00:00.000"))
        sid = conn.execute("SELECT id FROM sessions").fetchone()[0]
        conn.execute(
            "INSERT INTO events (session_id,seq,kind,tool,detail,created_at)"
            " VALUES (?,?,?,?,?,?)",
            (sid, 1, "observe", "observe", "看", "2026-10-01T10:00:01.000"))
        eid = conn.execute("SELECT id FROM events").fetchone()[0]
        conn.execute(
            "INSERT INTO findings (session_id,event_id,status,expect,actual,"
            "note,created_at) VALUES (?,?,?,?,?,?,?)",
            (sid, eid, "PASS", "旧预期", "旧实测", "", "2026-10-01T10:00:02.000"))
        fid = conn.execute("SELECT id FROM findings").fetchone()[0]
        conn.commit()
        return sid, fid, eid
    finally:
        conn.close()


def _connect(dbobj):
    """走 SessionDB._conn()（迁移在这里发生），随后立刻关掉该线程本地连接、
    再用裸 sqlite 读回 —— Windows 上临时目录清理要求文件句柄已释放
    （SessionDB 的线程本地连接不会自己关）。"""
    conn = dbobj._conn()
    conn.commit()
    path = dbobj.path
    _close(dbobj)
    out = sqlite3.connect(path)
    out.row_factory = sqlite3.Row
    return out


def _snapshot(dbobj):
    """可比较的库形状快照：列集合 / 表集合 / 行数据（读完即关连接）。"""
    conn = _connect(dbobj)
    try:
        return _snapshot_of(conn)
    finally:
        conn.close()


def _snapshot_of(conn):
    shape = {
        "tables": sorted(_tables(conn)),
        "sessions_cols": sorted(_cols(conn, "sessions")),
        "events_cols": sorted(_cols(conn, "events")),
        "findings_cols": sorted(_cols(conn, "findings")),
        "rows": [],
    }
    for t in ("sessions", "events", "findings"):
        shape["rows"].append((
            t, [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY id")]))
    shape["counts"] = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                       for t in ("facts", "auto_snapshot")}
    return shape


def _close(dbobj):
    conn = getattr(dbobj._local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        dbobj._local.conn = None


# ─────────────────────────────────────────────────────────────── MIG-01
@case("MIG-01 旧 schema 库迁移跑两遍：首遍补齐两段式列/表 + backfill，二遍不抛且结果一致")
def mig01_legacy_first_then_second():
    with tempfile.TemporaryDirectory(dir=_tmp_parent()) as td:
        path = Path(td) / "legacy.db"
        sid, fid, eid = _make_legacy(path)

        # 迁移前确实是「旧库」：两段式的东西一样都没有
        raw = sqlite3.connect(str(path))
        try:
            for c in _TWO_STAGE_SESSION_COLS:
                assert c not in _cols(raw, "sessions"), f"夹具造错了：旧库不该有 {c}"
            for x in _TWO_STAGE_TABLES:
                assert x not in _tables(raw), f"夹具造错了：旧库不该有 {x}"
        finally:
            raw.close()

        # 首次迁移：新实例连同一个库
        first_db = dbm.SessionDB(path)
        try:
            first = _connect(first_db)
            s_cols = _cols(first, "sessions")
            t = _tables(first)
            missing = [c for c in _TWO_STAGE_SESSION_COLS if c not in s_cols]
            assert not missing, f"首遍迁移没补上 sessions 列：{missing}"
            missing = [x for x in _TWO_STAGE_TABLES if x not in t]
            assert not missing, f"首遍迁移没建出表：{missing}"
            # backfill：旧会话 stage 落到 execute
            stage = first.execute(
                "SELECT stage FROM sessions WHERE id=?", (sid,)).fetchone()[0]
            assert stage == "execute", f"旧会话 stage 应回填 execute，实际 {stage!r}"
            # 旧数据仍在（迁移不丢行）
            assert first.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
            assert first.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 1
        finally:
            first.close()
            _close(first_db)

        # 第二遍：新 SessionDB 实例再连同一个库（等于重启工具层）—— 不抛 = 幂等
        snap1 = _snapshot(dbm.SessionDB(path))
        second_db = dbm.SessionDB(path)
        try:
            second = _connect(second_db)
            assert second.execute(
                "SELECT stage FROM sessions WHERE id=?", (sid,)).fetchone()[0] == "execute"
        finally:
            second.close()
            _close(second_db)
        snap2 = _snapshot(dbm.SessionDB(path))

        assert snap1["tables"] == snap2["tables"], "两遍迁移后表集合不一致"
        assert snap1["sessions_cols"] == snap2["sessions_cols"], "两遍迁移后 sessions 列不一致"
        assert snap1["findings_cols"] == snap2["findings_cols"], "两遍迁移后 findings 列不一致"
        assert snap1["events_cols"] == snap2["events_cols"], "两遍迁移后 events 列不一致"
        assert snap1["rows"] == snap2["rows"], "两遍迁移后行数据被改动"
        assert snap1["counts"] == snap2["counts"], "两遍迁移后 facts/auto_snapshot 计数变了"


# ─────────────────────────────────────────────────────────────── MIG-02
@case("MIG-02 backfill 只补 NULL：已有 stage=judge / verdict_source=judge 的行二次迁移不被改写")
def mig02_backfill_only_null():
    with tempfile.TemporaryDirectory(dir=_tmp_parent()) as td:
        path = Path(td) / "legacy2.db"
        sid, fid, _eid = _make_legacy(path)
        # 先迁一遍把列补上，再写入「已是判定段 / 已盖章 judge」的行（模拟
        # 迁移后跑过两段式的库，下一次启动会再次走到同一段迁移代码）
        d1 = dbm.SessionDB(path)
        try:
            c = _connect(d1)
            c.execute("UPDATE sessions SET stage='judge', facts_sealed=1 WHERE id=?", (sid,))
            c.execute("UPDATE findings SET verdict_source='judge' WHERE id=?", (fid,))
            c.commit()
            # 再造一条老行（stage/verdict_source 为 NULL），验证只补空
            c.execute(
                "INSERT INTO sessions (title,status,started_at) VALUES (?,?,?)",
                ("老行2", "running", "2026-10-02T10:00:00.000"))
            c.execute(
                "INSERT INTO findings (session_id,status,expect,actual,created_at)"
                " VALUES (?,?,?,?,?)", (sid, "FAIL", "x", "y", "2026-10-02T10:00:01.000"))
            c.commit()
        finally:
            c.close()
            _close(d1)

        d2 = dbm.SessionDB(path)
        try:
            c = _connect(d2)   # 第二次迁移：ALTER 全抛 duplicate 被吞、backfill 再跑
            stage = c.execute("SELECT stage FROM sessions WHERE id=?", (sid,)).fetchone()[0]
            assert stage == "judge", f"已是判定段的会话被 backfill 改回了 {stage!r}"
            sealed = c.execute(
                "SELECT facts_sealed FROM sessions WHERE id=?", (sid,)).fetchone()[0]
            assert sealed == 1, f"facts_sealed 被迁移改动：{sealed!r}"
            vs = c.execute(
                "SELECT verdict_source FROM findings WHERE id=?", (fid,)).fetchone()[0]
            assert vs == "judge", f"已盖章 judge 的 finding 被 backfill 改回 {vs!r}"
            # 空值才被补
            rows = [tuple(r) for r in c.execute(
                "SELECT title,stage FROM sessions ORDER BY id")]
            assert rows[0] == ("旧会话", "judge"), rows
            assert rows[1] == ("老行2", "execute"), f"NULL stage 应补 execute：{rows}"
            nulls = [tuple(r) for r in c.execute(
                "SELECT expect,verdict_source FROM findings ORDER BY id")]
            assert nulls[0] == ("旧预期", "judge"), nulls
            assert nulls[1] == ("x", "agent"), f"NULL verdict_source 应补 agent：{nulls}"
        finally:
            c.close()
            _close(d2)


# ─────────────────────────────────────────────────────────────── MIG-03
@case("MIG-03 新库上重复迁移 = no-op：列/表/行三样不变且不抛")
def mig03_new_db_repeat_noop():
    with tempfile.TemporaryDirectory(dir=_tmp_parent()) as td:
        path = Path(td) / "fresh.db"
        d = dbm.SessionDB(path)
        try:
            sid = d.start_session(title="新会话", user_input="x", device="fake",
                                  run_id="run-mig03")
            # 造一张带证据的事件 + 一张事实卡（事实卡要绑带证据事件）
            shot = Path(_tmp_parent()) / "run-mig03" / "step01" / "shot.png"
            shot.parent.mkdir(parents=True, exist_ok=True)
            shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
            ev = d.log_event(sid, "observe", "observe", "看", {"package": "x"},
                             evidence=str(shot))
            d.add_fact(sid, 1, "观察点", "实测原文", event_id=ev)
        finally:
            _close(d)

        snap_a = _snapshot(dbm.SessionDB(path))
        for i in range(3):        # 再连三次，每次都等于再一次启动工具层
            d2 = dbm.SessionDB(path)
            try:
                c2 = _connect(d2)
                c2.close()        # 裸连接也要关，否则 Windows 清理临时目录报 WinError 32
            finally:
                _close(d2)
        snap_b = _snapshot(dbm.SessionDB(path))

        assert snap_a == snap_b, "重复迁移改动了库形状或数据"
        assert "facts" in snap_a["tables"] and "auto_snapshot" in snap_a["tables"]
        assert "stage" in snap_a["sessions_cols"]
        assert snap_a["counts"]["facts"] == 1, snap_a["counts"]


# ─────────────────────────────────────────────────────────────── MIG-04
@case("MIG-04 旧数据不回填 facts：迁移后 facts 表 0 行、旧会话状态不被改写")
def mig04_legacy_no_facts_backfill():
    with tempfile.TemporaryDirectory(dir=_tmp_parent()) as td:
        path = Path(td) / "legacy4.db"
        sid, _fid, _eid = _make_legacy(path)
        d = dbm.SessionDB(path)
        try:
            c = _connect(d)
            n = c.execute(
                "SELECT COUNT(*) FROM facts WHERE session_id=?", (sid,)).fetchone()[0]
            assert n == 0, f"旧数据被回填了 facts（用户裁决：不回填）：{n} 行"
            status = c.execute(
                "SELECT status FROM sessions WHERE id=?", (sid,)).fetchone()[0]
            assert status == "PASS", f"迁移改写了旧会话结论：{status!r}"
            cov = d.coverage_of(sid)
            assert cov["total"] == 0 and cov["ok"] is True, (
                f"旧会话不该凭空长出覆盖缺口：{cov}")
        finally:
            c.close()
            _close(d)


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
