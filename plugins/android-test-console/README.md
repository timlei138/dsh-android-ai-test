# Android 测试控制台（DSH 插件）

> 初稿（T1）。完整说明（功能、原理、target/storage 解析、安全边界、安装/卸载、测试方法）将在 T8 补全。

- 插件包名：`@local/dsh-android-test-console`（host 入口 `lib/index.mjs`，客户端入口 `lib/client.js`）
- 路由前缀：`/android-test`（`ctx.webServer.register({ kind: "prefix", path: "/android-test", handler })`，默认 auth）
- 静态站点：`<target>/webui/*`（旧 `toolkit/webui/` 唯一一份，不复制）
- 数据：`<target>/storage/test.db`（只读连接 / 短写连接）、`<target>/assets/cases`、`<target>/assets/knowledge`
- 环境变量覆盖：`ANDROID_TEST_STORAGE`、`ANDROID_TEST_ASSETS`、`ANDROID_TEST_KNOWLEDGE`

## 测试

```powershell
cd plugins/android-test-console
node --test test/
```
