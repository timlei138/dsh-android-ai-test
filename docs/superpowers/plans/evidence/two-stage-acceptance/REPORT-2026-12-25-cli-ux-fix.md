# 两段式判定段「卡死」修复 —— AC-01/AC-04 变更与验收（2026-12-25 18:5x）

- **背景**：17:15 那份 Via 验收报告（`REPORT.md`，10/10 PASS）之后，端到端实跑暴露出一个问题：
  子 Agent 第一次发起的用例 #34/#35 跑到了**判定段**（`finish --status PASS` 已封包、盖上了「封存事实」的章），
  执行者在判定段里发现覆盖缺口，再 `finish --judge --status PASS` 被拒。**旧实现会直接把事实包解封、
  原地退回执行段**；但返回文案把「后续动作」写成了重新 `finish --status PASS`，执行者照做后反复撞墙，
  最后只能停下来问用户。用户裁决：
  > 「不要轻易退回到执行阶段，否则之前的盖章封存事实就白费了。」
  > 「它可以自己去决定是否退回执行阶段，要先给出它的选项：我可以重新执行、或者直接判定 BLOCKED。」
  > 「不要在判定段里反复发 finish，它会卡在死循环里。」
  > 「自动收尾，不要把程序卡死。」

## 一、行为变更（`toolkit/tools/session.py` / `toolkit/tools/judge_prompt.py` / `SKILL.md`）

| 编号 | 旧行为（17:15 快照） | 新行为（2026-12-25 18:5x） |
|---|---|---|
| ① `finish --judge --status PASS` 遇缺口 | 立即 `unseal_facts` + 回 execute，打印「按 need_evidence 补卡后重新 finish --status PASS」 | **只拒不解封**：留在 `stage=judge / sealed=True`，返回 `need_evidence` + `options` 二选一：`--back` 解封补卡 / `--judge --status BLOCKED` 落终态 |
| ② 判定段判 PASS 后又需要补卡 | 没有显式退回命令 | 新增 `finish --back`：显式 `unseal` + `set_session_stage('execute')`，不落终态 |
| ③ 判定段里不带 `--judge` 的 finish | 一律拒收（「判定段只读」） | **自动收尾**（`_auto_judge`）：按执行段草稿 + 覆盖派生结论落终态；`emit` 带 `auto=true / derived / declared`，`summary` 追加【自动收尾】留痕；派生结论过不了 `finish_session` 门禁时**不硬收**，拒收并给出下一条命令（`--back` / `--judge ... BLOCKED`） |
| ⑤ 引导文案 | `_GUIDE` 四、结束段写「被拒收 → 补卡重新封包」（旧的拒收即解封语义） | `_GUIDE` 与 `judge_stage_hint()` 同步为 `--back` 口径；SKILL.md「两段式」节同步为：缺口 PASS 只拒不解封、两条出路、`--back`、自动收尾 |
| ⑥ 派生瑕疵 | `FAIL requires a FAIL finding` 报错不带指引 | 判定段 FAIL 缺 FAIL finding 时给出「改判 BLOCKED」指引 |

**主路径不变**：`finish --status PASS`（封包）→ `finish --judge --status PASS|FAIL|BLOCKED`（判定段落终态）。
`--judge` 的语义仍是「判官就是同一个你」，与旧口径一致。

## 二、改动文件

- `share_v2/toolkit/tools/session.py`
  - 新增 `_auto_judge()`（自动收尾；含只读门禁预检：清单未勾完 / PASS 需 findings 全 PASS / FAIL 需有 FAIL / 崩溃终态只收 FAIL）；
  - `_finish_judge()`：缺口 PASS 默认只拒不解封，`--back` 才解封；
  - `finish` 分支：`--back` 单独退回；`--judge` 走判官路径；判定段其余 finish 走自动收尾；
  - `--back` 参数加入 `finish` 的参数表（help 文本）；
  - `_finish_judge` 落终态后返回 `auto=false / derived / declared`，与派生不一致时 summary 追加「以判官为准（留痕）」。
- `share_v2/toolkit/tools/judge_prompt.py`
  - `_GUIDE`「四、结束」段落改为新口径（PASS 被拒 → `--back` 或 BLOCKED；判定段只读；自动收尾提示）；
  - `judge_stage_hint()`：补卡路径改为 `finish --back`。
