"""调试：看最近会话的 findings 分布（排查「已勾过」误报）。"""
import json
from via_lib import q

for r in q("SELECT id, session_id, expect_id, status, verdict_source, note FROM findings ORDER BY id DESC LIMIT 8"):
    print(json.dumps(r, ensure_ascii=False))
