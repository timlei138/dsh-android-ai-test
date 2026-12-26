# 两段式 + 自动封包/自动收尾 —— 22 点后复核记录（Lead）

- **用途**：用户 22:17 指示「验收只做代码验收，真机由用户自跑」之后，Lead 对当前工作树的复核与最后一次补丁记录。
- **被测快照**：share_v2 `HEAD 5d42df6` + 未提交工作树（两段式实现、6 条修复、24 点后 --back 补丁）。

## 一、Via 代码验收（22:39）

- 报告：`REPORT-2026-12-25-code-acceptance.md` —— 总结论 **PASS（AC-01…AC-10 全过，按 ⑥ 口径）**。
- 发现 5 项非阻塞项（①裸 `--back` 与 argparse 矛盾、②`--back` 无回归用例、③测试文件头注释过期、④范围外 console 测试 flaky、⑤persona 示例块缺 `--judge`）。

## 二、Lead 复核

| 项 | 动作 | 结果 |
|---|---|---|
| 代码验收报告 | 读报告 + 抽读 `_finish_judge`（600-665 ⑥ 分支）、`_auto_judge`、finish 分派（2391-2430） | 与实现一致 |
| 观察① 裸 `finish --back` | `session.py`：`finish --status` 改非必填；`if not args.status` 在执行段/旧流程明确拒绝（session.py:2433 起） | 裸 `--back` 合法；执行段裸 finish 报错且会话保持 running |
| 观察② | `test_facts_judge.py` 新增 **AC-04e / AC-04f** 两条 | `test_facts_judge.py` **12/12 passed** |
| 观察③ | 文件头 AC-04 注释改为 ⑥ 自动封包口径 | 与测试断言一致 |
| 观察⑤ | persona 示例块在 `finish --status PASS` 后用注释补一句：两段式下该句只封包，还需 `finish --judge --status ...` | 与 641-651 全流程一致 |
| 观察④ | 不处理（`android-test-console` 测试，与两段式无关，已记录） | 范围外 |

## 三、收尾验证（Lead 亲自执行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 语法 | `python -m py_compile tools/session.py tools/judge_prompt.py` | exit 0 |
| 两段式回归 | `python tests/test_facts_judge.py`（toolkit 下） | **12/12 passed** |
| toolkit 全量 | `python tests/run_all.py`（toolkit 下） | **✅ 全部通过（39 个）** |
| 插件一致性 | `python tests/run_all.py`（plugins/android-auto-test-preset 下） | **✅ 全部通过（7 个）** |
| 数据面（只读） | `sqlite3 test.db`：#73/#77/#79/#80 PASS、#78 BLOCKED(verifier_source=auto)、running=0、current_session 指针已释放 | 干净 |

## 四、真机说明（已停，交给用户）

- 用户在 22:17 明示「验收只做代码验收，我会跑真机」；Via 自 22:22 起未再碰设备，设备最后停留为日历首页（AllInOneActivity，来自 #80 收尾）。
- 今天 20:40–20:57 Via 在真机上跑过一轮修复版验证（驱动日志 `rerun/rerun-driver.log`，**60/60 断言 PASS**；#71/#72 是驱动自身误用 python/缺陷作废的两次，非产品问题），结果见 §三 数据面。
- 用户自己跑真机时可参考：
  - 主路径：执行段 `facts` 逐条落卡 → `check` 勾满 → `finish --status PASS`（封包）→ `finish --judge --status PASS|FAIL|BLOCKED --summary "…"`（判定段落终态）。
  - ⑥ 缺口：判定段 `finish --judge --status PASS` 但覆盖有缺口 → 自动封包为 BLOCKED（`verdict_source=auto`，summary 带【自动封包】）并解封回执行段，`need_evidence` 点名缺哪条。
  - ④ 忘带 `--judge`：判定段里再 `finish` → 自动收尾（`auto=true`，summary 带【自动收尾】）。
  - 重开：`finish --back`（裸用即可）解封回执行段、不落终态。
