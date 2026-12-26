# 评审：执行/判定两段式实现 + persona / SKILL 一致性 + 判定段返回结构

- 日期：2026-12-26
- 对象：`share_v2` 分支 HEAD `9c9b3cb`（含两段式提交 `d098858` 及之后的 token / facts 适配）
- 方式：只读审查，未改任何代码。两段式行为在临时库（独立 `ANDROID_TEST_STORAGE`）里用脚本复现，未连真机。下文 E1–E12 指复现场景。
- 依据标注：**已确认** = 跑过或读代码确证；**推理/推测** = 未实跑。

---

## 0. 结论

1. **两段式目前有几条路径会降低结果可信度，需优先修。** 最严重的是：判定段里一次不带 `--judge` 的 `finish` 就能拿到 PASS 并标成 `verdict_source=judge`（H1）；判官只能给会话级结论，逐条结论不落库（M6）。
2. **另有几条路径会把本该 PASS 的用例冤判成 BLOCKED**（H2、H3），以及判定段收尾**漏了正常 finish 的收尾步骤**（不停录屏、不导出 `_steps.yaml`、丢崩溃标注、丢翻转记录，H4、H5）。
3. **persona / SKILL 与代码有多处不符**，其中三条照做必失败：命令示例全部缺 `--handle`；判定提示教「判 FAIL」但代码判不了；「补卡后重新封包」的路径走不通。
4. **判定段改为提交固定 JSON**：建议做，主要收益是可信度（逐条判定结构化落库），其次是返回体积与输出 token 下降。
5. **思考模式 low**：DSH 只能按子 Agent 设，执行段与判定段在同一子会话里无法分设；执行段 low 风险小，判定段不建议直接降，先用答案已知的用例做一致率对比。

---

## 1. 两段式实现问题

### 1.1 测试现状

- `toolkit/tests/run_all.py`：39 个模块过 38 个。失败的是 `test_device_guard.py` 的 `case_lock_per_serial`，报 `[WinError 32]`（`storage\tmp\...\locks\device.SNA.lock` 被占用）。单独运行 9/9 通过，属 Windows 锁文件清理的环境问题，与两段式无关。
- `test_facts_judge.py` 12/12 通过。
- `test_token_hygiene.py`、`test_auto_reap.py`、`test_click_methods.py` 存在但**未登记**进 `run_all.py` 的 MODULES（单独跑均通过）。9c9b3cb 提交说明「run_all 39 个全过」与 MODULES 实际内容不符。
- `plugins/android-auto-test-preset/tests/run_all.py`：`test_preset.py` 失败（见 §2 A13）。

### 1.2 高

**H1　判定段里不带 `--judge` 的 finish 按派生结论落终态，覆盖申报值，并标 `verdict_source=judge`**（已确认 E2 / E2b）
- 位置：`session.py:2500-2507`；`_auto_judge` `485-638`（重点 `568-572`、`607`）。
- 现象：封包后执行 `finish --status FAIL --summary "我认为第2条不符"`，会话落成 **PASS**，findings 全标 judge；重复一次 `finish --status PASS` 直接落 PASS，全程没有判官结论。测试 AC-04c 把「申报 PASS、summary 写『认为第1条不通过』仍落 PASS」锁成了预期行为。
- 风险：模型重试或误调一次 finish 就能绕过判定段拿到 PASS，来源还显示为 judge。
- 建议：判定段内非 `--judge` 的 finish 一律拒收；若保留自动收尾，只允许派生出非 PASS 的结论，标 `verdict_source=auto`，且不得把申报值改成更好的结论。

