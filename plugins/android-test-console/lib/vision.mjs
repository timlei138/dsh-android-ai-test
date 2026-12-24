// Android 测试控制台 —— 视觉模型配置（T5）。
// 对齐旧 toolkit/webui.py 的 _load_vision / _save_vision / _mask / _test_vision。
// 配置存 <storage>/vision.json；api_key 绝不明文回显（GET 只回 masked），也不写日志。
import fs from "node:fs";
import path from "node:path";

export const VISION_KEYS = ["base_url", "model", "api_key"];

// 64x64 小图（画了个对勾）：视觉连通性测试用，不依赖本地证据文件。
// 与旧 webui.py 的 _TINY_PNG 逐字节一致（尺寸需 >10x10，否则服务端会 400）。
export const TINY_PNG_B64 =
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAABEElEQVR42u2aMRKEMAhF45+9Efc/Qo6T3sImo7O7BoEE51Nomf8CKIFsrbWS2VCS2+d4iUg66bXW" +
  "F3mgZ1rf+nhJ7wECEIAABCAAAQhAAAIQwKFOzgdwqB9lwIJ7P8SABSNn6GCI1OrnAzxUv1YS61oKWGT71Q0RpFY/DcCwEYiMiTsTwFa9HkAXA+bqlQC6osVD/TCA" +
  "iOiKFif1wwC6hf3Ua0LotPxfJ7iqV+bAfQZv9Waf0TvJ4DQ9gVXhdWWwKha8PPCbIUb90xD6pixy5gnbIv70owgYHML1IBIw9sRqJ6w5AFetYSNn2O53/8zXWoxX" +
  "z+YuAQhAAAIQgAAEIEB5z73RjPd303tg4+31ybYDbuB13HUQTMgAAAAASUVORK5CYII=";

export function visionFile(dirs) {
  return path.join(dirs.storage, "vision.json");
}

/** 读配置：文件缺失/损坏/非对象 → 三项空串。 */
export function loadVision(dirs) {
  const conf = { base_url: "", model: "", api_key: "" };
  try {
    const data = JSON.parse(fs.readFileSync(visionFile(dirs), "utf8"));
    if (data && typeof data === "object" && !Array.isArray(data)) {
      for (const k of VISION_KEYS) conf[k] = String(data[k] || "");
    }
  } catch {
    /* 旧行为：静默用默认值 */
  }
  return conf;
}

/** 写配置：storage 目录不存在时创建；JSON 无尾换行（与旧 json.dumps 一致）。 */
export function saveVision(dirs, conf) {
  const out = {};
  for (const k of VISION_KEYS) out[k] = String(conf[k] || "");
  fs.mkdirSync(dirs.storage, { recursive: true });
  fs.writeFileSync(visionFile(dirs), JSON.stringify(out, null, 2), "utf8");
}

/** api_key 脱敏回显：只留首 4 与末 4 位。 */
export function maskKey(s) {
  const v = String(s || "");
  if (!v) return "";
  if (v.length <= 8) return "*".repeat(v.length);
  return v.slice(0, 4) + "*".repeat(v.length - 8) + v.slice(-4);
}

/** GET /api/vision 的返回：api_key 换成 api_key_masked（绝不回明文）。 */
export function publicVision(dirs) {
  const conf = loadVision(dirs);
  const key = conf.api_key;
  delete conf.api_key;
  conf.api_key_masked = maskKey(key);
  return conf;
}

/** POST /api/vision：api_key 留空 = 保留原值（避免只想改 model 却清掉密钥）。 */
export function updateVision(dirs, data) {
  const conf = loadVision(dirs);
  for (const k of VISION_KEYS) {
    const v = String(data[k] || "").trim();
    if (v || !(k === "api_key" && conf.api_key)) conf[k] = v;
  }
  saveVision(dirs, conf);
  return conf;
}

const HINT_NET = "网络不可达或 base_url 写错（需含 http(s):// 与 /v1 前缀，视服务而定）";

/**
 * 用已保存的配置做一次真实连通性验证（发 64x64 小图，验鉴权 + 模型可用）。
 * 返回结构与旧 _test_vision() 一致；永不抛出。
 */
export async function testVision(dirs, fetchImpl = fetch) {
  const conf = loadVision(dirs);
  const base = (conf.base_url || "").replace(/\/+$/, "");
  const model = conf.model || "";
  const key = conf.api_key || "";
  if (!(base && model && key)) {
    return { ok: false, error: "配置不完整（base_url / model / api_key 均必填）" };
  }
  const body = JSON.stringify({
    model,
    messages: [
      {
        role: "user",
        content: [
          { type: "text", text: "回复两个字：可用" },
          { type: "image_url", image_url: { url: `data:image/png;base64,${TINY_PNG_B64}` } },
        ],
      },
    ],
    max_tokens: 20,
  });
  const t0 = Date.now();
  let resp;
  try {
    resp = await fetchImpl(base + "/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
      body,
      signal: AbortSignal.timeout(30000),
    });
  } catch (err) {
    const name = (err && err.name) || "Error";
    const msg = (err && err.message) || String(err);
    return { ok: false, error: `${name}: ${msg}`, hint: HINT_NET };
  }
  if (!resp.ok) {
    let detail = "";
    try {
      detail = (await resp.text()).slice(0, 300);
    } catch {
      /* ignore */
    }
    let hint;
    if (resp.status === 400) hint = "400 多为请求内容问题（如测试图尺寸不合规）；配置本身可能没填错";
    else if (resp.status === 401 || resp.status === 403) hint = "401/403 多为 api_key 错误";
    else if (resp.status === 404) hint = "404 多为 base_url 少了或多了 /v1";
    else hint = "按 detail 里的 message 定位；鉴权类看 api_key，路径类看 base_url";
    return { ok: false, error: `HTTP ${resp.status} ${resp.statusText || ""}`.trim(), detail, hint };
  }
  try {
    const data = await resp.json();
    const ms = Date.now() - t0;
    if (!data || !data.choices || !data.choices[0] || !data.choices[0].message) {
      return { ok: false, error: "KeyError: 'choices'", hint: HINT_NET };
    }
    const text = data.choices[0].message.content;
    return {
      ok: true,
      latency_ms: ms,
      model,
      reply: String(text).slice(0, 200),
      usage: data.usage ?? null,
      hint: "连通成功：鉴权与模型均可用",
    };
  } catch (err) {
    const name = (err && err.name) || "Error";
    const msg = (err && err.message) || String(err);
    return { ok: false, error: `${name}: ${msg}`, hint: HINT_NET };
  }
}
