# 验收标准 · Android 测试控制台（DSH 插件）

- 版本/日期：v1，2026-12-24
- 验收员：**Via**（独立于实现者 Vector；只读/不修改代码；不重启 DSH 宿主）
- 被测对象：`D:\dsh\share_v2` 分支 `share_v2` 的插件 `@local/dsh-android-test-console`（已在运行中的 DSH Web profile 安装，Lead 完成挂载）
- 被测入口：Chrome 中的 DSH Web GUI `http://127.0.0.1:3080`（用 CUA 操作真实窗口）
- 被测数据：**副本** `D:\dsh\share_v2\toolkit\storage`（Lead 从旧工具层复制）。**绝不允许对 `D:\dsh\android-ai-test-share\` 做任何写操作**；验收中所有创建/修改/删除只发生在 `share_v2` 副本上，且清理临时用例等测试痕迹。
- 计划：`docs/superpowers/plans/2026-12-24-android-test-console.md`

## 0. 验收规则

1. **只通过 DSH Web GUI 的用户可见界面**验证功能（点、看、输入）；可用只读 shell 做辅助核对（文件是否存在/内容、DB 只读查询、进程/端口、git 状态、截图归档）。不得为定位问题去改代码、改配置、改数据文件（测试痕迹清理除外）。
2. 每条 AC 记录：PASS / FAIL / N/A(需理由)。FAIL 必须给出：AC 编号、现象、重现步骤、期望 vs 实际、截图路径、必要时的浏览器控制台/宿主日志信息。
3. 证据统一存：`D:\dsh\share_v2\docs\superpowers\plans\evidence\console-acceptance\<AC-ID>\<序号>-<说明>.png`（截图用 CUA 的 `getScreenshot()` 存/复制到该目录；txt/json 证据同目录）。至少每个 P0 AC 有 1 张能看清结论的截图；关键交互（面板打开、新会话 preset、CRUD 结果、删除确认）应有前后对照。
4. 失败不阻断其它 AC：继续把其余 AC 跑完并汇总；**不要**自行修复。发现白屏/JS 错误/崩溃，截图+记录地址栏/UI 文案即可，立刻通过消息告知 Lead。
5. 验收开始前记录基线：`git -C D:\dsh\share_v2 status --short`、`git -C D:\dsh\share_v2 rev-parse --short HEAD`、`git -C D:\dsh\android-ai-test-share status --short`、`git -C D:\dsh\android-ai-test-share rev-parse share`（期望 `b290433`，以实际基线为准，不写死）、旧 `D:\dsh\android-ai-test-share\toolkit\storage\test.db` 的 size+mtime、`D:\dsh\share_v2\toolkit\storage\vision.json` 的 sha256、当前监听端口里是否有 python 进程（`Get-NetTCPConnection -State Listen | ? OwningProcess | ...`）。存 `evidence\console-acceptance\baseline.txt`。
6. 验收结束清理：删除 AC-05 创建的临时用例；AC-06 切过的 type 恢复原值（若删除的是记录则删除本身即验收目的，保留删除结果并在报告写明被删 id）；视觉配置不改动或保存前后 sha256 相同；然后再次核对旧库未变、`git status` 干净（实现产物已提交，验收不应留下未提交改动；证据/报告文件不算代码改动，如 `git status` 出现 `docs/superpowers/plans/evidence/` 未跟踪可说明）。
7. 判定：**所有 P0 必须 PASS**。P1 失败需在报告列出并由 Lead 决定是否修复；P2 为提示性观察。若因数据本身缺少某类对象（如副本里没有带录屏的会话）导致无法操作，记 N/A 并写明核查方式（DB/文件只读查询）。

## 1. 环境前置（Lead 已保证；Via 只需确认）

- DSH 版本 0.3.0-rc.5，Web GUI 在 `http://127.0.0.1:3080`，profile 为 `C:\Users\leichao4\.dsh\profiles\web`（HMR live）。
- 副本数据已就位：`D:\dsh\share_v2\toolkit\storage\test.db` 存在（与旧库等价）；`assets\cases`、`assets\knowledge` 为 share_v2 工作树里的数据（写操作落在此处）。
- 旧服务 `webui.py` **没有**运行；控制台页面由 DSH 在 3080 端口提供（`/android-test/`）。

