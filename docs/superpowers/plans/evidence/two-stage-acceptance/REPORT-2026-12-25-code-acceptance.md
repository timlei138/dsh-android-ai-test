# 执行/判定两段式 —— 代码验收报告（2026-12-25）

- **验收人**：Via（独立验收 Agent）
- **验收模式**：代码验收（静态精读 + 不碰设备的测试套件）。按 Lead 2026-12-25 22:22 指令，真机部分由用户自跑，本报告只依据代码、测试输出与此前已计入成绩的真机轮次（#73–#80，Lead 已复核）。
- **被测对象**：`D:\dsh\share_v2`，分支 `share_v2`，HEAD `5d42df6`，工作树含两段式改动未提交（15 M + 5 ??，清单见 §5）。
- **判定口径**：
  - `docs\superpowers\plans\执行判定两段式-验收标准.md`（AC-01…AC-10）；
  - Lead 2026-12-25 16:01 封板指令的修订口径：缺口 PASS 默认**自动封包 BLOCKED 并解封**（⑥，不再是"只拒不解封"）、判定段裸 finish **自动收尾**（④）、`--back` 保留为显式退回。

---

## 1. 测试运行结果（本机实跑，均不碰设备）

| 套件 | 命令 | 结果 |
|---|---|---|
| toolkit 回归全集 | `python tests\run_all.py`（toolkit/） | **39/39 通过**，exit 0 |
| 两段式单测 | `python tests\test_facts_judge.py`（toolkit/） | **10/10 通过**，exit 0 |
| preset 一致性套件 | `python plugins\android-auto-test-preset\tests\run_all.py` | **7/7 通过**，exit 0（含 test_skill_matches_code / test_skill_card_consistency / test_discipline_consistency） |
| 语法编译 | `python -m py_compile tools\session.py tools\judge_prompt.py` | OK |
| console 插件 node 套件（范围外） | `node --test`（plugins/android-test-console/） | **44/45**，T3 录屏旗标 flaky，5/5 复现失败（见 §4 观察-4，与本验收改动无关） |

## 2. 逐 AC 结论

### AC-01 事实卡写入 —— **PASS**
- 判定依据：验收标准 AC-01（字段/自动绑证据/--missing/拒绝项/--list）。
- 代码：`toolkit\tools\session.py` facts 分支（`--list` 1630-1631、`--expect-id`/`--expect`/`--point`/`--observed`/`--missing`/`--event-id` 1632 起）。
- 测试：`toolkit\tests\test_facts_judge.py` AC-01（L137，字段齐全 + --list 读回）、AC-02（L169，无证据事件拒收 / 不存在事件拒收 / `--missing` 可省 observed / observed 必填 / 无证据事件整会话拒收 / 非法 expect_id 拒收）。
- 结论：写入字段、强制绑证据、豁免与拒绝项全部符合。

### AC-02 覆盖计算 —— **PASS**
- 判定依据：验收标准 AC-02（空清单 ok；缺卡 missing_items；missing 卡 missing_facts；不做语义正则）。
- 代码：`session.py` coverage 计算（`_auto_judge` 内 `_cov`/`_gaps`，420-500；判定包 `judge_prompt.py` build_pack 65-119 带 coverage 字段）。
- 测试：AC-02/AC-06/AC-06b 对 missing_items 与 missing_facts 两种缺口均断言 `need_evidence` 逐条列出；`run_all.py` 39/39 含 test_verdict_gates 等语义门禁回归（工具仍不做预期语义检查，只做结构门禁）。

### AC-03 封包进判定段 —— **PASS**
- 判定依据：验收标准 AC-03（finish --status PASS 不落终态 + judge_pack 落盘 + 引导 prompt + 判定段写操作拒收）。
- 代码：`session.py` finish 分派 2389-2430（判定段内非 --judge → 自动收尾 2423-2430）；`_finish_judge` 入口 575-596；`judge_prompt.py` render_guide 143-155（判定引导 + 覆盖摘要行）。
- 测试：AC-03（L218）断言 `stage=judge`、`sealed=1`、judge_pack.json 落盘、prompt 含逐条清单、findings 留 `provisional`；AC-04（L268）断言判定段 facts/check 写操作一律拒收。
- 真机佐证：#73（场景 A）finish --status PASS → 返回 prompt 且 DB status=running、stage=judge。

