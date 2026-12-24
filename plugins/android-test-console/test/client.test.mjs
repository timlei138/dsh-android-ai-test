// T7 客户端插件冒烟测试：不依赖 DOM / 真实 React，只验证 loader 契约、槽位注册参数
// 与「以此模式新建会话」按钮的默认 preset 解析 / startSession 调用。
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CLIENT_FILE = path.join(HERE, "..", "lib", "client.js");
const PKG_FILE = path.join(HERE, "..", "package.json");

/** 极简 hooks 运行时：顺序固定即可（组件每次 render 走同样顺序）。 */
function makeReact() {
  const states = [];
  let cursor = 0;
  let effects = [];
  const React = {
    createElement(type, props, ...children) {
      return { type, props: { ...(props || {}), children: children.length <= 1 ? children[0] : children } };
    },
    useState(init) {
      const i = cursor++;
      if (!(i in states)) states[i] = typeof init === "function" ? init() : init;
      const set = (v) => {
        states[i] = typeof v === "function" ? v(states[i]) : v;
      };
      return [states[i], set];
    },
    useRef(init) {
      const i = cursor++;
      if (!(i in states)) states[i] = { current: init };
      return states[i];
    },
    useEffect(fn) {
      const i = cursor++;
      if (!(i in states)) {
        states[i] = true;
        effects.push(fn);
      }
    },
    useCallback(fn) {
      cursor++;
      return fn;
    },
    __render(Component, props) {
      cursor = 0;
      effects = [];
      const tree = Component(props);
      const pending = effects.splice(0);
      return { tree, effects: pending };
    },
    __reset() {
      states.length = 0;
      cursor = 0;
      effects = [];
    },
  };
  return React;
}

function loadClient(React) {
  const source = fs.readFileSync(CLIENT_FILE, "utf8");
  let captured = null;
  const sandbox = {
    window: {
      __ModuleLoader__: {
        load(options) {
          captured = options;
        },
      },
    },
    console,
    Symbol,
    Object,
  };
  vm.runInNewContext(source, sandbox, { filename: "client.js" });
  assert.ok(captured, "loader.load 必须被调用");
  const mod = captured.factory((id) => {
    if (id === "react") return React;
    throw new Error("unexpected require: " + id);
  });
  return { captured, mod };
}

/** 在元素树里按条件找第一个节点。 */
function find(tree, pred) {
  if (!tree || typeof tree !== "object") return null;
  if (pred(tree)) return tree;
  const ch = tree.props && tree.props.children;
  if (Array.isArray(ch)) {
    for (const c of ch) {
      const hit = find(c, pred);
      if (hit) return hit;
    }
  } else if (ch && typeof ch === "object") {
    return find(ch, pred);
  }
  return null;
}

const flush = () => new Promise((r) => setTimeout(r, 0));

function setup({ remote, startSession } = {}) {
  const React = makeReact();
  const { captured, mod } = loadClient(React);
  const calls = { main: [], sidebar: [], inject: [] };
  const ctx = {
    get(name) {
      return name === "remote" ? remote : undefined;
    },
    slots: {
      inject(slot, cb) {
        calls.inject.push(slot);
        return cb();
      },
      register(options, component) {
        calls[slotName(options)].push({ options, component });
        return () => {};
      },
    },
    uiWorkspace: {
      startSession:
        startSession ||
        ((...args) => {
          calls.startSession = args;
        }),
    },
    effect(fn) {
      fn();
    },
  };
  function slotName(options) {
    return options.name === "main" ? "main" : "sidebar";
  }
  mod.apply(ctx);
  return { React, captured, mod, calls, ctx };
}

