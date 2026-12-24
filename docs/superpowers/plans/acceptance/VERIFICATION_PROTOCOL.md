# 验收执行协议（Via 专用）

适用验收单：`docs/superpowers/plans/2026-12-24-android-test-console-acceptance.md`
被验收实现：`D:\dsh\share_v2`（git 分支 `share_v2`）里的 `plugins/android-test-console` + `toolkit/webui`。
验收人：Via（独立验收员）。裁决原则：**只认证据，不认实现者/Lead 的口头描述**。

## 1. 环境事实

| 项 | 值 |
| --- | --- |
| 工作目录 | `D:\dsh\share_v2`（验收报告/证据也只写在这里，见 §3） |
| 正在运行的 DSH | `http://127.0.0.1:3080`（**不要重启、不要杀 node 进程**；宿主承载着本会话） |
| 专用测试 Chrome 窗口 | `windowId 2559542`，标题「插件工作台入口实现 — DeepSeek Harness - Google Chrome」，位于第二显示器（x=2560, y=0, 1920×1032） |
| **禁止触碰**的窗口 | `67592`（用户自己在用的 Chrome，当前是 JIRA 页面）、`7933226` 等其它 Chrome 窗口 |
| 插件入口 | DSH profile（`C:\Users\leichao4\.dsh\profiles\web`）已安装 `@local/dsh-android-test-console`（link 到 `share_v2\plugins\android-test-console`）|
| 数据副本 | `D:\dsh\share_v2\toolkit\storage`（由旧 `D:\dsh\android-ai-test-share\toolkit\storage` 复制，1.4GB；gitignored）|
| 旧仓库（只读参照） | `D:\dsh\android-ai-test-share`（分支 `share`，HEAD `b290433`）——验收全程不得写入 |
| 旧版 Python webui | `D:\dsh\android-ai-test-share\toolkit\webui.py`（可读作对照；验收时**不得**把它作为新控制台的后端来起服务） |
| 宿主 DSH 版本 / Node | DSH `0.3.0-rc.5`，Node `24.20.0`（`node:sqlite` 内置） |

CUA（`cua_run_code`）在本机可用：`cua.getCapabilities()`、`cua.getApp('Chrome')`、`app.getWindows()`、`win.getScreenshot()`、`win.getAccessibilityTree()`、`win.click()/setValue()/pressKey()/typeText()/scroll()`、`win.mouseMove` 等。开工前先 `skill` 读 `computer-use`。地址栏导航套路：在窗口树里找地址栏 Edit（id 每次重新读，不要复用旧 id）→ `win.setValue(id, url)` → `win.pressKey('Enter')` → 等 1.5~3s 再截图。
新开窗口用：`Start-Process "C:\Program Files\Google\Chrome\Application\chrome.exe" --new-window <url>`（Shell 由 `pwsh` 工具发起）；仅当 2559542 不见了才需要。

## 2. 行为边界（必须遵守）

1. **不改产品代码**：不编辑 `plugins/`、`toolkit/`、`scripts/`、`install.py` 等。发现缺陷 → 写进 `REPORT.md` 的 FAIL 项并回报 Lead，由开发（Vector）修。也不要 `git commit` 产品文件。
2. **不重启宿主**。若改了 host 侧代码需要重载：由 Lead 执行 `plugin_manager set_plugin target="include:android-test-console" enabled=false` 然后 `enabled=true`（entryId 才是合法 target）。验收中若怀疑 host 代码是旧版（例如新路由 404 但源码已有），先回报 Lead 重载再复测，不要自行反复 toggle。
3. **数据变更只能通过界面操作**（新建/编辑/删除用例、切换会话 kind、知识库保存、视觉配置保存等）；允许的 CLI 只做**只读核对**（`git status/log`、`node --input-type=module -e` 只读查 `test.db`、`Invoke-WebRequest` 探测 HTTP、读文件、`Get-Process`/`Get-NetTCPConnection`）。
4. **改完要恢复**：验收中新建的用例/会话 kind 切换/知识文件/视觉配置，结束后恢复原状（新建的删掉；改过的改回；`vision.json` 先备份到证据目录再还原）。删除操作只删本次验收产生的对象，不删真实数据。
5. **不泄露密钥**：`vision.json` 的 api_key、日志里的 token 不写进报告/截图（截图如含密钥要遮挡或避免截到）。证据里不出现完整 api_key。
6. **一个 AC 一个证据目录**；每个断言的结论要能对应到「哪张截图 / 哪条命令输出」。
7. 不确定就标 FAIL 或 PARTIAL 并说明，不要用「应该没问题」结案。

## 3. 产物