**H2　missing 卡不可撤销；封包前不做覆盖预检**（已确认 E3）
- 位置：`db.py:968-970`；`session.py:2668-2704`。
- 现象：会话里只要存在任何 `missing=1` 的卡，`coverage.ok` 恒为 False，不看同一条预期后来是否补了正常卡。复现：落 missing 卡 → `finish --back` → 重测补正常卡 → 重新封包，`ok` 仍 False → `--judge PASS` 被自动封包成 BLOCKED 终态。
- 旧流程（不落事实卡、有清单的 PASS）同样会被封包，最后只能落 BLOCKED，与计划 §0「旧流程仍可跑」不符。
- 建议：每条预期按最新一张卡判定是否 missing（或支持新卡替代旧卡）；`finish --status PASS` 封包前先查覆盖，不 ok 直接拒收并列出 need_evidence。

**H3　提示与文档里的「打回补卡后重新封包」路径实际走不通**（已确认 E8）
- 位置：`guard.py:344`、`common.py:2346-2348`、`judge_prompt.py:44-50`、`SKILL.md:1237-1247`、`cordis.patch.yml:653, 740-741`。
- 现象：提示说「finish --judge 被缺口打回（stage 自动回 execute）」，实际直接落 **BLOCKED 终态**；之后 `facts` 被拒（"Facts require an existing unfinished session"）。
- 风险：照提示操作，一条本可通过的用例被永久记成 BLOCKED。
- 建议：统一为一份提示；回执行段补卡只保留 `--back` 这一个入口。

**H4　判定段三条落终态路径缺少正常 finish 的收尾步骤**（读代码确认；录屏部分未真机实跑）
- 位置：`_auto_judge` `593-636`、自动封包 `682-730`、`_finish_judge` `748-805`；对照正常路径 `2706-2856`。
- 缺少：
  - 不调 `stop_video_recording`，scrcpy worker 一直跑到出现 `stop.flag`，并按段轮转写盘；
  - 不导出 `_steps.yaml`。有清单的 PASS 现在全走判定段，**`last_steps` 实际已不再更新**，翻转检测用的 `_steps_yaml_verdict` 基线也停在旧值；
  - `_compute_anomalies(..., 0, False)` 固定传 crash_n=0，丢「其它进程崩溃」标注；
  - 不写 ack-crash，没有 self_check 与效率统计。
- 建议：把落库后的收尾步骤抽成公共函数，三条路径都调用。

**H5　两段式 PASS 丢 `reversal_from` 和【反转说明】**（已确认 E4）
- 位置：`_rev_from` 在 `2616-2629` 算出，但封包分支 `2668-2704` 既不落库也不带进判定包；`_finish_judge` 在 `683`、`749` 传 None；`_auto_judge` 在 `594` 读不存在的 `args._rev_from`。
- 现象：上轮 FAIL、本轮带 `--reversal-why` 判 PASS，走判定段后 `reversal_from=None`，summary 无【反转说明】，仅 anomalies 里 `verdict_flip` 还在。webui「PASS ⚠反转」徽章在这条路径失效。
- 建议：封包时持久化 `_rev_from`（`set_reversal_from` 或写进判定包），判定落终态时传给 `finish_session`。

### 1.3 中

**M1　「自动封包」与验收标准、实现计划不符**（已确认）
- `session.py:666-730` 落 BLOCKED 终态后再把 stage 改回 execute、sealed 置 0，对终态会话无意义。验收标准 AC-04、计划 §2.5 / §9 要求的是「拒收、不落终态、解封回 execute」。口径变更只记在 `REPORT-2026-12-25-code-acceptance.md`，验收标准里仍写 AC-04 PASS。
- 建议：要么回到「拒收 + 解封」，要么把两份文档改成现口径。

**M2　verdict_source 不一致**（已确认 E6 / E7 / E8 / E9）
- 非判定路径的 FAIL / BLOCKED 收尾，findings 留在 `provisional`（计划要求 agent）；
- abandon 判定段会话后 findings 留在 provisional；
- 新增的 `auto` 不在计划枚举里，`report` 的 `source_counts`（`session.py:3299-3302`）只统计四类，自动封包会话 source_counts 为 `{}`；
- 判官改判 BLOCKED 时，findings 仍是 PASS 却标 judge，`finding_stats` 仍报 PASS。
- 建议：所有终态路径统一改写 verdict_source（非判定路径改 agent）；auto 计入统计；判官结论与 findings 不一致时不得标 judge。

