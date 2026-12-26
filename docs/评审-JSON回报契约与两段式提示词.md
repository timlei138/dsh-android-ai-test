# 评审：执行者回报 JSON 契约与两段式提示词（对 P0 草案的事实核对与结论）

> 评审对象：`D:\dsh\android-ai-test-share\docs\JSON回报契约与两段式提示词实施.md`（2026-12-25 14:32 起草，未入库、`git status` 显示为 `?? docs/`）
> 评审日期：2026-12-25
> 评审方式：逐条对照当前 `android-ai-test-share`（P0 基线，HEAD `0060937`）与部署实例 `share_v2`（HEAD `5d42df6`）的真实文件、真实库 `toolkit/storage/test.db`（61 个会话 / 261 条 findings）。
> 结论一句话：**方向对（AI 只输出它独有的信息、写路径唯一、fail-closed、两轨分离四条原则都站得住），但草案有 6 处事实不准、契约 C 有 4 个设计缺口，按现文直接进 P1 会产出「校验过了但报告仍是散话」的半成品。建议先按本文 §3 修正契约再动 SKILL.md。**

---

## 1. 事实核对（草案里写错或写旧的地方）

### 1.1 `report` 不是「只有文本输出」——它已经是结构化 JSON

草案 §3.2 第 3 条：「`session.py report` 只有文本输出，主 Agent 批量对照/统计不便」，P2 还要加 `--json`。**实测不是这样。**

`toolkit/tools/session.py:2601-2634`：`report` 子命令调 `print(json.dumps(out, ensure_ascii=False, indent=2))`，输出就是一个 JSON 对象；`--id <sid>` 时 `{"as_of","db","session":{...}}`，不给 `--id` 时 `{"as_of","db","note","sessions":[...]}`，每个 session 里 `findings` 是 `[{"finding_id","expect_id","expect_label","expect","status","actual"}]`（FAIL/BLOCKED 置顶）。现场验证可解析：

```text
python toolkit\tools\session.py report --id 1
→ 可直接 ConvertFrom-Json / json.loads，session 键 = session_id,title,status,case,device,started_at,n,fail,blocked,pass,findings
```

也就是说，草案 P2 的「可选工具层：给 report 加 `--json`」**在功能上已经是做好的**（只是默认就输出 JSON、没有开关）。真正缺的不是「能不能机读」，而是两件事：

1. `report` 的 `findings` 里**没有 `note`、没有 `verdict_source`、没有证据/step 引用**（数据库 `findings` 表实际有 `note`、`verdict_source` 两列，见下面探测）；要支撑主 Agent 做对照抽查，缺的是这三样，加 `--json` 开关救不了。
2. 输出没有 `quote`（预期原文的逐字切片）与「真实 step 引用」，而这两样恰是用户在本轮追加需求里点名要的（见 §2）。

**建议**：把 P2 里的「加 `--json`」改成「`report` 增补 `note`/`verdict_source`/证据引用字段」，别再加一个冗余开关。

### 1.2 「工具层已自动落盘、绝不让 LLM 复述」——只对了一半

草案原则 1 与 §1.2「每步操作的机器可读记录（events、`_steps.yaml`、`report`）工具层已经落盘」成立；但**验证点的落盘（`findings`）本身仍由 LLM 手写**：`toolkit/tools/session.py:213-260` 的 `_resolve_expect_id` 注释原文是「AI 记断言时想的是…」；实测库里 `findings.verdict_source` 全部是 `'agent'`（261/261）。所以：

- 可以不复述的：坐标、rid、帧、证据目录 —— 工具确实落了；
- **必须复述或必须引用的**：`actual` 文本、每条预期的结论、`--summary` 里的交接状态 —— 这些今天都是 AI 写的散文，也正是用户抱怨的部分。

从实际数据看这不是空话：`findings.actual` 平均 190 字符、最长 765 字符（261 行合计 49,640 字符），`sessions.summary` 平均 659 字符、最长 1,235 字符；库里真实失败样例（会话 69）里 `actual` 写的是「进入 EditTimetableActivity（新建课程表页），但名称框 et_schedule_name 为空，只有灰色占位「课程表名称（必填）」；OCR 该区域只读到…，视觉模型确认框内无实际文字。未见默认名称「我的课表19」。列表预置已实测 19 项…」——语义锚点齐全，但没有一处可直接机读的证据指针。契约 B 的方向（部分字段走结构化）是对的，但**把「actual 全文」再写一遍进 JSON 只会把同一段散文写两遍**（后详，见 §3.2）。

### 1.3 草案的 `SKILL.md` 行号与现状基本对得上，但 `:1036` 落点要改

