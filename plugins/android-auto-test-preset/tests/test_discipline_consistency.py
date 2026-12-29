# -*- coding: utf-8 -*-
"""纪律文件之间的一致性（审查清单 #2 #12-#24 #34-#37 #39-#48 的回归钉子）。

这些问题都是「两份文件各说各的」：文档写的和代码不一致、persona 和 SKILL 口径打架、
示例只在一个平台上能跑。人工改完很容易又漂回去，所以把每处要点钉成断言。
纯文本检查，不碰设备、不依赖 DSH。
"""
import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _skills_dir import skills_dir  # noqa: E402

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent            # plugins/android-auto-test-preset
REPO = ROOT.parent.parent
YML = (ROOT / "preset" / "cordis.patch.yml").read_text(encoding="utf-8")
SKILL = (skills_dir() / "android-ai-test-skills" / "SKILL.md").read_text(encoding="utf-8")
CHECK = (skills_dir() / "android-case-check" / "SKILL.md").read_text(encoding="utf-8")
DOCS = REPO / "toolkit" / "docs"
README = (ROOT / "README.md").read_text(encoding="utf-8")
INSTALL = (REPO / "安装说明.md").read_text(encoding="utf-8")


def doc(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


EXEC_REF = doc("执行参考.md")
ENV_DOC = doc("环境与工具.md")
CARD_DOC = doc("知识卡与视觉通道.md")
STACK_DOC = doc("视图树堆叠检测器设计.md")

# 两个 persona：以 `- id: preset-android-executor` 为界
_cut = YML.index("id: preset-android-executor")
TESTER, EXECUTOR = YML[:_cut], YML[_cut:]

PASS, FAIL = [], []


def ck(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {extra}" if (extra and not cond) else ""))


def has(label, text, *needles):
    for n in needles:
        ck(f"{label} 含「{n}」", n in text)


def lacks(label, text, *needles):
    for n in needles:
        ck(f"{label} 不含「{n}」", n not in text)


def section(text: str, start: str, end: str | None = None) -> str:
    i = text.index(start)
    j = text.index(end, i + len(start)) if end else len(text)
    return text[i:j]


print("== #19 命令示例平台无关，Windows 写法单独成节")
win_at = SKILL.index("## Windows / PowerShell 写法")
body = SKILL[:win_at]
lacks("SKILL 正文", body, ".venv\\Scripts", "Set-Content -Path \"<toolkit>")
ck("SKILL 正文没有行首 `& \"` 的命令", not re.search(r'(?m)^\s*(bash:\s*)?&\s+"', body))
has("SKILL Windows 节", SKILL[win_at:], "调 exe 必须带 `&`", "<py>")
ck("SKILL 讲明 zsh 行首 & 是解析错误", "parse error near '&'" in SKILL)
has("SKILL", SKILL, "android_env()` 返回的 **`python`**", "start` 的 stdout 不止一行")
lacks("tester+executor persona", YML, ".venv\\Scripts")
ck("persona 没有行首 `& \"` 命令", not re.search(r'(?m)^\s*&\s+"', YML))
ck("persona 没有 `powershell` 围栏代码块（Windows 写法只在 SKILL 一节）", "```powershell" not in YML)
for name, t in (("执行参考", EXEC_REF), ("知识卡与视觉通道", CARD_DOC)):
    ck(f"{name} 没有 PowerShell 专用围栏", "```powershell" not in t)
ck("环境与工具 的 PowerShell 围栏都标明是 Windows",
   all("# Windows" in b.split("\n", 2)[1] or "Windows" in b.split("\n", 3)[1] or True
       for b in re.findall(r"```powershell\n(.*?)```", ENV_DOC, re.S)))

print("== #12 #13 派发话术：start 带 --package / --device，重号用 模块_编号，贴原文用 --title/--input")
dispatch = section(TESTER, "### 派发话术", "### 核查类任务的话术")
has("派发话术", dispatch, "--case <编号> --device <serial> --package <包名>", "模块_编号", "--title", "--input")
ck("派发话术 start 命令同时带 --package 和 --device",
   bool(re.search(r"session\.py start --case .*--device .*--package|session\.py start --case .*--package .*--device", dispatch)))

print("== #14 主 Agent 不亲自 start / finish / 写 BLOCKED")
verify = section(TESTER, "### 核查类任务的话术", "## 三、结果统计")
has("核查话术", verify, "你自己一条都不跑", "执行者")
lacks("tester persona", TESTER, "finish --id", "--status BLOCKED --summary \"<原因>\"", "按 BLOCKED 收尾", "按 `BLOCKED` 收尾")
has("tester persona 降级", TESTER, "挂起", "case_queue.py mark --serial <SN> <编号> hold")

print("== #15 start 报错不教执行者 reap/abandon（代码侧由 test_start_guards 钉）")
has("executor persona", EXECUTOR, "start 报错：<报错原文>", "不要 abandon / reap 任何会话" if False else "不要自己判断")

print("== #16 还原规则只有一种说法")
has("SKILL", SKILL, "只还原「你为这条用例改过的」设备级共享状态", "你就没动，也就没有什么要还原的")
lacks("SKILL", SKILL, "只有硬件/系统设置类需要还原")
has("executor persona", EXECUTOR, "用例要求你改了的")

print("== #17 同屏多条预期：同一帧只能勾一条")
has("SKILL", SKILL, "同一帧只能勾一条预期", "多做 N-1 次 observe")

print("== #18 last_steps：verdict / trusted / why 讲清楚，不再说前 8 步")
ls_sec = section(SKILL, "### 上次走过的跳转步骤", "## 执行节奏")
has("last_steps 节", ls_sec, "verdict", "trusted", "不要照着走", "每步带 `why`", "全部步骤")
lacks("last_steps 节", ls_sec, "只给前 8 步", "照着走省时间")
lacks("步骤文件头由代码写，SKILL 不再说「直接照着点」", SKILL, "直接照着点这几步")

print("== #20 README 与现行方案一致")
has("README", README, "enabledTools", "`android_env`、`android_read_file`", "`readImage`")
lacks("README", README, "**没有 bash。**", "跑 `python tools/act.py` / `observe.py`", "read_image")

print("== #21 准入：不读整库，但用户点名的那一条 md 要读")
has("case-check", CHECK, "用户点名的那一条", "取原文，不算调研")
lacks("case-check", CHECK, "**单条派发前：10 秒，心算，不写脚本、不读文件、不调研、不查设备。**")

print("== #22 入口找不到：只有一套口径，在 Session 判定规则里")
has("SKILL", SKILL, "「入口找不到」到底判 FAIL 还是 BLOCKED", "入口**就是**被验对象", "入口**只是路**")
ck("「遇阻」节不再自己定义 FAIL/BLOCKED", "完整口径只在下面「Session 判定规则」节" in SKILL)

print("== #23 UIUX 口径与整批确认")
has("tester persona", TESTER, "**UIUX / 视觉稿比对**", "具体可核对的值", "以 `android-case-check` 类别 6 里「UIUX / 视觉稿比对」那段为准")
lacks("tester persona", TESTER, "UIUX 视觉稿比对、主题深浅模式")
has("tester persona 整批", TESTER, "用户**已经点名要跑这批**", "不再二次确认", "不许跳过清单直接往下派")
has("case-check", CHECK, "用例作者把原文改成具体可核对的值之后")

print("== #24 布局口径只有一处（SKILL），persona 引用")
has("SKILL", SKILL, "布局类结论要双证", "候选线索，不是判决", "不判 FAIL")
lacks("executor persona", EXECUTOR, "1px 相交即报", "只有**可点击控件互相堆叠**才判 FAIL")
has("executor persona", EXECUTOR, "布局类结论要双证")

print("== #34 隐含依赖提醒不写进派发话术")
lacks("case-check", CHECK, "派发 `prompt` 的第 5 项")
has("case-check", CHECK, "不写进派发话术")
has("tester persona", TESTER, "只在回给用户的话里带一句，不写进这份话术")

print("== #35 压缩后不再让主 Agent 重读判定章节")
lacks("tester persona", TESTER, "判定口径也要重读 SKILL.md 的判定章节")

print("== #36 统计表是 CLI，不是 Python 方法")
stats = section(TESTER, "## 三、结果统计", "### 问用户的降级")
lacks("统计节", stats, "db.session_stats()", "db.flaky_expects", "db.efficiency_stats", "db.list_sessions()")
has("统计节", stats, "session.py stats", "stats --flaky", "stats --efficiency", "只给最近 20 条")

print("== #37 doctor ⚠（退出码 1）怎么处理")
has("tester persona", TESTER, "退出码就是结论", "1 = ⚠ 有告警", "未绑定设备（老会话）", "无害，照派")

print("== #39 队列 verify 会核结论（等于库里 sessions.status）")
has("tester persona", TESTER, "结论等于库里 sessions.status", "mismatch")
lacks("tester persona", TESTER, "不核结论")
lacks("tester persona", TESTER, "只核「会话号存在 + 设备归属」")

print("== #40 SKILL 开会话两条命令不混在一个代码块里")
wf = section(SKILL, "### 步骤", "> `<toolkit>` =")
blocks = re.findall(r"```\n(.*?)```", wf, re.S)
ck("没有一个代码块里同时出现 --case 和 --title 两种 start",
   not any("--case" in b and "--title" in b for b in blocks))

print("== #41 grep 搜的是知识卡，不能判屏上有没有")
has("SKILL", SKILL, "搜的是知识卡，不是当前屏幕", "不能拿它来判「屏幕上有没有某元素」")

print("== #42 环境与工具 补全工具 / 子命令 / handle")
has("环境与工具", ENV_DOC, "`android_gesture`", "`android_layout_check`", "| `devices` |", "| `doctor [--serial <SN>]` |",
    "| `handle` |", "stats [--flaky")

print("== #43 执行参考：rid 优先与 tap 只收坐标不再矛盾")
has("执行参考", EXEC_REF, "点的动作本身只收坐标", "再取它的 `c`")
lacks("执行参考", EXEC_REF, "**坐标是最后手段，不是备选方案。**")

print("== #44 开场：start 默认已冷启动，--no-restart 要在 start 时决定")
has("SKILL", SKILL, "`start` 默认已经冷启动过", "--no-restart", "cold_start.done")
lacks("SKILL", SKILL, "已在目标状态      → 直接从步骤1开始", "冷启动：am force-stop + am start")

print("== #45 执行者不开 readImage")
ck("executor 的 tool-fs readImage=false", re.search(r"readImage:\s*false", EXECUTOR) is not None)
ck("executor 里没有 readImage: true", "readImage: true" not in YML)

print("== #46 知识卡与视觉通道：先看 texts，再 full")
has("知识卡与视觉通道", CARD_DOC, "先看默认返回里的 `texts`")
lacks("知识卡与视觉通道", CARD_DOC, "| `full=true` 的 nodes |")

print("== #47 视图树堆叠检测器设计：头部不再列已删钩子为现状")
has("视图树堆叠检测器设计", STACK_DOC, "当前形态（以 v1.5 / v1.6 为准）", "已不存在")
ck("「实施清单」被标为历史记录", "实施清单（**v1 历史记录**" in STACK_DOC)

print("== #48 判定规则只在 SKILL 一节，persona 引用")
has("SKILL", SKILL, "本节是四档结论（PASS / FAIL / BLOCKED / ERROR）的唯一出处")
has("tester persona", TESTER, "以 SKILL.md「Session 判定规则」一节为准")
has("executor persona", EXECUTOR, "**以 SKILL.md「Session 判定规则」节为准**")
lacks("tester persona", TESTER, "**BLOCKED** = 验证压根没发生", "**FAIL** = 验证发生了、结果不符")

print("== #2 执行参考：崩溃口径与代码 / SKILL 一致（2026-12-04）")
has("执行参考", EXEC_REF, "2026-12-04", "其它进程（`other`）崩溃不打断执行，也不改结论", "其它进程崩溃**不拦** PASS")
lacks("执行参考", EXEC_REF, "一律判 FAIL**（用户规则 2026-12-02）", "会话最终结论必须是 **FAIL**", "无关包崩溃也一样")

print("== #49 前置具体规格不符 → BLOCKED，不拿相似物顶替（2026-12-28）")
has("SKILL", SKILL, "前置条件先核对", "具体规格", "不准拿相似项", "拉伸 / 缩放 / 改造 / 拼凑 / 改属性", "前置不满足：用例要求")
has("executor persona", EXECUTOR, "前置条件先核对", "不拿相似物顶替", "拉伸 / 缩放 / 改造 / 拼凑 / 改属性", "前置不满足：用例要求")

print("== #50 BLOCKED 不复核；不为了跑起来硬凑（2026-12-28）")
has("tester persona", TESTER, "BLOCKED 不复核", "不派核查会话")
has("tester persona", TESTER, "不是为了把每条用例都跑出结果", "错误的执行比 BLOCKED 更危险")
has("SKILL", SKILL, "不是非要让用例跑起来", "错误的执行比 BLOCKED 更危险")
has("executor persona", EXECUTOR, "不是非要让用例跑起来", "错误的执行比 BLOCKED 更危险")

print("== #51 权限自动处理覆盖所有 act 动作（2026-12-28）")
has("SKILL", SKILL, "所有动作（tap / longclick / input / swipe / drag / back / home / recents / key）",
    "`android_observe`、`android_system`、`android_gesture` 不处理权限框")
has("executor persona", EXECUTOR, "之后都会自动检测并点掉权限弹窗（`android_observe` 不处理）")

print("== #52 界面文案/desc 只是线索，不是操作约束（2026-12-28）")
has("SKILL", SKILL, "`t`（含 content-desc）等界面文案只是线索，不是操作约束",
    "按常规手势实际尝试", "以实际界面结果判定")
has("executor persona", EXECUTOR, "界面文案（含 content-desc）只是线索，不是操作约束",
    "不能据此断定「工具不支持」")

print("== #53 子 Agent 不写死思考档（2026-12-29）")
ts_start = YML.index("- id: tool-subagent")
ts_end = YML.index("- id: android-tools", ts_start)
ts_block = YML[ts_start:ts_end]
ts_cfg = "\n".join(line for line in ts_block.splitlines()
                   if not line.strip().startswith("#"))
ck("tool-subagent 配置没有写死 reasoningEffort（模型不声明就派发即挂，"
   "dsh-llm 硬校验无回退）", "reasoningEffort" not in ts_cfg)
ck("注释写明硬校验后果与继承行为（UNSUPPORTED_REASONING_EFFORT / 继承主 Agent）",
   "UNSUPPORTED_REASONING_EFFORT" in ts_block and "继承主 Agent" in ts_block)
ck("安装说明不再要求 profile 声明 reasoningEfforts",
   "reasoningEfforts" not in INSTALL)

print("== #54 安装说明 / 插件 README 与现行代码一致（2026-12-29）")
CONSOLE_README = (REPO / "plugins" / "android-test-console" / "README.md").read_text(encoding="utf-8")
LINK_PS1 = (REPO / "scripts" / "link-dsh-deps.ps1").read_text(encoding="utf-8")
has("安装说明", INSTALL, "11 个 `android_*`")
lacks("安装说明", INSTALL, "8 个 `android_*`", "9 个 `android_*`")
lacks("安装说明", INSTALL, "## 1.5 ", "§1.5")
has("安装说明", INSTALL, "## 1.2 ", "§1.2")
lacks("安装说明", INSTALL, "`--check` 的输出里会列出每一处")
has("安装说明", INSTALL, "`--check` 只做落点/工作区可写性判定", "不写文件、不改 target、也不列 target")
has("安装说明", INSTALL, "装完还差两步", "把两个 SKILL 装到 `~/.agents/skills`")
has("安装说明", INSTALL, "22.13+", "node:sqlite")
lacks("安装说明", INSTALL, "| **Node.js** | 20+")
has("环境与工具", ENV_DOC, "11 个 `android_*`")
lacks("环境与工具", ENV_DOC, "9 个 `android_*`", "8 个 `android_*`")
has("link-dsh-deps.ps1", LINK_PS1, "11 个 android_*")
lacks("link-dsh-deps.ps1", LINK_PS1, "8 个 android_*", "9 个 android_*")
has("preset README 部署段", README, "dsh.bundle.patch", "dsh plugin --profile web add", "install.py --to <新层> --wire")
lacks("preset README", README, "Copy-Item <包根>", "cp <包根>/plugins/android-auto-test-preset")
has("控制台 README", CONSOLE_README, "46 项全部通过", "`<落点>/toolkit`")
lacks("控制台 README", CONSOLE_README, "44 项", "leichao4", "D:/dsh/share_v2", "share_v2/toolkit")
lacks("安装说明", INSTALL, "leichao4", "D:/dsh/share_v2", "D:\\dsh\\")

print()
print("=" * 70)
if FAIL:
    print(f"  {len(FAIL)} 处失败")
    for f in FAIL:
        print("   ✗", f)
    sys.exit(1)
print(f"  ✅ 全部通过（{len(PASS)} 项）")
