# -*- coding: utf-8 -*-
"""探针D：终态关闭后 facts --list 的 sealed 字段 vs 库值（AC-01.6 口径核对）。"""
import via_lib
from via_lib import cli

r = cli("facts", "--id", "11", "--list")
print("rc=", r["rc"])
print("out=", (r["out"] or "")[:800])