## 2. 验收项

### AC-01 左侧工作台入口（P0）
**步骤**
1. 用 CUA 观察 Chrome 中的 DSH 页面；如页面是旧状态，刷新一次（F5 / 重新打开 `http://127.0.0.1:3080`）。
2. 看左侧边栏（工作台/功能入口列表，和「插件」等入口同列）。
3. 找「测试控制台」入口（可能是图标或图标+文字；hover/读无障碍树确认 label/title）。
**期望**
- 左侧出现「测试控制台」入口，位置在侧栏列表内、图标正常不裂；它不影响其它已有入口（插件、设置等仍在）。
- 刷新后入口仍在（不是一次性的 toast/临时按钮）。
**证据**：`AC-01/01-sidebar.png`（截到整个左侧栏+入口；可加 hover 态）。

### AC-02 点击打开右侧控制台页面与布局（P0）
**步骤**
1. 点击「测试控制台」入口。
2. 观察主区域（原会话/工作区区域）切换为控制台页；等 2 秒加载。
3. 检查页面：顶部工具条（标题「测试控制台」+ 按钮「以此模式新建会话」）、下方嵌入的旧测试台界面（深/浅主题下左侧有「AI 测试台」logo、仪表盘/测试记录/用例库/知识库/视觉模型导航）。
**期望**
- 主区域完整显示控制台页；无白屏、无 404/报错文字；旧 webui 内容真实渲染（不是空 iframe/错误页）。
- 布局正常：页面铺满主区域；无横向溢出条/内容被截断到只剩一条；iframe 高度足以显示内容；左侧主侧栏仍可见且入口处于选中态（或至少仍可见可点）。
- 页面 title 无需改变；地址栏仍是 DSH 地址（`http://127.0.0.1:3080/...`），没有跳到独立端口。
**证据**：`AC-02/01-console-open.png`（整窗）；`AC-02/02-console-tabs-visible.png`。

### AC-03 既有数据展示正确（P0）
**步骤**
1. 在控制台内切换旧 webui 左侧导航：**仪表盘**、**测试记录**、**用例库**、**知识库**，各等加载完成并截图。
2. 只读 shell 核对：用 Python `sqlite3` 以 `mode=ro` 打开 `D:\dsh\share_v2\toolkit\storage\test.db`，`SELECT COUNT(*) FROM sessions`（以及 events 等，按实际表名）；用例数量对 `D:\dsh\share_v2\toolkit\assets\cases` 下 `.md` 文件数；知识库对 `toolkit\assets\knowledge\*.md` 数。
**期望**
- 仪表盘有统计/图表区域，非空非报错（数值应等于 DB 计数，允许各视图的筛选语义差异；至少「会话总数」类指标与 DB `sessions` 行数一致）。
- 测试记录列表非空，条目数/首条 id 与 DB 一致（若页面默认带筛选/分页，按页面显示的“命中/共 N 条”与对应筛选下的 DB 查询核对），标题等渲染正常。
- 用例库显示用例卡片且数量 ≈ `.md` 文件数（如有分组/筛选，记录实际看到的数字）；知识库显示已有知识卡列表并与目录文件对应；点开一张知识卡能看到正文。
- 全程无 `接口 404/500`、`加载失败`、`Failed to fetch` 之类错误条。
**证据**：每个视图 1 张截图；`AC-03/db-check.txt`（DB/文件计数的只读命令输出）。

