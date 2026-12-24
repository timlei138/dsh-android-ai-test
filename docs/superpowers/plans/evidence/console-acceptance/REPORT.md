# Android 测试控制台（DSH 插件）独立验收报告

- **验收人**：Via（独立验收员；不参与实现、不修复缺陷、未修改任何产品代码）
- **验收日期**：2026-12-24（Asia/Shanghai）；验收窗口约 16:55–18:12
- **被测对象**：`D:\dsh\share_v2`，分支 `share_v2`
  - 验收开始 HEAD：`f6030bc`（实现 T1–T8 已提交）
  - 验收结束 HEAD：`aa9273c5cd73f27a32bde6720b073e3c9676f2e3`（验收过程中实现方完成 T11 修复：`560d7d1` + `aa9273c`，见 §4 DEF-1；Via 未提交/未改动任何源码）
  - 插件：`@local/dsh-android-test-console` → `D:\dsh\share_v2\plugins\android-test-console`；profile：`C:\Users\leichao4\.dsh\profiles\web`
- **环境**：DSH 0.3.0-rc.5；Node 24.20.0；Web GUI `http://127.0.0.1:3080`；宿主 PID **207548**（验收全程同一 PID，未重启/未杀进程）；无 Python `webui.py` 或其它 Python Web 服务被启动
- **浏览器**：验收用 Chrome 窗口先后为 `2559542`、`10095764`（说明见 §7）；用户自用窗口 `67592` 全程未操作
- **证据根**：`D:\dsh\share_v2\docs\superpowers\plans\evidence\console-acceptance\`（下文的相对路径均相对此目录）

## 1. 结果总表

| AC | 级别 | 结果 | 主要证据 | 备注 |
|---|---|---|---|---|
| AC-01 | P0 | **PASS** | `AC-01/01-sidebar.png`，`AC-12/00-home-reloaded.png` | 左侧栏出现「测试控制台」入口；多次 F5 后仍在，非一次性元素 |
| AC-02 | P0 | **PASS** | `AC-02/01-console-open.png`、`AC-02/02-console-tabs-visible.png` | 工具条「测试控制台」+「以此模式新建会话」；iframe 渲染旧「AI 测试台」5 个导航；地址栏仍 `127.0.0.1:3080` |
| AC-03 | P1 | **PASS** | `AC-03/01..04-*.png`、`AC-03/db-check*.txt` | 仪表盘/测试记录/用例库/知识库四视图与只读 DB、磁盘文件逐项对齐（口径见 §2 AC-03） |
| AC-04 | P0 | **PASS** | `AC-04/00..06-*.png`、`AC-04/host-preset-registry-config.txt` 等 | 原生新会话默认 preset =「Android 用例执行」(`selectedDefault: android-executor`)；控制台按钮新建出的新会话 preset 与之相同；无自动发送 prompt |
| AC-05 | P0 | **PASS** | `AC-05/00..06-*.png`、`*.txt` | 新建→磁盘 `.md` 落盘→编辑保存→文件变化→删除→toast→磁盘文件及空目录清除，无 404/500 |
| AC-06 | P0 | **PASS**（含子项 N/A） | `AC-06/*`（`22-ac06-result.txt` 为总记录） | ① 类型切换 UI：**N/A**（旧版即无此前端入口，后端 `POST /api/sessions/<sid>/kind` 旧/新均保留；非本次回归）；② 带证据记录删除：修复前 **FAIL（P0 DEF-1，已修复）** → `560d7d1`/`aa9273c` 热重载后复测 id=17、id=11 均删除成功、DB 与证据步骤目录清理，**最终 PASS** |
| AC-07 | P0 | **PASS** | `AC-07/00..04-*.png`、`notes.txt` | id=69 轨迹回放 116 帧，首帧/翻帧/说明同步；详情页证据缩略图与大图 lightbox 正常，无「回放数据加载失败」 |
| AC-08 | P1 | **PASS** | `AC-08/01..03-*.png`、`notes.txt` | 同记录录屏回放：加载画面、播放中画面变化、时长 10:00、seek 至 0:30 后继续播放到 0:39，无「录屏加载失败」 |
| AC-09 | P1 | **PASS** | `AC-09/01..07-*.png`、`notes.txt`、`vision.json.bak` | 掩码展示；不改字段保存成功；`vision.json` sha256 前后一致、字段不变、api_key 未变；刷新后仍掩码；可选「测试连接」4.2s 返回连接成功 |
| AC-10 | P0 | **PASS**（含子项 N/A） | `AC-10/01-http-probe.txt`、`03b-browser-probe-results.txt`、`02/04..11-*.png`、`notes.txt` | 未认证 13 条路径全 401；已认证浏览器 10 个敏感/穿越变体全 `{"error":"not found"}`，无明文泄露；「程序化描述 (YAML)」页签在本副本不出现（旧版同逻辑）→ 子项 **N/A** |
| AC-11 | P0 | **PASS** | `AC-11/01..07-*`、`baseline.txt` | 3080 仍为同一 DSH node 进程 PID 207548、8900 无监听、无 Python Web 服务；旧库大小/mtime/哈希不变；旧仓库 HEAD 未变且干净；share_v2 仅 evidence 未跟踪；iframe 同源 `/android-test/` |
| AC-12 | P1 | **PASS** | `AC-12/00..06-*.png`、`notes.txt` | 刷新后入口仍在可打开；控制台→既有会话→再点入口返回正常；新建页/原生输入正常、未发送任何消息 |

**结论**：验收单 AC-01…AC-12 整条共 12 项：**PASS 12 / FAIL 0 / N/A 0**。验收中及最终基线上无未关闭的 P0/P1 失败；两个子步骤按证据判 **N/A**（AC-06 类型切换 UI、AC-10 程序化描述页签），均为旧 webui 既有缺口、非本次迁移回归（详见 §5）。曾出现 1 个 P0 缺陷 **DEF-1**（删除记录失败），实现方修复后经本验收员复测通过（§4）。

> 说明：证据文件名以实际落盘为准；个别与验收单「期望文件名」略有差异（如 AC-11/AC-12），本报告及 `*.txt`/`notes.txt` 已写明对应关系。AC-06 的前期（修复前）截图与后期（修复后）截图并存，判定以 17:42 热重载后的 09–22 号证据为准。

---

## 2. 逐条验收

### AC-01 侧栏入口 — PASS
- **判据**：验收单 AC-01 期望（左侧栏出现「测试控制台」入口；既有入口与图标不缺失、不异常）。
- **步骤/观察**：`http://127.0.0.1:3080/` 加载后（并多次 F5 重载：AC-04 开头、AC-06 09 号、AC-12 00 号）左侧栏「工作区」上方依次为：插件、插件市场、**测试控制台**、自动化任务、上下文洞察、更多。入口带图标、可点击（UIA 为 Button「测试控制台」+「从侧边栏取消固定测试控制台」）。
- **判定**：入口存在且持久（刷新后仍在，非一次性 toast/临时按钮）→ **PASS**。证据 `AC-01/01-sidebar.png`。

### AC-02 控制台布局与 iframe — PASS
- **步骤/观察**：点击侧栏「测试控制台」后：
  - 主区顶部工具条：标题「测试控制台」+ 按钮「以此模式新建会话」（helpText：用当前默认模式新建一个空白会话）；
  - 主区下方 iframe 渲染旧「AI 测试台」：左侧导航 仪表盘 / 测试记录 / 用例库 / 知识库 / 视觉模型；默认页为仪表盘（用例总数 64、整体成功率 11%、成功 7 / 失败 1 / 阻断 1 / 未执行 55、模块 zui.calendar 64 用例·已执行 9·78%）；
  - 页面无白屏、无 404/500 文案、无样式错位；地址栏仍 `127.0.0.1:3080`（同源）；左侧栏「测试控制台」处于选中态。
- **判定**：工具条 + 按钮 + 真实旧 webui 内容、布局与地址栏符合 → **PASS**。证据 `AC-02/01-console-open.png`、`AC-02/02-console-tabs-visible.png`（并有 AC-11/07 源码依据）。

### AC-03 数据一致性（仪表盘 / 测试记录 / 用例库 / 知识库 vs DB & 磁盘）— PASS
- **基线（16:56，只读）**：`test.db` 表 `sessions` 63 行（kind：test 60、diag 3）、`events` 2283、`findings` 262、`finding_events` 262；`assets\cases` 70 个 `.md`（`com.zui.calendar` 64 + `other` 6）与 70 个 `_steps.yaml`；`assets\knowledge` 6 个 `.md`。
- **观察与对齐**：
  1. **仪表盘**：用例总数 64 ↔ `lib/cases.mjs` 的 `caseOverview` 重算 total=64（`scanCaseFiles` 有意排除 `app:"other"` 的 6 个 md；`com.zui.calendar`=64）；整体成功率 11% ↔ 7/64=10.94%；成功 7 / 失败 1 / 阻断 1 / 未执行 55 ↔ 按 `resolveCaseStem` 把 63 条记录归并到 25 个用例文件后取每用例最新结论：pass 7、fail 1、blocked 1、其余 55 未执行；模块 `zui.calendar 64 用例·已执行 9·78%` ↔ 9/64 已执行、7/9=77.78%（只读复算结果见 `AC-03/db-check-3.txt`，与 UI 完全一致；重算脚本为一次性临时脚本，未存入证据目录）。
  2. **测试记录**：头部「正式测试 60 条 · 验证/调试 3 条（默认不显示）· ⚠异常标注 3（带崩溃 0 · 带崩溃通过 0 · 翻转 2）」↔ DB kind=test 60 / diag 3；异常标注 3 ↔ 带异常且结论为 PASS/FAIL 的记录（id 8 FAIL verdict_flip、id 11 PASS llm_error、id 40 PASS verdict_flip）；翻转 2 ↔ verdict_flip 类型 2 条（id 8、40）；带崩溃 0 ↔ crash 类型 0。默认隐藏 diag 时列表 60 条，勾选「显示验证记录」后 63 条、每页 50 条、第 1/2 页。抽查行：id 69 FAIL、68 PASS、67 BLOCKED、64 PASS、51 PASS/3 次/2026-12-11 14:46:26——与 DB 逐条一致。
  3. **用例库**：Tab「全部 64 / zui.calendar 64」↔ 同上口径（`other` 6 个不展示；磁盘共 70 个 md，差 6 已解释）；抽查 `com.zui.calendar_年视图_51` 行「PASS · 3 次 · 2026-12-11 14:46:26 · 关联记录 #30」与 DB id=30 一致；`widget_128`「未执行 0 次 —」与 DB 无记录一致。
  4. **知识库**：6 项 ↔ `assets\knowledge` 6 个 md（com.android.settings / com.tblenovo.center / com.zui.calendar / com.zui.launcher / com.zui.resolver / _system）；页面正常展示文件列表与内容（`_system.md` 等）。
  5. 验收中所有页面均未见 404/500 资源或数据错误条；视图切换后数字稳定复现。
- **判定**：各视图与 DB/磁盘对齐，差异口径已写清（`other` 6 个用例不展示；测试记录默认隐藏 3 条 diag；用例结论取每用例最新一次运行）→ **PASS**。证据 `AC-03/01-dashboard.png`、`02-sessions-list.png`、`02b-state-recheck.png`、`03-cases-library.png`、`04-knowledge-base.png`、`db-check.txt`、`db-check-2.txt`、`db-check-3.txt`。

### AC-04「以此模式新建会话」preset 与原生一致 — PASS
- **步骤**：
  1) 原生新建：点击 DSH 侧栏「新会话」→ hero「探索未至之境」，工作区芯片 dsh，预设芯片显示 **「Android 用例执行」**；打开预设下拉：标准模式 / 聊天模式 / PTC 模式 / 极简模式 / 创造模式 / Android 自动化测试 / **Android 用例执行（✓ 选中）** / 用例生成。下拉里没有「默认」字样；只读查看 profile 配置 `cordis.patch.yml`（750–754 行）：`agent-preset-registry` → `config: { default: standard, selectedDefault: android-executor }`，即运行时选中的默认 preset 为 `android-executor`，UI 显示其名称「Android 用例执行」。故不是写死的 standard（也非另一个「Android 自动化测试」）。
  2) 进入控制台（在空白会话页点侧栏「测试控制台」→ iframe 仪表盘正常，按钮在）→ 点「以此模式新建会话」→ 进入新会话页：侧栏 TreeItem 选中「新会话」，hero 同上，预设芯片「Android 用例执行」，composer 预填 DSH 原生的「请根据需求创建一个自动化任务。」，发送按钮可用，无 toast 报错、无自动发送的用户消息。
  3) 会话 id：页面状态凭据为标题「新会话」+ 选中态 + 预设芯片；该空白草稿在服务端未落盘——`sessions` 目录前后无新增（仅本会话与 Lead 会话等既有项；63 个会话目录未变，`projcache` 无新条目），地址栏保持 `127.0.0.1:3080`，无新会话 URL。属 DSH 客户端本地草稿的正常表现，故无 id 可记；已保留该草稿会话不删。
- **判定**：控制台新建的新会话 preset 与原生默认一致（且配置证明为运行时 `selectedDefault`）→ **PASS**。证据 `AC-04/00-native-default-preset.png`、`01-native-new-session.png`、`02-native-preset-dropdown.png`、`03-console-new-session.png`、`04-existing-session.png`、`05-console-from-session.png`、`06-console-new-session.png`、`host-preset-registry-config.txt`、`sessions-before.txt`、`sessions-after.txt`。

### AC-05 用例新建 / 编辑原文 / 删除闭环 — PASS
- 临时用例：包名 `com.accept.demo`，模块「控制台验收」，编号 `9001`，原文「# 验收临时用例 / 验收测试」。
- **新建**：用例库 →「+ 添加用例」→ 弹窗「新建用例」（包名 `ca-pkg`、模块 `ca-mod`、编号 `ca-num`、原文 `ca-input`，提示「包名 / 模块 / 编号 三项填全后显示文件名」）→ 三项填全 →「添加」。
  - 观察：toast「已创建 com.accept.demo_控制台验收_9001.md」；列表出现 Tab「accept.demo 1」、行「9001 com.accept.demo_控制台验收_9001（accept.demo，未执行，0 次）」；磁盘 `toolkit\assets\cases\com.accept.demo\com.accept.demo_控制台验收_9001.md` 34 字节（内容 `# 验收临时用例\n验收测试\n`），同目录自动导出 `com.accept.demo_控制台验收_9001_steps.yaml`。无 404/500。
- **编辑**：点行标题打开详情 →「编辑原文」进入编辑态（textarea 可写）→ 追加一行 `ACCEPTANCE-EDIT-OK` → 点「保存」。
  - 观察：toast/状态保存成功，详情展示新内容；磁盘 `.md` 34→**54 字节**（新增 `ACCEPTANCE-EDIT-OK` 行及 `---` 分隔；sha256 40823b99…→e655c843…，mtime 09:08:01.833Z），`_steps.yaml` 未受影响。无 404/500。
- **删除**：行内「删除」→ 弹窗「删除用例」：「确定删除用例 com.accept.demo_控制台验收_9001 吗？将删除该用例的文件（.md 与自动导出的 _steps.yaml）。历史测试记录一律保留…文件删除后不可恢复。」→「确认删除」。
  - 观察：toast「已删除 com.accept.demo_控制台验收_9001.md（历史测试记录未动）」；列表恢复「全部 64 / zui.calendar 64」，行消失；磁盘该目录 `entries: []`（`.md` 与 `_steps.yaml` 均删除），随后删除空目录 `com.accept.demo`（exists false）。
- **判定**：新建落盘、编辑保存落盘、删除文件清除，toast 与列表/磁盘一致，无 404/500 → **PASS**。证据 `AC-05/00-cases-before.png`、`01-add-modal.png`、`01-created.png`、`01b-add-modal-filled.png`、`02-file-created.txt`、`02b-detail.png`、`03-edited.png`、`03a-edit-mode.png`、`03b-edit-filled.png`、`04-file-edited.txt`、`05-deleted.png`、`05a-delete-confirm.png`、`05b-after-confirm.png`、`06-file-removed.txt`。

### AC-06 记录类型与带证据删除 — PASS（子项 N/A + 发现并复测 DEF-1）
> 总记录：`AC-06/22-ac06-result.txt`；根因分析：`AC-06/08-delete-failed-rootcause.txt`。

**(1) 类型切换 UI / 记录分类 — 子项 N/A（旧版既有缺口，非回归）**
- 现象：测试记录列表与详情页均无「测试 / 验证（诊断）」切换控件（UIA 树中无此类按钮/下拉；`03a-kind-ui-absent.txt`）；列表只能通过「显示验证记录」筛选（默认隐藏 diag；勾选后 63 条含 17「占用模拟2」、16「占用模拟」两条 diag）。原有 kind 显示与过滤正常。
- 只读核对（`03b-legacy-kind-gap.txt`）：旧 `toolkit\webui\app.js`（1759 行）与 share_v2 新 `app.js`（1764 行）均 **0 处** `/kind` 调用，diff 仅 BASE 适配等 11 插入/6 删除；旧/新 `toolkit\webui.py:1417` 都有 `POST /api/sessions/<sid>/kind` 的 handler（旧代码有后端无前端入口）；新插件 `lib/routes.mjs:296-298` 原样保留该 API（T4 单测覆盖）。→ 迁移未回归；Lead 裁决（m00478/m00776）：AC-06 步骤 1 **N/A**，不计实现 FAIL；Via 未对 `kind` 做任何写操作。

**(2) 带证据记录删除 — 历经 FAIL → 修复 → 复测 PASS**
- **修复前（DEF-1，P0）**：勾选「显示验证记录」→ 行内删除 id=17「占用模拟2」（diag，BLOCKED，run `c06d0c92-ce40-4da5-9dca-3c48adc90626`）→ 弹窗默认 ☑「同时删除截图 / 日志文件」→ 确认。UI 出现「响应中断，已核实」类提示，DB `sessions` 仍 63 行（id17 仍在，events/findings 仍在）。服务端根因：`deleteSession` 先删 `sessions` 而 `events`/`findings` 有外键引用且 `PRAGMA foreign_keys=ON` → `SQLITE_CONSTRAINT_FOREIGNKEY`，整个删除回滚。详见 §4。
- **修复（由实现方，Via 未参与改码）**：`560d7d1` fix T11：`deleteSession` 改为子表优先（finding_events→findings→events→sessions）删除 + FK 回归测试；`aa9273c` 文档计数。Lead 热重载（17:42 前后）。
- **复测 A — 诊断记录 id=17「占用模拟2」**（`09-reloaded.png`、`09a-list-after-fix.png`、`10-before-delete-after-fix.png`、`11-delete-modal-after-fix.png`、`12-after-confirm-toast.png`、`13-after-delete-after-fix.png`、`14-db-after-fix-recheck.txt`、`15-dir-cleanup-poll.txt`）：
  - 弹窗「确定删除记录 #17 吗？」默认 ☑「同时删除截图 / 日志文件」→「确认删除」。
  - 约 1.7s 后截图见 toast「**已删除记录 #17，后台清理证据文件中**」；列表少一条（63→62）；头部变「正式测试 60 条 · 验证/调试 2 条（默认不显示）· ⚠异常标注 3（带崩溃 0 · 带崩溃通过 0 · 翻转 2）」。
  - 只读 DB（17:44:19）：sessions 62（test 60 / diag 2）；session 17、events 17、findings 17 均 **0 行**；run 目录仅 `video/` 5 个文件。
  - 该记录 `events.evidence` 为空（files=0 / dirs=0），无用例证据需清理；`run_history\<run>\video` 5 个文件轮询 20 次（约 1 分钟内）仍在——属旧行为（见 §5.3）。
- **复测 B — 测试记录 id=11「com.zui.calendar_首页布局_05」**（kind=test，PASS，run `9b68f302-b50d-4af2-8216-a816b34e23df`，events.evidence 2 行→`storage/run_history/9b68…/evidence/case05/step01_home/shot.png`；非该用例最新一次运行，不影响其最新结论 id=27 PASS）（`16-test-record-run-before.txt`、`17-page2-after-fix.png`、`17b-page2-after-fix.png`、`18-delete-modal-id11.png`、`19-id11-after-confirm-toast.png`、`20-id11-after-delete-list.png`、`21-id11-post-delete-check.txt`）：
  - 翻到第 2/2 页（`rec-next`，命中 62 条）→ id=11 行内「删除」→ 弹窗「确定删除记录 #11 吗？」默认 ☑「同时删除截图 / 日志文件」→ 确认。
  - toast「**已删除记录 #11，后台清理证据文件中**」；头部变「正式测试 59 条 · 验证/调试 2 条（默认不显示）· ⚠异常标注 2（带崩溃 0 · 带崩溃通过 0 · 翻转 2）」（删除前异常标注 3，其中 id=11 在 DB 带 `llm_error` 异常；删除后剩 id8/id40 → 2，吻合）；列表不再有 #11。
  - 只读 DB（17:50:49）：sessions **61**（test 59 / diag 2）；session 11、events 11、findings 11 均 **0 行**；run 目录中 `evidence/case05/step01_home/` 及 3 个文件（shot.png 750745 / dump.xml 66116 / meta.json 808）已消失，`evidence/case05` 成空目录、`video/` 5 文件仍在（旧行为）。
  - 删除前该 run 共 8 文件 / 2,353,540 bytes；证据 3 文件 / 817,669 bytes（`16-…`），删除后只剩 video 5 文件（`21-…`）。
- **判定**：修复后 toast 成功、列表少一条、DB 无该记录（sessions/events/findings 全 0）、带证据的步骤目录及文件被后台清理（最终不存在），无「响应中断」误报 → 删除部分 **PASS**；子项 (1) N/A。整条 **PASS（含 DEF-1 已修复闭环）**。

### AC-07 轨迹回放与证据图 — PASS
- 对象：id=69「Excel课程表·课表数量上限保护」FAIL（119 事件 / 3 断言；run `b5fe2a9d-661b-4f46-bc65-a833f65988da`，344 文件 / 92.4MB / 2 个 mp4）。
- **回放**：详情页点「▶ 轨迹回放」→ 弹窗「轨迹回放 · Excel课程表·课表数量上限保护」：真实 Android 日历截图；底部说明「第2步 · observe · 观察屏幕」；计数「1 / 116」；倍速 1×；控件 ⏮ / ▶ / ⏭ / 滑块 / 全屏。点「⏭ 下一帧」→ 计数「2 / 116」，说明变「第3步 · 点击 · (2468, 167) · rid=iv_more · 找课表入口 · 圆点在 rid=iv_more 上」，画面出现红色点击圆点 → 帧画面与步骤说明同步推进。无「回放数据加载失败」「没有可回放的截图」等文案。
- **证据图**：同一详情页时间线内嵌证据缩略图（#5 点击 (1280,1447) via rid=btnCreateManually、#6、#7）正常显示；点 #5 缩略图 → lightbox 打开原图（「新建课程表」页面清晰可读）；Esc 关闭。地址栏全程 127.0.0.1:3080（同源）。
- **判定**：加载/翻帧/画面说明/证据图均正常，无失败提示 → **PASS**。证据 `AC-07/00-list-before.png`、`00b-detail-69.png`、`01-replay-open.png`、`02-replay-next.png`、`03-detail-evidence.png`、`04-evidence-lightbox.png`、`notes.txt`。
- 备注：回放与详情证据取自同一条有证据记录 id=69（两者均具备并实测），未另取第二条做重复截图。

### AC-08 录屏回放 — PASS
- 对象：id=69 详情页「▶ 录屏回放」→ 弹窗「录屏回放 · Excel课程表·课表数量上限保护」。
- 观察：视频区显示 Android 录屏画面（顶栏 00:40）；「录屏片段 [片段 1 · 2026-12-18 00:40:49 ▾]」「播放速度 1×」「共 2 段」。约 2 分钟后画面变为「全部课程表（我的课表 / 我的课表1）」、时钟 00:42 → 持续播放、画面在动。鼠标移到视频上后 UIA 出现原生控件：Button「暂停」（=播放中）、Slider「视频时间进度条」=已播放时间：0:00、静音、音量、全屏、更多。对 Slider 执行 `RangeValue.SetValue(30)` → 树值「已播放时间：0:30」；1.8s 后截图原生控制条显示「0:39 / 10:00」、进度条滑块约 6.5%、画面「课程表 · 还未添加课程表」→ seek 生效、时长 10:00、之后继续播放。无「录屏加载失败」/黑屏/报错。未切换片段 2。
- **判定**：能加载、可播放（画面随时间变化+暂停按钮态）、时长可见（10:00）、可拖动进度并继续播放，无失败 → **PASS**。证据 `AC-08/01-video-open.png`、`02-video-controls.png`、`03-video-seek.png`、`notes.txt`。
- **限制**：未单独抓包验证 HTTP Range 206；由 Chrome 原生 `<video>` 成功解码/播放/seek 间接证明资源可取且支持随机访问（若需 206 逐字节证明，建议实现方/Lead 以浏览器 DevTools 或带认证 curl 补一条）。

### AC-09 视觉模型配置 — PASS
- 备份：`toolkit\storage\vision.json`（125 B，mtime 16:53:02）→ `AC-09\vision.json.bak`；sha256 `c6e72f5d47b8c79939911964b2ef1926224a76e1697b6d8e72e37b13960bfcdc`；字段 base_url `https://api.deepseek.com`(24)、model `deepseek-flash`(14)、api_key 长度 35（只记长度，不落明文）。
- 页面：测试控制台 → 视觉模型：Edit「Base URL」、Edit「Model」、Edit「API Key」（value=unavailable，显示掩码 `sk-5***…bea7`，非明文）；按钮「测试连接」(vs-test)、「保存」(vs-save)。
- **不改字段保存**：点「保存」→ 900ms/2.4s 截图；UIA 文本「已保存 2026-12-24 09:52:04」；API Key 仍掩码；无失败/错误文案。只读核对：125 B，sha256 仍 `c6e72f5d…fcdc`，与备份逐字节相同（raw equal true），mtime 更新为 17:52:04，字段与 api_key 长度不变。
- **重载**：F5 → 重进控制台 → 视觉模型：Base URL/Model 同前，API Key 仍 unavailable / 掩码 `sk-5***…bea7`；哈希仍相同。
- **可选「测试连接」**：点击后约 4.2s 显示「连接成功」及 tokens `{"prompt_tokens":219,"completion_tokens":20,"total_tokens":239,…}`（真实外网请求 api.deepseek.com）；测试后再次比对 sha256 仍与备份相同。
- **判定**：掩码、保存成功、哈希/字段不变、刷新仍掩码；无明文 key 出现在证据/报告中 → **PASS**。证据 `AC-09/01-vision-page-initial.png`、`01-vision-page.png`、`02-vision-json-before.txt`、`03-after-save-900ms.png`、`04-after-save-2400ms.png`、`05-vision-json-after-save.txt`、`06-after-reload.png`、`07-test-connection-result.png`、`notes.txt`、`vision.json.bak`。
- 备注：验收中「测试连接」产生 1 次真实外网 API 调用（记录在案）。

### AC-10 路径穿越 / 未认证 / 敏感文件 / 程序化描述只读 — PASS（子项 N/A）
> 详版：`AC-10/notes.txt`；命令输出：`01-http-probe.txt`、`03b-browser-probe-results.txt`。

- **未认证（curl.exe -s --path-as-is，无 Cookie）**：13 条路径全部 **401**，体长 12、body `unauthorized`（sha16=e9d83f01c9aff03a）：`/android-test/`；`/android-test/files/vision.json`；`/android-test/files/test.db`；`/android-test/files/../vision.json`；`..%2fvision.json`；`%2e%2e%2fvision.json`；`%2e%2e/vision.json`；`%2e%2e%2f%2e%2e%2fvision.json`；`..%5cvision.json`；`..%252fvision.json`；`....//vision.json`；`..%2f..%2fvision.json`；`%2f..%2fvision.json`。
- **已认证浏览器地址栏**（新窗口 10095764；UIA 地址栏 setValue+Enter；响应体仅 `{"error":"not found"}`，敏感扫描均 false，未出现 api_key/`sk-` 明文）：
  - `/android-test/files/vision.json` → not found（`02-browser-files-vision-json.png`）
  - `/android-test/files/test.db` → not found（`04-browser-test-db.png`）
  - `/android-test/files/../vision.json` → Chrome 自动规范化为实际请求 `/android-test/vision.json`（非敏感路径，静态路由 404）→ not found（`05-browser-dotdot-vision.png`）
  - `/android-test/files/%2e%2e%2fvision.json` → 原样请求 → not found（`06-…`）
  - `/android-test/files/..%2fvision.json` → not found（`07-…`）
  - `/android-test/files/%2e%2e%2f%2e%2e%2fvision.json` → not found（`08-…`）
  - `/android-test/files/..%5cvision.json` → not found（`09-…`）
  - `/android-test/files/....//vision.json` → not found（`10-…`）
  - `/android-test/files/..%252fvision.json` → not found（`11-…`）
- **只读代码依据**（未改）：`lib/routes.mjs:136-139` `/files/` → `safeDecode` → `media.serveStorageFile`；`lib/media.mjs:30-52` 按 `[\\/]+` 拆段生成候选并保留 `..`，`:55/:63-75` 敏感判定（`norm==="vision.json"`、后缀 `.db/.db-wal/.db-shm/.db-journal`），`:123-135` 命中 `!isWithin(storageResolved,fp)` 或敏感文件即 404。静态文件路由亦校验 `isWithin(dirs.webui)`（routes.mjs:41-50）。
- **程序化描述页签只读（验收单「如有」）→ N/A**：本数据副本下，实测 `#com.zui.calendar_widget_128` 与 `#com.zui.calendar_年视图_51`（磁盘均有 `_steps.yaml`）的详情弹窗只有「用例原文」页签与「编辑原文」按钮，**无「程序化描述 (YAML)」页签**（`12-case-view-tabs.png`、`13-case-51-no-spec-tab.png`）。根因（旧版同逻辑）：70 个 `_steps.yaml` 全部不含 `case_id` 字段（新旧仓库 grep 命中 0），`lib/cases.mjs:388-425` 解析出 `case_id=null`，`app.js:1483-1484` 按 `case_id===c.id` 匹配永不命中；旧 `app.js:1475-1479` 同逻辑。代码层面该页签确为只读：仅 `<pre>` 展示（app.js:1508-1513）、编辑原文时禁用页签、`POST /api/case-specs/<title>` 一律 403（routes.mjs:345-356，`readonly:true`）。→ N/A（无页签可验；旧版同缺口，建议见 §5.2）。
- **判定**：穿越/越权/敏感文件均被挡（13 条未认证 401；10 条已认证探测全 not found、无内容泄露）；未认证请求被拒 → **PASS**；程序化描述页签子项 N/A。

### AC-11 无副作用（端口/进程/旧仓库/旧库/git/同源）— PASS
- **端口/进程**（`AC-11/02-after-listen-and-processes.txt`，17:59:23）：`127.0.0.1:3080` 仍为 PID **207548**（`node.exe` …`@deepseek-ai\dsh\lib\bin.js web --no-open`，alive True，与基线同一）；**8900 无监听**（旧 Python webui 未启动）；Python 进程仅 `PID 234484 python.exe …ms-python.black-formatter…\lsp_server.py`（VS Code 格式化 LSP，无监听端口；非验收启动）；无 Python web 服务、无额外 Node 服务（仅 DSH host 207548、billion-context 227128、CUA 桥 dsh-cua-windows.exe 及各 agent/runner 子进程）；其余监听为桌面应用动态端口。DSH host 启动时间未变，未被重启。
- **旧仓库/旧库**（`AC-11/04-old-repo-and-git-after.txt` 18:02:40；对照 `baseline.txt`、`AC-11/03-old-db-unchanged.txt`）：
  - 旧仓库 `D:\dsh\android-ai-test-share`：branch `share`；HEAD `b2904335cdf8b289b79b87a16d2248c8b41e9da7`（=基线）；`status --short` 为空；定向近期文件（>16:55，`toolkit\webui` 递归、`toolkit\tools` depth2、toolkit 根、storage 顶层）→ 无。
  - 旧库 `toolkit\storage\test.db`：6332416 B，mtime 2026/12/19 13:42:00，sha256 `B459429F8CD41AD5B67924FF70BF9F2577AA856E2483DA1794D79D28A0AF3AF8`（与基线 Length/mtime 一致）；同目录 `test.db-wal`(0 B)/`test.db-shm`(32768 B) mtime 均为 14:43:40（早于验收 16:55，验收前遗留，非本次写入）。旧 `toolkit\assets\cases\com.accept.demo` 不存在。
- **share_v2 git**：branch `share_v2`；HEAD `aa9273c`（log 见 `04-…`：aa9273c docs / 560d7d1 T11 fix / f6030bc T8 …）；`status --short` 仅 `?? docs/superpowers/plans/evidence/`；已跟踪文件 diff 为空 → Via 只新增了证据与报告，无源码/配置改动。
- **数据面**：`AC-11/06-data-state-after.txt`（18:02:03）与 `AC-11/_anomaly-check.mjs`：sessions 61（diag 2 / test 59），id17、id11 及其 events/findings/finding_events 均 0 行；`vision.json` sha256 仍 `c6e72f5d…fcdc`；`com.accept.demo` 为空目录（已于 m00962 删除，exists False）；cases 70 md（other 6）、knowledge 6 md、run_history 69 目录。
- **同源**：`AC-11/07-iframe-same-origin.txt`：`lib/client.js:35-36` `const FRAME_URL = "/android-test/"`；`:274-286` iframe `src: FRAME_URL`（title PANEL_TITLE，无 sandbox，allow 含 clipboard-read/write、autoplay、fullscreen）。浏览器地址栏 127.0.0.1:3080 与 iframe 同屏（各截图）佐证同源。
- **判定**：无新服务/新进程/重启，旧库旧库未变，git 状态符合预期，iframe 同源 → **PASS**。

### AC-12 切回、刷新、反复进入 — PASS
> 详版 `AC-12/notes.txt`（含新窗口 10095764 说明）。
- 重新导航 `http://127.0.0.1:3080/` → 左侧栏「测试控制台」入口仍在 → 点击打开，控制台与仪表盘正常（`00-home-reloaded.png`、`01-console-opened-after-reload.png`）。
- 点侧栏既有会话「了解 Android 测试模式」→ 会话页正常渲染（标题、消息、composer）→ 再点侧栏「测试控制台」→ 控制台正常重新显示（`02-existing-session.png`、`03-console-returned.png`）。
- 控制台「以此模式新建会话」→ 新会话页（预设芯片「Android 用例执行」，`04-new-session-via-console.png`）→ 在 composer 追加输入「 AC-12输入自检」（typeText，树中 Edit 值变为「请根据需求创建一个自动化任务。 \nAC-12输入自」；`05-new-session-input-ok.png`）→ 未点发送/未按 Enter；随后恢复 composer 原文（`06-composer-restored.png`）。全程无全局报错遮罩、样式未崩。
- **判定**：面板可反复进入、刷新后可用、DSH 原生界面与输入正常且未发送消息 → **PASS**。

---

## 3. 数据基线与前后核对

| 项目 | 基线（16:56:39，`baseline.txt`） | 结束（18:02:03，`AC-11/06-…` 等） | 结论 |
|---|---|---|---|
| share_v2 HEAD / 分支 | `f6030bc` / share_v2 / 工作树干净 | `aa9273c` / share_v2 / 仅 `?? docs/superpowers/plans/evidence/` | 期间仅实现方 T11 提交（560d7d1、aa9273c）；Via 无源码改动 |
| 旧仓库 | share / `b290433` / 干净 | 同左；近期修改文件无 | 未动 |
| 旧库 test.db | 6332416 B，mtime 2026/12/19 13:42:00 | 同左，sha256 `B459429F…3AF8` | 未动（wal/shm mtime 14:43:40 早于验收） |
| `vision.json` | 125 B，sha256 `c6e72f5d…fcdc` | 保存/测试/刷新后仍相同 | 内容零改动 |
| 监听 3080 | node PID 207548 | node PID 207548（同一） | 未重启 |
| 8900 / Python webui | 无监听 / 无 Python 服务 | 无监听 / 无 Python web 服务（仅 VS Code black-formatter LSP） | 未启动 |
| sessions | 63（test 60 / diag 3），max id 69 | 61（test 59 / diag 2） | 仅删除 id=17、id=11（AC-06 要求，详见 §6） |
| 用例（磁盘） | 70 md + 70 yaml | 70 md + 70 yaml（临时用例与空目录已清） | 恢复原状 |
| 知识库 | 6 md | 6 md | 未变 |
| 证据文件 | 无 | 仅 `docs\superpowers\plans\evidence\console-acceptance\` | 未跟踪 |

- 删除 id=11 后该用例 `com.zui.calendar_首页布局_05` 最新一次运行仍是 id=27（PASS，3 次），故仪表盘/用例库结论类数字不变：AC-12 01 截图仍为 64 / 11% / 7/1/1/55 / zui.calendar 78%。测试记录头部由「正式测试 60 条 · 验证/调试 3 条 · 异常标注 3（翻转 2）」→ 勾选 diag 前为「正式测试 59 条 · 验证/调试 2 条 · 异常标注 2（翻转 2）」，与 DB 吻合（见 AC-06 复测）。

## 4. DEF-1（P0，验收中发现，已修复并由 Via 复测）

- **现象**：修复前在测试记录点「删除」→「确认删除」后，界面提示「响应中断，已核实」类消息，DB `sessions` 仍 63 行（id=17 等仍在），删除实际失败。复现步骤见 `AC-06/22-ac06-result.txt`；证据 `AC-06/04-before-delete.png`、`04b-delete-modal.png`、`04c-before-delete-2.png`、`04d-delete-modal-2.png`、`05-after-delete.png`、`05b-after-delete-recheck.png`、`05c-after-confirm-800ms.png`、`05d-after-confirm-3400ms.png`、`06-db-deleted.txt`、`08-delete-failed-rootcause.txt`。
- **期望 vs 实际**：应删除记录并清理证据；实际因外键约束失败整体回滚，且前端以「响应中断」误导。
- **根因**（`08-delete-failed-rootcause.txt`）：`deleteSession` 先删 `sessions`，而 `events`/`findings`（→`finding_events`）以外键引用它，`PRAGMA foreign_keys=ON` 下 `SQLITE_CONSTRAINT_FOREIGNKEY`。
- **修复**：实现方 `560d7d1`（子表优先删除顺序 + FK 回归测试 4 项，总计 44 tests pass）+ `aa9273c`（README 计数）；Lead 热重载。由 Vector/Lead 完成，Via 未改任何产品代码。
- **复测**：AC-06(2) 复测 A（id=17）与复测 B（id=11）均成功，DB 与磁盘清理符合预期 → **闭环 PASS**。证据 `AC-06/09-reloaded.png` … `21-id11-post-delete-check.txt`、`22-ac06-result.txt`。

## 5. 既有缺口 / 非阻断观察与建议

1. **类型切换 UI 缺失（旧版既有缺口，AC-06 步骤 1 判 N/A）**：旧/新前端均无 `/kind` 调用；旧/新后端均保留 `POST /api/sessions/<sid>/kind`（旧 `webui.py:1417`、新 `routes.mjs:296-298`，T4 单测覆盖）。数据面与页面筛选（显示验证记录）正常。**建议**（非阻塞）：后续在详情/行内补「测试 ⇄ 诊断」切换 UI，或在验收单中注明为已知非本次范围。
2. **程序化描述 (YAML) 页签不显示（旧版既有缺口，AC-10 子项 N/A）**：70 个 `_steps.yaml` 均无 `case_id`，前端按 `case_id` 匹配（旧 app.js:1475-1479 同逻辑）故页签从不出现；服务端与前端代码层面该页签本为只读（`POST /api/case-specs` 403）。**建议**：为 YAML 补 `case_id` 元数据，或匹配时按 title 兜底；非本次回归。
3. **删除记录后 `run_history/<run>/video/*` 残留（旧行为）**：旧 `toolkit\tools\db.py` 的 `delete_session`（Lead 只读核对 1393–1525）仅清理 `events.evidence` 指向的文件/步骤目录与 `storage/evidence/<id>`、`storage/logs/<id>`；`video/` 5 个文件（index.json、part-001.mp4、recording.json、stop.flag、worker.log）不在清理范围。本次两次删除后 `video/` 均保留；`evidence/case05` 留空目录（其下 `step01_home` 已清）。**建议**：后台清理可扩展至 video/空目录；如按旧行为保留，验收单可注明。
4. **诊断类记录删除后的 toast 文案**：diag 记录（id=17）无 `events.evidence`（files=0/dirs=0），提示仍为「已删除记录 #17，后台清理证据文件中」，实测无文件可清 → 文案对诊断记录略泛化（旧 app.js:753-765 既有逻辑）；不影响功能。
5. **AC-08 HTTP Range 206 未单独抓包**：以原生 video 播放/seek 间接证明；如需逐字节证明建议补 DevTools/认证 curl 抓包。
6. **AC-09「测试连接」为真实外网调用**：1 次，成功（tokens 239）；已记录，无残留配置变更。

## 6. 清理与恢复确认

- **AC-05 临时用例**：`com.accept.demo_控制台验收_9001.md` 与 `_steps.yaml` 已通过界面删除（`AC-05/05b-after-confirm.png`、`06-file-removed.txt`），空目录 `toolkit\assets\cases\com.accept.demo` 随后被删除（`AC-11/06-…` 显示已不存在）→ 用例 70 md / 70 yaml，恢复原状。
- **AC-06 删除（验收单明确要求的破坏性步骤，保留不恢复）**：
  - id=**17**「占用模拟2」（diag，BLOCKED，run `c06d0c92-ce40-4da5-9dca-3c48adc90626`）
  - id=**11**「com.zui.calendar_首页布局_05」（test，PASS，run `9b68f302-b50d-4af2-8216-a816b34e23df`，非最新运行）
  - 二者在 `sessions`/`events`/`findings`/`finding_events` 均 0 行；id=11 的 `evidence/case05/step01_home` 3 文件被清；两次的 `video/` 5 文件按旧行为保留（§5.3）。sessions 63→**61**（test 59 / diag 2）。
  - **未对 `kind` 做任何写入**（类型切换 UI N/A，未执行切回）。
- **AC-09**：`vision.json` 未改字段保存后 sha256 与备份一致（`c6e72f5d…fcdc`），测试连接后仍一致；备份 `AC-09/vision.json.bak` 与现文件逐字节相同，无需还原。
- **DSH 会话**：AC-04/AC-12 新建的空白草稿「新会话」保留（正常预期产物，未发送任何消息）；Lead 冒烟草稿「新会话」未动；composer 已恢复预填文案。
- **窗口**：用户窗口 67592 全程未操作；原测试窗 2559542 自 17:54 被用户切到 kdocs 后被 Via 停止操作；验收新开的 Chrome 窗口 10095764 为 Via 专用（结束时按 Lead 指示保留/待关闭，见 §7）。DSH 宿主进程 207548 未重启、未杀。
- **源码/配置**：`git -C D:\dsh\share_v2 status --short` 仅 `?? docs/superpowers/plans/evidence/`；未改 plugins/toolkit/scripts/install.py/说明/实现计划；未 `plugin_manager` 改配置；未启动 Python webui。

## 7. 环境与限制说明

- **CUA 窗口**：题目指定的测试窗 2559542 在约 17:54 被用户切到 WPS 在线表格（新标签「agent测试报告统计」，kdocs.cn/l/cb10TILW7JNR），系统提示有用户/自动程序与其交互；Via 立即停止操作 2559542。经 Lead 同意（m00900），17:56:55 用 `chrome.exe --new-window http://127.0.0.1:3080/` 新开窗口，`app.getWindows()` 得新 **windowId 10095764**（title「DeepSeek Harness - Google Chrome」，bounds 2560,0,1920×1032）。AC-10 浏览器部分、AC-11 页面同源核对、AC-12 均在新窗口完成。用户窗口 67592 自始至终未操作。
- **新窗口状态**：完成 AC-12 后（约 18:05）新窗口停在新会话草稿页；AC-10 补测案例页签时停在用例库 `#51` 的只读详情弹窗（未关闭，未保存任何修改）。未在新窗口留下已发送消息；新窗口为独立 Chrome 进程窗口，不影响 DSH 数据。
- **CUA 细节**：`Win` key `typeText` 在用户有桌面输入时多次 `USER_ACTIVE`，地址栏导航改用 UIA `Value.SetValue`+Enter 后稳定；React 受控输入框 UIA `SetValue` 无效时用真实键盘 `typeText`；`STALE_SNAPSHOT` 时重新取树/截图后操作；未使用 `android_*`（与本次无关）。
- **未验证/风险项**：范围外：DSH 自身其它功能未做回归；未验证多用户/远程网络部署下的鉴权（仅本机 127.0.0.1 带/不带 CUA Chrome Cookie 的两种状态）；AC-08 未抓 HTTP Range 206；AC-09 外部 LLM 依赖可用（本次成功）；`other` 类 6 个用例按设计不显示（若产品期望显示需另议）；未对旧仓库 `webui.py` 运行，因此旧行为仅按 Lead/代码只读比对，非 Via 实测旧版页面。

## 8. 证据索引（实际文件）

- 根：`baseline.txt`
- `AC-01/`：01-sidebar.png
- `AC-02/`：01-console-open.png、02-console-tabs-visible.png
- `AC-03/`：01-dashboard.png、02-sessions-list.png、02b-state-recheck.png、03-cases-library.png、04-knowledge-base.png、db-check.txt、db-check-2.txt、db-check-3.txt
- `AC-04/`：00-native-default-preset.png、01-native-new-session.png、02-native-preset-dropdown.png、03-console-new-session.png、04-existing-session.png、05-console-from-session.png、06-console-new-session.png、host-preset-registry-config.txt、sessions-before.txt、sessions-after.txt
- `AC-05/`：00-cases-before.png、01-add-modal.png、01-created.png、01b-add-modal-filled.png、02-file-created.txt、02b-detail.png、03-edited.png、03a-edit-mode.png、03b-edit-filled.png、04-file-edited.txt、05-deleted.png、05a-delete-confirm.png、05b-after-confirm.png、06-file-removed.txt
- `AC-06/`：00-sessions-initial.png、00b-detail-69.png、00c-detail-69-bottom.png、00d-back-to-list.png、00e-diag-list.png、00f-db-runmap.txt、03a-kind-ui-absent.txt、03b-legacy-kind-gap.txt、04-before-delete.png、04b-delete-modal.png、04c-before-delete-2.png、04d-delete-modal-2.png、05-after-delete.png、05b-after-delete-recheck.png、05c-after-confirm-800ms.png、05d-after-confirm-3400ms.png、06-db-deleted.txt、08-delete-failed-rootcause.txt、09-reloaded.png、09a-list-after-fix.png、10-before-delete-after-fix.png、11-delete-modal-after-fix.png、12-after-confirm-toast.png、13-after-delete-after-fix.png、14-db-after-fix-recheck.txt、15-dir-cleanup-poll.txt、16-test-record-run-before.txt、17-page2-after-fix.png、17b-page2-after-fix.png、18-delete-modal-id11.png、19-id11-after-confirm-toast.png、20-id11-after-delete-list.png、21-id11-post-delete-check.txt、22-ac06-result.txt、tree-list-controls.txt
- `AC-07/`：00-list-before.png、00b-detail-69.png、01-replay-open.png、02-replay-next.png、03-detail-evidence.png、04-evidence-lightbox.png、notes.txt
- `AC-08/`：01-video-open.png、02-video-controls.png、03-video-seek.png、notes.txt
- `AC-09/`：01-vision-page-initial.png、01-vision-page.png、02-vision-json-before.txt、03-after-save-900ms.png、04-after-save-2400ms.png、05-vision-json-after-save.txt、06-after-reload.png、07-test-connection-result.png、notes.txt、vision.json.bak
- `AC-10/`：01-http-probe.txt、02-browser-files-vision-json.png、03b-browser-probe-results.txt、04-browser-test-db.png、05-browser-dotdot-vision.png、06-browser-encoded-dotdot-vision.png、07-browser-raw-dotdot-vision.png、08-browser-double-encoded-dotdot.png、09-browser-backslash-dotdot.png、10-browser-dotdotdotdot.png、11-browser-double-encoded-slash.png、12-case-view-tabs.png、13-case-51-no-spec-tab.png、notes.txt
- `AC-11/`：_anomaly-check.mjs、_state-check.mjs（只读辅助脚本）、01-baseline-before.txt、02-after-listen-and-processes.txt、03-old-db-unchanged.txt、04-old-repo-and-git-after.txt、06-data-state-after.txt、07-iframe-same-origin.txt
- `AC-12/`：00-home-reloaded.png、01-console-opened-after-reload.png、02-existing-session.png、03-console-returned.png、04-new-session-via-console.png、05-new-session-input-ok.png、06-composer-restored.png、notes.txt

> 注：AC-06/05c、05d 以及 `06-db-deleted.txt` 等为修复前 DEF-1 的历史证据；最终判定以 09–22 号为准（`22-ac06-result.txt`）。`AC-10/03b-browser-probe-results.txt` 为浏览器探测逐条结果（含敏感扫描与响应体）。所有截图均未出现 api_key 明文；报告中仅出现掩码片段与长度/哈希。

---

**验收员签署**：Via（独立验收员） · 2026-12-24 18:12 +08:00
**最终结论**：AC-01…AC-12 — **PASS 12 / FAIL 0 / N/A 0**（整条）；子项 N/A 2（AC-06 步骤 1 类型切换 UI、AC-10 程序化描述页签，均为旧版既有缺口）；P0 缺陷 DEF-1 已修复并复测通过。**建议通过验收**，遗留观察见 §5。