### AC-04 判定段收尾 —— **PASS（按 ⑥ 修订口径）**
- 判定依据：验收标准 AC-04 + Lead 16:01 修订（缺口 PASS → ⑥ 自动封包，独立闸门；显式 B 实验心跳置位不受影响）。
- 代码：`session.py` `_finish_judge` 575-739：覆盖齐 PASS → 682-739 落终态 `verdict_source=judge`；缺口 PASS 且无 --back → **600-665 自动封包**（finish_session(BLOCKED, 【自动封包】summary) → unseal 638 → stage=execute 639 → verdict_source=auto 640 → 事件 `auto-sealed` 649 → emit ok:true auto:true 653-664）；带 --back → 666-681 老行为（unseal + rejected）；自动封包本身被终态门禁拦下时 → 619-637 退回"只拒不解封"并把两条出路写进 options。
- 测试：AC-05（L317）显式 --judge PASS → judge + 终态后 --judge 拒收；AC-06（L355）/AC-06b（L405）/AC-04d（L558）缺口 PASS（缺卡/missing 卡/显式 --judge）→ 全部断言 `ok=true, auto=true, status=BLOCKED, verdict_source=auto, stage=execute, sealed=false, need_evidence=[…]` + DB 行 BLOCKED + `auto-sealed` 事件。
- 真机佐证：#78（场景 B，判 PASS 有缺口）→ 自动封包 BLOCKED，UI 列表正确显示。

### AC-05 旧流程兼容 —— **PASS**
- 判定依据：验收标准 AC-05（空清单直接终态 agent、非 judge FAIL/BLOCKED/ERROR 直接终态、旧数据不崩、check PASS=provisional）。
- 代码：finish 分派 2389-2430 —— 判定段之外 `--judge` 不可能进入（`_finish_judge` 594 强校验 stage）；执行段 FAIL/BLOCKED 照旧直接落终态（SKILL.md:1215 同口径）。
- 测试：`run_all.py` 39/39（旧套件全过 = 旧路径无回归）；AC-03 断言 check PASS 草稿 `provisional`；AC-06b 第二会话显式 BLOCKED → `judge`。

### AC-06 report 扩展 —— **PASS**
- 判定依据：验收标准 AC-06（note/verdict_source/facts/coverage 只增不删）。
- 代码：`session.py` emit 载荷（653-664 自动封包含 need_evidence/coverage/derived/declared；728-739 判官终态含 verdict_source:judge）；findings 的 verdict_source 沿用 `mark_findings_verdict_source`（auto/judge/provisional/agent 四值）。
- 测试：AC-03/04/05/06/06b/04b/04c/04d 全部断言 verdict_source 字段；真机 #73-#80 的 session 详情/报告均已带 facts、coverage、note、verdict_source（此前 UI 验证与 session 缓存取证已确认）。

### AC-07 判定引导单一来源 —— **PASS**
- 判定依据：验收标准 AC-07。
- 代码：`judge_prompt.py` —— `_GUIDE`（24-58）四节：逐条判/三类判据/引用格式/结束；45-49 缺口 PASS 自动封包文案与 ⑥ 实现逐点一致（自动 BLOCKED、verdict_source=auto、auto=true、need_evidence、补卡→重新封包→再 --judge）；54-55 自动收尾文案与 ④ 一致；`judge_stage_hint`（158-167）自述"工具层 guard 与 session.py 共用"，只给流程不给判定纪律。SKILL.md:1225 明确"以 finish 返回的 prompt 为准，这里不复述"。
- 测试：preset 套件 7/7（含 SKILL↔代码一致性检查）。