### AC-04 「以此模式新建会话」加载默认 preset（P0）
**步骤**
1. 先确定 DSH 当前默认 preset（黑盒）：在 DSH 自身界面用常规方式新建一个空白会话（或看新建会话页的预设选择器/设置→Agent 预设页的“默认”标记），记录显示的 preset 名称并截图（记为 `AC-04/00-native-default-preset.png`）。不要发送任何消息。
2. 回到「测试控制台」页（若已离开，从左侧入口重新点开）。
3. 点击工具条按钮「以此模式新建会话」（按钮 `title` 若显示预设名可一并记录）。
4. 等待 1–3 秒。
**期望**
- 主区域切到 DSH 对话页，并新建了一个**空白会话**（没有用户消息、没有自动发送 prompt）。
- 会话的预设（composer 上显示的模式名/芯片，或会话标题/详情中的 preset）**等于第 1 步记录的 DSH 默认 preset**（例如当前 profile 默认是 android-executor 这类自定义预设，而不是固定写死 standard）。
- 没有 toast 报错/notice 报错；按钮点击期间有 busy 反馈（可选观察，不单独判 FAIL）。
- 记录新会话 id/标题作为证据；验收结束不删除此空白会话（可保留；若生成多个，报告说明）。
**证据**：`AC-04/00-native-default-preset.png`、`AC-04/01-after-click-new-session.png`、`AC-04/02-preset-shown.txt`（预设名与来源）。

