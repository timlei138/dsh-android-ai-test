# 执行/判定两段式修复 —— 独立验收报告（Via）

- 验收人：Via（独立验收，不参与实现；黑盒场景 + 只读代码/DB 核对）
- 验收时间：2026-12-26 21:00 – 2026-12-27 01:50
- **被测基线（终验）：commit `88409d4`**（AC-08 十项文档订正 + DB 迁移幂等单测），CLI 场景跑在干净 worktree `D:\dsh\tmp-via-ae2f2c`（依次 checkout 1ffdea4 / 73cbb80 / f88960a / 88409d4）
- 验收轮次：初验 `1ffdea4`（AC-01/02/03）→ `73cbb80`（D1–D4；发现 AC-05.1 / AC-07.2 FAIL）→ `f88960a`（E1/E2 修复，全部重跑；AC-08 22/32 + 09.2 差迁移单测）→ **`88409d4` 终验（AC-08 32/32 + 41 模块含迁移幂等）**
- 88409d4 相对 f88960a 的 toolkit 代码差异：仅 guard.py **注释**（两处闸门范围说明）+ run_all 登记 + 新增迁移单测，无行为改动 → AC-01…07/OBS-01 的 f88960a CLI 场景结果在 88409d4 继续有效，且 41 模块 run_all 在 88409d4 全绿复核
- 验收标准：`docs/superpowers/plans/两段式修复-验收标准.md`（92 行）
- 驱动脚本：`evidence/two-stage-fix/tools/`（via_lib.py 公共件 + 每 AC 一脚本）；CLI 全程跑临时库 `D:\dsh\tmp-via-store`（ANDROID_TEST_STORAGE 指向），**未写 `toolkit/storage`**、未动产品数据；真机不跑（验收标准 §0）
- 方法：临时库 + CLI 场景（start → frame/facts/check → finish 封包 → 判定段各命令），辅以只读 sqlite 查询核对落库；文档 AC 用 grep/对照代码行；测试 AC 独立复跑

## 汇总表

| AC | 内容 | 结果 | 证据 |
|----|------|------|------|
| AC-01 | 判定段无法绕过 | **PASS**（45/45） | `AC-01/result.json`、`AC-01/cli-log.txt` |
| AC-02 | missing 卡可撤销 + 封包预检 | **PASS**（23/23） | `AC-02/result.json`、`AC-02/precheck-rejection.txt`、`AC-02/covergate-rejection.txt` |
| AC-03 | 缺口回退唯一入口 `--back` | **PASS**（22/22） | `AC-03/result.json`、`AC-03/judge-reject.txt`、`AC-03/wording-grep.txt` |
| AC-04 | 判定段终态收尾完整 | **PASS**（18/18） | `AC-04/result.json`、`AC-04/cli-log.txt` |
| AC-05 | 观察类工具判定段放行 | **PASS**（9/9，两轮） | `AC-05/result.json`、`AC-05/cli-log.txt` |
| AC-06 | abandon/reap/resume 复位 | **PASS**（3/3） | `AC-06/result.json`、`AC-06/cli-log.txt` |
| AC-07 | 旧流程与旧数据兼容 | **PASS**（4/4，两轮） | `AC-07/result.json`、`AC-07/cli-log.txt` |
| AC-08 | 文档一致性（A/B 清单） | **PASS**（32/32，88409d4；f88960a 时 22/32） | `AC-08/checks.txt`、`AC-08/result.json` |
| AC-09 | 测试与回归 | **PASS**（run_all 41 / TFJ 29 / 迁移 4 / console 45） | `AC-09/`（4 个套件输出） |
| AC-10 | 计划/验收文档一致性 | **PASS**（映射 + 内容一致） | `AC-10/commit-mapping.txt` |
| OBS-01 | coverage 最新卡口径（定稿） | **PASS**（6/6） | `OBS-01/result.json` |