**M3　判定段「只读」有漏洞**（已确认 E5）
- `finding`、`findings-batch` 未调用 `_judge_only_reject`（`session.py:2184`、`2370`），判定段里能写 finding。
- 建议：加同一个判定段闸门。

**M4　abandon / reap / resume 不复位阶段**（已确认 E6；reap 为读代码）
- abandon 后会话 ERROR，但 `stage=judge`、`facts_sealed=1` 保留；再 `resume` 恢复成 running+judge，一次普通 finish 即自动落 PASS(judge)，叠加 H1。reap（`2930`）同理。
- 建议：abandon / reap 复位 stage 与 seal 并标 verdict_source；resume 遇判定段会话回 execute 或拒绝。

**M5　进程中断后卡在判定段**（推测，E6 / E11 部分佐证）
- running+judge 时设备工具全被拒，同设备 start 被占用检查拦住，需等 30 分钟空闲被自动回收成 ERROR；判定段不产生事件，空闲计时一直走。回收后 stage 仍为 judge、findings 仍 provisional，唯一恢复入口是同一句柄 `finish --judge`。
- 建议：start / doctor 遇判定段会话明确提示用 `finish --judge` 收尾；回收时一并复位 stage。

**M6　判官不能逐条给结论**（推理）
- 判定只有会话级 `--status` + 自由文本 summary，findings 不被改写，只把草稿的 `verdict_source` 从 provisional 改标 judge（`mark_findings_verdict_source(sid, "judge")`，`session.py:776`）。
- 草稿全 PASS 时判官想判 FAIL 会被 "FAIL requires a FAIL finding"（`db.py:731-732`）拒绝，只能改判 BLOCKED。
- 判定 PASS 时「每条预期都有结论」只依赖封包那一刻的草稿对账，判官自己的逐条结论无结构化存储。
- 建议：`--judge` 接收逐条 JSON，工具按逐条结果派生会话结论（见 §3）。

**M7　观察类工具在判定段也被拒，与计划不符**（已确认 E11）
- `common.guard_terminated`（`2329-2338`）对判定段所有工具一律拒绝，observe 返回 rc=3，`session_stage_guard(read_only=True)` 的放行分支永远走不到。计划 §9 写明判定段允许 observe / read / vision。
- 建议：二选一，放行只读工具，或改计划与 guard 的 docstring。

### 1.4 低

| # | 位置 | 问题 | 依据 |
|---|---|---|---|
| L1 | `db.py:888-897` | 事实卡 `--event-id` 可绑本会话任意更早的带证据事件，所有卡都绑同一张图覆盖也算 ok（「不属本会话」「无证据」能拦住） | 读代码 |
| L2 | `_finish_judge` 返回值 | 判定 PASS 后库里 `facts_sealed` 仍为 1，返回却是 `sealed:false`；该字段不被任何闸门读取，只有 stage 起作用 | 已确认 E1 |
| L3 | 封包 / 落终态 | 封包分三次提交（写包 → seal → set_stage），落终态也分开提交，中断可留下「终态 + provisional + stage=judge」 | 推理 |
| L4 | `_finish_judge` | 判定 PASS 不再查封包后新出现的 scope 不明崩溃与 ack-crash（终态崩溃仍由 `finish_session` 兜底） | 推理 |
| L5 | `db.py:948-970` | 清单为空且无卡时 `coverage_of` 返回 ok=True；清单解析失败时判定路径会传 `[]` | 推理 |
| L6 | `db.py:330/376` | stage / facts_sealed / verdict_source 迁移幂等（打开 3 次一致，旧行回填 execute/agent）。旧问题：`_SCHEMA` 在 ALTER 补 `kind` 前建 `idx_sessions_kind`，缺 kind 列的极旧库打开即报错 | 已确认 E12 |

### 1.5 测试覆盖缺口