### AC-05 用例库：新建 / 编辑 / 删除 闭环（P0）
**步骤**（全部在控制台 iframe 内的旧 webui「用例库」操作；只写 `share_v2` 副本）
1. 点「+ 添加用例」；填：包名 `com.accept.demo`，模块 `控制台验收`，编号 `9001`，原文填任意可识别文本（如 `# 验收临时用例\n验收测试`）；点「添加」。
2. 看 toast/列表；只读 shell 检查 `D:\dsh\share_v2\toolkit\assets\cases\com.accept.demo\` 下新增的 `.md`（文件名三段拼接），内容含填写文本。
3. 在列表中点开该用例 → 点「编辑原文」→ 在原文末尾追加一行标记（如 `ACCEPTANCE-EDIT-OK`）→ 点「保存」；检查 toast「已保存 …」与磁盘文件内容包含该标记。
4. 回到用例库列表，点该用例的「删除」→ 确认删除；检查文件从磁盘移除（`.md` 与可能生成的 `_steps.yaml`）、列表不再出现。
5. 可选：若有 `_steps.yaml` 的程序化描述用例，打开可看到「程序化描述」只读页签（不要求）。
**期望**
- 新建成功（toast 提示已创建 `com.accept.demo_控制台验收_9001.md` 或等价文件名）、列表出现、磁盘文件存在且内容一致。
- 编辑保存成功并持久化到文件。
- 删除成功，文件消失，列表刷新后不再有。
- 全程无 404/500/`请求失败`。
**证据**：`AC-05/01-created.png`、`02-file-created.txt`、`03-edited.png`、`04-file-edited.txt`、`05-deleted.png`、`06-file-removed.txt`。

### AC-06 测试记录：切换类型与删除（P0）
**步骤**
1. 在「测试记录」里选一条**记录**（建议选一条较旧、不含被其它 AC 依赖的记录，记下 id），记下其当前类型/分组（测试/诊断）与在列表中的显示位置；进入其详情查看类型切换控件（若列表行内有切换按钮，直接点击）。把该记录从当前类型切成另一种（测试↔诊断），刷新页面/重新进入列表，确认仍为新类型；再用只读 sqlite 查询该会话对应字段（按 DB schema 实际列名查）确认持久化。完成后**切回原类型**。
2. 选一条用于删除的一次性记录（记下 id；不要删 AC-07 要用的那条，先做 AC-07 或另选），点行内「删除」→ 在弹窗中**勾选/保持勾选“同时删除截图 / 日志文件”** → 点「确认删除」；等 toast/列表刷新。
3. 只读核对：DB 中该 id 不再存在（如 `sessions` 表）；`storage/run_history/<id>`（或对应 run 目录）已被删除（若旧逻辑是后台清理，等几秒再看）；列表不再显示该条。
**期望**
- 类型切换生效并持久化（文件/DB 侧可核对），刷新后不丢；切回也成功。
- 单条删除：确认后 toast 成功（如「已删除记录 #…」）、列表少一条、DB 无该记录、证据目录被清理（或后台清理，最终不存在）；无「响应中断」异常（若出现但核实后仍成功，按旧逻辑的“核实兜底”算 PASS，需记录）。
- 无 404/500。
**证据**：`AC-06/01-before-kind.png`、`02-after-kind.png`、`03-db-kind.txt`、`04-before-delete.png`、`05-after-delete.png`、`06-db-deleted.txt`、`07-evidence-removed.txt`。

### AC-07 轨迹回放与证据图片（P0）
**步骤**
1. 在「测试记录」找一条**有回放/证据**的记录（行内「▶ 轨迹回放」可点，或详情里有截图/证据区；用只读文件/DB 或页面提示定位 `has_evidence` 的记录，记录其 id）。
2. 点开其「▶ 轨迹回放」：观察弹窗是否加载并显示回放画面（截图帧、播放/进度控件、步骤列表/点击命中圈等；按旧 webui 行为）。
3. 另找一条有截图证据的记录，点开详情，确认证据缩略图/大图能加载（非破图）。
4. 关闭弹窗。
**期望**
- 回放数据接口返回正常，弹窗能打开并显示首帧/可播放；无「回放数据加载失败」「这条记录没有可回放的截图」误报（若该条实际有证据）。
- 详情内截图/证据图能正常显示（`/android-test/files/...` 加载成功，无 404）；如为视频封面也正常。
**证据**：`AC-07/01-replay-open.png`、`02-replay-frame.png`、`03-evidence-image.png`。若所选记录确实没有 replay 帧（旧 webui 也不可回放），换一条并记录。

### AC-08 录屏回放（P1）
**步骤**
1. 用只读方式找一条有录屏的记录（`has_video` 为真；查看 `storage/run_history` 下有视频文件或 DB 标志；旧 webui 的「▶ 录屏回放」可点）。
2. 点击「▶ 录屏回放」→ 弹窗出现 `<video>` → 点播放，或至少确认视频元数据/时长已加载、首帧/封面可见；拖动进度一次（验证 Range/seek）。
3. 关闭弹窗。
**期望**
- 视频元素加载成功（有 duration/画面/可播放）；拖动后能继续；无「录屏加载失败」错误、无 404/416 异常（正常 Range 应 206）。
- 若副本中没有任何带录屏的记录（只读核查确认），记 N/A 并写明核查记录。
**证据**：`AC-08/01-video-open.png`、`02-video-playing.txt/png`、`03-video-notes.txt`。

### AC-09 视觉模型配置（P1）
**步骤**
1. 打开「视觉模型」页：确认显示 Base URL、Model、API Key 输入框（密码型、值为空、placeholder 为掩码提示如 `sk-****`），页面无报错。
2. 记录保存前 `D:\dsh\share_v2\toolkit\storage\vision.json` 的 sha256 与其 api_key 长度（只读，不要打印明文 key）。
3. 不改任何字段，直接点「保存」；等状态显示「已保存 …」；刷新/重新进入该页。
4. 只读核对 `vision.json`：api_key 仍保留原值（内容/长度不变），其它字段未变；页面再次进入时 Key 仍只显示掩码。
5. （可选，不单独判 FAIL/PASS）点「测试连接」：应在 30s+ 内出现 `✅ 连接成功` 或 `❌ 连接失败` 的明确结果框（取决于外网/额度），不得出现 JS 未捕获异常或一直卡在 pending；无论结果都记录之。
**期望**
- 页面正常渲染，掩码正确，不向 DOM/页面暴露明文 key（输入框 `value` 为空、页面文本无明文）。
- 保存成功并对齐旧语义（空 api_key 保存保留原值）；`vision.json` 的 key 不变。
**证据**：`AC-09/01-vision-page.png`、`02-json-hash-before-after.txt`、`03-optional-test-result.png`。

### AC-10 只读保护与路径安全（P1）
**步骤**
1. 在 Chrome 新标签/同标签地址栏直接访问：
   - `http://127.0.0.1:3080/android-test/files/../vision.json`（以及 URL 编码变体 `%2e%2e%2fvision.json`）→ 应被拒绝（400/403/404），**绝不能返回 vision 配置内容**（重点是不能看到 api_key 明文）。
   - `http://127.0.0.1:3080/android-test/api/case-specs/xxx` 用 POST 不容易从地址栏做；改为：若用例库存在带程序化描述的用例，其「程序化描述」页签无编辑按钮（只读）。可用 CUA 观察；不要求构造 POST。
