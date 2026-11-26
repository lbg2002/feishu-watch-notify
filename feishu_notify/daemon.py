"""Background daemon that monitors GNOME desktop notifications and forwards to Feishu."""

from __future__ import annotations

import datetime
import logging
import signal
import sys
import time
from typing import Any

from .config import append_history, get_config_path, load_config
from .dbus_listener import (
    DesktopNotification,
    get_gnome_idle_seconds,
    iter_dbus_notifications,
    spawn_dbus_monitor,
)
from .feishu import format_notification_text, send_feishu_text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("feishu-watch-notify")


def _parse_hhmm(value: str) -> int | None:
    try:
        parts = value.strip().split(":")
        if len(parts) != 2:
            return None
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        pass
    return None


def is_in_quiet_hours(
    cfg: dict[str, Any],
    now: datetime.datetime | None = None,
) -> bool:
    if not cfg.get("quiet_hours_enabled", False):
        return False
    start_m = _parse_hhmm(str(cfg.get("quiet_start", "23:00")))
    end_m = _parse_hhmm(str(cfg.get("quiet_end", "08:00")))
    if start_m is None or end_m is None or start_m == end_m:
        return False

    cur = now or datetime.datetime.now()
    cur_m = cur.hour * 60 + cur.minute
    if start_m < end_m:
        return start_m <= cur_m < end_m
    # Spans midnight (e.g. 23:00 -> 08:00)
    return cur_m >= start_m or cur_m < end_m


def _matches_any(target: str, patterns: list[str]) -> bool:
    t = target.lower()
    for pat in patterns:
        p = pat.strip().lower()
        if p and p in t:
            return True
    return False


def evaluate_notification(
    notif: DesktopNotification,
    cfg: dict[str, Any],
) -> tuple[bool, str]:
    """Decide whether a notification matches the user's filter rules.

    Returns (should_send, reason).
    """
    if not cfg.get("enabled", True):
        return False, "推送总开关已关闭"

    app_name = notif.app_name or ""
    full_text = f"{notif.app_name}\n{notif.summary}\n{notif.body}"

    blacklist = cfg.get("app_blacklist", [])
    if app_name and _matches_any(app_name, blacklist):
        return False, f"命中应用黑名单 ({app_name})"

    mode = cfg.get("filter_mode", "whitelist_or")
    if mode == "blacklist":
        return True, "黑名单模式放行"

    whitelist = cfg.get("app_whitelist", [])
    keywords = cfg.get("keywords", [])

    app_hit = bool(app_name) and _matches_any(app_name, whitelist)
    kw_hit = _matches_any(full_text, keywords) if keywords else False

    if mode == "whitelist_and":
        if not app_hit:
            return False, f"应用不在白名单 ({app_name or '未知应用'})"
        if keywords and not kw_hit:
            return False, "应用命中白名单，但未命中关键词"
        return True, "命中应用白名单且匹配关键词"

    # Default: whitelist_or
    if app_hit:
        return True, f"命中应用白名单 ({app_name})"
    if kw_hit:
        return True, "命中关键词规则"
    return False, f"未命中白名单或关键词 ({app_name or '未知应用'})"