以下路径没有测试：
- 执行段直接 `finish --judge`（E10 行为正确但无测试）；
- 非判定路径 FAIL 的 verdict_source=agent（计划第 6 项，现状为 provisional）；
- report 的 facts / coverage / source_counts 字段（计划第 8 项）与旧会话兼容（计划第 7 项）；
- 判定段会话被 abandon / reap / resume；
- 翻转会话走判定段后的 reversal_from；
- 判定段收尾时的录屏、步骤导出、异常标注；
- 判定段 act 被拒、observe 行为；
- 判定段写 finding / findings-batch；
- missing 卡重测后的流程（E3）；
- 申报 FAIL 被自动收尾成 PASS（E2）——现有测试 AC-04c 反把同类行为锁成预期；
- DB 迁移幂等性。

---

## 2. persona / SKILL 与代码一致性

缩写：P = `plugins/android-auto-test-preset/preset/cordis.patch.yml`，S = `skills/android-ai-test-skills/SKILL.md`，CC = `skills/android-case-check/SKILL.md`，JP = `toolkit/tools/judge_prompt.py`，ENV = `toolkit/docs/环境与工具.md`。

### 2.1 A 类：与当前代码不符

| # | 位置 | 问题 | 代码依据 | 建议 | 置信度 |
|---|---|---|---|---|---|
| A1 | JP:32、36；S:1242-1243；P:648-655 | 判定段结构上判不了 FAIL：封包要求草稿全 PASS，而 FAIL 终态要求至少一条 FAIL finding；提示却教「不符判 FAIL」 | session.py:2643-2662；db.py:731-732；实测 rc=1 | 改代码（判官 FAIL 免此约束，或逐条 JSON），或改提示写明只有 PASS / BLOCKED | 确证 |
| A2 | P:653、741；S:1238-1240、1245-1247；JP:44-48 | 说「缺口 → 自动封包 BLOCKED 并解封回执行段补卡再封包」，实际已落终态，之后 facts 被拒 | session.py:682、704；db.py:880-881；test_facts_judge.py:438 | 改为「已落 BLOCKED 终态，重判需新会话」；补卡只走 `--back` | 确证 |
| A3 | S:173-186、302、329-331、359、956-959、1301-1302；P:360、690、811-814；JP:41-55；judge_stage_hint（JP:162-167）；执行参考.md:47-49；ENV:436-440 | `check` / `facts` / `finish` / `finding` 示例全部缺 `--handle`，带 owner_token 的会话不带一律被拒 | session.py:353-368 | 全部补 `--handle <N:token>` | 确证 |
| A4 | index.js:375、467、584、746、808、859、942 | 7 个工具 `handle` 参数描述写「start 返回的 sid」，与必须传整串矛盾 | common.py:2010-2034 | 改为「start 返回的 handle 整串（sid:owner_token）」 | 确证 |
| A5 | P:836 | 示例 `android_state(..., handle=N)` 只给整数 | 同 A3/A4 | 改 `handle="<N:owner_token>"` | 确证 |
| A6 | S:822；ENV:224；index.js:639 | vision `max_tokens` 写默认 2000，实际 4000 | vision.py:36；index.js:661 | 统一为 4000，或改代码默认 | 确证 |
| A7 | S:1234 | 判定包路径写 `storage/runs/<run>/` | db.py:59-67 实为 `storage/run_history/<run_id>` | 改路径 | 确证 |
| A8 | S:1251 | `agent` 写成「非两段式直接收尾」；实际 check 写入一律 provisional，直接收尾不改写；自动收尾记 judge 而非 auto；`source_counts` 不含 auto | session.py:2342、607、3301 | 按实际枚举重写；代码侧见 M2 | 确证 |
| A9 | P:377-381；S:1250 | 把 report 当「判定抽查唯一抓手」，但 report 逐条 status 是执行段草稿 | session.py:776、3273-3300 | 写明逐条是草稿，会话 status + summary 才是判定结论（或按 M6 修代码） | 确证 |
| A10 | S:206、365-366、524、599；P:712 | 说 finish 会导出 `_steps.yaml`、收录屏、写反转说明；判定段路径都不做 | 见 H4 / H5 | 修代码；修好前文档注明 | 确证 |
| A11 | S:994；执行参考.md:23-26 | 说其它进程崩溃会汇进 anomalies；判定段两条路径 crash_n 硬编码 0 | session.py:611、711、780 | 修代码传真实计数 | 确证 |
| A12 | S:1241 | 说 `--judge --status PASS --back` 是「只拒不解封、留在判定段」；实际会解封退回执行段 | session.py:731-745 | 改为「解封退回执行段，不落终态」 | 确证 |
| A13 | P:543、965 | `config.target` 写死本机 `D:\dsh\share_v2\toolkit`，README 约定留空由 `--wire` 写入 | test_preset.py 3 项 FAIL；README:73-74 | 改回空串 | 确证 |
| A14 | ENV:439 | finish 行仍写「PASS 有缺口拒收并退回执行段」（旧行为），缺 `--back` / `--ack-crash` / `--handle` | session.py:1669-1697 | 按 `--help` 重写 | 确证 |
| A15 | S:340 | 引用的拒绝文案与代码原文不一致（S:1054 引的才对） | session.py:858 | 统一用代码原文 | 确证 |
| A16 | S:749、816、820 | 写「evidence.png」，返回字段是 `evidence.png`（路径），文件名是 `shot.png`，易误导去找不存在的文件 | act.py:712；common.py:1319 | 写成「返回里 `evidence.png` 字段的路径（文件名 shot.png）」 | 推测 |
| A17 | JP:54 | 写「走上面 ① 的 --back」，引导文本里没有 ① | JP:28-56 | 改为「见第四节」 | 确证 |
| A18 | P:182-187 | 说 `mark done` 不一致靠 `verify` 事后列出；实际当场核库拒写（rc=1），除非 `--override`；两段式下会话尚 running 回报也会被拒 | case_queue.py:228-282 | 写明当场核库与 `--override`，done 须等 `finish --judge` 落终态 | 确证 |
| A19 | prompt-trim.patch.yml:58 | 注释写「取消主 Agent 的压缩」，tester preset 自己配了压缩（阈值 0.5） | P:556-569 | 删或改注释 | 确证 |

