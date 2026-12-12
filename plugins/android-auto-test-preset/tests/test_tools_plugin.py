# -*- coding: utf-8 -*-
"""android-tools-plugin/lib/index.js 的行为（清单 #3、#4 的插件侧）。

DSH 的 `@deepseek-ai/schemastery` / `dsh-tools` 在这台机器上不一定有，
所以在临时目录里放两个最小桩（schemastery 返回任意可链式调用的对象；
defineTool 原样返回定义），再用 node 真跑 index.js：

  · 不给 enabledTools：注册全部 11 个 android_* 工具；
  · 给 enabledTools=[android_env, android_read_file]：只注册这两个（#3）；
  · android_perm 带 handle 参数，调用时转成 `--handle`（#4）。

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

// android_perm：参数里有 handle，且 execute 会把它转成 --handle
const perm = all.find((t) => t.name === 'android_perm')
let captured = null
const ctx2 = {
  tools: { register: () => {} },
  shell: {
    resolve: (r) => r,
    execute: async (spec) => { captured = JSON.parse(spec.stdin); return { result: async () => ({ stdout: '{"ok":true}', stderr: '', exitCode: 0 }) } },
  },
}
const regs = []
ctx2.tools.register = (t) => regs.push(t)
apply(ctx2, { target: '/x' })
const perm2 = regs.find((t) => t.name === 'android_perm')
await perm2.execute({ package: 'p', grant: 'CAMERA', handle: '12', serial: 'SN1' }, {})

console.log(JSON.stringify({
  all: all.map((t) => t.name),
  only: only.map((t) => t.name),
  permParams: Object.keys(perm.parameters),
  permArgs: captured && captured.args,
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
       out["permArgs"] and "--handle" in out["permArgs"]
       and out["permArgs"][out["permArgs"].index("--handle") + 1] == "12", str(out["permArgs"]))

print()
if fails:
    print(f"  {len(fails)} 处失败")
    sys.exit(1)
print("  ✅ 全部通过")
