"""调试：打印 facts 表结构与最近行。"""
import json
from via_lib import q

print(json.dumps(q("SELECT sql FROM sqlite_master WHERE name='facts'"), ensure_ascii=False))
for r in q("SELECT * FROM facts ORDER BY id DESC LIMIT 4"):
    print(json.dumps(r, ensure_ascii=False))
