# -*- coding: utf-8 -*-
"""webui.py 的请求来源校验（清单 #8）。

起一个真的 ThreadingHTTPServer（端口 0），用 http.client 手写请求头，验证：
  · 恶意网页的跨站 POST（Origin 是别的域）不能改 vision 配置，也不能删用例；
  · DNS rebinding（Host 是攻击者域名）连 GET 都不行；
  · 带请求体的 POST 必须是 application/json（表单类 Content-Type 一律 415）；
  · 正常的同源 JSON 请求、没有 Origin 的脚本请求照常放行。
"""
import http.client
import json
import os
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="webui_guard_"))
os.environ["ANDROID_TEST_STORAGE"] = str(_TMP)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import webui  # noqa: E402

webui._test_vision = lambda: {"ok": False, "error": "stub"}   # 不出网

FAILS = []


def check(name, cond, note=""):
    print(("  ok  " if cond else "  FAIL") + f"  {name}" + (f"   [{note}]" if note and not cond else ""))
    if not cond:
        FAILS.append(name)


def _req(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    vision = _TMP / "vision.json"
    good = json.dumps({"base_url": "http://ok.example", "model": "m", "api_key": "k"})
    evil = json.dumps({"base_url": "http://evil.example", "model": "m", "api_key": "k"})
    J = {"Content-Type": "application/json"}
    try:
        st, _ = _req(port, "POST", "/api/vision",
                     {**J, "Origin": "http://evil.example"}, evil)
        check("跨站 POST（Origin 是别的域）→ 403", st == 403, st)
        check("跨站 POST 没改到配置", not vision.exists() or "evil.example" not in vision.read_text(encoding="utf-8"))

        st, _ = _req(port, "POST", "/api/vision",
                     {**J, "Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "cross-site"}, evil)
        check("Sec-Fetch-Site=cross-site → 403", st == 403, st)

        st, _ = _req(port, "DELETE", "/api/cases/x", {"Origin": "http://evil.example"})
        check("跨站 DELETE → 403", st == 403, st)

        st, _ = _req(port, "GET", "/api/vision", {"Host": "evil.example:8900"})
        check("DNS rebinding（Host 是攻击者域名）GET → 403", st == 403, st)

        st, _ = _req(port, "POST", "/api/vision",
                     {"Content-Type": "text/plain"}, evil)
        check("text/plain 请求体 → 415", st == 415, st)
        st, _ = _req(port, "POST", "/api/vision",
                     {"Content-Type": "application/x-www-form-urlencoded"}, "a=b")
        check("表单请求体 → 415", st == 415, st)

        st, _ = _req(port, "POST", "/api/vision",
                     {**J, "Origin": f"http://127.0.0.1:{port}"}, good)
        check("同源 JSON POST → 200", st == 200, st)
        check("同源 POST 确实写入", vision.exists() and "ok.example" in vision.read_text(encoding="utf-8"))

        st, _ = _req(port, "POST", "/api/vision", J, good)
        check("没有 Origin 的脚本请求（curl）→ 200", st == 200, st)

        st, _ = _req(port, "GET", "/api/vision", {"Host": f"localhost:{port}"})
        check("Host=localhost → 200", st == 200, st)

        st, _ = _req(port, "POST", "/api/vision/test", {"Origin": f"http://127.0.0.1:{port}"})
        check("无请求体的同源 POST（vision/test）不要求 Content-Type", st != 415 and st != 403, st)
    finally:
        srv.shutdown()

    # 纯函数边界
    f = webui.check_request_origin
    check("IPv6 回环 Host 放行", f("GET", {"Host": "[::1]:8900"}) is None)
    check("空 Host 拒绝", f("GET", {"Host": ""}) is not None)
    check("Origin scheme 非 http(s)（file/null）拒绝",
          f("POST", {"Host": "127.0.0.1:1", "Origin": "null", "Content-Length": "0"}) is not None)


main()
print("=" * 60)
if FAILS:
    print(f"❌ {len(FAILS)} 项失败：{FAILS}")
    sys.exit(1)
print("✅ 全部通过")
