# Android 测试控制台（DSH 插件）

把旧 `toolkit/webui.py` 的「AI 测试台」搬进 DSH：左侧栏一个「测试控制台」入口，
主区一个全高 iframe 展示原测试台的全部页面（看板 / 会话 / 回放 / 录屏 / 用例 /
知识库 / 视觉配置），并多一个「以此模式新建会话」按钮，用运行时的默认 Agent
preset 直接开一个空白会话。

- 插件包名：`@local/dsh-android-test-console`
- 路由前缀：`/android-test`（DSH `webServer` 的 `prefix` 路由，默认 **auth required**）
- 运行依赖：**零 npm 依赖**。host 只用 Node 内置（`node:http`/`node:sqlite`/`node:fs`/
  `node:path`/`node:url`/`node:child_process`；`node:sqlite` 需 Node 22.13+，DSH 0.4.x 自身要求 Node 24.22.3+），
  client 只 `require("react")`（loader 提供）。
- 旧代码只读参照：`toolkit/webui.py`、`toolkit/tools/{db,common,video_recording}.py` 原样保留、
  未改；本插件是它们的 **Node 移植**（行为 parity，见下）。

---

## 1. 功能

| 页面 / 能力 | 说明 |
|---|---|
| 看板 Dashboard | 用例总览、模块统计、近 3 天运行统计、会话状态统计（`/api/dashboard`、`/api/modules`） |
| 会话 Sessions | 列表（分页 / 状态 / 关键字 / 只看反转 / 只看异常 / 全部含 diag）、详情、切换 `test`/`diag` kind、删除（可选保留证据文件）、回放帧、录屏分片 |
| 回放 Replay | 按事件重建帧序列：操作帧（坐标 / via / why）、点击前画面回溯、`hit_box` 吸附 dump.xml 节点、权限帧、末尾「结果页面」、缺图统计 |
| 录屏 Video | `/api/sessions/<sid>/video` 返回校验后的 `part-N.mp4` 分片；`/files/...` 支持 HTTP Range（206/416） |
| 用例 Cases | 扫描 `<cases>/<app>/*.md|*.yaml|*_steps.yaml`、按历史会话聚合运行次数/最后状态；新建（校验包名/模块/编号、CRLF 归一、重号 warn、409）、编辑 `.md` 原文、删除（只删用例文件，不动历史） |
| 用例程序化描述 Case Specs | 列表 / 读取 YAML / 读取已渲染 `.md`；**只读**：`POST /api/case-specs/<title>` 恒 403 `{error, readonly:true}` |
| 知识库 Knowledge | 列出 / 读取 / 保存 `<knowledge>/*.md`（名称白名单校验） |
| 视觉配置 Vision | 读取（`api_key` 脱敏回显 `api_key_masked`）、保存（`api_key` 留空保留原值）、`POST /api/vision/test` 发一次最小 chat/completions 探活（错误带 hint） |
| 新建会话 | 控制台页面顶部导航按钮：实时 `remote.agentPresets.list()` → 选 `isDefault && !broken` → `uiWorkspace.startSession(undefined,{agentPreset})` |

### 路由清单（均挂在 `/android-test` 前缀下）

```
GET    /                                    旧控制台 index.html
GET    /index.html
GET    /static/<rel>                        <target>/webui/<rel>
GET    /files/<rel>                         <storage>/<rel>（mp4 Range；防穿越；敏感文件 404）
GET    /api/sessions?all=&status=&q=&size=&page=&rev=&anom=
GET    /api/sessions/<sid>
GET    /api/sessions/<sid>/replay
GET    /api/sessions/<sid>/video
POST   /api/sessions/<sid>/kind             {kind:"test"|"diag"}
DELETE /api/sessions/<sid>?evidence=0|false
GET    /api/dashboard
GET    /api/modules
GET    /api/cases
GET    /api/cases/<key>                      key = item.id 或 item.title
POST   /api/cases                            {package, module, num, content?}
POST   /api/cases/<stem>/content             {content}
DELETE /api/cases/<stem>
GET    /api/case-specs
GET    /api/case-specs/<title>
GET    /api/case-specs/<title>/rendered
POST   /api/case-specs/<title>               → 恒 403（只读）
GET    /api/knowledge
GET    /api/knowledge/<name>.md
POST   /api/knowledge/<name>.md              {content}
GET    /api/vision
POST   /api/vision                           {base_url, model, api_key?}
POST   /api/vision/test
```