class NotificationDaemon:
    def __init__(self) -> None:
        self._running = True
        self._proc = None
        self._cfg: dict[str, Any] = load_config()
        self._cfg_mtime: float = self._get_cfg_mtime()
        self._recent_sent: dict[tuple[str, str, str], float] = {}

    @staticmethod
    def _get_cfg_mtime() -> float:
        p = get_config_path()
        try:
            return p.stat().st_mtime if p.exists() else 0.0
        except OSError:
            return 0.0

    def _reload_config_if_needed(self) -> dict[str, Any]:
        mtime = self._get_cfg_mtime()
        if mtime != self._cfg_mtime:
            self._cfg = load_config()
            self._cfg_mtime = mtime
            logger.info("检测到配置更新，已热加载新配置")
        return self._cfg

    def _is_duplicate(self, notif: DesktopNotification, dedup_seconds: int) -> bool:
        if dedup_seconds <= 0:
            return False
        now = time.monotonic()
        key = (notif.app_name, notif.summary, notif.body)
        # Clean up stale entries
        stale = [k for k, ts in self._recent_sent.items() if now - ts > max(dedup_seconds, 60)]
        for k in stale:
            self._recent_sent.pop(k, None)

        last_ts = self._recent_sent.get(key)
        if last_ts is not None and (now - last_ts) < dedup_seconds:
            return True
        self._recent_sent[key] = now
        return False

    def handle_notification(self, notif: DesktopNotification) -> None:
        cfg = self._reload_config_if_needed()
        matched, reason = evaluate_notification(notif, cfg)

        if not matched:
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "filtered",
                    "reason": reason,
                }
            )
            return

        if is_in_quiet_hours(cfg):
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "quiet_skipped",
                    "reason": f"处于勿扰时段 ({cfg.get('quiet_start')}-{cfg.get('quiet_end')})",
                }
            )
            return

        if cfg.get("idle_only", False):
            threshold = float(cfg.get("idle_seconds", 30))
            idle_sec = get_gnome_idle_seconds()
            if idle_sec is not None and idle_sec < threshold:
                append_history(
                    {
                        "app_name": notif.app_name,
                        "summary": notif.summary,
                        "body": notif.body,
                        "status": "idle_skipped",
                        "reason": f"电脑活跃中 (空闲 {idle_sec:.0f}s < {threshold:.0f}s)",
                    }
                )
                return

        dedup_sec = int(cfg.get("dedup_seconds", 10))
        if self._is_duplicate(notif, dedup_sec):
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "dedup_skipped",
                    "reason": f"{dedup_sec} 秒内重复通知已跳过",
                }
            )
            return

        webhook_url = str(cfg.get("webhook_url", "")).strip()
        if not webhook_url:
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "error",
                    "reason": "未配置飞书 Webhook 地址",
                }
            )
            return

        text = format_notification_text(
            app_name=notif.app_name,
            summary=notif.summary,
            body=notif.body,
            prefix=str(cfg.get("message_prefix", "⌚ [电脑通知]")),
            include_body=bool(cfg.get("include_body", True)),
            max_body_length=int(cfg.get("max_body_length", 200)),
        )
        ok, msg = send_feishu_text(
            webhook_url=webhook_url,
            text=text,
            secret=str(cfg.get("secret", "")),
        )
        if ok:
            logger.info("已转发通知至飞书: [%s] %s", notif.app_name, notif.summary)
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "sent",
                    "reason": reason,
                }
            )
        else:
            logger.warning("飞书推送失败: %s", msg)
            append_history(
                {
                    "app_name": notif.app_name,
                    "summary": notif.summary,
                    "body": notif.body,
                    "status": "error",
                    "reason": msg,
                }
            )

    def stop(self, *_args: Any) -> None:
        self._running = False
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def run(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)
        logger.info("飞书手表通知助手后台服务已启动，正在监听 GNOME 桌面通知...")

        while self._running:
            try:
                self._proc = spawn_dbus_monitor()
                for notif in iter_dbus_notifications(self._proc):
                    if not self._running:
                        break
                    self.handle_notification(notif)
                self._proc.wait(timeout=3)
            except FileNotFoundError:
                logger.error("未找到 dbus-monitor 命令，请确认系统已安装 dbus")
                time.sleep(10)
            except Exception as e:
                logger.error("监听循环异常: %s", e)
            finally:
                if self._proc is not None and self._proc.poll() is None:
                    try:
                        self._proc.terminate()
                    except Exception:
                        pass
                self._proc = None

            if self._running:
                logger.info("D-Bus 监听断开，3 秒后重连...")
                time.sleep(3)

        logger.info("后台服务已停止")


def main() -> None:
    daemon = NotificationDaemon()
    daemon.run()


if __name__ == "__main__":
    main()
