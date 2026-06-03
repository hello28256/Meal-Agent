#!/usr/bin/env python3
"""Mock WeChat code2session 端点 (阶段 3 E2E 用)。

按 js_code 参数决定返回哪个 (openid, unionid) 对, 让 e2e 跑出
两个独立用户 A / B, 用以验证多租户鉴权与按用户隔离的 RabbitMQ 队列。

约定 code 命名:
    code_A_e2e   -> openid_A_e2e, unionid_A_e2e
    code_B_e2e   -> openid_B_e2e, unionid_B_e2e

未识别的 code 返回 errcode=40029 (与微信真接口一致)。
"""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

USERS: dict[str, dict[str, str]] = {
    "code_A_e2e": {
        "openid": "openid_A_e2e",
        "unionid": "union_A_e2e",
        "nickname": "Alice_E2E",
    },
    "code_B_e2e": {
        "openid": "openid_B_e2e",
        "unionid": "union_B_e2e",
        "nickname": "Bob_E2E",
    },
}


class MockWechatHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/sns/jscode2session":
            self._write(404, {"errcode": -1, "errmsg": "not found"})
            return
        params = parse_qs(parsed.query)
        code = (params.get("js_code") or [""])[0]
        if code in USERS:
            u = USERS[code]
            payload = {
                "openid": u["openid"],
                "unionid": u["unionid"],
                "session_key": "mock_session_" + code,
                "errcode": 0,
                "errmsg": "ok",
            }
            self._write(200, payload)
        else:
            self._write(200, {"errcode": 40029, "errmsg": "invalid code (mock)"})

    def _write(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A003
        sys.stderr.write("[mock-wechat] " + (fmt % args) + "\n")


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 19090
    server = HTTPServer(("127.0.0.1", port), MockWechatHandler)
    sys.stderr.write(f"[mock-wechat] listening on 127.0.0.1:{port}\n")
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