- 证据：`docs/superpowers/plans/evidence/console-acceptance/<AC-ID>/<序号>-<说明>.png`（或 `.txt` 命令输出）。截图可直接用 `win.getScreenshot()` 返回的 `path` 复制过去（`Copy-Item`）；也可 `ssh`/shell 保存。
- 报告：`docs/superpowers/plans/evidence/console-acceptance/REPORT.md`，格式：
  - 顶部：验收时间、验收对象 commit（`git -C D:\dsh\share_v2 rev-parse HEAD`）、环境说明。
  - 汇总表：`AC-ID | 判定 PASS/FAIL/PARTIAL | 一句话结论 | 证据`。
  - 每项 AC 小节：做了什么（步骤）、看到什么（实际值/截图）、对应验收标准原文判据、判定与证据路径；FAIL 附复现步骤和建议。
  - 「实现偏离计划处」「未验证/不可验证项」「环境/数据恢复确认」。
- 报告与证据文件由 Via 写入（这两块是 Via 的写权限范围）；是否 commit 由 Lead 决定，Via 不 commit。

## 4. 判定口径

- **PASS**：验收单里该 AC 的「判据」全部有独立证据满足，且未发现回归。
- **PARTIAL**：核心路径可用但判据有子项没验证到，或仅有轻微不符合（记录并降级）。
- **FAIL**：判据任一硬项不满足 / 页面报错 / 数据错误 / 安全缺口。
- 每条 AC 至少覆盖验收单里列出的全部子项；验收单里写明「不可自动验证」的项（如真实外网模型调用）由 **stub/本地替代 + 说明**，不强行要求外网。
- 性能/时间只做合理上限（页面首屏 5s 内、API 2s 内），不抠毫秒。

## 5. 建议的验收顺序与操作要点

1. 读验收单 + `docs/superpowers/plans/2026-12-24-android-test-console.md` 的「总体方案」；`git log --oneline` 记录被测 commit；确认 `git status` 干净、旧仓库 `git -C D:\dsh\android-ai-test-share status --short` 干净且 HEAD=b290433、旧分支 share 未动（AC-01/AC-02 先固定住）。
2. **不动界面先做只读快照**：`share_v2\toolkit\storage\test.db` 的会话总数/kind 分布/`assets` 用例文件清单/`knowledge` 清单/`vision.json` 的掩码形态，作为后面对比的基线。
3. DSH 界面：测试窗口里刷新 `http://127.0.0.1:3080` → 看左侧入口「测试控制台」→ 点它 → 右侧主区应出现面板（工具条 + iframe 的旧测试台页面五个导航）。逐步截图。核对无「加载中…」卡死、无白屏、控制台报错（可用 `win.getAccessibilityTree()` / 截图 / 直接地址栏访问 `/android-test/`）。
4. 逐页验收：仪表盘、测试记录（列表/搜索/筛选/详情/回放/视频/证据）、用例库（新建→编辑→删除；原样可恢复）、知识库、视觉模型（只验证掩码显示与保存保留旧 api_key 行为——可先备份 `vision.json`，保存空 api_key + 改一个无关键，再核对文件/还原）。
5. 「以此模式新建会话」按钮：点击后应跳到新建会话页且默认 preset 为 `Android 用例执行`（以 `url`/界面/hero 选择器为准）；再回到测试控制台确认仍可用；检查没有破坏已有会话列表/当前会话（AC-04/AC-12）。如果副作用（多出新会话空记录）无法删除，如实记录。
6. 接口层核对：直接用 Chrome 新标签或 `Invoke-WebRequest`（带上同源 cookie 不易，Chrome 里看即可）看关键 JSON；未认证请求（curl 无 cookie）应 401；`/android-test/../` 穿越、只读模式 403 等按验收单做。可以用 `node --input-type=module -e` 只读查数据库/文件核对页面数字（总数为 60、模块分布、某会话详情字段等），**至少抽 3 个数字与 DB 完全一致**。
7. 免 Python 服务核对：`Get-Process python -ErrorAction SilentlyContinue`、`Get-NetTCPConnection -State Listen` 看没有 webui.py 起的监听端口；`Get-CimInstance Win32_Process` 查命令行不含 `webui.py`（旧 webui 可能不在跑；注意区分系统其它 python 进程，如实记录）。
8. 回归：切回「新会话」/已有会话/其他侧栏入口是否照常（至少点 1 个原有会话能打开、刷新后仍在）。
9. 全部跑完：恢复数据（见 §2.4）、写 REPORT、回报 Lead「验收完成 + 汇总表 + FAIL 清单」。

## 6. 回报给 Lead 的格式（最终消息）

```
验收结论：X PASS / Y FAIL / Z PARTIAL（共 N 项）
被测 commit：<hash>
报告：<绝对路径>
FAIL 项：AC-xx 一句原因（每项一行）…
偏离/风险：…
数据恢复：已恢复 / 未恢复项…
未验证：…
```
