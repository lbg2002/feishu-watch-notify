"""Unit and integration tests for feishu-watch-notify."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from feishu_notify.config import DEFAULT_CONFIG, load_config, save_config
from feishu_notify.daemon import evaluate_notification, is_in_quiet_hours
from feishu_notify.dbus_listener import (
    DesktopNotification,
    iter_dbus_notifications,
    parse_gtk_add_notification_block,
    parse_liquid_shell_alert_block,
    parse_notify_block,
    spawn_dbus_monitor,
)
from feishu_notify.feishu import format_notification_text, gen_feishu_sign
from feishu_notify.gui import create_server


class TestDbusParser(unittest.TestCase):
    def test_parse_multiline_and_quotes(self) -> None:
        lines = [
            "method call time=1795691222.816780 sender=:1.1 -> destination=org.freedesktop.Notifications serial=3 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify",
            '   string "Antigravity"',
            "   uint32 0",
            '   string "dialog-information"',
            '   string "任务已完成 "Build""',
            '   string "第一行',
            '第二行 🚀 完成"',
            "   array [",
            "   ]",
            "   array [",
            "      dict entry(",
            '         string "urgency"',
            "         variant             byte 1",
            "      )",
            "   ]",
            "   int32 5000",
        ]
        notif = parse_notify_block(lines)
        self.assertIsNotNone(notif)
        assert notif is not None
        self.assertEqual(notif.app_name, "Antigravity")
        self.assertEqual(notif.summary, '任务已完成 "Build"')
        self.assertEqual(notif.body, "第一行\n第二行 🚀 完成")

    def test_skip_gnome_internal_proxy_relay(self) -> None:
        relay_lines = [
            "method call time=1795915913.831681 sender=:1.11 -> destination=:1.1 serial=18 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify",
            '   string "Antigravity"',
            "   uint32 0",
            '   string ""',
            '   string "任务完成"',
            '   string "编译通过"',
            "   array [",
            "   ]",
            "   array [",
            "      dict entry(",
            '         string "x-shell-sender"',
            '         variant             string ":1.5"',
            "      )",
            "   ]",
            "   int32 5000",
        ]
        self.assertIsNone(parse_notify_block(relay_lines))

    def test_live_dbus_session_capture(self) -> None:
        """End-to-end test using a real dbus-run-session and dbus-monitor."""
        script = r"""
import subprocess, threading, time
from feishu_notify.dbus_listener import spawn_dbus_monitor, iter_dbus_notifications

proc = spawn_dbus_monitor()
results = []

def reader():
    for n in iter_dbus_notifications(proc):
        results.append((n.app_name, n.summary, n.body))
        break

