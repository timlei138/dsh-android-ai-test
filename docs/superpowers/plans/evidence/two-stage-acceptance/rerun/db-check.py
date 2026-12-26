# -*- coding: utf-8 -*-
"""复验快查：真库 sessions >= 71 的终态 + 事实包/事件侧写。只读。"""
import sqlite3

con = sqlite3.connect(r"file:D:/dsh/share_v2/toolkit/storage/test.db?mode=ro", uri=True)
con.row_factory = sqlite3.Row
rows = con.execute(
    "SELECT id, title, status, stage, facts_sealed, summary FROM sessions WHERE id >= 71 ORDER BY id"
).fetchall()
for r in rows:
    s = r["summary"] or ""
    print("#%s %-4s stage=%s sealed=%s %s | %s" % (
        r["id"], r["status"], r["stage"], r["facts_sealed"],
        (r["title"] or "")[:18], s[:52].replace("\n", " / ")))
print("running count:", con.execute(
    "SELECT count(*) FROM sessions WHERE status='running'").fetchone()[0])
