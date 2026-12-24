// Android 测试控制台 —— DSH host 插件入口（Cordis）。
//
// 只做三件事：
//   1. 解析工具层目录 target（config.target 显式优先，否则 ../../toolkit 回退，见 D6）；
//   2. 解析数据目录（storage/assets/knowledge，见 D5，绝不使用 process.cwd()）；
//   3. 用 ctx.webServer.register({ kind: "prefix", path: "/android-test", handler }) 挂路由。
//
// 路由默认 auth（不写 auth 字段 = required）：未登录访问由 DSH 拒绝；不移植旧 webui 的 Host/Origin 守卫（D7）。
// 真正的业务逻辑全在 lib/routes.mjs 及其依赖里，不依赖 Cordis，可脱离宿主单测。
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createHandler } from "./routes.mjs";
import { PREFIX, resolveTarget, checkTarget, resolveDirs } from "./util.mjs";

/** 插件名（Loader 用；同一 profile 内唯一）。 */
export const name = "android-test-console";

/** 必须声明的服务：DSH 的 webServer 提供 register()。 */
export const inject = ["webServer"];

const INVALID_TARGET_HINT =
  "工具层目录（target）无效或缺失：需要在插件 config.target 指定 toolkit 目录（含 webui/index.html 与 tools/），" +
  "或保持为空以回退到插件目录的 ../../toolkit。";

/**
 * Cordis apply：注册 /android-test 前缀路由。
 * @param {any} ctx Cordis 上下文（提供 webServer / effect / logger）
 * @param {{ target?: string }} [config]
 */
export function apply(ctx, config = {}) {
  const pluginDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const target = resolveTarget(pluginDir, config || {});
  const dirs = resolveDirs(target, process.env);

  if (!checkTarget(target)) {
    const msg = `[android-test-console] ${INVALID_TARGET_HINT} 当前解析为：${target}`;
    try {
      if (ctx && ctx.logger && typeof ctx.logger.warn === "function") ctx.logger.warn(msg);
      else console.warn(msg);
    } catch {
      /* 日志失败不影响注册：请求进来时仍会按 503 降级 */
    }
  }

  const handler = createHandler(dirs, { prefix: PREFIX });

  // 注册 prefix 路由；ctx.effect 负责在插件卸载/重载时释放路由。
  // 不传 auth：默认 required（受 DSH 认证保护），绝不 anonymous。
  ctx.effect(() => ctx.webServer.register({ kind: "prefix", path: PREFIX, handler }));
}
