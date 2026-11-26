"""Localhost-only visual configuration UI server and desktop app launcher."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import clear_history, load_config, load_history, save_config
from .feishu import format_notification_text, send_feishu_text
from .service_ctl import (
    control_service,
    get_service_status,
    send_local_desktop_notification,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18923
UI_HTML_PATH = Path(__file__).parent / "web_ui.html"


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _open_as_app_window(url: str) -> None:
    """Open URL in standalone Chrome/Edge/Chromium app window if available, else xdg-open."""
    for browser in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
        "brave-browser",
    ):
        exe = shutil.which(browser)
        if exe:
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=980,820"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            except OSError:
                pass

    if shutil.which("xdg-open"):
        try:
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
        except OSError:
            pass

    webbrowser.open(url)


class ConfigUIHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal quiet unless debugging
        if os.environ.get("FEISHU_NOTIFY_DEBUG"):
            super().log_message(format, *args)

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 1024 * 1024))
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            html = UI_HTML_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/api/config":
            self._send_json(load_config())
            return

        if self.path == "/api/history":
            self._send_json(load_history())
            return

        if self.path == "/api/service/status":
            self._send_json(get_service_status())
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        body = self._read_json_body()

        if self.path == "/api/config":
            try:
                saved = save_config(body)
                self._send_json({"ok": True, "config": saved})
            except Exception as e:
                self._send_json({"ok": False, "message": str(e)}, HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/test-feishu":
            webhook_url = str(body.get("webhook_url", "")).strip()
            secret = str(body.get("secret", "")).strip()
            prefix = str(body.get("message_prefix", "⌚ [电脑通知]"))
            text = format_notification_text(
                app_name="飞书手表通知助手",
                summary="测试推送成功 🎉",
                body="如果华为 GT4 手表震动并显示此消息，说明手机与手表通道已就绪！",
                prefix=prefix,
            )
            ok, msg = send_feishu_text(webhook_url, text, secret)
            self._send_json({"ok": ok, "message": msg})
            return

        if self.path == "/api/test-local":
            ok, msg = send_local_desktop_notification()
            self._send_json({"ok": ok, "message": msg})
            return

        if self.path == "/api/service/control":
            action = str(body.get("action", ""))
            ok, msg = control_service(action)
            self._send_json({"ok": ok, "message": msg})
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        if self.path == "/api/history":
            clear_history()
            self._send_json({"ok": True})
            return
        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), ConfigUIHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="飞书手表通知助手可视化配置界面")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="仅启动配置服务，不自动打开窗口")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"

    # If already running, just open the window and exit cleanly
    if _is_port_open(args.host, args.port):
        if not args.no_browser:
            _open_as_app_window(url)
        return

    server = create_server(args.host, args.port)
    print(f"飞书手表通知助手配置界面已启动: {url}", flush=True)

    if not args.no_browser:
        threading.Timer(0.3, _open_as_app_window, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
