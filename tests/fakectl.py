#!/usr/bin/python3
"""测试用的假 mihomo 控制接口：在 unix socket 上模拟 /configs、/proxies、/connections。

前置条件：/usr/bin/python3（标准库即可）；只用于回归测试，配合 CLAUDE_NET_GUARD_SOCK 使用，不碰真实的 Clash。
状态文件是 JSON：{"configs": {...}, "proxies": {...}, "connections": [...]}，每次请求都重新读取，
测试中途改文件即可模拟“运行中关闭 TUN”等场景。收到的 DELETE 请求逐行追加到 --log 文件。

用法：
  claude-net-guard-fakectl --sock /tmp/x/fake.sock --state /tmp/x/state.json --log /tmp/x/deletes.log
  claude-net-guard-fakectl -h
"""

import argparse
import http.server
import json
import os
import socketserver
import sys


class Handler(http.server.BaseHTTPRequestHandler):
    def _reply(self, code, payload=None):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            with open(self.server.state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return self._reply(500, {"message": "bad state file"})
        path = self.path.split("?", 1)[0]
        if path == "/configs":
            return self._reply(200, state.get("configs", {}))
        if path == "/proxies":
            return self._reply(200, {"proxies": state.get("proxies", {})})
        if path == "/connections":
            return self._reply(200, {"connections": state.get("connections", [])})
        return self._reply(404, {"message": "not found"})

    def do_DELETE(self):
        with open(self.server.log_path, "a", encoding="utf-8") as fh:
            fh.write(self.path + "\n")
        self._reply(204)

    def address_string(self):
        return "unix"

    def log_message(self, *_args):
        pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description="测试用假 mihomo 控制接口")
    parser.add_argument("--sock", required=True, help="监听的 unix socket 路径（已存在会先删除）")
    parser.add_argument("--state", required=True, help="状态 JSON 文件路径")
    parser.add_argument("--log", required=True, help="记录 DELETE 请求的文件路径")
    args = parser.parse_args()
    if os.path.lexists(args.sock):
        os.unlink(args.sock)
    server = Server(args.sock, Handler)
    server.state_path, server.log_path = args.state, args.log
    try:
        server.serve_forever()
    finally:
        os.unlink(args.sock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