test("client.js：loader id 等于包名，package.json 暴露 ./client 与 dsh.client", () => {
  const pkg = JSON.parse(fs.readFileSync(PKG_FILE, "utf8"));
  const React = makeReact();
  const { captured, mod } = loadClient(React);
  assert.equal(captured.id, pkg.name);
  assert.equal(captured.id, "@local/dsh-android-test-console");
  assert.equal(pkg.exports["./client"], "./lib/client.js");
  assert.equal(pkg.exports["."], "./lib/index.mjs");
  assert.equal(pkg.dsh.client.platform, "web");
  assert.ok(pkg.dsh.client.inject.includes("@deepseek-ai/dsh-client-ui-slots"));
  assert.ok(pkg.dsh.client.inject.includes("@deepseek-ai/dsh-client-ui-workspace"));
  assert.equal(typeof mod.apply, "function");
  assert.equal(typeof mod.name, "string");
  assert.deepEqual(Array.from(mod.inject), ["slots", "uiWorkspace"]);
  assert.equal(mod.name, "android-test-console");
});

test("client.js：apply 注册 main 面板与 sidebar.panellist 入口", () => {
  const { mod, calls } = setup();
  assert.deepEqual(calls.inject, ["main", "sidebar.panellist"]);
  assert.equal(calls.main.length, 1);
  assert.equal(calls.sidebar.length, 1);

  const main = calls.main[0];
  assert.equal(main.options.name, "main");
  assert.equal(main.options.key, "android-test-console");
  assert.equal(typeof main.options.inject, "function");
  const injected = main.options.inject();
  assert.equal(typeof injected.startDefaultSession, "function");
  assert.equal(typeof main.component, "function");

  const side = calls.sidebar[0];
  assert.equal(side.options.name, "sidebar.panellist");
  assert.equal(side.options.id, "android-test-console");
  assert.equal(side.options.order, 2);
  assert.equal(typeof side.options.label, "function");
  assert.equal(side.options.label(), "测试控制台");
  assert.equal(typeof side.component, "function");
  // 图标：16x16 SVG，currentColor，aria-hidden
  const icon = side.component({ size: 18, active: false });
  const svg = find(icon, (n) => n.type === "svg");
  assert.ok(svg, "图标应包含 svg");
  assert.equal(svg.props.width, 18);
  assert.equal(svg.props.height, 18);
  assert.equal(svg.props.stroke, "currentColor");
  assert.equal(svg.props["aria-hidden"], "true");
  assert.ok(find(icon, (n) => n.type === "rect"));
});

test("findDefaultPreset 语义：isDefault 且未 broken 才选；坏形状返回 null", () => {
  const React = makeReact();
  const { mod } = loadClient(React);
  const f = mod.findDefaultPreset;
  assert.equal(f(null), null);
  assert.equal(f({ ok: false, error: { message: "x" } }), null);
  assert.equal(f({ ok: true, value: { presets: "nope" } }), null);
  assert.equal(f({ ok: true, value: { presets: [] } }), null);
  assert.equal(
    f({ ok: true, value: { presets: [{ id: "a", isDefault: false }, { id: "b", isDefault: true, broken: "缺依赖" }] } }),
    null
  );
  const chosen = f({
    ok: true,
    value: {
      presets: [
        { id: "a", isDefault: false },
        { id: "broken", isDefault: true, broken: "x" },
        { id: "standard", isDefault: true, name: "标准" },
      ],
    },
  });
  assert.equal(chosen.id, "standard");
  assert.equal(chosen.name, "标准");
  assert.equal(f({ ok: true, value: { presets: [{ id: "", isDefault: true }] } }), null);
});