响应体与状态码与旧 `webui.py` 保持一致。未知路径 → 404 JSON `{"error":"not found"}`；
坏 JSON body → 400 `{"error":"bad body"}`；非 GET/HEAD 打静态/文件 → 405 JSON。
`segments[].url` 仍是 `/files/run_history/...` 相对路径，由前端 `BASE` 拼接：API 全部挂在 `/android-test` 前缀下；`BASE` 适配写在 `app.js` 内部（`/^\/android-test(?=\/|$)/` → `"/android-test"`，否则 `""`）。

---

## 2. 原理：host + client 两个入口

```
plugins/android-test-console/
├── package.json          exports: "." → lib/index.mjs, "./client" → lib/client.js,
│                         "./cordis.patch.yml"; dsh.bundle.patch; dsh.client{platform:"web",inject:[...]}
├── cordis.patch.yml      - insert: - id: android-test-console, name: '@local/dsh-android-test-console',
│                                    config: { target: '' }
├── lib/
│   ├── index.mjs         host 入口（Cordis）：name / inject=['webServer'] / apply(ctx, config)
│   ├── util.mjs          PREFIX、resolveTarget、checkTarget、resolveDirs、isWithin、mime、sendJson/sendBytes
│   ├── routes.mjs        纯 Node 请求分发 createHandler(dirs)：静态、/files、/api/* 全部路由
│   ├── db.mjs            node:sqlite 访问（只读连接读、短连接写；不迁移、不建表）
│   ├── sessions.mjs      会话列表/详情/统计/kind/删除 + 录屏探测（旧 webui.sessions_page 等）
│   ├── cases.mjs         用例扫描/聚合/新建/编辑/删除、知识库、case-specs（含 resolve_case_stem 移植）
│   ├── vision.mjs        vision.json 读写脱敏 + 探活
│   ├── replay.mjs        回放帧重建（旧 _replay + _via_keys/_attr_eq/_hit_box）
│   ├── video.mjs         录屏 manifest 校验 / video_file_info / ffprobe 探测（video_recording.py 移植）
│   ├── media.mjs         /files Range 服务、/video 分片列表、敏感文件拦截
│   └── client.js         **浏览器端**入口：window.__ModuleLoader__.load({id, factory})
├── test/*.test.mjs       node:test 单测（46 项）
└── README.md
```

### host 入口（`lib/index.mjs`）

```js
export const name = "android-test-console";
export const inject = ["webServer"];
export function apply(ctx, config = {}) {
  const target = resolveTarget(pluginDir, config || {});
  const dirs = resolveDirs(target, process.env);
  const handler = createHandler(dirs, { prefix: "/android-test" });
  ctx.effect(() => ctx.webServer.register({ kind: "prefix", path: "/android-test", handler }));
}
```

- `kind:"prefix"`：匹配 `/android-test` 与 `/android-test/...`（`/android-test` 会 302 到 `/android-test/`，
  以便前端相对/绝对 BASE 都落在带斜杠的目录下）；重复注册同 `(kind,path)` 由 DSH 抛错，`ctx.effect` 的
  disposer 负责插件重载时释放。
- **不写 `auth` 字段** → DSH 默认 `required`：未登录访问由 DSH 自己拒绝，不是匿名路由。
- 不传 `config.target`（或 `''`）时回退到 `path.resolve(pluginDir, "../../toolkit")`。
  target 无效（缺 `webui/index.html` 或 `tools/`）时：页面 503 可读文本页、API 503 JSON `{error}`，
  启动时 `ctx.logger.warn` 一条，不崩溃、不抛异常。
- 静态站点直接读 `<target>/webui/*`，**不复制**：旧 `toolkit/webui/` 仍是唯一一份前端。

### client 入口（`lib/client.js`）

- 手写 bundle，不经打包：`window.__ModuleLoader__.load({ id: "@local/dsh-android-test-console", factory(require) {...} })`。
  `require` 只用 loader 提供的 `react`；`package.json` 的 `dsh.client` 声明 `platform:"web"` 与
  依赖的客户端包 `@deepseek-ai/dsh-client-ui-slots`、`@deepseek-ai/dsh-client-ui-workspace`。