**最终结论：PASS 11 / FAIL 0 / PARTIAL 0**（AC-01…AC-10 + OBS-01 全部通过；终验基线 88409d4）。验收过程中发现的 AC-05.1/AC-07.2（E1/E2 修复）与 AC-08/09.2/10（88409d4 修复）均已按「发现 → 修复 → 复验翻绿」闭环，逐项记录见各 AC 节与 §修复历程。

---

## AC-01 判定段无法绕过 —— PASS（45/45）

场景：`tools/ac01.py`（45 断言全过；判据 AC-01.1–.6 全覆盖）。

1. **封包自动进判定段**（判据 1 前置）：执行段逐条 facts→check 后 `finish --status PASS` → `{"ok":true,"stage":"judge","sealed":true}`，会话 running，`judge_pack.json` 落盘（facts、items 草稿、verdicts_template、prompt）。
2. **不带 --judge 的 finish 一律拒收**（判据 1/2）：申报 PASS/FAIL/BLOCKED/不给 --status 四种，rc 均 ≠0，输出明确下一步（补 `--verdicts` 或 `--back`），判定段保持、不落终态——**无自动收尾路径**。
3. **写命令一律拒**（判据 4）：判定段 facts / facts-batch / check / finding / findings-batch 全部 rc≠0，stage 保持 judge。
4. **只读放行**（判据 4 反面）：判定段 `facts --list` 正常返回（sealed=true）。
5. **逐条 JSON 校验矩阵**（判据 3）：六类坏 verdicts（缺条 / PASS 不引卡 / FAIL 缺 why / 跨条引用 / 清单外 id=99 / 非法结论值）全部 rc=3 拒收 + `need_evidence`，判定段保持；`--status` 与算出结论不符 → 拒；坏 JSON → 拒。
6. **合法判官落地**（判据 5/6）：`finish --judge --verdicts <逐条JSON> --status PASS` → rc=0，终态 PASS，findings 两行 `verdict_source=judge`，`report` 的 `source_counts` 全量统计；**D2 修复核对**：终态后库内 `facts_sealed=0` 与响应 `sealed:false` 一致（`sealed_consistent_d2`、`judge_land_resp_sealed_false` 两断言）。

## AC-02 missing 卡可撤销 + 封包预检 —— PASS（23/23）

场景：`tools/ac02.py` + 探针 `dbg_precheck.py` / `dbg_covergate.py`（f88960a 上 23 断言全过；含 OBS-01 定稿后口径统一）。

1. **missing 卡可撤销**（判据 1）：条2 落 `missing=1` 卡 → `finish --status PASS` 拒收 → `finish --judge --back` 解封 → 补 `missing=0` 卡 → check → 重新封包成功（sealed=1、stage=judge）。最新卡口径（C-1 定稿）：覆盖看每条预期**最新一张卡**；全量 missing 卡在 `missing_facts_total`/`need_evidence_audit(superseded)` 留审计，**不洗白**。
2. **覆盖门拒收**（判据 2）：勾齐清单但条2 最新卡 missing → `finish --status PASS` → **rc=3**，JSON 带 `need_evidence:[{expect_id, fact_id, why}]` + 下一步 hint，stage=execute、不进判定段、不落终态（`covergate-rejection.txt`）。
3. **两道门顺序实证**（判据 1/2 互补）：清单草稿门在前（未勾全 → rc=1、stderr 逐条列缺口，`precheck-rejection.txt`），覆盖门在后（rc=3 JSON）——`tools/dbg_o2.py` 探针锁定。
4. **覆盖 ok 才进判定段**（判据 3）：落 missing 更正卡 → 再拒 → 补复验卡（`latest_ids` 更新）→ 封包成功；旧流程兼容：missing 卡 + `finish --status BLOCKED` 直接落终态 rc=0。

## AC-03 缺口回退唯一入口 `--back` —— PASS（22/22）