test("Panel：iframe 同源 /android-test/、无 sandbox；点击按钮按运行时默认 preset 调 startSession", async () => {
  const React = makeReact();
  const { captured, mod } = loadClient(React);
  let sessionArgs = null;
  const registrations = [];
  const ctx = {
    get: (n) => (n === "remote" ? { agentPresets: { list: async () => ({ ok: true, value: { presets: [{ id: "standard", isDefault: true, name: "标准" }, { id: "other", isDefault: false }] } }) } } : undefined),
    slots: {
      inject: (slot, cb) => cb(),
      register: (options, component) => {
        registrations.push({ options, component });
        return () => {};
      },
    },
    uiWorkspace: {
      startSession: (...args) => {
        sessionArgs = args;
      },
    },
    effect: () => {},
  };
  mod.apply(ctx);
  const Panel = registrations.find((r) => r.options.name === "main").component;

  let r = React.__render(Panel, {});
  const iframe = find(r.tree, (n) => n.type === "iframe");
  assert.ok(iframe, "Panel 必须渲染 iframe");
  assert.equal(iframe.props.src, "/android-test/");
  assert.equal(iframe.props.title, "测试控制台");
  assert.equal("sandbox" in iframe.props, false, "iframe 不能加 sandbox");
  const root = r.tree;
  assert.equal(root.props.style.display, "flex");
  assert.equal(root.props.style.flexDirection, "column");
  assert.equal(root.props.style.minHeight, 0);
  assert.equal(iframe.props.style.flex, "1 1 auto");
  assert.equal(iframe.props.style.minHeight, 0);
  assert.equal(iframe.props.style.border, 0);

  // 初次渲染触发的 effect：拉取默认 preset 用于提示（失败静默）
  for (const fx of r.effects) fx();
  await flush();

  const btn = find(r.tree, (n) => n.type === "button");
  assert.ok(btn);
  assert.equal(btn.props.type, "button");
  assert.equal(btn.props.children, "以此模式新建会话");
  assert.equal(btn.props.disabled, false);

  await btn.props.onClick();
  await flush();
  assert.equal(JSON.stringify(sessionArgs), JSON.stringify([null, { agentPreset: "standard" }]));

  // 重渲染后出现默认模式提示
  r = React.__render(Panel, {});
  const hint = find(r.tree, (n) => typeof n.props?.children === "string" && n.props.children.startsWith("默认模式："));
  assert.ok(hint, "解析到默认 preset 后应显示提示");
  assert.equal(hint.props.children, "默认模式：标准");
  const btn2 = find(r.tree, (n) => n.type === "button");
  assert.ok(btn2.props.title.includes("标准"));
});

test("Panel：remote 缺失 / 列表失败时回退到宿主默认（不传 agentPreset）", async () => {
  for (const remote of [undefined, { agentPresets: { list: async () => { throw new Error("boom"); } } }, { agentPresets: { list: async () => ({ ok: false, error: { message: "no" } }) } }]) {
    const React = makeReact();
    const { mod } = loadClient(React);
    let args = null;
    let reg = null;
    const ctx = {
      get: (n) => (n === "remote" ? remote : undefined),
      slots: { inject: (s, cb) => cb(), register: (o, c) => { if (o.name === "main") reg = { o, c }; return () => {}; } },
      uiWorkspace: { startSession: (...a) => { args = a; } },
      effect: () => {},
    };
    mod.apply(ctx);
    const r = React.__render(reg.c, {});
    const btn = find(r.tree, (n) => n.type === "button");
    await btn.props.onClick();
    await flush();
    assert.deepEqual(args, [undefined, undefined]);
  }
});

test("Panel：startSession 抛错时显示 role=alert 错误且按钮恢复可用", async () => {
  const React = makeReact();
  const { mod } = loadClient(React);
  let reg = null;
  const ctx = {
    get: (n) => (n === "remote" ? { agentPresets: { list: async () => ({ ok: true, value: { presets: [{ id: "standard", isDefault: true }] } }) } } : undefined),
    slots: { inject: (s, cb) => cb(), register: (o, c) => { if (o.name === "main") reg = { o, c }; return () => {}; } },
    uiWorkspace: { startSession: () => { throw new Error("工作区不可用"); } },
    effect: () => {},
  };
  mod.apply(ctx);
  let r = React.__render(reg.c, {});
  const btn = find(r.tree, (n) => n.type === "button");
  await btn.props.onClick();
  await flush();
  r = React.__render(reg.c, {});
  const alert = find(r.tree, (n) => n.props && n.props.role === "alert");
  assert.ok(alert, "应显示 role=alert");
  assert.ok(String(alert.props.children).includes("工作区不可用"));
  const btn2 = find(r.tree, (n) => n.type === "button");
  assert.equal(btn2.props.disabled, false);
  assert.equal(btn2.props.children, "以此模式新建会话");
});
