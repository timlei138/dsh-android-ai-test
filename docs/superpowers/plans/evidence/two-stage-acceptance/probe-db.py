# -*- coding: utf-8 -*-
"""检查上一轮 CLI 驱动跑剩的 cli-root/test.db：AC05.4 的 findings verdict_source 实际值。"""
import sqlite3

root = r"D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-acceptance\cli-root"
conn = sqlite3.connect(root + r"\test.db")
conn.row_factory = sqlite3.Row
for r in conn.execute("SELECT id, status, stage FROM sessions ORDER BY id").fetchall():
    fs = conn.execute(
        "SELECT expect_id, status, verdict_source FROM findings WHERE session_id=?",
        (r["id"],)).fetchall()
    print(f"session #{r['id']} status={r['status']} stage={r['stage']} findings=" +
          str([(f["expect_id"], f["status"], f["verdict_source"]) for f in fs]))