### 2.2 B 类：过时

| # | 位置 | 问题 | 建议 |
|---|---|---|---|
| B1 | S:1005-1015 三条律第 3 条 | 「判定发生在 check 当下，判完不再改动」与两段式冲突（session.py:2632-2637、785） | 改为「check 是草稿，终态由 `finish --judge` 写」 |
| B2 | S:1021-1027 | 只写「finish --status 与派生不一致就拒收」，未说 `--judge` 例外 | 补一句 |
| B3 | P:328 派发话术 | 「start → check → finish」漏了 facts 和 `finish --judge` | 照执行者 persona 的完整链路 |
| B4 | P:352-363 核查话术 | `finish --status <PASS\|FAIL>` 缺 BLOCKED 档，未带 `--handle` | 改 `<PASS\|FAIL\|BLOCKED>` 并加 `--handle` |
| B5 | P:459、939 注释 | 「read / glob / grep」，prompt-trim 已关 glob（prompt-trim:44-46） | 改为 read / grep |
| B6 | P:666；S:1084 | 「list/webui/队列拿不到 token」，5d42df6 本意删 persona 里的 webui 说明 | 删 webui |
| B7 | P:400-430 占用裁决 | 未提 start 自动回收空闲 ≥30 分钟的会话（session.py:1031、1083）；现有阈值 10 / 20 / 30 / 60 分钟，文档只写前两个 | 补一行 |

### 2.3 C 类：重复与冲突