t = threading.Thread(target=reader, daemon=True)
t.start()
time.sleep(0.4)
subprocess.run([
    "gdbus", "call", "--session",
    "--dest", "org.freedesktop.Notifications",
    "--object-path", "/org/freedesktop/Notifications",
    "--method", "org.freedesktop.Notifications.Notify",
    "zcode", "0", "", "代码生成完成", "已修改 3 个文件\n请查收", "[]", "{}", "5000"
], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
t.join(timeout=3.0)
proc.terminate()
assert len(results) == 1, f"Expected 1 notification, got {results}"
assert results[0][0] == "zcode", results
assert results[0][1] == "代码生成完成", results
assert "已修改 3 个文件" in results[0][2] and "请查收" in results[0][2], results
print("LIVE_DBUS_OK")
"""
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        res = subprocess.run(
            ["dbus-run-session", "--", "python3", "-c", script],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stderr: {res.stderr}\nstdout: {res.stdout}")
        self.assertIn("LIVE_DBUS_OK", res.stdout)

    def test_parse_gtk_and_liquid_shell_alert_blocks(self) -> None:
        gtk_lines = [
            "method call time=1795915665.282124 sender=:1.1 -> destination=org.gtk.Notifications serial=3 path=/org/gtk/Notifications; interface=org.gtk.Notifications; member=AddNotification",
            '   string "org.gnome.Ptyxis"',
            '   string "task-1"',
            "   array [",
            "      dict entry(",
            '         string "title"',
            '         variant             string "编译完成"',
            "      )",
            "      dict entry(",
            '         string "body"',
            '         variant             string "第一行',
            '第二行"',
            "      )",
            "   ]",
        ]
        n1 = parse_gtk_add_notification_block(gtk_lines)
        self.assertIsNotNone(n1)
        assert n1 is not None
        self.assertEqual(n1.app_name, "Ptyxis")
        self.assertEqual(n1.summary, "编译完成")
        self.assertEqual(n1.body, "第一行\n第二行")

        ls_lines = [
            "signal time=1795915700.100000 sender=:1.5 -> destination=(null destination) serial=12 path=/io/github/lbg2002/LiquidShell/Island; interface=io.github.lbg2002.LiquidShell.Island; member=AlertReceived",
            '   string "Antigravity"',
            '   string "Agent 等待确认"',
            '   string "请审批执行"',
            "   uint32 1",
        ]
        n2 = parse_liquid_shell_alert_block(ls_lines)
        self.assertIsNotNone(n2)
        assert n2 is not None
        self.assertEqual(n2.app_name, "Antigravity")
        self.assertEqual(n2.summary, "Agent 等待确认")
        self.assertEqual(n2.body, "请审批执行")

    def test_live_gtk_and_liquid_shell_signals(self) -> None:
        script = r"""
import subprocess, threading, time
from feishu_notify.dbus_listener import spawn_dbus_monitor, iter_dbus_notifications

proc = spawn_dbus_monitor()
results = []

def reader():
    for n in iter_dbus_notifications(proc):
        results.append((n.app_name, n.summary, n.body))
        if len(results) >= 2:
            break

t = threading.Thread(target=reader, daemon=True)
t.start()
time.sleep(0.4)
subprocess.run([
    "gdbus", "call", "--session",
    "--dest", "org.gtk.Notifications",
    "--object-path", "/org/gtk/Notifications",
    "--method", "org.gtk.Notifications.AddNotification",
    "org.gnome.Ptyxis", "n1", '{"title": <"构建完成">, "body": <"全部通过">}'
], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
subprocess.run([
    "gdbus", "emit", "--session",
    "--object-path", "/io/github/lbg2002/LiquidShell/Island",
    "--signal", "io.github.lbg2002.LiquidShell.Island.AlertReceived",
    "LiquidAlertApp", "下载完毕", "镜像校验通过", "uint32 7"
], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
t.join(timeout=4.0)
proc.terminate()
assert len(results) == 2, results
assert results[0] == ("Ptyxis", "构建完成", "全部通过"), results
assert results[1] == ("LiquidAlertApp", "下载完毕", "镜像校验通过"), results
print("GTK_AND_ALERT_DBUS_OK")
"""
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        res = subprocess.run(
            ["dbus-run-session", "--", "python3", "-c", script],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stderr: {res.stderr}\nstdout: {res.stdout}")
        self.assertIn("GTK_AND_ALERT_DBUS_OK", res.stdout)


class TestFilterAndQuietHours(unittest.TestCase):
    def test_blacklist_blocks_feishu_loop(self) -> None:
        cfg = dict(DEFAULT_CONFIG)
        notif = DesktopNotification("飞书", "⌚ [电脑通知]", "Antigravity 完成")
        ok, reason = evaluate_notification(notif, cfg)
        self.assertFalse(ok)
        self.assertIn("黑名单", reason)

    def test_whitelist_or(self) -> None:
        cfg = dict(DEFAULT_CONFIG)
        cfg["filter_mode"] = "whitelist_or"
        ok1, _ = evaluate_notification(DesktopNotification("Antigravity", "Hi", ""), cfg)
        self.assertTrue(ok1)
        ok2, _ = evaluate_notification(DesktopNotification("UnknownApp", "ChatGPT 回复完成", ""), cfg)
        self.assertTrue(ok2)
        ok3, _ = evaluate_notification(DesktopNotification("UnknownApp", "无关系统提示", "电量低"), cfg)
        self.assertFalse(ok3)

    def test_whitelist_and(self) -> None:
        cfg = dict(DEFAULT_CONFIG)
        cfg["filter_mode"] = "whitelist_and"
        cfg["app_whitelist"] = ["Google Chrome"]
        cfg["keywords"] = ["ChatGPT"]
        ok1, _ = evaluate_notification(DesktopNotification("Google Chrome", "ChatGPT", "Done"), cfg)
        self.assertTrue(ok1)
        ok2, _ = evaluate_notification(DesktopNotification("Google Chrome", "YouTube", "New video"), cfg)
        self.assertFalse(ok2)

    def test_quiet_hours_wrap_midnight(self) -> None:
        cfg = {"quiet_hours_enabled": True, "quiet_start": "23:00", "quiet_end": "08:00"}
        self.assertTrue(is_in_quiet_hours(cfg, datetime.datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(is_in_quiet_hours(cfg, datetime.datetime(2026, 1, 1, 7, 59)))
        self.assertFalse(is_in_quiet_hours(cfg, datetime.datetime(2026, 1, 1, 8, 0)))
        self.assertFalse(is_in_quiet_hours(cfg, datetime.datetime(2026, 1, 1, 14, 0)))


class TestFeishuAndGuiApi(unittest.TestCase):
    def test_sign_and_format(self) -> None:
        sig = gen_feishu_sign("1700000000", "test-secret")
        self.assertTrue(len(sig) > 20)
        txt = format_notification_text("Antigravity", "任务完成", "全部测试通过")
        self.assertIn("【Antigravity】", txt)
        self.assertIn("任务完成", txt)
        self.assertIn("全部测试通过", txt)

    def test_gui_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_cfg = os.environ.get("XDG_CONFIG_HOME")
            old_state = os.environ.get("XDG_STATE_HOME")
            os.environ["XDG_CONFIG_HOME"] = tmp
            os.environ["XDG_STATE_HOME"] = tmp
            try:
                server = create_server("127.0.0.1", 0)
                port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    base = f"http://127.0.0.1:{port}"
                    # HTML page
                    with urllib.request.urlopen(f"{base}/") as r:
                        self.assertEqual(r.status, 200)
                        self.assertIn("飞书手表通知助手", r.read().decode("utf-8"))

                    # POST config
                    payload = json.dumps({"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/demo", "idle_seconds": 45}).encode("utf-8")
                    req = urllib.request.Request(f"{base}/api/config", data=payload, headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(req) as r:
                        res = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(res["ok"])

                    # GET config
                    with urllib.request.urlopen(f"{base}/api/config") as r:
                        cfg = json.loads(r.read().decode("utf-8"))
                        self.assertEqual(cfg["idle_seconds"], 45)
                        self.assertTrue(cfg["webhook_url"].endswith("/demo"))
                finally:
                    server.shutdown()
                    server.server_close()
            finally:
                if old_cfg is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old_cfg
                if old_state is None:
                    os.environ.pop("XDG_STATE_HOME", None)
                else:
                    os.environ["XDG_STATE_HOME"] = old_state


if __name__ == "__main__":
    unittest.main()
