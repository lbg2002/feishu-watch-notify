"""Systemd user service and local notification test helpers."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

from . import APP_ID

SERVICE_NAME = f"{APP_ID}.service"


def _run_systemctl(*args: str) -> tuple[int, str, str]:
    if not shutil.which("systemctl"):
        return 127, "", "系统未找到 systemctl"
    try:
        res = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def get_service_status() -> dict[str, Any]:
    rc_active, out_active, err_active = _run_systemctl("is-active", SERVICE_NAME)
    rc_enabled, out_enabled, _ = _run_systemctl("is-enabled", SERVICE_NAME)

    systemd_available = rc_active != 127 and "Failed to connect to bus" not in err_active
    running = out_active == "active"
    autostart = out_enabled == "enabled"

    return {
        "systemd_available": systemd_available,
        "running": running,
        "state": out_active or ("unknown" if not systemd_available else "inactive"),
        "autostart": autostart,
        "autostart_state": out_enabled or "disabled",
    }


def control_service(action: str) -> tuple[bool, str]:
    if action not in ("start", "stop", "restart", "enable", "disable"):
        return False, f"不支持的操作: {action}"

    if action == "enable":
        rc, _, err = _run_systemctl("enable", "--now", SERVICE_NAME)
    elif action == "disable":
        rc, _, err = _run_systemctl("disable", SERVICE_NAME)
    else:
        rc, _, err = _run_systemctl(action, SERVICE_NAME)

    if rc == 0:
        return True, f"操作 {action} 成功"
    return False, err or f"操作 {action} 失败 (code={rc})"


def send_local_desktop_notification(
    app_name: str = "Antigravity",
    summary: str = "任务已完成（本地端到端测试）",
    body: str = "如果你在飞书和华为 GT4 手表上收到这条消息，说明整条链路已完全打通！",
) -> tuple[bool, str]:
    """Emit a real GNOME desktop notification to test the full D-Bus -> Feishu pipeline."""
    if shutil.which("notify-send"):
        try:
            res = subprocess.run(
                ["notify-send", "-a", app_name, summary, body],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0:
                return True, "已发送本地桌面通知，请留意手表震动"
            return False, res.stderr.strip() or "notify-send 执行失败"
        except Exception as e:
            return False, str(e)

    if shutil.which("gdbus"):
        try:
            res = subprocess.run(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.Notifications",
                    "--object-path",
                    "/org/freedesktop/Notifications",
                    "--method",
                    "org.freedesktop.Notifications.Notify",
                    app_name,
                    "0",
                    "dialog-information",
                    summary,
                    body,
                    "[]",
                    "{}",
                    "5000",
                ],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0:
                return True, "已通过 D-Bus 发送本地测试通知"
            return False, res.stderr.strip() or "gdbus 发送失败"
        except Exception as e:
            return False, str(e)

    return False, "未找到 notify-send 或 gdbus 命令"