| # | 位置 | 问题 | 唯一出处建议 |
|---|---|---|---|
| C1 | 自动封包规则 6 处：P:653、P:741、S:1238、S:1245、JP:44、ENV:439 | 口径不一（A2 / A12 / A14） | JP `_GUIDE`；S 与 persona 只留指针 |
| C2 | S:977 与 JP 文件头都自称判定「唯一出处」 | README:53-56 未把判定段收进表 | README 加一行：判定段判据 = `judge_prompt._GUIDE`；四档语义 = S「Session 判定规则」 |
| C3 | 句柄说明 5 处：P:310-327、P:659-677、S:133-136、S:1070-1092、ENV:101-106 | P:668「查两件事」vs S:1080「查三件事」 | S「归属句柄」节；persona 各留两行 |
| C4 | 「一次发两个工具」：P:683-686、P:887-891、S:640 | 同文件重复 | 只留 S |
| C5 | P:885 标题「`next` 里没有 ≠ 页面上没有」下为空，正文在 P:893-895 | 结构错位 | 移回原标题下 |
| C6 | toast 三层判法 4 处：P:764、S:735、S:748-751、S:811 | 措辞各异 | 只留 S:748 |
| C7 | 设备选择 3 处：P:69-75、P:216-247、P:400-418；P:252「唯一准入动作是 doctor」与 P:91「必须先过 case-check」冲突 | 自相矛盾 | 只留「设备占用」一节；P:252 改为「设备侧唯一动作」 |
| C8 | P:91-119 复述准入六类，漏了「拒绝并不再询问」和灵动岛 | 与 CC 不全一致 | 以 CC 为准，persona 只留「先加载 case-check」 |
| C9 | 翻转：P:701-713、S:353-371、ENV:459 | 三份基本相同 | 只留 S |
| C10 | start 报错与会话边界：P:715-731、P:954-960、S:232-244 | 同文件重复 | 只留 S |
| C11 | FAIL/BLOCKED 判法：S:943-951、S:1158-1171、S:1040-1043 | 与判定表重叠 | 只留 S:983-990 的表与「入口找不到」小节 |
| C12 | finding 与 `--event-id`：S:265-266、289-293、347-351、373-383 | 重复 4 遍 | 只留 S:373 |
| C13 | CC 内「描述没写清归类别 4」约 5 处；「类别 6 · 隐含依赖」标题与「隐含依赖不算命中」矛盾 | 标题误导 | 标题改为「隐含依赖（不属任何类别）」 |
| C14 | prompt-trim 的 profile 级补丁（关 ui-cua、tool-fs write:false）作用于同 profile 所有 preset，与文件头「只减不碰」冲突 | 取决于 DSH patch 作用域 | 推测，需确认 |

### 2.4 篇幅与可删冗余

| 文档 | 字符数 | 可删估计 | 最值得删的段 |
|---|---|---|---|
| executor persona | 10,937 | 约 40%（4.3k） | 「操作要点」P:773-822（2,125，SKILL 已有）；「一条预期勾一次」+「翻转」（1,350）；句柄（901）；节奏与 start 报错重复（约 640）；「判结论」与两段式重复（约 340） |
| tester persona | 13,843 | 约 25%（3.4k） | 准入复述 P:89-119（1,195）；设备检查三处合一（约 1,000）；「会话归属」P:310-330（1,366）；「一次只派一个」重复（约 300） |
| SKILL.md | 41,983 | 约 16%（6.8k） | 「每条预期单独结论」整组 S:246-383（4,800，可删约 1.5k）；「操作循环」S:695-762（2,436，可删约 800）；判定规则内部重复（约 1k）；两段式节内部重复（约 500）；toast 与看图重复（约 600）；「遇阻」复述判定（约 500） |
| case-check | 14,952 | 约 20% | 类别 4/6 边界重复说明；两处「拦下之后要说清两条路」 |

---

## 3. 判定段返回结构与思考模式

### 3.1 现状体积（实测，n = 预期条数）