- `share_v2/skills/android-ai-test-skills/SKILL.md`
  - 「两段式」节：覆盖缺口 PASS 默认只拒不解封、`options` 两条出路、`--back`、自动收尾、FAIL 需草稿有 FAIL finding。
- `share_v2/toolkit/tests/test_facts_judge.py`
  - 9 条用例（AC-01…AC-06b + 新增 AC-04 / AC-04b / AC-04c）按新口径重写；
  - 顶部注释改为「验收标准编号 vs 实跑集编号」双口径说明（回应 Via 观察④）。

## 三、验收证据（自检，供 Via 复核）

| 检查 | 命令 | 结果 |
|---|---|---|
| 语法 | `python -m py_compile tools/session.py tools/judge_prompt.py` | exit 0 |
| 两段式回归（9 条） | `python tests/test_facts_judge.py` | `9/9 passed` |
| 全量回归 | `python tests/run_all.py` | `✅ 全部通过（39 个）` |

关键断言（`test_facts_judge.py`）：

- `AC-06`：缺口 PASS 第一次 → `rejected=True / stage=judge / sealed=True`（**未解封**），返回 `options` 含 `--back`；
  第二次带 `--back` → `stage=execute / sealed=False`（才真正解封）。
- `AC-04`：判定段里不带 `--judge` 的 finish → `auto=True / status=派生结论 / stage=execute`，`summary` 含「自动收尾」。
- `AC-04b`：覆盖有缺口时申报 PASS 也派生 `BLOCKED`（`need_evidence` 非空），**绝不替执行者判 PASS**。
- `AC-04c`：判定段 check 仍被拒；派生过不了门禁的 finish 被拒并返回 `options`；显式 `--judge` 与派生不一致 → 以判官为准 + summary 留痕。

## 四、未改动 / 不在本报告范围

- `db.py` 的 `finish_session` 终态门禁（PASS 需 findings 全 PASS、FAIL 需有 FAIL finding、崩溃终态只收 FAIL）**未改**；
  自动收尾只做只读预检，不绕过它。
- 判定段拒绝提示的「三处近似副本」（Via 观察②）本轮只同步了 `judge_prompt.judge_stage_hint` 的文案；
  `common.py` / `guard.py` 的内联副本仍是命令指针，未合并（非阻塞观察项，保持原状）。
- 控制台 WebUI 未改；判定段/封存状态仍以 `sessions.stage / facts_sealed` 为准。
- `plugins/android-auto-test-preset/preset/cordis.patch.yml` 两处 `target` 被 17:39 的 `install.py --wire`
  写成了本机盘符路径（违反 `test_preset.py` 的「target 不写死 Windows 盘符」规则，插件一致性套件因此 1 失败）；
  已按 17:39 备份 `.bak-wire-20261225-173917` 与 `77f2ade` 的约定**还原为空串** `target: ''`
  （运行时装机由 `install.py --wire` 现场写入，不当成仓库内容）。插件一致性套件复跑 **7/7 全过**；
  `.bak-wire-*` 备份文件与 `prompt-trim.patch.yml` 原样保留。

## 五、复现路径（对应用户问题）

用户侧看到的现象：执行者在判定段发 `finish --judge --status PASS` 被拒 → 反复 `finish` → 会话一直 `running`
→ 最后由 Lead 手工 `finish`。修复后：

1. 缺口 PASS 被拒时返回 `options`，执行者**二选一**（`--back` 补卡 / `judge BLOCKED`），不再"原地撞墙"；
2. 执行者忘带 `--judge` 再 finish 一次 → 自动收尾（按事实派生），会话不再永远 `running`；
3. 唯一会解封的行为只剩显式 `--back`（以及「缺口 PASS —back」路径），封存的事实包不再被一次普通的 finish 冲掉。

## 六、22:40 补丁：`finish --back` 可裸用（修复报告观察①）

- `toolkit/tools/session.py`：`finish --status` 改为非必填（`required=False`），仅 `finish --back` 走解封分支时允许省略；
  执行段/旧流程没有 `--status` 时在代码里明确拒绝（「finish 需要 --status」），不再出现 argparse required 误拒。
- 新增两条回归：AC-04e（判定段裸 `finish --back` 合法、解封回执行段、不落终态、留痕 `session finish --back`）、
  AC-04f（执行段裸 finish 明确报错、会话保持 running）；`test_facts_judge.py` 12/12。
- 文件头注释与 persona 示例块补充两段式 `--judge` 后续步骤（对应 22:39 代码验收报告观察③⑤）。