- 「Session 判定规则」节起始 `:942` 正确，SKILL.md 现总 1,233 行；
- 草案说新节放「约 :1036 附近」。`:1036` 是判定规则节的结束处，中间到 `:1177`（「知识卡：只读，写不了」）之间还有若干节，放进 `:1036` 会**插在别的节中间**。应明确写「放在 `## 知识卡：只读，写不了`（:1177）之前 / 判定规则节之后」，不要用行号锚。
- 草案 §5.1 / §5.2 引用 persona 的 `:589-880` / `:27-458` 范围过宽：`cordis.patch.yml` 全文里 `:589` 是 `plugins:`（配置段起点），`:458` 是 `- id: skill-filesystem`（skill 装载区），都不是「执行者 persona 段」。派发话术模板 `:282-335`、汇报纪律 `:435-442` 这两处对得上。

### 1.4 一致性测试的门槛不是「全绿」二字能覆盖的

草案 P1/P2 验收写「9 套测试全绿（discipline 125 / case_gate_persona 42 / case_screen 233 / skill_card 15 / skill_matches_code 17 / tools_plugin / preset 17）」。这串数字与仓里现有测试文件对得上（`plugins/android-auto-test-preset/tests/` 下 `test_case_gate_persona.py`、`test_case_screen_consistency.py`、`test_discipline_consistency.py`、`test_preset.py`、`test_skill_card_consistency.py`、`test_skill_matches_code.py`、`test_tools_plugin.py` 七套 + `run_all.py` 汇总；`toolkit/tests/run_all.py` 38 模块）。但：

- **`test_discipline_consistency.py` 是按「段落 + 关键词」抓一致性的**（`:63` 用 `text.index(end, i+len(start))` 切片），新增「回报契约」节若和既有段落用同一批触发词（如 summary / finish / 判定 / report），很可能被它当成「同一条纪律写了两处」而判不一致 —— 这是设计要求必须正视的：**契约的完整定义只放 SKILL.md，persona 只放格式表 + 指针**（草案 §5.1 已写，落地时要写进验收，别只笼统说「全绿」）。
- 草案 P2 说「同步到部署实例 `D:\dsh\share_v2\...`」——实测 share_v2 的 `plugins/android-auto-test-preset` 是**独立副本、不是 junction**（`os.path.samefile` 为 False，两侧 `cordis.patch.yml` 内容也不等），所以确实**两处都要改**，但两个仓 HEAD 不同（share `0060937` / share_v2 `5d42df6`），按「单提交 + 两仓同步」口径写，会漏掉 share_v2 上已有的 webui 删除提交。建议改成「以 share 为源，应用到 share_v2 时按现有 `5d42df6` 基线重放」。

### 1.5 契约 C 的 `sid` 与执行者手里的 `handle` 不是同一个东西

草案 §4.3 契约 C 的 `sid: 461`，§4.4 规则 7 用 `session.py list` 找 `sid`。实测 `session.py:259` 原文：handle 收 `N` **或 `N:owner_token`**（start 返回的 handle 字段原样），`session.py:332` 有属主校验（`status != running` 直接拒）。所以：

- 契约 C 里应明确写「`sid` = start 返回的 handle 里的整数 N，**不带 owner_token**」，否则执行者可能把 `461:ab12…` 写进 JSON，主 Agent 拿它去 `list` 对不上；
- 更关键：**主 Agent 派发时就必须把 expect_items 的条数/序号告诉执行者**（`session.py:1705` `out["expect_items"]`），否则执行者无法保证契约 C 的 `exp` 键数 = 条数（规则 6），也漏了草案 §4.1 契约 A 里 `exp` 的合法取值范围。

### 1.6 契约 C 的 `anomalies` 类型与库里的结构不匹配

草案把 `anomalies` 定义成「字符串，无则空」。但库里 `sessions.anomalies` 是**结构化列表**（`session.py:2141` `_anomalies: list`；`:782` `{"type":"verdict_flip","from":...,"to":...}`；`_compute_anomalies` 在 `:745`），`stats` 已按 `fail_with_crash / fail_functional / pass_with_crash / verdict_flip / annotated` 五项聚合。把它在契约里压成字符串，等于**让 AI 复述工具已经算好的结构化事实**，与草案自己的原则 1 相悖，还会让校验规则 7 之后的「状态一致」无法机读。应按类型走（`[]` 或 `{"verdict_flip":[...], ...}` 这类结构），而不是「空字符串」。

---

## 2. 与用户本轮追加需求的对齐情况

用户后续明确追加的诉求是「**JSON 报告（含预期原文逐字、真实 step 引用等）**」。对照草案：