| 指标 | n=2 | n=5 | n=10 |
|---|---|---|---|
| 封包返回（字符） | 3,010 | 4,435 | 6,859 |
| 其中 `prompt` | 1,976 | 2,618 | 3,718 |
| 其中 `facts` | 358 | 895 | 1,800 |
| 其中 `conclusions` | 200 | 500 | 1,003 |
| `--judge` 返回 | 783 | 1,290 | 2,151 |
| 其中回显 `facts` | 358 | 895 | 1,800 |
| `judge_pack.json` | 2,528 | 5,564 | 10,692 |

冗余来源：
- 每多一条预期约 +480 字符；固定引导文字每次约 1.5k 字符。
- facts 与 conclusions 在 prompt 文本里又完整渲染一遍；包路径出现 3 次。
- `coverage` 带 `labels` 和完整 `missing_facts` 行，与 facts 重复；每行 fact 带判定用不上的 `session_id` / `created_at` / `note`。
- `--judge` 返回在 n=10 时 84% 是 facts 原样回显。
- 判定包文件 indent=2，facts 存两份（`items[].facts` 与顶层 `facts`）。
- 判官输出侧：现行 summary 为自由中文，库里 `sessions.summary` 平均 659 字。

### 3.2 建议：判定段提交固定 JSON

**主要收益是可信度，速度是附带。** 它直接修掉 M6 / A1 / A9。

- 判官逐条提交，例如：
  ```json
  {"1": {"v": "PASS", "facts": [12]},
   "3": {"v": "FAIL", "facts": [15], "why": "默认名为空，预期「我的课表19」"}}
  ```
- 工具校验：每条预期都有结论；PASS 必须引用本条的事实卡且卡不是 missing；FAIL 必须引用事实卡并带 why；BLOCKED 带 why。
- 校验通过后按条写判官 finding（`verdict_source=judge`），会话结论由工具机械派生，summary 由工具渲染。判官不再能只给一个总状态。
- 体积：封包只返回 `items[{id,label,text,draft,facts[{fid,point,observed,missing,ev,evidence}]}]`、`coverage{ok,missing_items,missing_fact_ids}`、`pack_path` 和一段短引导（或按版本号引用引导）；`--judge` 只返回 status / verdict_source / need_evidence。估算 n=10 封包返回约 3.3k 字符，`--judge` 返回 300 字符以内。判官输出从数百字中文降到一两百字符的 JSON，校验为确定性，减少「格式不对 → 拒 → 重写」往返。

### 3.3 思考模式 low

- DSH 的思考强度按子 Agent 设：`subagent` 工具开启 `modelSelection` 后可传 `reasoning_effort`，作用于整个子会话（`dsh-tool-subagent`；`dsh-llm` 的 `reasoningEffort` 是会话级调用配置）。
- 执行段与判定段在**同一子会话**，无法只给判定段设 low。要分设，需把判定段拆成独立子 Agent（即计划里预留的「独立判定官」）。
- 执行段多为导航决策，low 大概率够用，省时最明显。
- 判定段要对照预期原文与实测值，是可信度核心，不建议直接降。
- 建议：先建准确率基线（抽样人工复核已有 PASS / FAIL），再用同一批答案已知的用例对比 low 与当前设置的结论一致率，用数据决定。

---

## 4. 建议修复顺序

1. **堵住会让 PASS 不可信的路径**：H1、M3、M4；判定段改为逐条 JSON 提交（M6 + §3.2）。同时改掉把错误行为锁成预期的测试 AC-04c。
2. **修冤判 BLOCKED 与功能回退**：H2、H3、H4、H5，以及 M2、M7。
3. **整理文档**：按 §2 统一唯一出处、补 `--handle`、删重复；修 `test_preset`（A13）与 `run_all.py` 漏登记。

每一步先写测试锁住正确行为，再改代码。

---

## 附：环境副作用

- 测试在 `toolkit\storage\tmp` 下留下 11 个本日生成的 `tmp*` 目录（含 `tmp00m2s177`），原因是锁文件被占用清理失败。审查未动 storage，需手动清理。
- 审查过程中产生的临时目录（仓库根 `tsx\`、`toolkit\auto_reap_*`、`toolkit\tok_hyg_*`、`_review_tmp`）已删除。
