# Android 测试控制台（DSH 插件）实施计划

- 日期：2026-12-24
- 分支/worktree：`D:\dsh\share_v2`（分支 `share_v2`；基线 `b290433`）。**旧 `share` 分支与 `D:\dsh\android-ai-test-share` 只读，不改任何文件。**
- 需求（用户原话，见会话 m00474 / m00124）：
  1. 测试控制台以 **DSH 插件**实现（不放独立 Python Web 服务），左侧工作台入口点击后在右侧主区域打开页面；
  2. 页面上能「加载默认 preset 模式」（新建一个使用默认 agent preset 的会话）；
  3. 页面展示现有 `toolkit/webui` 的测试管理界面（会话/用例/知识/看板/视觉设置/回放/录制视频），全部功能平移，免起 `webui.py` 服务。
- 角色：**Lead**（本计划、集成挂载、给 Vector 答疑）；**Vector**（实现 Task 1–8 并自测、提交）；**Via**（按验收文档做黑盒功能验收，不改代码）。
- 参考验收标准：`docs/superpowers/plans/2026-12-24-android-test-console-acceptance.md`

---

## 0. 背景事实（已调研，直接可用）

- DSH 版本 0.3.0-rc.5，Web GUI `http://127.0.0.1:3080`，profile 目录 `C:\Users\leichao4\.dsh\profiles\web`（`dsh.profile.patchReload: live`，已有 HMR）。
- 运行环境 Node **v24.20.0**：`node:sqlite`（`DatabaseSync`，无 flag 直接可用，已实测打印了 sqlite 版本）、全局 `fetch`、`node --test` 均可用；**不要新增 npm 依赖**。
- 插件可从**本仓库源码路径**直接安装（`plugin_manager install_bundle` 支持本地路径；profile 里是 `link:D:/...`）。插件代码被 host 进程 in-process 加载，不改 DSH 源码。
- 运行时关键路径：
  - 老工具层（只读参照）：`D:\dsh\android-ai-test-share\toolkit`（其中 `storage/test.db` 6.3MB、`storage/run_history` 约 1.4GB、`vision.json`、`assets/cases`、`assets/knowledge`）。
  - 本 worktree：`D:\dsh\share_v2\toolkit\webui\`（`index.html` / `app.js` / `style.css` / `echarts` 等静态前端）、`toolkit\webui.py`（1642 行 Python 参照实现）、`toolkit\tools\`（`common.py` `db.py` `runtime.py` `recording.py` 等）。
  - Python 3.11 可用：`C:\Program Files\python\3.11\python.exe`；老 venv：`D:\dsh\android-ai-test-share\toolkit\.venv\Scripts\python.exe`。可用来跑 golden 对照（只读旧库、或把旧库拷到临时目录设 `ANDROID_TEST_STORAGE` 后起老 webui 于临时端口）。
- 验收数据：Lead 会把老 `toolkit/storage` **复制**到 `D:\dsh\share_v2\toolkit\storage`（gitignore 内）。插件 target 指向 `D:\dsh\share_v2\toolkit`，所以所有写操作只落在副本上。
- DSH 插件机制（已从真实插件源码确认，照抄格式即可）：
  - profile 的插件包名与 loader id 一致，**含 scope**：`@local/dsh-android-test-console`。
  - **client**：`package.json` 里 `"exports": { ".": "./lib/index.mjs", "./client": "./lib/client.js", "./cordis.patch.yml": "./cordis.patch.yml", "./package.json": "./package.json" }`，`"dsh": { "bundle": { "patch": "./cordis.patch.yml" }, "client": { "platform": "web", "inject": ["@deepseek-ai/dsh-client-ui-slots", "@deepseek-ai/dsh-client-ui-workspace"] } }`。`lib/client.js` 是浏览器脚本，格式（官方包与第三方插件都这样，id 用完整包名）：
    ```js
    window.__ModuleLoader__.load({ id: "@local/dsh-android-test-console", factory: (require) => { var module = { exports: {} }; var exports = module.exports; Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" }); const React = require("react"); ... exports.apply = apply; exports.inject = inject; exports.name = name; return module.exports; } });
    ```
    `require("react")`、`require("react-dom")` 由 loader 提供，无需打包。无需 build 步骤。
  - **host**：`lib/index.mjs`（ESM），Cordis 插件导出 `name`、`inject`、`apply(ctx, config)`。参考 `C:\Users\leichao4\.dsh\profiles\web\node_modules\dsh-connect-workbuddy\lib\index.js` 里 `ctx.webServer.register(...)` 的用法：`ctx.effect(() => ctx.webServer.register(entry))`。`entry = { kind: "prefix", path: "/android-test", handler: (req, res) => {...} }`；默认 `auth` 为 required（同源 iframe 带登录态），**不要**设 `auth: "anonymous"`。handler 是 Node 原生 `http.IncomingMessage` / `ServerResponse`。
  - **client 注册真实范例**（`dsh-connect-workbuddy/lib/client.js` 附近）：
    - main 面板：`ctx.slots.inject("main", () => ctx.slots.register({ name: "main", key: PANEL_ID, inject: () => ({...}) }, Panel))`
    - 左侧工作台入口：`ctx.slots.inject("sidebar.panellist", () => ctx.slots.register({ name: "sidebar.panellist", id: PANEL_ID, order: 2, label: () => "测试控制台" }, Icon))`
    - 二者用同一 `PANEL_ID = "android-test-console"`；sidebar 自动处理点击选中（`ctx.layout.selectPanel(id)` 已内建）。`sidebar.panellist` 的 occupant 是图标组件（返回一个 svg/span 即可），label 可以是返回字符串的函数；同一 id 注册多次 swizzle 可换图标，需要清理时用 `ctx.effect` 或保存 disposer，仿照 workbuddy。
    - 组件 props 来自 `inject` 返回值，随 props 传入。
  - **默认 preset 会话** API（`@deepseek-ai/dsh-client-ui-workspace`）：
    - `uiWorkspace.startSession(workspaceId?: WorkspaceId, options?: StartSessionOptions): void`，`StartSessionOptions.agentPreset?: string`；`workspaceId` 缺省继承当前/最近 workspace；同步调用，创建 blank 会话并导航到对话；失败时 workspace 自己会弹 notice。
    - roster：`const result = await ctx.remote.agentPresets.list()` 返回 `{ ok: true, value: { presets: AgentPresetRow[] } } | { ok: false, error }`；`AgentPresetRow = { id: string; isDefault: boolean; name?: string; description?: string; broken?: string }`。当前 profile 的默认 preset 很可能是 `android-executor`（`agent-preset-registry` 配置 `default: standard, selectedDefault: android-executor`），以 roster `isDefault: true && !broken` 为准；找不到或 remote 不可用则 `startSession(undefined, undefined)`（Host 默认）仍要工作。
    - 需要声明的客户端服务：`export const inject = ["slots", "uiWorkspace"]`；`remote` 用 `ctx.get("remote")` 软取（避免服务缺失导致整插件不加载）。`uiWorkspace` 来自 `@deepseek-ai/dsh-client-ui-workspace`（该包本身由 dsh-web-app 内置加载，无需在 profile 里额外添加）。
  - DSH 设计 token（用于按钮/工具栏，变量来自官方包 CSS）：`--dsw-alias-label-primary` `--dsw-alias-label-secondary` `--dsw-alias-border-l3` `--dsw-alias-interactive-bg-hover` `--dsw-radius-md` `--dsw-radius-sm` `--dsw-alias-state-error-primary`；没有把握的 token 给 fallback。
- `toolkit/webui` 前端：原生 JS + echarts，`app.js` 内 `api(path, opts)` 统一 fetch；还有直接拼的 `/files/...`、`/api/...` 字面量（开发时用 grep 全量找出）。当前 `index.html` 资源用相对路径（`./app.js` 等）。
- 路径约定：新插件目录 `plugins/android-test-console/`；测试 `plugins/android-test-console/test/`（`node --test`）；README `plugins/android-test-console/README.md`。

---

## 1. 目标与非目标

**目标**
- G1 左侧工作台出现「测试控制台」入口（带图标），点击后右侧主面板显示控制台页面（整页，占满 main 区域）。
- G2 页面顶部工具条有「以此模式新建会话」按钮：点击后新建一个 **blank 会话**，其 agent preset = 运行时默认 preset；无需用户再选模式。
- G3 控制台主体是现有 `toolkit/webui` 界面（同源 iframe，占满剩余高度），所有既有功能可用：会话列表/详情、用例列表/详情、用例新建/编辑/删除、程序化描述（case-specs）查看、知识查看/保存、看板、视觉设置（掩码/保存/测试）、回放（replay）、证据/录制视频（Range 播放）。**运行时不启动 Python 服务**（`webui.py` 文件保留作参照/回退，但控制台的功能全部由 Node/TS 实现）。
- G4 数据落在 target 工具层（验收时是 share_v2 的 storage 副本）：读写语义与旧 webui 一致；不迁移、不改 schema、不在启动时建表；库缺失/表缺失/数据为空时按旧行为降级，不抛 500 崩页面。
- G5 不新增 npm 依赖（只用 Node 内置 + 浏览器已有 React）；不修改 DSH 自身源码；旧 share 分支与旧工具层不改动。

**非目标**
- 不重写 Python 工具链（tools/、android 测试执行层）；不改 webui 的视觉/交互设计；不增加旧 webui 没有的新功能（除了工具条按钮）。
- 不做多用户/公网暴露；不做数据迁移工具。
- 不要求 `webui.py` 删除；不要求去掉 `storage/vision.json` 格式兼容。

---

## 2. 架构与数据流

```
浏览器（DSH Web GUI，http://127.0.0.1:3080，已登录）
├─ client bundle  @local/dsh-android-test-console  (lib/client.js，手写、无构建)
│   ├─ slots.sidebar.panellist[id=android-test-console] → 图标 + label「测试控制台」
│   └─ slots.main[key=android-test-console] → Panel
│        ├─ 工具条 <button>以此模式新建会话</button>  ── ctx.remote.agentPresets.list() ─┐
│        │                                           └ ctx.uiWorkspace.startSession(undefined,{agentPreset}) ─→ DSH 新会话
│        └─ <iframe src="/android-test/">（同源；旧 webui 页面，100% 高/宽）
│
└─ host 插件 @local/dsh-android-test-console (lib/index.mjs，Cordis，进程内)
     └─ ctx.webServer.register({ kind:"prefix", path:"/android-test", handler })   （默认 auth，受 DSH 认证保护）
          ├─ GET /android-test/、/android-test/{index.html,static/*}  → <target>/webui/*（静态文件，mime）
          ├─ /android-test/api/*    → Node 实现（lib/*.mjs）：node:sqlite 直读 <target>/storage/test.db（只读连接/短写连接）、fs 读写 assets/cases、assets/knowledge、storage/vision.json；fetch 做 vision test
          └─ /android-test/files/*  → <target>/storage/*（支持 Range，206）用于图片/视频证据
```

- **同源 iframe**：parent `http://127.0.0.1:3080` 内嵌 `src="/android-test/"`（同源、默认带 cookie/session，能过 DSH auth）。iframe 内 `window.location.pathname` 以 `/android-test` 开头，前端据此算出 BASE 前缀，所以所有接口都走 `/android-test/api/...`、`/android-test/files/...`。直接用根路径 `/api/...` 会撞上 DSH 自己的 client-connection `/api` 路由（前缀最长匹配 + 未匹配连接 404），**不要**挂根路径。
- **不注入 base script**：`index.html` 原样返回；`app.js` 顶部自算 `BASE`（在根路径下为空串，保证旧 `python webui.py` 仍工作）。
- **target 解析（D6）**：host 插件 `apply(ctx, config)` 的 `config.target` 为显式工具层目录（install.py `--wire` 会写）；若为空则回退 `path.resolve(pluginDir, "../../toolkit")`（插件与 toolkit 同仓库/同安装层时的天然邻接）。target 下必须存在 `toolkit` 的特征：`webui/index.html`、`tools/`。target 无效时：静态、API 不能崩溃——`/android-test/` 返回 503 可读文本页（说明 target 未配置），API 返回 503 JSON `{ "error": "..." }`；host 日志 warn。
- **storage 解析（D5）**：`ANDROID_TEST_STORAGE` 环境变量优先（非空）；否则 `<target>/storage`。**不要**用 `process.cwd()` 推断（DSH 进程 cwd 与工具层无关，旧 runtime.py 的 cwd 推断不适用于插件）。assets = `ANDROID_TEST_ASSETS || <target>/assets`；knowledge = `ANDROID_TEST_KNOWLEDGE || assets/knowledge`；cases 目录 = `assets/cases`。docs 里的验收环境 target = `D:\dsh\share_v2\toolkit`，storage 是副本，故验收不会碰旧库。
- **视 screencast 等**：不需要。

---

## 3. 关键设计决定

- **D1 一个 bundle 两入口**：同一个包 `@local/dsh-android-test-console` 同时有 host（`lib/index.mjs`）与 client（`lib/client.js`）；`cordis.patch.yml` 只插入一条 host 插件行（id `android-test-console`），client 由 shell 按 `dsh.client` 自动加载。`config.target: ''` 由 `install.py --wire` 回填（见 Task 8）。
- **D2 不复制 webui 静态前端**：继续用 `toolkit/webui/` 唯一一份；插件静态 handler 从 target 读。旧 `webui.py` 保留不删。仅给 `webui/app.js` 加 base 支持（派生前缀），且根路径下保持原行为。
- **D3 API 全部挪到 `/android-test` 前缀**：`/android-test/api/...`、`/android-test/files/...`、`/android-test/static/...`；返回体和旧 webui **字段/语义一致**（日期格式 `YYYY-MM-DDTHH:mm:ss`，本地时间、秒精度、无时区），只是 `video` 返回的 `segments[].url` 仍输出 `/files/...` 相对形式（前端加 BASE；见 D4）。前端 `app.js` 统一走 helper 加 BASE。
- **D4 base 适配在 app.js 内部**：`const BASE = /^\/android-test(?=\/|$)/.test(location.pathname) ? "/android-test" : "";`；`api()` 内 `BASE + path`；新增 `fileUrl(path)` = `BASE + path` 并替换所有 `'/files/...'` 直接使用点；`/static/...` 若有字面量同样加。要求最终 grep `'/api/`、`"/api/`、`'/files/`、`"/files/` 只出现在 helper 定义/调用中。旧 webui（根路径）BASE="" → URL 不变。
- **D5 数据层原则**：只读接口用 `new DatabaseSync(dbPath, { readOnly: true })`（如 Node 版本行为异常则退回普通连接 + `PRAGMA query_only=ON`；WAL 库在副本上）；写接口（set kind / delete session / vision.json / 文件写）用**短连接**（用完 close），每个请求一条，不跨请求持有写锁。**绝不执行迁移/建表/PRAGMA 写入**；遇到缺表/缺库/锁忙要按旧 webui 的降级或错误语义返回（先读 `toolkit/webui.py` 对应函数与 `tools/db.py`、`tools/common.py`、`tools/runtime.py`、`tools/recording.py` 相关函数确认）。绝不给旧 share 数据写任何东西（验收只在副本）。
- **D6 target 回退**见 §2（让 share_v2 工作树无需改 git 文件即可挂载）。
- **D7 不移植旧 webui 的 Host/Origin 守卫**（`check_request_origin` 等）：那是对独立 Python 服务缺认证的补偿；插件路由走 DSH 默认 auth（未登录访问由 DSH 拒绝）。但仍保留路径穿越防护（`SPEC_NAME_RE`、`MD_NAME_RE`、`_split_sid`、resolve 后必须在对应根目录内；`/files` 同样校验）。README 说明安全边界变化。
- **D8 不做服务发现/健康检查**：页面就是 iframe；iframe 加载失败显示浏览器错误页；工具栏不显示额外状态。若 target 缺失，root 返回 503 文本页可读。验收环境 target 有效。
- **D9 Playback parity**：`/api/sessions/<sid>/replay`、`/video`、`/files/*` 的复杂逻辑（PNG 尺寸、dump 节点、via keys、hit box、segments 校验/reconcile、Range）逐一从 `toolkit/webui.py` 移植，尽量逐行对应；旧 Python 源码是唯一的语义标准。

---

## 4. 路由清单（TS 侧最终形态，全部在 `/android-test` 前缀下）

GET：
- `/android-test/`、`/android-test/index.html` → `<target>/webui/index.html`
- `/android-test/static/<rel>` → `<target>/webui/<rel>`（resolve 后须仍在 webui 目录内）
- `/android-test/files/<rel>` → `<target>/storage/<rel>`，支持 `Range`（206/416），Content-Type 按扩展名（mp4/png/jpg/webp/json/md/txt…）
- `/android-test/api/sessions`（query：`all`、`status`、`q`、`size`、`page`、`rev`、`anom`）→ 同旧 `/api/sessions`：`{sessions:[{...,has_video}],total,page,size,pages,stats,kinds}`
- `/android-test/api/sessions/<sid>` → 旧 `session_detail`
- `/android-test/api/sessions/<sid>/replay` → 旧 `_replay`
- `/android-test/api/sessions/<sid>/video` → 旧 video 接口 `{title,segments:[{...,url:"/files/..."}]}`
- `/android-test/api/vision` → 旧 `_load_vision` + 掩码（`api_key_masked`）
- `/android-test/api/modules` → `{modules}`
- `/android-test/api/dashboard` → `{overview, modules, recent, sessions}`
- `/android-test/api/cases` → `{items}`
- `/android-test/api/cases/<key>` → `_case_detail`
- `/android-test/api/knowledge` → `{items:[{name,size,mtime}]}`
- `/android-test/api/knowledge/<name>.md` → `{name,content}`
- `/android-test/api/case-specs` → `{items:[...]}`
- `/android-test/api/case-specs/<title>` → yaml `{name,content}`
- `/android-test/api/case-specs/<title>/rendered` → md `{name,content}`

POST（JSON body；bad body 400 `{"error":"bad body"}`）：
- `/android-test/api/vision` → 保存（`api_key` 为空且已有非空则保留原值；其它键空串覆盖；写 `storage/vision.json`）→ `{ok:true}`
- `/android-test/api/vision/test` → `_test_vision()`（读 848-926 行，按同样方式调用视觉模型；返回结构一致；**日志/响应绝不带明文 api_key**）
- `/android-test/api/sessions/<sid>/kind` → `{kind}` → `{ok}`
- `/android-test/api/cases` → 创建用例（字段校验、重号 warn、409 同名、默认模板、返回 `{ok,stem,path,warn?}`）
- `/android-test/api/cases/<stem>/content` → 改写 md（`{ok,path,bytes,mtime}`）
- `/android-test/api/case-specs/<title>` → 一律 403 `{error: "...只读...", readonly:true}`（中文文案照旧）
- `/android-test/api/knowledge/<name>.md` → 保存 md → `{ok:true}`

DELETE：
- `/android-test/api/cases/<stem>` → 删 md 与 `_steps.yaml`（只删文件）→ `{ok,removed,note}`
- `/android-test/api/sessions/<sid>`（`evidence=0|false` 时只删记录）→ 结果同旧

其它：404 JSON `{"error":"not found"}`（与旧一致）。各路由的状态码/错误文案按上文与旧 webui 对齐（先读 webui.py 再写）。

---

## 5. 文件结构（新建）

```
plugins/android-test-console/
  package.json              # name @local/dsh-android-test-console, type module, version 1.0.0, exports, dsh{bundle.patch, client}
  cordis.patch.yml          # - insert: - id: android-test-console / name: '@local/dsh-android-test-console' / config: target: ''
  README.md                 # 原理、安装/挂载、target/storage 解析、安全边界变化、webui.py 保留说明、测试方法
  lib/
    index.mjs               # Cordis host：apply/inject/name；target 解析；注册 prefix 路由；错误边界（handler 内 try/catch → 500 JSON/文本）
    routes.mjs              # 分发器（纯函数，易测）：(req,res,ctxDirs) 解析 path/method → 调各 handler；可注入 dirs 便于单测
    db.mjs                  # node:sqlite 访问层（读取 sessions/events/stats；写 kind/delete）；与旧 db.py 语义对齐
    sessions.mjs            # sessions_page / session_detail / stats / kind counts / run stats / has_video 等移植
    cases.mjs               # cases 扫描/详情/创建/更新/删除、case-specs 列表/读取、knowledge
    vision.mjs              # vision 配置读写/掩码/test（fetch）
    replay.mjs              # _replay 移植（PNG 尺寸、dump nodes、via keys、hit box）
    media.mjs               # /files 静态/Range、video 接口（segments、reconcile_recording）
    util.mjs                # 日期格式化、mime、json helper、路径校验等
    client.js               # 手写浏览器 bundle：loader 注册、slots 注册、Panel、Icon
  test/
    *.test.mjs              # node --test；fixtures 用临时目录
    fixtures/               # 小型 test.db（脱敏/由脚本生成）+ 样例 run_history 结构
```

> 说明：文件名可按实现需要合并/拆分，但 **client.js 与 host 入口位置须与 package.json 一致**；`lib/routes.mjs` 必须可脱离 Cordis 单测。

---

## 6. 任务分解（Vector 依次完成 T1–T8；T9 由 Lead 做；T10 验收由 Via 做）

> 每个 Task 完成后：跑对应测试；`git add` 相关文件并在 `share_v2` 分支提交（信息如 `feat(android-test-console): ...`）。**不要** `git push`，不要切换分支，不要修改 `plugins/android-tools-plugin`、`plugins/android-auto-test-preset`、`toolkit/webui.py`、`toolkit/tools/*`、`docs/specs/*`、`docs/superpowers/plans/*` 既有文件（除 `toolkit/webui/app.js` 的 base 适配、`install.py`、`toolkit/tests/test_install_layout.py`、`toolkit/tools/runtime.py`? 不改 runtime.py、根 `安装说明.md` 可选择性更新）。遇到计划里没写清的本地事实，以旧 `webui.py` 实现为准。

### T1 插件骨架 + host 静态站点 + 路由骨架
- 建 `plugins/android-test-console/`：`package.json`、`cordis.patch.yml`、`lib/index.mjs`、`lib/routes.mjs`、`lib/util.mjs`。
- host 路由注册：`ctx.effect(() => ctx.webServer.register({ kind: "prefix", path: "/android-test", handler }))`；参考 workbuddy host 的写法确认 `kind/path/handler` 字段名与 prefix 匹配（读 `dsh-host-webserver` 的 types 或 workbuddy 用法；如 prefix 不支持（需确认），可对具体静态/API 各注册 exact 路由——但优先 prefix）。**注意**：`/android-test` 的 prefix 规则要确认 `/android-test/`、`/android-test/api/...` 都被匹配（若 prefix 只匹配带尾斜杠，则注册 `/android-test` 与 `/android-test/` 两条或按 types 定义处理）。
- `routes.mjs` 内先实现：GET `/`、`/index.html`、`/static/*`（mime、UTF-8、防穿越）；未知路径 404 JSON（`/api/*`）或纯文本 404；其它方法 405/404 按旧行为。
- target 解析（D6）：`config.target` → 相对插件目录 `../../toolkit` 回退；target 校验；缺失时 503 行为。
- `README.md` 初稿（可 T8 完成）。
- 验证：写 `test/routes.test.mjs` 直接 import `routes.mjs`，给 fixture webui 目录/临时 target，用 Node `fetch` 起临时 http server 或直接假 req/res 测试 200/404/穿越；用 `node --test` 通过。
- 提交。

### T2 webui/app.js basePath 适配
- 读 `toolkit/webui/app.js` 与 `index.html`，grep 出全部绝对路径 URL 构造点（`/api/`、`/files/`、`/static/`、`fetch(`、`src=`、`href=`、`new URL`...）。
- 加 `BASE` 计算 + `api()` 拼 BASE + `fileUrl()` helper；替换直接拼接点；保证在根路径下 BASE="" 行为完全不变。若 `index.html` 有绝对路径的 `<link>/<script>/<img>` 也一并改为相对路径（保持旧根路径可用）。
- 验证：`node --check toolkit/webui/app.js`；grep 检查无遗漏；如可行用 Python 老 webui 在临时端口（读副本 storage）抓页面/关键 API 与改后静态无回归（至少 root 页面 200）。把「BASE 适配点清单」写进 README 或提交信息。
- 提交（此文件属于 `toolkit/webui/app.js`）。

### T3 会话数据层（db + sessions）
- 读 `toolkit/webui.py` 的 `all_sessions/sessions_page/session_detail/session_stats_all/session_kind_counts_all/run_stats_all/_run_has_video/_probe_video_dir*` 与 `toolkit/tools/db.py`、`common.py`、`recording.py` 里被调用的函数，弄清 SQL/字段/时间格式。
- 实现 `lib/db.mjs`、`lib/sessions.mjs`（或合并）；`node:sqlite` 只读查询 + 短写连接（kind/delete 在 T4/T6 再挂路由也可）。
- **golden 对照**（重点）：用老 Python 生成参照——把旧 `storage/test.db`（连同 -wal/-shm）复制到临时目录，起老 webui（`ANDROID_TEST_STORAGE=<tmp>`，注意别设指向旧库；或者直接 `cd 老 toolkit; .venv\Scripts\python.exe webui.py --port 3999` 前先确认 `runtime.py` 用环境变量覆盖）请求 `/api/sessions`（多组 query）、`/api/sessions/<sid>`、`/api/dashboard`、`/api/modules` 等，保存为 JSON golden（放 `test/fixtures/golden/` 或只在本机临时目录；若含隐私数据不要提交仓库，测试时即时生成）。再把同一临时库交给 TS 路由，逐字段 deep-equal 对比（允许排除生成时间类字段）。日期格式必须一致。
- 测试：`test/sessions.test.mjs`（空库/缺库降级、分页/过滤/搜索、详情、stats 字段集合）全部通过。
- 提交。

### T4 用例 / case-specs / 知识 API
- 移植 `_scan_case_files/_case_detail/_find_spec/_case_number/_normalize_crlf`、`_module_stats/_case_overview`（后两个 T5 dashboard 用）、knowledge 列表/读取/保存、case 新建/改原文/删除、case-specs 列表/读取/rendered、只读 403。
- 所有路径校验照抄正则（SPEC_NAME_RE、MD_NAME_RE）；文件写入用 UTF-8（`_normalize_crlf` 仅用于用例 md 写入，knowledge 不 normalize）；中文错误文案照旧。
- 测试 `test/cases.test.mjs`：用临时 assets fixture（小 yaml/md）；覆盖创建成功/重名 409/非法字段 400、编辑 content、删除只删文件、knowledge 保存、越权路径 `../` 拒绝、case-specs 403。提交。

### T5 看板 + 视觉配置
- `/api/dashboard` 组装（依赖 T3 stats + `_case_overview`/`_module_stats`）；`/api/modules`。
- `lib/vision.mjs`：`_load_vision`/`_save_vision`/`_mask`/`_test_vision` 的 TS 移植（读 `webui.py:803-926`；`_test_vision` 用 Node `fetch`，按原请求体/headers/解析逻辑与超时，返回同结构；任何日志都不打印 api_key）。`/api/vision` GET/POST、`/api/vision/test`。
- 测试 `test/vision.test.mjs`：临时 storage；GET 掩码不泄明文；POST 保存空 api_key 保留旧值、其它键覆盖、写文件正确；`_test_vision` 用本地 stub HTTP server 模拟上游返回（不要真实外网）。提交。

### T6 回放、视频与文件服务
- `lib/replay.mjs`：移植 `_replay`（1001-1130 行）及其依赖 `_read_slice/_png_size/_dump_nodes/_via_keys/_attr_eq/_hit_box/_dist/_split_sid/_open_db/_run_has_video` 等；输出 JSON 与旧一致（golden 对照：用旧库中有回放的会话比较）。
- `lib/media.mjs`：`/files/*`（storage 根，防穿越，Range 206/416、Accept-Ranges、内容类型、HEAD 可选）；`/api/sessions/<sid>/video`（读 `reconcile_recording`/`video_file_info` 定义与 `index.json` 结构，逐段校验并输出 `{title,segments}`）。
- 若 `reconcile_recording` 会改文件，保持与旧 webui 相同的写行为（在副本上）；不可在 GET 时做超范围删除。**先读源码确认**。
- 测试 `test/media.test.mjs`：Range 头解析（0-99、开区间、越界 416）、防穿越、video 接口成功/跑目录缺失 404 文案。提交。

### T7 客户端插件
- `lib/client.js`：loader 注册（id=`@local/dsh-android-test-console`）；`export const inject = ["slots","uiWorkspace"]`；`apply(ctx)`：
  - `ctx.slots.inject("main", () => ctx.slots.register({ name:"main", key: PANEL_ID, inject: () => ({ startDefaultSession }) }, Panel))`
  - `ctx.slots.inject("sidebar.panellist", () => ctx.slots.register({ name:"sidebar.panellist", id: PANEL_ID, order: 2, label: () => "测试控制台" }, Icon))`
  - `PANEL_ID = "android-test-console"`；注册结果做 disposer（`ctx.effect` 或仿 workbuddy 收集）。
- `Icon`：16×16 inline SVG（试管/柱状图/终端样式，stroke currentColor，`aria-hidden`），放进 span（继承 sidebar glyph 尺寸；先看 workbuddy 图标如何包）。
- `Panel`：
  - 根 div：`display:flex; flex-direction:column; width:100%; height:100%; min-height:0; overflow:hidden`；必要时 `boxSizing:border-box`。
  - 工具条：`flex:none; display:flex; align-items:center; gap:12px; padding:8px 14px; border-bottom:1px solid var(--dsw-alias-border-l2, rgba(128,128,128,.22));` 左侧标题「测试控制台」（fontWeight 600）。按钮：`type=button`，文案「以此模式新建会话」，`title` 提示当前默认 preset 名（解析到后），busy 时 `disabled` 文案「正在新建…」；样式用 DSH token（border 1px solid var(--dsw-alias-border-l3); border-radius: var(--dsw-radius-md, 8px); background: transparent; color: var(--dsw-alias-label-primary); padding: 4px 12px; font-size: 13px; cursor: pointer；hover 用 JS? 简单加 `onMouseEnter` 改 state 或直接用 `var(--dsw-alias-fill-tsp-secondary)` 作底色；不要引入 CSS 文件，除非通过 loader 的 meta stylesheet）。错误显示：`role="alert"` 小字 `var(--dsw-alias-state-error-primary)`。
  - iframe：`src="/android-test/"`，`title="测试控制台"`，`style={{flex:'1 1 auto', width:'100%', minHeight:0, border:0, display:'block'}}`；**不要** sandbox 属性（需同源 fetch/存储/媒体播放）；也可设 `allow="clipboard-read; clipboard-write; autoplay; fullscreen"`（可选）。
  - 组件用函数式 + React hooks（`React.useState`/`useCallback`/`useEffect`）；`const h = React.createElement`。
  - 默认 preset 逻辑（点击时实时获取，不要缓存过期；应用加载时也可拉一次用于按钮 title，但失败静默）：
    ```js
    async function resolveDefaultPreset() {
      try {
        const remote = ctx.get("remote");
        const res = await remote?.agentPresets?.list?.();
        const rows = res && res.ok ? res.value?.presets : null;
        if (!Array.isArray(rows)) return null;
        const def = rows.find((p) => p && p.isDefault && !p.broken);
        return def?.id ? def : null;
      } catch { return null; }
    }
    function startDefaultSession(preset) {
      ctx.uiWorkspace.startSession(undefined, preset ? { agentPreset: preset.id } : undefined);
    }
    ```
    点击：`setBusy(true); setErr(""); try { const preset = await resolveDefaultPreset(); startDefaultSession(preset); } catch (e) { setErr(String(e?.message ?? e)); } finally { setBusy(false); }`。注意 `startSession` 是同步 void，成功后本组件会随导航卸载；若 `ctx.uiWorkspace` 缺失/抛错显示错误。
  - **不要**在 panel 里调用 `ctx.layout.selectPanel(null)` 等；正常导航由 workspace 完成。
- 语法检查：`node --check lib/client.js`。可写一个极小的 Node 冒烟（不依赖 DOM）：在 `globalThis.window = {__ModuleLoader__:{load(o){ capture=o }}}` 下 evaluate 文件，断言 `capture.id` 与 exports 的 `apply/inject/name` 存在（`require` mock 提供 react/react-dom 占位；此测试只验骨架而不是跑组件）。提交。

### T8 install.py / 布局测试 / README / 总自测
- `install.py`：
  - `wire()` 的 rel 列表加 `plugins/android-test-console/cordis.patch.yml`（保持顺序：tools、preset、console 均可）；
  - 帮助文案处「3 处 config.target」→「4 处」（`--wire` 行、顶部说明、`--wire` 选项 help、`wire` 打印等所有出现处）；
  - 顶部候选到期：检查 `link_dsh_deps` 的 NOTE 文字（新插件不依赖外部包，无需链接）；无需新增依赖；
  - `安装说明.md` 如有「3 处」同步改（grep）。
- `toolkit/tests/test_install_layout.py`：补断言（如 `plugins/android-test-console/lib/index.mjs`、`cordis.patch.yml` 被铺出；不改已有断言语义）；跑 `python toolkit/tests/test_install_layout.py` 通过（用系统 python 3.11；若缺依赖 bytes 不用装，这文件只 import 标准库）。
- `plugins/android-test-console/README.md` 完整版：功能、目录、怎么被 DSH 加载（client/host）、target 解析（D6）、storage 解析（D5）、安全边界（D7）、`webui.py` 保留原因、旧 webui 按钮/接口 parity 说明、单测命令、如何本地装到 profile（Lead 用 plugin_manager 安装，README 写手动步骤：`plugin_manager install_bundle` 本地路径或 `pnpm add link:` + bundles 列表 + 重启）/如何卸载、已知限制。
- 总自测：`cd plugins/android-test-console && node --test test/`；`node --check toolkit/webui/app.js`；`python -m pytest toolkit/tests/test_install_layout.py -q`（或直接 python 跑）；确保 `git status` 干净（所有改动已提交，无临时 golden 大文件入库）。
- 提交；向 Lead 汇报：改了哪些文件、测试命令与结果、未决风险（如无法本地验证的 DSH 运行时假设：prefix 路由匹配、slot 注册、remote 接口等）。

### T9 集成挂载（Lead 执行，Vector 不碰 live profile）
1. 复制数据副本：`D:\dsh\android-ai-test-share\toolkit\storage` → `D:\dsh\share_v2\toolkit\storage`（只读源；大文件 1.4GB，用 robocopy /MIR 或 Copy-Item；确认副本 `test.db`、`vision.json`、`run_history` 存在）。若磁盘不足可只复制 `test.db`、`vision.json`、`-wal/-shm` 与含视频/证据的 run 目录若干（记录说明）。
2. 用 `plugin_manager` 工具 `install_bundle`，target 传本地路径 `D:\dsh\share_v2\plugins\android-test-console`（如报错或不受支持，改用手工：在 profile `package.json` dependencies 加 `"@local/dsh-android-test-console": "link:D:/dsh/share_v2/plugins/android-test-console"` 且 `dsh.profile.bundles` 末尾追加同名；在 `node_modules/@local/` 建 junction；再用 `plugin_manager list_bundles`/`set_bundle` 或触发 HMR；若仍 `restart-required` 则告知用户需重启才能验收，不得强杀会话进程）。确认返回 applied，`list_bundles` 出现 `@local/dsh-android-test-console` enabled 且有 host 行 `android-test-console`。
3. 刷新 Chrome 中的 DSH 页面（或重新打开 `http://127.0.0.1:3080`）→ 检查 sidebar 出现「测试控制台」；点击、看 iframe 加载；把任何 JS 报错/白屏/路由 404 反馈给 Vector 修复（Vector 改 share_v2 → 若 link 则 HMR 自动；否则重新安装）。
4. 全部冒烟 OK 后通知 Via 正式验收。

### T10 验收（Via）
按 `docs/superpowers/plans/2026-12-24-android-test-console-acceptance.md` 独立执行；证据截图存 `D:\dsh\share_v2\docs\superpowers\plans\evidence\console-acceptance\`（不改代码；只读检查文件/进程；测试产生的用例文件可清理回原状）。出具逐条 PASS/FAIL 报告给 Lead。

---

## 7. 风险与预案
- **DSH 运行时假设未在真实运行时验证**（slots 注册格式、prefix 路由、auth、remote.agentPresets 返回）：T9 冒烟最先暴露；Vector 须严格照 workbuddy/client 与 host 范例；如 client 没加载，检查 `dsh.client.inject` 是否包含所需包、`exports["./client"]` 路径、id 是否完全等于包名。可以看 DSH HMR/log（`C:\Users\leichao4\.dsh\logs\`）里的 client module 报错。
- **`/api`/`/files` 前缀碰撞**：已通过 BASE 适配避免；若 app.js 里有遗漏的绝对路径，验收会表现为 404 或走错接口。
- **node:sqlite WAL/只读**：副本包括 `-wal`/`-shm`；若只读打开失败，用普通连接 + 查询后 close（绝不写）。缺表→降级空数据。
- **visual test 外网**：验收时可能因网络/额度失败，按旧接口的失败返回显示即为正常；验收项看的是「请求发出并展示结果/错误」，不是必须成功。
- **1.4GB 副本**：如磁盘不足，至少复制 test.db + vision.json + 若干带视频/回放的 run 目录；在验收报告说明。
- **HMR 粒度**：client.js 改动后需刷新浏览器；host 改动 HMR 可能重载插件（路由重新注册）。若 HMR 失败且需要重启 harness，停下来找用户，不自行杀进程。
- **不触碰旧分支/旧库**：所有写路径只走 target=share_v2；验收后核对旧 `test.db` 的 mtime/size 未变。

## 8. 完成定义（DoD）
- T1–T8 提交在 `share_v2`，`node --test` 全绿、install_layout 测试过、README 完整。
- T9 live 冒烟：入口可见、页面加载、按钮新建默认 preset 会话、核心读写可用。
- T10 Via 报告所有 P0 验收项 PASS（或缺陷已由 Vector 修复并复验）。
- Lead 汇总最终结果用中文回复用户（含改动摘要、使用方法、遗留事项/未做事项）。
