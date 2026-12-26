# -*- coding: utf-8 -*-
"""看 report --id 的真实输出 JSON 结构（供驱动断言用）。"""
import json
import os
import subprocess
import sys

TOOLS = r"D:\dsh\share_v2\toolkit\tools"
ROOT = r"D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-acceptance\cli-root"
env = dict(os.environ)
env["ANDROID_TEST_STORAGE"] = ROOT
env["ANDROID_TEST_RECORD"] = ROOT
env["PYTHONIOENCODING"] = "utf-8"
r = subprocess.run([sys.executable, TOOLS + r"\session.py", "report", "--id", "14"],
                   env=env, capture_output=True, text=True, encoding="utf-8",
                   cwd=TOOLS, timeout=60)
print("rc =", r.returncode)
for i, line in enumerate((r.stdout or "").strip().splitlines()):
    print(f"--- line {i}: {line[:220]}")
