# Android 自动化测试 preset

> 本文描述**现行**方案。2026-10-27 的第一版（执行者用 bash 跑 `act.py` / `observe.py`、主 Agent 没有 bash）
> 已经被取代，那些说法不要再信。真源是 `preset/cordis.patch.yml`；
> `tests/test_preset.py` 与 `tests/test_tools_plugin.py` 钉住下面的能力划分。
>
> **为什么重建**：旧方案（`android-runner-preset`，历史参考）给子 Agent 只挂
> `android_case` 一个工具，然后用 18851 行 Python 补回被剥夺的能力。
> 结论：**那 18851 行大部分在防 AI 出错，而 AI 本来不会犯那些错。**
> 新方案：放开工具的权限，把纪律写进 SKILL，**把真正不能靠自觉的闸门放进工具层代码**。

---

## 两个 preset

### `android-tester`（主 Agent，order 50）

职责三块：**用例分发**（含准入判定、队列落盘、占用裁决）、**工具检查**、**结果统计**。
**不碰屏幕、不执行用例、不判定执行结果**（判 PASS / FAIL / BLOCKED 是执行者的事）。

| 能力 | 有没有 | 用来干什么 |
|---|---|---|
| `subagent`（只能派 `android-executor`，`maxDepth: 1`） | ✅ | 派发，一条用例一个执行者 |
| `bash` | ✅（可后台） | 只跑：`session.py doctor / devices / list / stats / reap --dry-run`、`case_queue.py`。**不 `start` / `finish`** |
| 只读文件（read / glob / grep） | ✅ | 读用例 md、SKILL、看运行产物；`write` / `edit` 关闭 |
| skill | ✅ | 先加载 `android-case-check` 再派发 |
| `android_*` 工具 | **只有 `android_env`、`android_read_file`** | 工具检查、读用例原文。其余 9 个（act / observe / state / gesture / system / read / vision / layout_check / perm）**按名字关掉**（`android-tools` 的 `enabledTools`） |

最后一行是关键：`handle` 是可选参数，不传就退回会话指针，主 Agent 要是能调 `android_act`，
它的点击会记进仍在 `running` 的执行者会话。所以不靠 persona「请不要」，而是不注册。

### `android-executor`（执行子 Agent，order 51）

**按用例执行、如实记录**，不派发、不判占用、不碰队列。

| 能力 | 有没有 | 说明 |
|---|---|---|
| `android_*` 全部 11 个 | ✅ | **动设备、看屏幕一律走它们**（参数是结构化 JSON，不走 shell） |
| `bash` | ✅ | **只用来跑 `session.py`**（开会话 / 勾断言 / 收尾）。**不要**用 bash 调 `act.py` / `observe.py` —— 那会绕过 `handle` 归属保护 |
| 只读文件 | ✅ | 读 SKILL.md、知识卡、用例 md；`write` / `edit` 关闭 —— 跑不通如实报，不许改工具层 |
| `readImage` | ❌ | **看图只走 `android_vision`**；让模型直接读截图会把整张图喂进上下文（全流程最贵的一步） |
| `subagent` | ❌ | 不能再往下派 |

> 为什么仍然关 write / edit：用户明确要求过「不允许自己改代码」。
> 让它能跑 `session.py` 不等于能改源码；后者会在跑不通时去改工具层，掩盖真问题。

---

## 谁说了算（防重复）

同一条规则只写在一处，其余地方引用：

| 规则 | 唯一出处 |
|---|---|
| 四档结论（PASS / FAIL / BLOCKED / ERROR）怎么分 | `skills/android-ai-test-skills/SKILL.md`「Session 判定规则」 |
| 用例够不够格派（六类准入） | `skills/android-case-check/SKILL.md` |
| 派发话术、队列、占用裁决 | `preset/cordis.patch.yml` 的 tester persona |
| 设备互斥、会话闸门、翻转闸门 | 工具层代码（`toolkit/tools/guard.py` / `session.py`），persona 只说「撞了怎么办」 |

---

## 部署

```
# 1. 同步到 DSH 真实加载位置（<包根> = 本仓库根目录）
cp <包根>/plugins/android-auto-test-preset/preset/cordis.patch.yml  <plugins目录>/android-auto-test-preset/cordis.patch.yml
# Windows PowerShell:
#   Copy-Item <包根>\plugins\android-auto-test-preset\preset\cordis.patch.yml <plugins目录>\android-auto-test-preset\cordis.patch.yml

# 2. 在 profile 的 package.json 里挂上这个 bundle
#    ~/.dsh/profiles/<profile>/package.json（Windows: C:\Users\<你>\.dsh\profiles\...）
#    "dsh": { "profile": { "bundles": [ ..., "@local/dsh-android-auto-test-preset" ] } }

# 3. 把 config.target 指到本机 toolkit：python3 install.py --wire
#    （preset 里默认留空；留空时工具返回「config.target 未配置」，不会静默乱猜路径）

# 4. 重启 DSH（preset 与 config.target 都是启动时加载的）
```

## 测试

```
python3.10+ plugins/android-auto-test-preset/tests/run_all.py
```

默认读**仓库里的** `skills/`；想验已安装到 `~/.agents/skills/` 的那份，设环境变量
`ANDROID_TEST_SKILLS_DIR`。

---

## 两段式（执行 / 判定）

执行段落事实卡、`finish --status PASS` 封包进判定段；判定段只读事实包，用 `finish --judge --verdicts '<逐条JSON>'`（或 `--verdict-file`）落终态。
判定规则与逐条结论结构**只在工具现场生成的 prompt（`toolkit/tools/judge_prompt.py`）写一次**，SKILL 与 persona 只留流程指针。

---

## 相关文件

- 工具层与 SKILL：本包 `toolkit/` 与 `skills/`
- 工具层的详细参数 / 排障：`toolkit/docs/环境与工具.md`、`toolkit/docs/执行参考.md`
- 旧方案（历史参考，不随包）：`langgraph-poc`、`android-runner-preset`
- 用例原文 / 知识卡：本包 `toolkit/assets/cases/`、`toolkit/assets/knowledge/`