### AC-08 SKILL / preset / 文档一致 —— **PASS**
- 判定依据：验收标准 AC-08。
- `skills\android-ai-test-skills\SKILL.md`「★ 两段式」节 1209-1243：两段表 1215-1216（执行段 FAIL/BLOCKED 照旧直接落终态）；缺口 PASS 自动封包 1229-1232（补卡→重新封包→--judge；缺口没验到→显式 BLOCKED）；1233 明确"想保留只拒不解封老行为 → `finish --judge --status PASS --back`"；1237-1238 自动封包 `verdict_source=auto`；1240-1241 自动收尾 `auto=true`。与代码实现一致（Lead 20:13 修订已生效）。
- `plugins\android-auto-test-preset\preset\cordis.patch.yml`：两段式流程 644-651（执行段/判定段两步 + 自动封包说明 651）、判定段纪律 734-737（`verdict_source=auto` + 补卡重判）、641 主流程链。与 SKILL/代码一致（Lead 20:14 修订已生效）。
- 测试：preset 套件 7/7（test_skill_matches_code / test_skill_card_consistency / test_discipline_consistency / test_case_screen_consistency 全过）。

### AC-09 测试套件 —— **PASS（范围内全绿；范围外 flaky 见观察-4）**
- 判定依据：验收标准 AC-09（run_all 全过 + 插件一致性套件 + 无语义闸）。
- toolkit 39/39、test_facts_judge 10/10、preset 7/7、py_compile OK（§1 表）。
- 无语义闸：AC-04d 断言 `verdict_source=auto`（自动封包不冒充判官结论）；toolkit 全集含 test_verdict_gates 语义门禁回归。

### AC-10 交付物 —— **PASS**
- judge_pack.json 落盘（AC-03 断言）、`_steps.yaml` 导出链（SKILL.md:523 口径未动）、判定 prompt（render_guide）、文档三处同步（SKILL/yml/验收标准）。真机 #73-#80 全链路已证（此前轮次，Lead 已复核计入）。

## 3. 专项结论（Lead 点名三处）

### ⑥ 自动封包（`session.py` `_finish_judge` 600-665）—— **PASS**
分派正确（`--judge` 优先于 `--back`，2399-2409）；自动封包后**同步解封**（638-639）与 Lead 第 19 条修订口径一致；verdict_source=auto（640）不冒充 judge；自动封包自身被终态门禁拦下时优雅降级回"只拒不解封"并给出两条出路（619-637）。AC-06/06b/04d 三条单测 + 真机 #78 覆盖。

### ④ 自动收尾（`session.py` `_auto_judge` 420-572）—— **PASS**
只读探门禁（461-483）不过时 `emit ok:false options` + exit 3，不自动改口径；通过则按派生结论 finish_session 并把 findings verdict_source 标 judge（542）、stage 复位 execute（543）、事件留痕（556）、emit auto:true（561-571）。AC-04（全绿→PASS auto）/AC-04b（缺口→BLOCKED，申报 PASS 不采纳）/AC-04c（check 拒 + 门禁拒 + 显式 BLOCKED vs 派生 PASS 以判官为准留痕）覆盖。

### `--back` —— **功能 PASS；单测覆盖缺口（观察-2）**
- 分派：不带 --judge 的 back → 2410-2422（unseal + 回 execute + emit ok:true running）；带 --judge 的 back → `_finish_judge` 666-681 老行为（unseal + rejected + need_evidence）。
- 真机 #80：`finish --status PASS --back` → ok:true 解封 → 重新封包 → `--judge` 终态，全链可用。
- 但 `test_facts_judge.py` **没有任何 @case 实际执行 --back**（文件头 L18 宣称测了，实际没有）；建议补两条：判定段裸 `finish --status PASS --back`、`finish --judge --status PASS --back`。

## 4. 缺陷与观察清单（按严重度）

1. **【轻微缺陷】裸 `finish --back` 提示与 CLI 校验矛盾（6 处）**。`session.py:1601` `--status` 为 `required=True`，照抄下面任一处提示都会 argparse rc=2（`the following arguments are required: --status`）：
   - `toolkit\tools\judge_prompt.py:47`（_GUIDE："先 `finish --back` 补事实卡"）
   - `toolkit\tools\judge_prompt.py:166`（judge_stage_hint："`session.py finish --back`"）
   - `toolkit\tools\session.py:490`（_auto_judge options："finish --back（自己回执行段处理）"）
   - `toolkit\tools\session.py:631`（_finish_judge options①："或直接 finish --back"）
   - `toolkit\tools\session.py:1626`（argparse help："或单独 finish --back 在自动收尾前退回"）
   - `skills\android-ai-test-skills\SKILL.md:1236`（"判定段里想改事实卡？`finish --back` 显式退回执行段"）

   可用变体：`finish --status PASS --back`（back 分派不校验 status 值，真机 #80 已验）。**建议**：统一改为 `finish --status PASS --back`（或把 `--status` 对 back 路径设为可选）。非阻塞：每处只多浪费一次往返。