- `inject = ["slots","uiWorkspace"]`；`remote` 用 `ctx.get("remote")` 软取（缺失不报错）。
- `apply(ctx)`：
  - `ctx.slots.inject("main", () => ctx.slots.register({name:"main", key:"android-test-console", inject:()=>({startDefaultSession})}, Panel))`
  - `ctx.slots.inject("sidebar.panellist", () => ctx.slots.register({name:"sidebar.panellist", id:"android-test-console", order:2, label:()=>"测试控制台"}, ConsoleIcon))`
  - 两个 `id`/`key` 相同，点击侧栏入口时 DSH 的 layout 用 `selectPanel("android-test-console")` 切到我们的 main 面板。
- `Panel`：只有一个全高的 `iframe src="/android-test/"`；iframe 加载后把默认模式名提示、按钮「以此模式新建会话」（busy「正在新建…」）和 `role=alert` 错误插进页面顶部导航（主题按钮左侧）；
  `iframe src="/android-test/"`（**无 sandbox**，同源 fetch / 剪贴板 / 媒体播放需要），`flex:1 1 auto; min-height:0`。
  样式只用 `--dsw-*` token（带 fallback），不引 CSS 文件。
- 新建会话：点击时**实时**调 `remote.agentPresets.list()`，取 `res.ok && res.value.presets.find(p => p.isDefault && !p.broken)`；
  有 → `ctx.uiWorkspace.startSession(undefined, {agentPreset: def.id})`；无/失败 → `startSession(undefined, undefined)`（宿主默认）。
  `startSession` 是同步 void，成功后组件随导航卸载；抛错则显示错误并恢复按钮。
  顶部导航提示「默认模式：<name>」来自加载时的一次同源查询，失败静默，仅用于提示。

---

## 3. 数据与路径解析

**不使用 `process.cwd()`**（DSH 进程的 cwd 不是 toolkit）。

| 目录 | 解析顺序 |
|---|---|
| `target` | `config.target`（非空）→ 否则 `path.resolve(插件目录, "../../toolkit")`；必须含 `webui/index.html` 与 `tools/` |
| `storage` | 环境变量 `ANDROID_TEST_STORAGE`（非空）→ 否则 `<target>/storage` |
| `assets` | `ANDROID_TEST_ASSETS` → 否则 `<target>/assets` |
| `knowledge` | `ANDROID_TEST_KNOWLEDGE` → 否则 `<assets>/knowledge` |
| `cases` | `<assets>/cases` |
| `db` | `<storage>/test.db`（**只读打开**读路径；写路径短连接、用完即关；从不迁移 schema、不建表） |
| `vision.json` | `<storage>/vision.json` |

- 缺 `test.db` 或缺表：读路径按旧 webui 的降级行为返回空数据/404，**不会**新建空库。
- 写操作（kind、删除、用例/知识库保存、vision 保存）走短连接，`busy_timeout` 与旧实现一致。
- 默认 `target` 就是「插件目录上两级的 `toolkit`」：在标准层布局 `<落点>/plugins/android-test-console` 下
  即 `<落点>/toolkit`；若把插件与 toolkit 分开放，请在 profile 的 `cordis.patch.yml` 写 `config.target`。

---

## 4. 安全边界

- **认证**：`webServer.register` 不传 `auth` → 默认 `required`，由 DSH 会话认证保护；不移植旧 `webui.py`
  的 Host/Origin 守卫（它假定独立监听端口；挂到 DSH 同源后 Host 是 DSH 的，旧守卫会误伤）。
- **路径校验全部保留**：
  - 静态：`<target>/webui/<rel>` resolve 后必须在 `webui/` 内（`isWithin`，非字符串前缀；同前缀兄弟目录不放行）。
  - 文件：候选 `<storage>/<rel>`（及 `storage/` 前缀 / `run_history/` 兼容候选）resolve 后必须在 `storage/` 内；
    解码后的 `..`、`%2f`、反斜杠、盘符路径一律 404。
  - 用例名 `SPEC_NAME_RE`、知识库名 `MD_NAME_RE`、`run_id` `[\w-]{1,80}`、分片名 `part-\d+\.mp4`、video 路径
    `parent === videoDir`，均按旧实现校验；不合法 → 400/404。
  - `/api/case-specs/<title>` POST 恒 403（用例程序化描述只读）。
- **敏感文件加固（2026-12-24）**：`/files/` 不暴露 storage 根目录的 `vision.json`（含 api_key）与任何
  `*.db` / `*.db-wal` / `*.db-shm` / `*.db-journal`（`test.db` 等）。命中与「不存在」同一响应
  `404 {"error":"not found"}`，不泄露存在性；证据（png/xml/json/mp4）与录屏不受影响。