场景：`tools/ac03.py` + 探针 `dbg_judge_reject.py` + 五文件口径 grep（`wording-grep.txt`）。

1. **校验不过 rc=3 拒收、判定段保持、不自动解封**（判据 1）：缺条 + PASS 不引卡探针 → rc=3、`rejected:true`、`stage:"judge"`、`sealed:true`、`need_evidence` 明确列出每条 why，`next` 指向 `finish --back` 回执行段补卡后重新封包 / 或补齐 `--verdicts` 再提交。
2. **--back 上限 5 次**（判据 1）：5 次 `finish --judge --back` 全 rc=0（back_n 1→5，每次解封回 execute），第 6 次 rc=3 拒收且判定段保持（DB stage/sealed/status 三项核对一致）。`MAX_BACKS=5`（session.py:1368）。回退全程不落终态。
3. **唯一回退入口、无 reopen**（判据 1）：session.py:3063 注释「唯一的回退入口，没有 reopen」；CLI 无 reopen 子命令。
4. **口径唯一**（判据 2）：guard.py / common.py / judge_prompt.py / SKILL.md / cordis.patch.yml 全量 grep——「自动封包/自动收尾/自动打回」字样全部为**否定表述**，回退统一表述为 `finish --back` 解封回执行段补卡再重新封包，与实测一致。

## AC-04 判定段终态收尾完整 —— PASS（18/18）

场景：`tools/ac04.py`（两轮会话：FAIL 判官收尾 → 翻转后 PASS 判官收尾；判据 AC-04.1/.2/.3）。

1. **收尾总闸全走**（判据 1）：判定段 `finish --judge` FAIL/PASS 落终态时——停录屏门执行（`r2_video_gate_ran`）、`_steps.yaml` 仅 kind=test 写出（`r2_steps_yaml_written`、内容含判官结论与翻转说明字段、导出路径正确）、anomalies 用**真实 crash_n/crash_events**（`r2_real_crash_n`、`r2_crash_events_field`，非硬编码 0）、ack-crash 事件记录（`r1_ack_event_logged`、`r1_ack_override_anomaly`）。
2. **翻转标注与正常路径一致**（判据 2，C-4/H5 = commit 73cbb80 D1 修复项）：首轮 FAIL 判官收尾 `reversal_from=null`（无翻转不标）；次轮 PASS 命中翻转 → `reversal_from` 写入 + 【反转说明】在 finding 与 `_steps.yaml`（`r2_reversal_from_set`、`r2_reversal_note`、`r2_steps_reversal_note_field`、`r2_verdict_flip_anomaly`）。
3. **last_steps 基线更新**（判据 3）：判定段 PASS 收尾后下一轮 start 的 hint 带上一轮 verdict=PASS（`r3_hint_present`、`r3_hint_verdict_pass`）。

## AC-05 观察类工具判定段放行 —— PASS（9/9；两轮记录）

场景：`tools/ac05.py`（f88960a）。**两轮口径**：73cbb80 上 AC-05.1 FAIL（observe/read/vision 全被 `guard_terminated` 判定段分支拦截）→ **f88960a E1 修复后复验 PASS**。

1. **只读放行**（判据 1，计划 §9 选「放行只读」路线）：判定段内 `observe` / `read` / `read --image` / `vision` 四个调用全部**穿过会话层闸门**（到达设备连接层才报「无设备 serial」类错误 = 已放行），guard 白名单 `JUDGE_READ_ONLY_TOOLS={observe, read, vision, logcat}`（guard.py:318，单一出处）。
2. **写类仍拒**（判据 2）：判定段 `act` / `system` / `state`（写操作）rc=3 拒收，错误文案「已在判定段，拒绝执行…」。
3. 执行段对照：同类调用行为不受影响。

## AC-06 abandon / reap / resume 复位 —— PASS（3/3）

场景：`tools/ac06.py`（判据 AC-06.1/.2/.3）。

