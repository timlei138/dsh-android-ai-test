# 执行/判定两段式 + 事实卡落盘（share_v2）独立验收报告

- **日期**：2026-12-25 17:15
- **验收人**：Via（独立验收，不参与实现）
- **验收方式**：独立 CLI 黑盒场景驱动（自写 `cli-scenarios.py`，不依赖实现方 `test_facts_judge.py`）+ 代码/文档审查 + 回归套件独立重跑
- **被测快照**：share_v2 分支 HEAD `5d42df6`（2026-12-25 11:16:44）**+ 两段式实现为未提交工作树变更**（15 个 M + 3 个新增：`toolkit/tools/judge_prompt.py`、`toolkit/tests/test_facts_judge.py`、`docs/`）——快照按验收落地时点取，基线明细见 [baseline.txt](baseline.txt) 与 [baseline-full.diff](baseline-full.diff)
- **隔离**：驱动走 `ANDROID_TEST_STORAGE` 独立临时根（`evidence\two-stage-acceptance\cli-root\`），全程未碰 `toolkit\storage\test.db`（mtime 保持 2026-12-24 17:50:29）与旧仓库

## 一、汇总

| AC | 内容 | 结果 | 证据 | 备注 |
|---|---|---|---|---|
| AC-01 | 事实卡写入 | **PASS** | `cli-scenarios-output.txt`（14 项） | 含全部拒绝分支 |
| AC-02 | 覆盖摘要 | **PASS** | 同上（4 项，CLI 面） | coverage_of 无清单口径见观察① |
| AC-03 | finish PASS 进判定段 | **PASS** | 同上（14 项） | 含判定包落盘+内容核验 |
| AC-04 | 判定段提交（含拒收回退/派生门禁） | **PASS** | 同上（15 项） | 裁决点①（草稿全 PASS→judge BLOCKED）验证通过 |
| AC-05 | 旧流程与旧数据兼容 | **PASS** | 同上（11 项） | verdict_source=provisional 草稿口径验证 |
| AC-06 | report 扩展 | **PASS** | 同上（6 项） | report --id 与 report list 形式同形 |
| AC-07 | 判定引导与事实包（单一来源） | **PASS** | 代码审查（见 §三 AC-07） | 观察②：拒绝提示文案三处近似副本 |
| AC-08 | 文档与 persona | **PASS** | git diff 审查（见 §三 AC-08） | persona 只放指针不重复规则 |
| AC-09 | 回归 | **PASS** | `ac09-toolkit-runall.log`（39/39）、`ac09-plugins-runall.log`（7/7） | 本验收员独立重跑，exit=0 |
| AC-10 | 交付物与纪律 | **PASS** | git 状态核对（见 §三 AC-10） | 观察③：Vector 自检表未落盘；观察④：测试文件 AC 编号错位 |

**结论：10/10 全部 PASS**（4 条非阻塞观察项，见 §四）。

## 二、CLI 驱动说明

- 驱动：[cli-scenarios.py](cli-scenarios.py)（8 个场景组，65 条断言），输出：[cli-scenarios-output.txt](cli-scenarios-output.txt)（**65/65 PASS，exit=0**，末轮 17:06:37）。
- 每条被测行为均走真实子进程 `python session.py <sub>`（黑盒 CLI 面），setup 走 db API；场景间共享同一临时库，全程真实迁移/真实门禁。
- 调试过程三轮内自纠两处**驱动自身**断言口径（非产品缺陷，见 §四 观察①及 AC-04a 说明），末轮全绿。

## 三、逐条判定（判定依据=验收标准行号）

### AC-01 事实卡写入 — PASS
- **驱动 14 项全过**：`facts --expect-id N --point --observed [--missing] [--event-id]` 落库字段齐全（expect_id/point/observed/missing/event_id/created_at）；observed 原样落库；`--missing` 允许 observed 为空且 missing=1；不给 `--event-id` 自动绑**最新带证据事件**；指定 `--event-id` 绑指定事件（依据 L20-21）。
- 拒绝分支全部落 CLI 面：非法 expect_id → rc≠0 `ok:false`；无带证据事件 → 拒并提示先带证据 observe/act；judge 段写 facts → 拒（依据 L22）；每个分支在驱动里有独立断言（L24「拒因落到 stub/mock 级」由实现方 `test_facts_judge.py` 补充覆盖，亦在 39/39 内）。
- `facts --list` 只读返回已落卡+coverage，`--expect-id` 过滤生效（L23）。

### AC-02 覆盖摘要 — PASS
- **CLI 面（facts --list 的 coverage，清单由 CLI 传入）**：齐全 must=3 covered=3 ok=True；缺第 3 卡 ok=False 且 missing_items 含 3；第 3 条只有 missing 卡 → ok=False 且 missing_facts 指到 expect_id 3（L28 三形态）。
- 语义正则不跑：observed 写「未实测，没看到」但非 missing → ok 仍 True（L29，结构性事实）。

### AC-03 finish PASS 进判定段 — PASS
- 有清单且全部 check 勾完 → `finish --status PASS` **不落终态**：DB `stage='judge'`、`facts_sealed=1`、status 仍 running；返回 `ok:true` + prompt + coverage + facts + conclusions（L32）。
- 判定包落盘（`storage/runs/<run_id>/judge_pack.json`，无 run 目录退 `storage/sessions/<sid>/`），内容含清单（text/execution_status）、facts（point/observed/missing/event_id/**证据路径 evidence**）、evidence 映射、coverage（L33，驱动 AC03.5-7 逐项断言）。
- 判定段内 `facts`/`check` 写拒；非 `--judge` 的 finish 拒收（L34）；清单 pending 时 `finish --status PASS` 沿用现行门禁拒绝、不进判定段（L35）。

### AC-04 判定段提交 — PASS
- **AC-04a**：覆盖 ok → `finish --judge --status PASS` 落终态 PASS；findings 全部 `verdict_source='judge'`（report source_counts.judge=3）；report 可读；stage 复位 execute（L39）；终态后重复 judge 拒。
  - 注：终态时 `facts_sealed` 保留 1（历史封包标记）——验收标准 L39 只钉「stage 复位/终结」、实现计划 L60 只钉「stage 复位（终态）」，均未要求终态解封；CLI emit 返回 `sealed:false` 与 DB 列并存记为观察②附属。
- **AC-04b（拒收回退，8 项）**：缺卡也能封包（缺口在 judge 处拦）；judge PASS 缺口 → rc≠0 ok:false + `need_evidence` 逐条点名 expect_id=3 缺什么 → **unseal + stage 回 execute + 仍 running**；拒后可补卡；重封；草稿全 PASS 但判 BLOCKED → 落终态 BLOCKED（**裁决点①：允许改判**，findings 全 judge）；stage 复位（L40-41）。
- **AC-04c**：judge PASS 但 findings 非全 PASS → 沿用 `finish_session` 派生门禁拒绝，会话留判定段（L42）。

### AC-05 旧流程与旧数据兼容 — PASS
- 自由文本（清单空）finish PASS 直接落终态、不进判定段，verdict_source 保持 agent（L45）；FAIL/BLOCKED（非 judge）直接落终态 agent（L46，驱动断言「无 judge 串写」）。
- 旧形态会话（verdict_source=NULL、无 facts 行）`report`/`list`/`stats` rc=0 不崩，verdict_source 缺省显示 agent（L47）。
- 执行段 `check --status PASS` 不因缺事实卡被拒，落 `verdict_source='provisional'` 草稿（L48）。

### AC-06 report 扩展 — PASS
- `report --id`：findings 项带 `note`（原文保留）与 `verdict_source='judge'`；会话项带 facts（id/expect_id/point/observed/missing/event_id）+ coverage（must/covered/ok）+ source_counts verdict 汇总（L51-53）。
- `report`（list 形式）：同一会话条目同形（findings note/verdict_source + facts + coverage）（L51）。
- 既有字段保留（session_id/status/n/fail 等，只增不删改）+ 旧数据缺字段不崩（L54）。

### AC-07 判定引导与事实包 — PASS（代码审查）
- **引导可直接照做**（L57）：`judge_prompt._GUIDE`（judge_prompt.py:24-53）含五要素——逐条判 PASS/FAIL/BLOCKED 三选一、三类判据（missing=覆盖缺口不能判 PASS、产品缺陷判 FAIL、缺证据不判 PASS）、结论引用事实卡格式、`finish --judge --status ... --summary` 结束、事实包路径可读。驱动 AC03 断言 emit.prompt 非空返回。
- **引导文本只写一处**（L58）：`_GUIDE` 全库唯一（grep「【判定段】执行段已结束」仅 1 处，judge_prompt.py:25）；`render_guide()`（:138）渲成 prompt；persona（cordis.patch.yml）只放流程/命令指针，明写「规则全文只在 prompt 与 SKILL.md，这里不重复」「这里不另写一份」。
- **落盘+内联同源**（L59）：`build_pack()`（judge_prompt.py:60）是唯一数据源；session.py:2304-2334 同一 `_pack`/`_facts`/`_cov`/`_items` 既写文件（`_write_judge_pack`）又进返回（emit prompt/coverage/facts/conclusions）。

### AC-08 文档与 persona — PASS（diff 审查）
- `SKILL.md`：新增「两段式」小节（L1204 区域，执行者节尾、知识卡节前）+ 落事实卡子节（L311 区域）+ finish 通关说明更新（L166/L211/L973 区域）；「怎么判以 prompt 为准，这里不复述」指针化；**frontmatter 触发词段落未动**（diff hunks 全部从 L166 起）（L62）。
- `cordis.patch.yml`：三处改动 hunk（636/664/714）全部落在执行者段（`preset-android-executor` 从 L570 起；主 Agent 段 L18-569 未触碰）；`yaml.safe_load` 解析通过（L63）。
- `toolkit/docs/环境与工具.md`：finish 行更新两段式口径 + 新增 facts 行（最小增量，+2 行）（L64）。

### AC-09 回归 — PASS（独立重跑）
- `python toolkit/tests/run_all.py`：**39/39 全过，exit=0**（含新增 `test_facts_judge.py` 与既有 `test_verdict_gates.py`——check 语义正则闸未回潮）→ [ac09-toolkit-runall.log](ac09-toolkit-runall.log)（L67）。
- `python plugins/android-auto-test-preset/tests/run_all.py`：**7/7 全过，exit=0** → [ac09-plugins-runall.log](ac09-plugins-runall.log)（L68，含 test_discipline_consistency.py）。
- 纪律（L69）：两段式工作窗口（16:00 起）内旧仓库 `share` 分支无新提交（tip `0060937` @12:12，窗口内未变）；share_v2 无新提交（HEAD `5d42df6` @11:16）。两轮均由本验收员真跑。

### AC-10 交付物与纪律 — PASS
- `执行判定两段式-实现计划.md`、`执行判定两段式-验收标准.md` 均在 share_v2 docs 内（`docs/superpowers/plans/`）；`docs/` 未跟踪内容保留（`_pass_hits.txt`、`流程图-*.html`、`评审-*.md` 等均在）（L72）。
- `git branch --show-current` = share_v2 ✓；旧仓库 `share` HEAD 窗口内未变 ✓（L73）。
- 测试真跑：toolkit 39/39 + plugins 7/7 由本验收员独立重跑并留完整日志（L74 前半）。「Vector 自检表」见观察③。

## 四、遗留观察（非阻塞，均不影响 AC 判定）

1. **`coverage_of(sid, items=None)` 的「facts 自洽」口径**（db.py:941-951）：纯库调用不传清单时拿已落 facts 的 expect_id 当清单（docstring 明示）。CLI 面永远传清单，行为正确；但若有第三方直接调库函数而期望清单语义会得到自洽答案。建议保持现状（docstring 已写明），无需改。
2. **判定段拒绝提示文案有三处近似副本**：`common.py:2309 _judge_stage_hint`（工具层统一入口用）、`guard.py:337-341`（SessionRequiredError 内联）、`judge_prompt.py:153 judge_stage_hint`（session.py:375 使用）。三处均为**命令指针**（该读什么、该跑哪条命令），不含判据规则，不违 AC-07「引导文本只写一处」；但 `judge_prompt.judge_stage_hint` 的 docstring 声称「工具层 guard 与 session.py 共用」，而 guard.py 实际内联了自己的副本——docstring 与实现不符，建议后续统一走单一函数。另：judge 终态落库后 emit 返回 `sealed:false` 而 DB `facts_sealed` 列保留 1（历史标记，两义并存），语义上无害，报告留档。
3. **Vector 自检表未在仓库/docs 落盘**：实现计划 L137 要求交接附「AC 自检表（AC 编号 → 测试名/命令 → 结果）」，未见于 share_v2 任何文件；若只存在于 Lead↔Vector 会话，验收侧无法独立核验。本验收以独立驱动+独立重跑补足了客观验证（65/65 + 39/39 + 7/7），不影响 AC-10 判定，但建议下次交接把自检表落盘进 evidence。
4. **`test_facts_judge.py` 顶部注释的 AC 编号与验收标准文档错位**：测试文件自述 AC-02=「强制绑证据」、AC-04=「判定段只读」、AC-05=「判定收尾」、AC-06=「判定不过自动回退」、AC-07=「缺口仍可判 FAIL/BLOCKED」，而验收标准文档的 AC-02=覆盖摘要、AC-04=判定段提交（含上述 05/06/07 内容）。描述文本可对上，但编号引用会误导。建议把测试文件顶部注释改成「验收标准 AC 编号」口径。

## 五、数据与环境核查（验收前后一致）

| 项 | 冻结时（baseline.txt） | 验收后（17:15 复核） | 一致 |
|---|---|---|---|
| share_v2 HEAD | 5d42df6 | 5d42df6 | ✓ |
| share_v2 工作树 | 15 M + 3 ??（同清单） | 同清单 | ✓ |
| 旧仓库 share tip | 0060937 | 0060937 | ✓ |
| 旧仓库工作树 | 仅 `?? docs/`（预存） | 同 | ✓ |
| share_v2 `toolkit\storage\test.db` | 2026-12-24 17:50:29 / 6332416B | 同 | ✓（验收全程走独立 ANDROID_TEST_STORAGE 根，未碰真库） |

## 六、结论

**执行/判定两段式 + 事实卡落盘（share_v2 @ 5d42df6 + 未提交工作树变更）：AC-01~AC-10 全部 PASS（10/10）。**

验收证据目录：`D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-acceptance\`