- 写入范围仅限：`<cases>/<package>/*.md`（新建/编辑）、`<cases>` 内已有 `.md`/`_steps.yaml` 的删除、
  `<knowledge>/*.md`、`<storage>/vision.json`、以及会话删除对应的 DB 行 / 证据 / 录屏目录。
- 日志不打印 `api_key`；`/api/vision` GET 只回 `api_key_masked`（前 4 后 4，中间 `*`）。

---

## 5. 与旧 `webui.py` 的关系 / 为什么保留它

- `toolkit/webui.py` 是旧入口（`python webui.py` 独立起 HTTP 服务），仍可原样运行；**本插件不调用、不改它**，
  只复用它的静态前端 `toolkit/webui/*` 与数据目录。Node 侧逻辑逐函数移植自：
  - `webui.py`：`sessions_page`、`session_detail`、`session_stats_all`、`session_kind_counts_all`、`run_stats_all`、
    `_scan_case_files`、`_module_stats`、`_case_overview`、`_case_detail`、`_load_vision`/`_save_vision`/`_mask`/`_test_vision`、
    `_replay`（含 `_via_keys`/`_attr_eq`/`_hit_box`/`_png_size`/`_dump_nodes`）、`_storage_file`、`_static` 及各路由；
  - `tools/db.py`：`get_db`/`SessionDB` 的 `list_sessions`/`get_session`/`session_stats`/`session_kind_counts`/`run_stats`/
    `set_session_kind`/`delete_session`/`run_dir_missing`；
  - `tools/video_recording.py`：`reconcile_recording`/`_read_manifest`/`_validated_segments`/`video_file_info`；
  - `tools/common.py`：`resolve_case_stem`（用例文件与历史会话的对应关系）。
- 保留 `webui.py` 的原因：它是旧版/命令行/独立部署的唯一入口，也是 parity 对照基准（golden 对照用旧实现跑
  真实数据库与真实 run 目录，Node 侧逐字段比对）。**不要同时**在旧端口起 `webui.py` 与 DSH 插件指向同一
  storage：两边同时写 `test.db` 虽由 SQLite 串行化，但没有必要。
- 已知差异（有意）：
  - 不校验 Host/Origin（认证交给 DSH；见 §4）；
  - 请求体 JSON 解析失败返回 400 `{"error":"bad body"}`（与旧实现同文案）；
  - 日期格式保持旧实现的本地时间 `YYYY-MM-DDTHH:mm:ss`（无时区），由 SQLite `localtime` 语义与 Node 侧格式化保证；
  - `case-specs` 的 YAML `case_id` 用轻量解析（`meta.case_id` 行），不引 YAML 库；解析不到时回退为 null/文件名；
  - 录屏 `video_file_info` 的 ffprobe 探测：有 `ffprobe` 才跑，无则按文件大小等基本校验（同旧实现降级）。
- 旧 `toolkit/webui/app.js` 与 `index.html` 的唯一改动：加 `BASE`（`/^\/android-test(?=\/|$)/` → `"/android-test"`，
  否则 `""`），所有 API/文件/静态请求前缀 `BASE`；`index.html` 的静态引用改为相对路径 `static/...`。
  旧独立 webui 下 `BASE === ""`，行为不变。

---

## 6. 测试

```powershell
cd plugins/android-test-console
node --test test/*.test.mjs        # 注意：Windows 上 `node --test test/` 会把目录当文件报错，用通配
node --check lib/client.js
node --check ../..\toolkit\webui\app.js
cd ..\..
python toolkit\tests\test_install_layout.py
```

当前：**46 项全部通过**（routes 9 / sessions 8 / cases 8 / dashboard 5 / media 5 / client 6 / delete-fk 4 / token 1）。
测试全部用临时目录 fixture（`test/helpers.mjs`：临时 target + 最小 schema 的 sqlite + 临时 HTTP 服务），
不读真实 storage、不写仓库内文件；`test/video` 的 ffprobe 用例在无 ffprobe 时跳过真实探测断言。