- **abandon**（判据 1）：判定段会话 abandon 后 status=ERROR，stage=execute、facts_sealed=0（解封）、无 judge 章 findings。
- **reap**（判据 2）：自动回收判定段会话同样复位（stage=execute、解封）。
- **resume**（判据 3）：判定段会话 resume 后回 running+execute+解封，**不存在 running+judge+sealed=1 组合**；findings 章 verdict_source=agent。
- 单测对照：`test_facts_judge.py` D1b（abandon 不算翻转基准）+ `test_auto_reap.py` + `test_pointer_dangling.py` 锁同口径。

## AC-07 旧流程与旧数据兼容 —— PASS（4/4；两轮记录）

场景：`tools/ac07.py`（f88960a）。**两轮口径**：73cbb80 上 AC-07.2 FAIL（非判定 FAIL 收尾 findings 残留 `verdict_source=provisional`）→ **f88960a E2 修复后复验 PASS**（`db.mark_provisional_findings(source="agent")`，session.py 终态/abandon/reap 三处收尾调用）。

1. **无清单直接收尾**（判据 1）：无用例原文会话 `finish --status PASS` 按现行口径直接收尾，不误进判定段。
2. **非判定 FAIL/BLOCKED = agent**（判据 2）：session #82 实测 `finish --status FAIL --summary` → findings 两行 `verdict_source=agent`、`report.source_counts={"agent":2}`（`cli-log.txt:89`），无 provisional 残留。
3. **旧会话工具不崩**（判据 3）：无 facts 行/历史 verdict_source 会话 `report`/`list`/`stats` 正常。
4. **解析失败不静默 ok**（判据 4）：代码读验证——`common.py:843-867`：`ExpectationParseError`（ValueError 子类）区分「解析失败」与「确实无清单」；闸门用 `case_expectations(strict=True)` 解析**抛错**（不吞成 `[]`）；`db.coverage_of`（db.py:1025-1066）的 `ok` 由清单覆盖状态计算，无 try/except 静默 ok=True 路径。
5. **合并铁律（判据 5，AC-06c）**：`test_facts_judge.py::AC-06c` 保守左倾定稿（1ffdea4）——无包指纹的 auto 旁路历史会话本轮 `finish --judge` 一律拒收、`--back` 后仍拒；有 `auto_snapshot` 指纹的同包同结论拒/包变放行。单测锁死（AC-09 套件内全绿）。

## AC-08 persona / SKILL / 文档一致性 —— PASS（32/32，88409d4）

方法：`tools/check_ac08.py` 32 项机械检查（grep + 对照代码行 + `--help`）。**三轮记录**：73cbb80 与 f88960a 均 22/32（10 项 FAIL）→ **88409d4 修复后 32/32 全过**。

f88960a 时的 10 项 FAIL → 88409d4 修复核对（抽查 + 机器检查双确认）：

| 项 | 修复核对 |
|----|------|
| A4 | index.js handle 描述 7 处已改为「start 返回的 handle 整串（形如 sid:owner_token，原样照抄）」（人工抽查 :375/:467/:584/:746） |
| A6 | vision max_tokens 三处文档统一 default=4000（vision.py:36 为准） |
| A7 | SKILL 判定包路径改为 `storage/run_history/<run_id>` |
| A18 | persona 补 `--override "<理由>"`/当场核库口径（与 case_queue.py:271-282 一致） |
| A19 | prompt-trim.patch.yml:54-58 改为更正注记「本补丁没有关闭任何压缩…此前注释声称…**与实际不符，已按实际改写**」——旧说法仅作为被更正的历史原文出现（检查器口径同步更新：仅在无更正注记时判 FAIL，f88960a 前为肯定语气原状=FAIL） |
| B1 | SKILL 三条律第 3 条旧文「判定发生在 check 的当下」已删，全文统一「check 勾草稿 / 执行段的 check 只是草稿，verdict_source=provisional / 判定段 finish --judge」（:176/:215-217/:317 抽查） |
| B4 | 核查话术补 BLOCKED 档 + `--handle` |
| B5 | persona 去 glob（与 prompt-trim `glob: false` 一致） |
| B6 | webui 否定式提及清除 |
| B7 | persona 补 30 分钟自动回收档（AUTO_REAP_IDLE_MIN=30） |

