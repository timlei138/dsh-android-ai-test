# -*- coding: utf-8 -*-
"""android-tools-plugin/lib/index.js 的行为（清单 #3、#4 的插件侧）。

DSH 的 `@deepseek-ai/schemastery` / `dsh-tools` 在这台机器上不一定有，
所以在临时目录里放两个最小桩（schemastery 返回任意可链式调用的对象；
defineTool 原样返回定义），再用 node 真跑 index.js：

  · 不给 enabledTools：注册全部 11 个 android_* 工具；
  · 给 enabledTools=[android_env, android_read_file]：只注册这两个（#3）；
  · android_perm 带 handle 参数，调用时转成 `--handle`（#4）；
  · android_vision / android_layout_check 也收 handle 并透传
    （多设备下事件归属靠它，2026-12-29 执行者上报）。

没有 node 就整体 SKIP（不算失败）。
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT.parent / "android-tools-plugin" / "lib" / "index.js"

if not shutil.which("node"):
    print("SKIP: 没有 node")
    sys.exit(0)

SCRIPT = r"""
import { apply, makeRegister } from './lib/index.js'

function run(config) {
  const registered = []
  const ctx = { tools: { register: (t) => registered.push(t) }, shell: {} }
  apply(ctx, config)
  return registered
}
const all = run({ target: '/x' })
const only = run({ target: '/x', enabledTools: ['android_env', 'android_read_file'] })

// execute 调用桩：捕获每次透传给工具脚本的 stdin 参数
const captures = []
const ctx2 = {
  tools: { register: () => {} },
  shell: {
    resolve: (r) => r,
    execute: async (spec) => { captures.push(JSON.parse(spec.stdin)); return { result: async () => ({ stdout: '{"ok":true}', stderr: '', exitCode: 0 }) } },
  },
}
const regs = []
ctx2.tools.register = (t) => regs.push(t)
apply(ctx2, { target: '/x' })
const find = (name) => regs.find((t) => t.name === name)
await find('android_perm').execute({ package: 'p', grant: 'CAMERA', handle: '12', serial: 'SN1' }, {})
await find('android_vision').execute({ image: 'i.png', prompt: 'q', handle: '34' }, {})
await find('android_layout_check').execute({ evidence: 'e', handle: '56' }, {})

console.log(JSON.stringify({
  all: all.map((t) => t.name),
  only: only.map((t) => t.name),
  permParams: Object.keys(find('android_perm').parameters),
  permArgs: captures[0] && captures[0].args,
  visionParams: Object.keys(find('android_vision').parameters),
  visionArgs: captures[1] && captures[1].args,
  layoutParams: Object.keys(find('android_layout_check').parameters),
  layoutArgs: captures[2] && captures[2].args,
}))
"""

with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    (td / "lib").mkdir()
    shutil.copy2(PLUGIN, td / "lib" / "index.js")
    (td / "package.json").write_text(json.dumps({"type": "module"}), encoding="utf-8")
    for pkg, body in (
        ("@deepseek-ai/schemastery",
         "const chain = new Proxy(function () {}, { get: () => chain, apply: () => chain });\n"
         "export default chain\n"),
        ("@deepseek-ai/dsh-tools", "export const defineTool = (d) => d\n"),
    ):
        d = td / "node_modules" / pkg
        d.mkdir(parents=True)
        (d / "package.json").write_text(
            json.dumps({"name": pkg, "type": "module", "main": "index.js"}), encoding="utf-8")
        (d / "index.js").write_text(body, encoding="utf-8")
    (td / "t.mjs").write_text(SCRIPT, encoding="utf-8")
    r = subprocess.run(["node", "t.mjs"], cwd=td, capture_output=True, text=True, timeout=60)

fails = []


def arg_after(args, flag):
    """args 里 flag 后面的那个值；没有就 None。"""
    if not args or flag not in args:
        return None
    return args[args.index(flag) + 1]


def ck(name, cond, extra=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  -> {extra}" if (extra and not cond) else ""))
    if not cond:
        fails.append(name)


ck("node 能跑通 index.js", r.returncode == 0, (r.stderr or r.stdout)[-600:])
if r.returncode == 0:
    out = json.loads(r.stdout.strip().splitlines()[-1])
    ck("不限制时注册 11 个工具", len(out["all"]) == 11, str(out["all"]))
    ck("enabledTools 限制后只剩 android_env / android_read_file",
       sorted(out["only"]) == ["android_env", "android_read_file"], str(out["only"]))
    ck("android_perm 有 handle 参数", "handle" in out["permParams"], str(out["permParams"]))
    ck("android_perm 把 handle 转成 --handle 12",
       arg_after(out["permArgs"], "--handle") == "12", str(out["permArgs"]))
    ck("android_vision 有 handle 参数", "handle" in out["visionParams"], str(out["visionParams"]))
    ck("android_vision 把 handle 转成 --handle 34",
       arg_after(out["visionArgs"], "--handle") == "34", str(out["visionArgs"]))
    ck("android_layout_check 有 handle 参数", "handle" in out["layoutParams"], str(out["layoutParams"]))
    ck("android_layout_check 把 handle 转成 --handle 56",
       arg_after(out["layoutArgs"], "--handle") == "56", str(out["layoutArgs"]))

print()
if fails:
    print(f"  {len(fails)} 处失败")
    sys.exit(1)
print("  ✅ 全部通过")
