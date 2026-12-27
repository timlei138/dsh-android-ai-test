# -*- coding: utf-8 -*-
"""给执行者看的说明必须与属主校验一致：handle 是整串 `sid:owner_token`。

带 owner_token 的会话拒绝裸 sid（common._set_handle_env / session._sid_or_exit），
所以说明里教「只取 N」或写命令不带 --handle，照做一定被拒。
"""
import io
import re
import sys
from pathlib import Path

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
INDEX = REPO / "plugins" / "android-tools-plugin" / "lib" / "index.js"
DOCS = ([REPO / "skills" / "android-ai-test-skills" / "SKILL.md",
         REPO / "plugins" / "android-auto-test-preset" / "preset" / "cordis.patch.yml"]
        + sorted((ROOT / "docs").glob("*.md")))

BARE_SID = re.compile(r"handle=N\b|handle=\d|--handle N\b|只取 N|整数 N|\"handle\":\"N\"|返回的 sid")
WRITE_CMD = re.compile(r"(session\.py[\"']?\s+|^\s*)(finish|check|finding|findings-batch)\s+--")


def scan(paths, bad_line):
    return [f"{p.name}:{n}" for p in paths
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if bad_line(line)]


def main() -> int:
    checks = [
        ("说明与工具描述不教裸 sid 当 handle",
         scan(DOCS + [INDEX], BARE_SID.search)),
        ("写命令示例都带 --handle",
         scan(DOCS, lambda line: WRITE_CMD.search(line) and "--handle" not in line)),
    ]
    for name, bad in checks:
        print(f"  [{'FAIL' if bad else 'PASS'}] {name}" + (f" -> {bad}" if bad else ""))
    return 1 if any(bad for _, bad in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