| 用户要的 | 草案覆盖 | 缺口 |
|---|---|---|
| 预期原文逐字 | 契约 B/C 都没有「原文引用」字段；`report` 的 `expect` 字段是执行者写的文本（实测带「预期1 …」前缀，见会话 69 `expect` = `预期1 进入新课表设置，默认名称为「我的课表19」。`） | **缺 quote 字段**，且「逐字」要有来源约束：从 `start` 返回的 `expect_items[i].text` 取，不能由执行者复写 |
| 真实 step 引用 | 契约 A 的 `step` 是执行者自标序号，**不是**工具层真实步号；草案 §4.1 还写明「漏写不阻塞执行（审计降级）」 | **必须让 step 引用指向工具层可核对的事实**（events 的 `id`/`call_id`，或证据目录下的帧），否则「真实 step 引用」四个字落不了地 |
| JSON 报告 | 契约 C 只是「一条纯 JSON」，字段是 verdict/exp/left 等摘要级 | **不是报告**：没有逐条预期、没有证据、没有用例元信息（包名/设备/版本/起止时间），主 Agent 拿到它仍然要人肉拼报告 |

结论：草案的 P0 契约**解决的是「回报不散」**，没有解决「报告可机读」。用户本轮要的是后者。如果按草案 CAGR（契约 A/B/C）做完，用户验收时会说「我要的报告 JSON 呢」—— 这是典型的「做对了一部分、验收不通过」。

---

## 3. 契约修正建议（P0 定稿必须解决）

### 3.1 契约 C 应扩成「报告 JSON」，而不仅是「回报 JSON」

建议把契约 C 的定位改成：**执行者的最终回报 = 一份报告 JSON**，`case/sid/verdict/exp/left/anomalies/kb/err` 保留为**摘要层**，再增设**明细层**：

```json
{
  "case": "日历_03", "sid": 461, "verdict": "FAIL",
  "pkg": "com.zui.calendar", "device": "HA24ELYE", "ver": "…", "started": "…", "ended": "…",
  "expects": [{"i": 1, "q": "预期原文逐字…", "v": "PASS"},
              {"i": 2, "q": "预期原文逐字…", "v": "FAIL", "actual": "…", "ev": [{"step": "2185", "kind": "observe"}]}],
  "left": "停在…", "anomalies": [], "kb": "", "err": ""
}
```

要点：

- `q` = 逐字原文，来源必须是 `start` 的 `expect_items[i].text`，**校验时可与库里的 `findings.expect` 对照**（但见 §3.2 的已知偏差）；
- `ev` = 真实 step 引用，来源限 events 表 `id` / `call_id`（`events.session_id` + `id`，实测 69 号会话 events id 形如 2184/2185），或证据目录相对路径（`storage/run_history/<uuid>/evidence/<name>/shot.png`，见 `toolkit/docs/执行参考.md:103`）；
- `actual` 仍是执行者写的语义观察，但**只允许在 FAIL/BLOCKED 条目上出现**，PASS 条目不重复写（与既有纪律「actual 必含实测到值/文案」一致，但不把 PASS 的长文再抄一遍，控 token）。

### 3.2 先解决「原文逐字」的来源偏差，再写校验

`findings.expect` 存的是执行者提交的文本，实测**带「预期N」前缀**（会话 69 第一条 `expect` = `预期1 进入新课表设置，默认名称为「我的课表19」。`），不是用例原文的纯逐字切片。如果直接拿它当「逐字原文」，会把前缀也当成原文。建议：

- 执行者 `check` 时 `--expect` 用 `expect_items[i].text` 原样传；或在 `session.py` 里把 `expect_items` 的原始文案与编号分开存（`findings.expect_id` 已有，`expect_label` 已有），`report` 输出时让 `expect` 回归原文、`label` 单列；
- 报告 JSON 的 `q` 只接受 `findings.expect` 与 `expect_items[i].text` **完全相等**的条目（校验规则可加「q 一致」），不一致就打回。

实测支撑：库里 261 条 findings，`expect` 无空值（0 条），但带前缀的比例需 P1 时统计（本次只抽验了 69 号）；`actual` 里含 `|` 的有 12 条（表格类观察），说明 `actual` 文本本身有自由格式，**不能假设它可被正则切开** —— 这也正是当年 `db.py:642-657` 废掉「正则抓 summary 计数」的原因（原文：「这是跟自然语言打地鼠，永远补不完」），JSON 契约若不加「来源限定」，只是把打地鼠挪了个地方。

### 3.3 契约 B 不要重复写 actual

草案 §4.2 契约 B 的 `actual` 与随后 `check --actual` 是「一一对应」。这等于每步验证点把同一段长文本写两遍（实测平均 190 字符）。建议契约 B **只保留「想清楚」的部分**：`{"exp": 2, "v": "PASS", "ev": {"step": "2185"}}`，actual 只在 `check` 里写一次，JSON 契约不承载它。否则「省 token」这条收益会反向变成「多花一倍」。