2. 只读 shell：`curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:3080/android-test/`（不带登录 cookie）→ 不应是 200（应被 DSH auth 拒绝：401/403/重定向），并记录；确认 `/android-test/` 资源在未认证时不可读。
**期望**
- 穿越/越权读取被挡住（400/403/404，响应体不含 vision 内容）；未认证请求被拒（非 200）。
**证据**：`AC-10/01-traversal-blocked.txt`（含 HTTP 状态与响应体前几行，脱敏）、`02-unauth.txt`、`03-spec-readonly.png`（若有）。

### AC-11 无独立服务 / 旧数据与旧分支未改（P0）
**步骤**
1. 验收开始与结束时各记录一次：
   - `Get-NetTCPConnection -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess | Sort-Object LocalPort`，并映射进程名：确认没有 `python.exe` 监听 3xxx 等测试台端口；3080 属于 DSH（node）。
   - 旧 `D:\dsh\android-ai-test-share\toolkit\storage\test.db` 的 Length/LastWriteTime（验收前后一致）；旧库目录最近写入（`Get-ChildItem -Recurse | Sort LastWriteTime -Desc | Select -First 5` 时间不晚于验收开始时间）。
   - `git -C D:\dsh\android-ai-test-share status --short` 全空；`git -C D:\dsh\android-ai-test-share rev-parse share` 与基线一致（b290433）。
   - `git -C D:\dsh\share_v2 branch --show-current` = `share_v2`；`git -C D:\dsh\share_v2 status --short` 只允许出现验收证据/报告目录，不应有源码未提交改动；`git -C D:\dsh\share_v2 log --oneline -5` 含实现提交。
2. 确认本次验收全程没有手动启动任何 python webui 服务。
**期望**
- 无 python 独立服务监听；页面完全由 3080 上的 DSH 提供（可在 Chrome DevTools Network 或页面地址核实 iframe 源是 `http://127.0.0.1:3080/android-test/`，同源）。
- 旧 share 分支工作区/旧数据未变；share_v2 分支已提交、位于 `share_v2`。
**证据**：`AC-11/01-ports-before.txt`、`02-ports-after.txt`、`03-old-db-unchanged.txt`、`04-git-state.txt`。

### AC-12 回归与持久性（P1）
**步骤**
1. 从控制台切到 DSH 自身的其它页面（如点左侧一个原有会话 / 设置），再点左侧「测试控制台」入口返回；控制台应正常重新显示（不白屏）。
2. 刷新浏览器（F5）；等 DSH 恢复后入口仍在、点击可打开（如当前选中态丢失，允许点入口重新打开）。
3. 用 DSH 自身新建一个普通会话（或打开已有会话），确认对话页仍正常渲染、可输入（DSH 自身功能未被插件破坏）。
**期望**
- 一切正常：面板可反复进入、刷新后可用、DSH 核心界面无回归（无全局报错遮罩、样式未崩）。
**证据**：`AC-12/01-reenter.png`、`02-after-refresh.png`、`03-dsh-native-ok.png`。

## 3. 验收报告（Via 输出）

写入 `D:\dsh\share_v2\docs\superpowers\plans\evidence\console-acceptance\REPORT.md`，并给 Lead 一条消息摘要。报告包含：

- 日期/时间、被测版本（share_v2 HEAD、profile 安装结果）、环境（DSH 0.3.0-rc.5、Node、Chrome）。
- 结果总表：AC 编号 | 级别 | 结果 PASS/FAIL/N/A | 证据路径 | 备注。
- 每个 FAIL：现象、重现步骤、期望 vs 实际、证据、初步归因（仅基于界面/日志观察，不改代码）。
- 数据基线核对：DB 计数、验收前后旧库不变证明、git 状态。
- 遗留观察/改进建议（非阻断）。