判定：**PASS**（判据 1「A1–A19 全部消除」、判据 2「B1–B7 全部消除」、判据 3（target 空串 + preset run_all 7/7）、判据 4（C 组唯一出处抽查）全过）。

## AC-09 测试与回归 —— PASS

独立复跑（88409d4 worktree，输出落 `AC-09/`）：

1. **09.1 PASS**：`toolkit/tests/run_all.py` **41 模块全绿**（`toolkit-run_all.txt`；f88960a 时 40，88409d4 新增 `test_db_migration_idempotent.py`），MODULES 含 test_token_hygiene / test_auto_reap / test_click_methods。
2. **09.2 PASS**：`test_facts_judge.py` **29/29 全绿**（`test_facts_judge.txt`，含 AC-04c 改正 + E1 只读放行用例）。评审 §1.5 六缺口**全部有测试锁定**：执行段直接 `--judge`（AC-04e）、判定段写 finding（TFJ:14/:354）、missing 重测（AC-05d/AC-06d）、申报 FAIL 不自动 PASS（AC-05b/05c/06b）、abandon/reap/resume（D1b + test_auto_reap + test_pointer_dangling + 本验收 ac06.py 3/3）、**DB 迁移幂等性**（`test_db_migration_idempotent.py` **4/4**：MIG-01 旧库迁移跑两遍结果一致 / MIG-02 backfill 只补 NULL / MIG-03 新库重复迁移 no-op / MIG-04 旧数据不回填 facts）。
   - 口径注记：验收标准 AC-09.2 原文「rumor 迁移幂等」为笔误，评审 §1.5 实为「DB 迁移幂等性」（Lead 已裁决），本报告按后者验收。
3. **09.3 PASS**：`plugins/android-test-console` **45/45**（`console-node-test.txt`）。口径注记：正确命令是 `node --test "test/*.mjs"`（含 helpers.mjs 作为 top-level 文件，共 45 个 test()）；若用 `node --test "test/*.test.mjs"` 只有 44——**44 不代表回归**（Lead 主仓亲测口径一致）。
4. **09.4 PASS**：88409d4 基线 `git status` 干净（仅证据目录 `docs/superpowers/plans/evidence/two-stage-fix/` 未跟踪）。

## AC-10 修改计划与验收文档本身 —— PASS

1. **A–E 分组 → commit 映射**（判据 2）：`AC-10/commit-mapping.txt` —— A→e819f14+5b28099；B/C/D→323ec1f+1ffdea4+436b54a(+ae2fd2c 定稿)；C-4/H5→73cbb80；C-5/C-6→f88960a；A-4/D-3 文档清单收口→88409d4；底座 d098858。映射齐全，无「不做无理由」项。
2. **内容一致**（判据 1）：主干口径一致（判定判据唯一出处 judge_prompt、coverage 最新卡四方一致、判定段只读白名单 guard.py:318 单一出处、E1/E2 属计划 C-6/C-5「放行只读」路线有 commit 有计划文字）；f88960a 时的 A-4/D-3 残留 10 项已由 88409d4 全部消除（AC-08 32/32 复验）→ **PASS**。

## OBS-01 coverage.ok / need_evidence 最新卡口径（436b54a 定稿）—— PASS（6/6）