### 3.4 契约 A 的 `cp` 决定要不要给「漏写不阻塞」开绿灯

草案 §4.1 说契约 A「漏写不阻塞执行（审计降级）」。但契约 A 是「两段式提示词」的切换信号（`cp=true` → 下一条消息进入判定段）。**漏写 cp 就等于两段式失效**，而草案又把「漏写」定义成可接受的审计降级 —— 这是自相矛盾。要么 cp 缺失时按「默认进入判定段」兜底（保守），要么承认两段式只靠纪律、不设硬闸。建议前者，并在验收里加「cp 缺失时的行为」测试。

### 3.5 校验规则 5/6 的实际可验性

- 规则 5「`verdict=PASS` ⇔ `exp` 全 PASS」：与 `finish` 派生规则一致，但**实测库里存在「PASS 会话却 verdict_flip」**（`stats` 显示 `verdict_flip: 2`、`annotated: 3`），校验时应排除翻转门禁改判的条目，否则规则 5 会和 `_compute_anomalies` 打架。
- 规则 6「`exp` 键数 = expect_items 条数」：实测会话 17（`占用模拟` diag 会话）`findings` 是 0 条、summary 里工具写的是 `[统计] 断言 0 条：PASS 0 / FAIL 0 / BLOCKED 0`。**无清单/无 findings 的会话不该要求 exp 键数**，契约 C 要允许 `exp: {}` + 一个「为何无预期」的说明，否则 diag 会话必打回。

---

## 4. 结论与给用户的建议

1. **P0 不能直接定稿**：按草案原样进 P1，会做出一套「格式通了、但报告仍不可机读」的东西，与用户本轮追加的「JSON 报告（逐字原文 + 真实 step 引用）」对不上。
2. **最小改动版本**：把契约 C 扩成报告 JSON（§3.1），补 `quote` 与 `ev` 两个字段与来源校验（§3.2），契约 B 去掉 `actual` 重复（§3.3），修正 1.5/1.6 的两处类型与 handle 口径，加上 3.5 的无 findings 例外 —— 这五处仍是「文档层改动」，不先动代码，正好符合草案「不改变落盘方式」的非目标。
3. **工具层只需两件小事**（不必等 P2）：`report` 输出补 `note`、`verdict_source`；或更省事：**主 Agent 收报后用一次 `report --id <sid>` 取库里的权威 findings 做交叉校验**（今天就能做，`report` 已输出这些字段的「expect/actual/status」三项），把「AI 报告 vs 库」的偏差在收报环节当场显形。
4. **P3 试点门槛应加一条**：报告 JSON 的 `q` 与库 `findings.expect` 逐字相等率 100%（本次实测 69 号会话的 3 条均一致，但不能只抽样本就推广）。
5. **落点提醒**：新节落 SKILL.md「判定规则」之后、「知识卡：只读，写不了」之前（不是 `:1036`）；persona 只放格式表 + 指针，避免 `test_discipline_consistency.py` 判「同一纪律写两处」。

---

## 附录：本评审的现场证据

| 事实 | 来源 |
|---|---|
| `report` 输出 JSON | `toolkit/tools/session.py:2601-2634`；实跑 `report --id 1/17/69` |
| handle 收 `N` 或 `N:owner_token` | `toolkit/tools/session.py:259, 332` |
| `findings` 列含 `note`、`verdict_source` | `pragma table_info(findings)` → `id, session_id, event_id, status, expect, expect_id, expect_label, actual, note, created_at, verdict_source` |
| `verdict_source` 全为 `agent` | 实库 `select distinct verdict_source from findings` → `[('agent',)]` |
| findings 规模 | 261 条；`actual` 平均 190 / 最长 765 字符；`expect` 平均 28.5 / 最长 170 字符 |
| summary 规模 | 61 会话；平均 659 / 最长 1,235 字符；`69` 号末尾有工具追加的 `[统计] 断言 3 条：PASS 2 / FAIL 1 / BLOCKED 0` |
| 无 findings 的会话（17 号） | `report --id 17` → `n: 0`，summary = `占用模拟，非用例` + `[统计] 断言 0 条…` |
| anomalies 是结构化列表 | `session.py:745, 782, 2141`；`stats` 输出五项聚合 |
| 曾经废掉「正则抓 summary 计数」 | `toolkit/tools/db.py:642-657` 注释原文 |
| 期望原文带「预期N」前缀 | 实库会话 69 `findings.expect` 首条 |
| SKILL.md 节边界 | `:942` 判定规则节；`:1177` 知识卡节；总 1,233 行 |
| persona 行号 | `:282-335` 派发话术、`:435-442` 汇报纪律对得上；`:458` 是 skill-filesystem、`:589` 是 `plugins:` |
