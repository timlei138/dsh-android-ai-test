/* Android 测试控制台 —— DSH Web 客户端插件（浏览器端）
 *
 * 由 DSH 的 client module loader 加载（package.json 的 exports["./client"] +
 * dsh.client）。本文件不经过打包：直接是 loader 认识的
 * `window.__ModuleLoader__.load({ id, factory })` 形态，factory 内只 require
 * loader 提供的 `react`（不引第三方依赖、不引 CSS 文件）。
 *
 * 职责（见计划 T7）：
 *   - 在 `main` 槽位注册一个 keyed 面板（PANEL_ID），里面是一个全高 iframe 指向
 *     同源的 `/android-test/`（host 插件的静态站点 + API）。
 *   - 在 `sidebar.panellist` 注册入口「测试控制台」，点它由 DSH 的 layout 切到
 *     我们的 main 面板（不需要自己调 ctx.layout.selectPanel）。
 *   - 面板工具条上的「以此模式新建会话」按钮：实时读取
 *     `ctx.remote.agentPresets.list()`，找到运行时的默认 preset（isDefault 且
 *     未 broken），用 `ctx.uiWorkspace.startSession(undefined, { agentPreset })`
 *     新建一个使用该 preset 的空白会话。
 */
window.__ModuleLoader__.load({
  id: "@local/dsh-android-test-console",
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });

    const React = require("react");
    const h = React.createElement;

    const name = "android-test-console";
    /** 需要的 DSH 客户端服务：slots（注册槽位）、uiWorkspace（startSession）。 */
    const inject = ["slots", "uiWorkspace"];

    /** main 槽位的 key 与 sidebar.panellist 的 id，必须一致才能互相切换。 */
    const PANEL_ID = "android-test-console";
    const PANEL_TITLE = "测试控制台";
    /** host 插件的静态站点前缀（iframe 同源加载）。 */
    const FRAME_URL = "/android-test/";

    /* ---------- 默认 preset 解析 ---------- */

    /**
     * 从 `remote.agentPresets.list()` 的返回里挑出运行时的默认 preset。
     * 返回形状（DSH 0.3.0）：{ ok:true, value:{ presets:[{id,isDefault,name?,broken?}] } }
     * 或 { ok:false, error:{message} }；任何不符合预期的形状都当「没有」处理。
     */
    function findDefaultPreset(result) {
      const rows = result && result.ok && result.value ? result.value.presets : null;
      if (!Array.isArray(rows)) return null;
      const def = rows.find((p) => p && p.isDefault && !p.broken);
      return def && typeof def.id === "string" && def.id ? def : null;
    }

    function errorText(e) {
      if (e && typeof e === "object" && "message" in e && e.message) return String(e.message);
      return String(e);
    }

    /* ---------- 图标（16×16 线框，currentColor，继承侧栏 glyph 颜色） ---------- */

    function ConsoleIcon(props) {
      const size =
        props && typeof props.size === "number" && props.size > 0 ? props.size : 16;
      return h(
        "span",
        {
          "aria-hidden": "true",
          style: {
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            width: size + "px",
            height: size + "px",
            lineHeight: 0,
            flex: "none",
          },
        },
        h(
          "svg",
          {
            width: size,
            height: size,
            viewBox: "0 0 24 24",
            fill: "none",
            stroke: "currentColor",
            strokeWidth: 1.8,
            strokeLinecap: "round",
            strokeLinejoin: "round",
            "aria-hidden": "true",
            focusable: "false",
          },
          // 手机外框 + 终端提示符 + 光标
          h("rect", { key: "phone", x: 5.5, y: 2.5, width: 13, height: 19, rx: 2.6 }),
          h("path", { key: "speaker", d: "M10 5.6h4" }),
          h("path", { key: "chevron", d: "M9.2 10.6l2.3 2.2-2.3 2.2" }),
          h("path", { key: "cursor", d: "M13 15h2.2" })
        )
      );
    }

    /* ---------- 面板 ---------- */

    function apply(ctx) {
      /**
       * 点击时实时解析默认 preset（不缓存过期结果）；失败静默回退到宿主默认。
       * 注意：ctx.get() 对未提供的服务返回 undefined，不抛错。
       */
      async function resolveDefaultPreset() {
        try {
          const remote = typeof ctx.get === "function" ? ctx.get("remote") : undefined;
          const res = await remote?.agentPresets?.list?.();
          return findDefaultPreset(res);
        } catch {
          return null;
        }
      }

      /** startSession 是同步 void；成功后本组件通常会随导航卸载。 */
      function startDefaultSession(preset) {
        ctx.uiWorkspace.startSession(
          undefined,
          preset ? { agentPreset: preset.id } : undefined
        );
      }

      function Panel(props) {
        const [busy, setBusy] = React.useState(false);
        const [err, setErr] = React.useState("");
        const [hover, setHover] = React.useState(false);
        const [preset, setPreset] = React.useState(null);
        const busyRef = React.useRef(false);

        // 应用加载时拉一次默认 preset，仅用于按钮 title 提示；失败静默。
        React.useEffect(() => {
          let alive = true;
          (async () => {
            const def = await resolveDefaultPreset();
            if (alive && def) setPreset(def);
          })();
          return () => {
            alive = false;
          };
        }, []);

        const onStart = React.useCallback(async () => {
          if (busyRef.current) return;
          busyRef.current = true;
          setBusy(true);
          setErr("");
          try {
            const def = await resolveDefaultPreset();
            if (def) setPreset(def);
            startDefaultSession(def);
          } catch (e) {
            setErr("新建会话失败：" + errorText(e));
          } finally {
            busyRef.current = false;
            setBusy(false);
          }
        }, []);

        const presetName =
          preset && (preset.name || preset.id) ? String(preset.name || preset.id) : "";
        const buttonTitle = presetName
          ? "用当前默认模式「" + presetName + "」新建一个空白会话"
          : "用当前默认模式新建一个空白会话";

        return h(
          "div",
          {
            style: {
              display: "flex",
              flexDirection: "column",
              flex: "1 1 auto",
              width: "100%",
              height: "100%",
              minHeight: 0,
              minWidth: 0,
              overflow: "hidden",
              boxSizing: "border-box",
            },
          },
          h(
            "div",
            {
              role: "toolbar",
              "aria-label": PANEL_TITLE,
              style: {
                flex: "none",
                display: "flex",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "10px 12px",
                padding: "8px 14px",
                borderBottom:
                  "1px solid var(--dsw-alias-border-l2, rgba(128,128,128,.22))",
                boxSizing: "border-box",
              },
            },
            h(
              "span",
              {
                style: {
                  fontWeight: 600,
                  fontSize: "13px",
                  lineHeight: "20px",
                  color: "var(--dsw-alias-label-primary, inherit)",
                  marginRight: "2px",
                  whiteSpace: "nowrap",
                },
              },
              PANEL_TITLE
            ),
            h(
              "button",
              {
                type: "button",
                disabled: busy,
                title: buttonTitle,
                onClick: onStart,
                onMouseEnter: () => setHover(true),
                onMouseLeave: () => setHover(false),
                style: {
                  font: "inherit",
                  fontSize: "13px",
                  lineHeight: "20px",
                  padding: "4px 12px",
                  borderRadius: "var(--dsw-radius-md, 8px)",
                  border: "1px solid var(--dsw-alias-border-l3, rgba(128,128,128,.32))",
                  background:
                    hover && !busy
                      ? "var(--dsw-alias-fill-tsp-secondary, rgba(128,128,128,.12))"
                      : "transparent",
                  color: "var(--dsw-alias-label-primary, inherit)",
                  cursor: busy ? "default" : "pointer",
                  opacity: busy ? 0.6 : 1,
                  whiteSpace: "nowrap",
                },
              },
              busy ? "正在新建…" : "以此模式新建会话"
            ),
            presetName
              ? h(
                  "span",
                  {
                    title: "当前默认模式",
                    style: {
                      fontSize: "12px",
                      lineHeight: "20px",
                      color: "var(--dsw-alias-label-secondary, rgba(128,128,128,.85))",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                      minWidth: 0,
                    },
                  },
                  "默认模式：" + presetName
                )
              : null,
            err
              ? h(
                  "span",
                  {
                    role: "alert",
                    style: {
                      fontSize: "12px",
                      lineHeight: "20px",
                      color: "var(--dsw-alias-state-error-primary, #d33)",
                      overflowWrap: "anywhere",
                    },
                  },
                  err
                )
              : null
          ),
          h("iframe", {
            src: FRAME_URL,
            title: PANEL_TITLE,
            // 不加 sandbox：旧控制台需要同源 fetch / 存储 / 媒体播放 / 剪贴板。
            allow: "clipboard-read; clipboard-write; autoplay; fullscreen",
            style: {
              flex: "1 1 auto",
              width: "100%",
              minHeight: 0,
              border: 0,
              display: "block",
            },
          })
        );
      }

      const disposers = [];
      const collect = (fn, label) => {
        try {
          const d = fn();
          if (typeof d === "function") disposers.push(d);
        } catch (e) {
          console.error("[android-test-console] " + label + " failed:", e);
        }
      };

      // 1) main 槽位的 keyed 面板
      collect(
        () =>
          ctx.slots.inject("main", () =>
            ctx.slots.register(
              {
                name: "main",
                key: PANEL_ID,
                inject: () => ({ startDefaultSession }),
              },
              Panel
            )
          ),
        "main panel registration"
      );

      // 2) 侧栏入口行（id 与 main 的 key 相同，DSH layout 据此切换面板）
      collect(
        () =>
          ctx.slots.inject("sidebar.panellist", () =>
            ctx.slots.register(
              {
                name: "sidebar.panellist",
                id: PANEL_ID,
                order: 2,
                label: () => PANEL_TITLE,
              },
              ConsoleIcon
            )
          ),
        "sidebar entry registration"
      );

      // 3) 卸载时释放（如果 slots.inject 返回的是非函数，忽略）。
      if (typeof ctx.effect === "function") {
        ctx.effect(() => () => {
          for (const d of disposers.splice(0)) {
            try {
              d();
            } catch {}
          }
        }, "android-test-console: slot disposers");
      }
    }

    exports.apply = apply;
    exports.inject = inject;
    exports.name = name;
    exports.findDefaultPreset = findDefaultPreset;
    return module.exports;
  },
});