2. **【观察项·覆盖缺口】`--back` 两条路径无单测**（见 §3 --back）。功能真机已验可用，建议补回归用例，防止后续重构静默破坏。

3. **【观察项·注释过期】`toolkit\tests\test_facts_judge.py:19-20`** 文件头仍写旧 ③ 口径"首次只拒不解封（留在判定段 + options），加 --back 才 unseal 回 execute"——与 ⑥ 实现（600-665 自动封包+解封）及同文件 L380-381/L579 注释矛盾。测试本体断言的是 ⑥ 行为（全绿），仅文件头注释过期，建议改一句话。

4. **【观察项·范围外·flaky 测试】** `plugins\android-test-console\test\sessions.test.mjs:421`「T3 录屏旗标」在 L437 断言失败，**5/5 复现**；该插件今日零改动（git status 干净，L437 相关 `lib\sessions.mjs` 最后一次改动是历史提交 98925f9）。根因（已实测定位）：测试连续写文件依赖 video 目录 mtime 变化触发 `VIDEO_FLAG_CACHE`（`lib\sessions.mjs:88-111`，签名=目录 mtimeMs）失效，但本机 NTFS 目录 mtime 量子约 16ms —— 实测连续 5 次写文件 4 次报告同一 mtimeMs —— part-0 与 part-1 两次写落在同一量子时缓存不失效，L437 返回陈旧 false。今天 20:50 同套件曾 45/45（时机运气）。**建议**：测试在每次写后用 `fs.utimesSync` 强制 mtime 递增。产品侧理论影响（同一量子内两次变更夹一次探测 → has_video 短暂陈旧）实际可忽略（录屏分段写入间隔远大于 16ms）。与两段式验收无关，不计入本报告判定。

5. **【极轻微·文档】** `plugins\android-auto-test-preset\preset\cordis.patch.yml:804-809` 命令示例块只演示执行段 `finish --status PASS`，未带后续判定段 `finish --judge` 步骤；两段式全流程在同文件 641-651 已完整覆盖，语法示例块可接受，建议顺手补一行注释避免执行者误以为 `finish --status PASS` 即终点。

## 5. 环境与基线

- HEAD `5d42df6`；工作树（验收时点）：
  - M：`plugins/android-auto-test-preset/preset/cordis.patch.yml`、`skills/android-ai-test-skills/SKILL.md`、`toolkit/docs/环境与工具.md`、`toolkit/tests/run_all.py`、`toolkit/tools/{act,common,db,gesture,guard,logcat,observe,read,session,state}.py`
  - ??：`docs/`、`plugins/.../cordis.patch.yml.bak-wire-20261225-173917`、`plugins/.../prompt-trim.patch.yml`、`toolkit/tests/test_facts_judge.py`、`toolkit/tools/judge_prompt.py`
- 本报告未修改任何产品源码与测试；仅本报告文件为新增。

## 6. 总结论

**代码验收：通过（PASS）。** AC-01…AC-10 全部 PASS（AC-04 按 Lead 16:01 修订的 ⑥ 自动封包口径判定）；⑥ 自动封包、④ 自动收尾实现与文案/文档/测试三方一致；`--back` 功能可用。随附 1 个轻微缺陷（裸 `finish --back` 提示与 argparse 矛盾，6 处，建议统一改 `finish --status PASS --back`）+ 2 个测试卫生观察项（--back 无单测、test_facts_judge.py 文件头注释过期）+ 1 个范围外 flaky 测试根因报告（console T3，NTFS mtime 量子），均不阻塞。
