# -*- coding: utf-8 -*-
"""install.py 铺出来的层是否完整（清单 #7）+ --wire 对空 target 的改写（清单 #9）。

不跑 pip / doctor：只调 `lay_code`（纯拷文件）和 `TARGET_RE`。
`install.py` 在仓库根（toolkit 的上一层）；单独拿 toolkit 目录跑时没有它，跳过。
"""
import importlib.util
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT / "tools"))
from common import ensure_utf8_stdio  # noqa: E402

ensure_utf8_stdio()  # GBK 控制台单独运行时，emoji 才不会 UnicodeEncodeError
INSTALL = REPO / "install.py"

if not INSTALL.is_file():
    print("skip: 没有 install.py（只有 toolkit 目录）")
    sys.exit(0)

spec = importlib.util.spec_from_file_location("dsh_install", INSTALL)
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


with tempfile.TemporaryDirectory() as td:
    to = Path(td) / "layer"
    buf = io.StringIO()
    with redirect_stdout(buf):
        inst.lay_code(REPO, to)
    lay_out = buf.getvalue()
    check("DOC_FILES 里的文件在仓库根都存在", all((REPO / f).is_file() for f in inst.DOC_FILES),
          str(inst.DOC_FILES))
    check("铺代码不报「文档没拷全」", "文档没拷全" not in lay_out, lay_out)
    tk = to / "toolkit"
    check("装出来的层有 webui 前端（index.html）", (tk / "webui" / "index.html").is_file())
    check("装出来的层有 webui/app.js", (tk / "webui" / "app.js").is_file())
    check("装出来的层有 docs/（SKILL 要求「碰到再读」）", (tk / "docs" / "执行参考.md").is_file())
    check("webui.py 本身也在", (tk / "webui.py").is_file())
    check("不带 .venv / storage 历史", not (tk / ".venv").exists())
    # Android 测试控制台插件（host + client 两个入口）必须随层铺出
    console = to / "plugins" / "android-test-console"
    check("装出来的层有测试控制台插件 host 入口（lib/index.mjs）", (console / "lib" / "index.mjs").is_file())
    check("装出来的层有测试控制台插件 client 入口（lib/client.js）", (console / "lib" / "client.js").is_file())
    check("装出来的层有测试控制台插件清单与 cordis 补丁",
          (console / "package.json").is_file() and (console / "cordis.patch.yml").is_file())
    check("装出来的层有测试控制台插件说明（README.md）", (console / "README.md").is_file())
    check("装出来的层仍保留旧的 tools 插件与 preset",
          (to / "plugins" / "android-tools-plugin" / "cordis.patch.yml").is_file()
          and (to / "plugins" / "android-auto-test-preset" / "preset" / "cordis.patch.yml").is_file())
    # 测试控制台的 cordis.patch.yml 必须带可被 --wire 改写的 target: 行
    cp = console / "cordis.patch.yml"
    if cp.is_file():
        cp_text = cp.read_text(encoding="utf-8")
        check("测试控制台 cordis.patch.yml 有 target: 行且 name/id 正确",
              any(inst.TARGET_RE.match(l.rstrip("\n")) for l in cp_text.splitlines())
              and "android-test-console" in cp_text
              and "@local/dsh-android-test-console" in cp_text)

check("TOOLKIT_SKIP 不再含 webui / docs",
      "webui" not in inst.TOOLKIT_SKIP and "docs" not in inst.TOOLKIT_SKIP, str(inst.TOOLKIT_SKIP))

# #9：--wire 的正则要能改写空 target（默认值不再是某台 Windows 机器的路径）
line = "        target: ''\n"
m = inst.TARGET_RE.match(line.rstrip("\n"))
check("TARGET_RE 命中空 target 行", bool(m) and m.group(1).strip() == "target:")

# --wire 的改写清单必须覆盖 4 处 target（tools 插件 1 + preset 2 + 测试控制台 1）
wire_files = getattr(inst, "WIRE_TARGET_FILES", ())
check("--wire 改写清单含测试控制台插件的 cordis.patch.yml",
      "plugins/android-test-console/cordis.patch.yml" in wire_files, str(wire_files))
check("--wire 改写清单仍含旧的 tools 插件与 preset",
      "plugins/android-tools-plugin/cordis.patch.yml" in wire_files
      and "plugins/android-auto-test-preset/preset/cordis.patch.yml" in wire_files, str(wire_files))
_wire_src = INSTALL.read_text(encoding="utf-8")
check("--wire 文案已从 3 处改为 4 处（不再有「3 处 config.target/target」）",
      "4 处" in _wire_src and "3 处" not in _wire_src)

# 测试临时目录（tempfile 默认落在 toolkit 根）铺代码时必须跳过，
# 否则残留目录被整棵拷进新层、拖慢 install。
check("测试临时目录被跳过（start_guard_/tmp*/fail_closed_ 等）",
      all(inst._is_test_tmp(n) for n in
          ("start_guard_abc", "tmp47wh97pn", "fail_closed_x", "webui_guard_y"))
      and not any(inst._is_test_tmp(n) for n in
                  ("tools", "tests", "assets", "docs", "webui", "scripts")))

print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