场景：`tools/obs01.py`（f88960a 重构版）。初版（2026-12-26）三处 FAIL 系**场景假设错误**（假设「带最新卡缺口仍可封包」，与定稿 C-1 矛盾），非产品缺陷；重构后 6 检查全过：O1 missing 时 coverage.ok=False 且指向最新卡 → O2 勾齐清单带缺口 finish → rc=3 + need_evidence → O3 补卡后 ok=True 且 missing_facts_total 留史 → O4 覆盖 ok 才进判定段 → O5 判官引旧 missing 卡判 PASS → 拒收点名最新卡 → O6 判官 PASS 落终态 + audit `superseded:true`。门序（清单门→覆盖门）由 `tools/dbg_o2.py` 锁定。初轮的「coverage.ok 双口径混排」观察已在 436b54a（OBS-01 统一）+ 73cbb80（OBS-02 补卡重封包单测）消除。

---

## 修复历程（验收中发现的 FAIL，均已闭环）

| 轮次 | 发现 | 修复 | 复验 |
|----|------|------|------|
| 73cbb80 | AC-05.1 FAIL：判定段 observe/read/vision 被 guard_terminated 全拦 | `f88960a` E1：JUDGE_READ_ONLY_TOOLS 白名单放行只读 | f88960a 9/9 PASS |
| 73cbb80 | AC-07.2 FAIL：非判定 FAIL 收尾 findings 残留 verdict_source=provisional | `f88960a` E2：mark_provisional_findings(source="agent") 三处收尾 | f88960a 4/4 PASS（session #82 实测 source_counts={"agent":2}） |
| f88960a | AC-08 FAIL 22/32（10 项文档/话术遗留） | `88409d4` 十项订正 | 32/32 PASS（A4/B1/A19 人工抽查确认） |
| f88960a | AC-09.2 缺 DB 迁移幂等单测 | `88409d4` test_db_migration_idempotent.py | 4/4 PASS（MIG-01..04），run_all 40→41 |

## 数据基线核对（验收期间）

- 被测 HEAD 演进：1ffdea4 → 73cbb80 → f88960a → **88409d4（终验）**，全部在干净 worktree `D:\dsh\tmp-via-ae2f2c` 上 checkout 验证；share_v2 主仓 HEAD 与之一致。
- 所有 CLI 场景写 `D:\dsh\tmp-via-store`（ANDROID_TEST_STORAGE 临时库副本）；**`toolkit/storage` 零写入**（share_v2 `git status` 无 storage 变更）。
- share_v2 工作树验收结束时（01:50 快照）：仅 `docs/superpowers/plans/evidence/two-stage-fix/`（未跟踪，本验收产物，52 文件）；无其他改动。
- 旧仓库 `D:\dsh\android-ai-test-share` / 旧 webui / 3080 DSH 宿主：未触碰（本次为 toolkit 两段式代码验收，无 GUI/真机操作）。

## 清理与恢复确认

- 临时库 `D:\dsh\tmp-via-store` 与 worktree `D:\dsh\tmp-via-ae2f2c`（含 `toolkit/assets/cases/com.example.via/` 场景残留）保留作证据复现环境，可随时整目录删除，不影响产品。
- 驱动/探针脚本全部归档 `evidence/two-stage-fix/tools/`（ac01–ac07、check_ac08、obs01、dbg_*、via_lib）。
- 无产品代码/文档改动、无 git 写操作、无插件配置改动、无 DSH 重启。

## 遗留观察（不计入判定）

1. `两段式修复-验收标准.md:73` 的「rumor 迁移幂等」为笔误（应为「DB 迁移幂等性」，评审 §1.5 原文如此）；验收按「DB 迁移幂等性」口径执行并已通过，建议后续文档 commit 顺手更正。
2. console 测试入口口径：`node --test "test/*.mjs"` = 45（含 helpers.mjs）；`node --test "test/*.test.mjs"` = 44。**44 不代表回归**——后来人核对数字时注意。
3. `check_ac08.py` B3 的 P:330 摘要行缩写为次要残留（语义完整信息在 P:643，不构成 FAIL）。

---
*Via · 2026-12-27 01:50 · 终验基线 88409d4*