覆盖要点：前缀路由与 302、静态 MIME/防穿越、target 无效 503、未知路径 404、内部异常 500；
sessions 过滤/分页/统计、缺库降级、kind、删除（保留/清理证据）、录屏旗标缓存；
cases 扫描/聚合、新建校验/模板/CRLF/重号/409、编辑、删除、知识库、case-specs 只读 403；
dashboard/modules、vision 脱敏/留空保留/探活各类错误；回放帧（回溯、hit_box、权限帧、结果帧、缺图）、
`/files` Range 206/416/HEAD、敏感文件 404、`/video` 分片校验；客户端 loader 契约、槽位注册、默认 preset 选择、
`startSession` 参数、错误提示。

---

## 7. 安装到 DSH profile / 卸载

### 方式 A：插件管理（推荐）

DSH 的 `plugin_manager` 工具对本地目录执行 `install_bundle`（target = 本插件目录绝对路径），或在 Web 的
插件管理页面选择本地插件目录。安装后 `list_bundles` 应出现 `@local/dsh-android-test-console` 且 enabled，
host 行 `android-test-console`。若返回 `restart-required`，需用户重启 DSH（不要强杀正在跑的会话进程）。

### 方式 B：手工（等价）

在 profile 的 `package.json`（`~/.dsh/profiles/<profile>/package.json`，Windows 为
`C:\Users\<你>\.dsh\profiles\<profile>\package.json`）：

```jsonc
{
  "dependencies": {
    "@local/dsh-android-test-console": "link:<落点>/plugins/android-test-console"
  },
  "dsh": { "profile": { "bundles": [ ..., "@local/dsh-android-test-console" ] } }
}
```

`<落点>` 是安装说明里的层根目录（本仓库根，或 `install.py --to` 装出来的新层；JSON 里用 `/` 或 `\\`）。
再让 `node_modules/@local/dsh-android-test-console` 指向该目录（pnpm/link 或 junction），然后重启/重载 DSH。
`cordis.patch.yml` 的 `config.target` 留空时默认回退到「插件目录上两级」的 `toolkit`；若插件不在层根目录的
`plugins/` 下，改成你的 toolkit 绝对路径。`install.py --wire` 会把 4 处 `config.target`
（tools 插件 1 + preset 2 + 本插件 1）统一改到落点。

### 验证

1. 打开 DSH Web（默认 `http://127.0.0.1:3080`），左侧栏出现「测试控制台」；点击 → iframe 显示旧测试台看板，顶部导航右侧有「以此模式新建会话」。
2. 点「以此模式新建会话」→ 跳到新会话页，模式为运行时默认 preset（如「Android 用例执行」）。
3. 浏览器 DevTools Network 里 `/android-test/api/*` 均为 200；未登录/匿名访问 `/android-test/api/dashboard` 应被 DSH 拒绝。

### 卸载

插件管理里 disable/remove；或从 profile `dsh.profile.bundles` 与 `dependencies` 移除并重载。
卸载不影响 `toolkit/storage` 数据、不改旧 `webui.py`；本插件没有独立后台进程/端口，停用即停。

---

## 8. 已知限制与未在真实运行时验证的假设

- 运行时假设（冒烟已实测通过）：`webServer.register({kind:"prefix"})` 的前缀匹配与默认 auth；
  `slots.inject/register` 的 `main` keyed 面板与 `sidebar.panellist` 行（`id` 与 `key` 同名）；`ctx.get("remote")`
  软取；`remote.agentPresets.list()` 返回 `{ok:true,value:{presets:[{id,isDefault,name,broken}]}}`；
  `uiWorkspace.startSession(undefined,{agentPreset})`。
- `node:sqlite` 只读连接对 WAL 库：若 `-wal` 存在但只读连接无法恢复，会退回旧 webui 的「缺库」降级（只读查询）；
  不会写库。实际副本（含 `-wal/-shm`）在冒烟验证中已能读出真实数据。
- `case-specs` 的 YAML `case_id` 轻量解析只识别 `meta.case_id` 风格；其它 YAML 结构下 `case_id` 可能为 null。
- 视觉探活 `POST /api/vision/test` 需要外网/服务可用；失败按旧接口返回 `{ok:false,error,detail?,hint}`，不是插件错误。
- 回放 `hit_box` 依赖 `dump.xml` 与证据图片同目录且节点 bounds 合法；缺失时 `hit_box=null`（同旧实现）。
- 大视频 Range 流式传输由 Node `fs.createReadStream` 实现；无独立转码/切片能力（沿用旧录屏产物）。
- 不处理旧 `webui.py` 的「独立端口 + Host/Origin 守卫」场景（那是旧入口自己的事）。
