"""Configuration and notification history persistence (XDG-compliant)."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from . import APP_ID

DEFAULT_CONFIG: dict[str, Any] = {
    "webhook_url": "",
    "secret": "",
    "enabled": True,
    # filter_mode:
    #   "whitelist_or"  -> 命中应用白名单 OR 命中关键词即推送
    #   "whitelist_and" -> 命中应用白名单 AND 命中关键词才推送（关键词为空时仅看白名单）
    #   "blacklist"     -> 转发除黑名单以外的所有通知
    "filter_mode": "whitelist_or",
    "app_whitelist": [
        "Antigravity",
        "Google Chrome",
        "Chromium",
        "Firefox",
        "Code",
        "Cursor",
        "zcode",
        "Ptyxis",
        "gnome-terminal-server",
    ],
    "app_blacklist": [
        "飞书",
        "Feishu",
        "Lark",
        "feishu-watch-notify",
        "Spotify",
    ],
    "keywords": [
        "ChatGPT",
        "Antigravity",
        "Claude",
        "zcode",
        "完成",
        "已完成",
        "finished",
        "completed",
        "done",
        "等待",
    ],
    "idle_only": False,
    "idle_seconds": 30,
    "dedup_seconds": 10,
    "quiet_hours_enabled": False,
    "quiet_start": "23:00",
    "quiet_end": "08:00",
    "message_prefix": "⌚ [电脑通知]",
    "include_body": True,
    "max_body_length": 200,
}

MAX_HISTORY = 50


def get_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    path = root / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base) if base else Path.home() / ".local" / "state"
    path = root / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def get_history_path() -> Path:
    return get_state_dir() / "history.json"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_config() -> dict[str, Any]:
    """Load config merged with defaults."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    path = get_config_path()
    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                cfg.update(user_cfg)
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate, normalize, and atomically save config."""
    merged = copy.deepcopy(DEFAULT_CONFIG)
    merged.update(cfg)

    # Normalize list fields
    for key in ("app_whitelist", "app_blacklist", "keywords"):
        val = merged.get(key, [])
        if isinstance(val, str):
            val = [x.strip() for x in val.splitlines() if x.strip()]
        elif isinstance(val, list):
            val = [str(x).strip() for x in val if str(x).strip()]
        else:
            val = []
        # Deduplicate preserving order
        seen: set[str] = set()
        deduped = []
        for item in val:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        merged[key] = deduped

    merged["webhook_url"] = str(merged.get("webhook_url", "")).strip()
    merged["secret"] = str(merged.get("secret", "")).strip()
    merged["enabled"] = bool(merged.get("enabled", True))
    if merged.get("filter_mode") not in ("whitelist_or", "whitelist_and", "blacklist"):
        merged["filter_mode"] = "whitelist_or"
    merged["idle_only"] = bool(merged.get("idle_only", False))
    merged["idle_seconds"] = max(1, int(merged.get("idle_seconds", 30)))
    merged["dedup_seconds"] = max(0, int(merged.get("dedup_seconds", 10)))
    merged["quiet_hours_enabled"] = bool(merged.get("quiet_hours_enabled", False))
    merged["quiet_start"] = str(merged.get("quiet_start", "23:00")).strip() or "23:00"
    merged["quiet_end"] = str(merged.get("quiet_end", "08:00")).strip() or "08:00"
    merged["message_prefix"] = str(merged.get("message_prefix", "⌚ [电脑通知]"))
    merged["include_body"] = bool(merged.get("include_body", True))
    merged["max_body_length"] = max(20, min(2000, int(merged.get("max_body_length", 200))))

    _atomic_write_json(get_config_path(), merged)
    return merged


def load_history() -> list[dict[str, Any]]:
    path = get_history_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def append_history(entry: dict[str, Any]) -> None:
    history = load_history()
    entry_with_ts = {
        "timestamp": entry.get("timestamp", time.time()),
        "app_name": entry.get("app_name", ""),
        "summary": entry.get("summary", ""),
        "body": entry.get("body", ""),
        "status": entry.get("status", "unknown"),
        "reason": entry.get("reason", ""),
    }
    history.insert(0, entry_with_ts)
    history = history[:MAX_HISTORY]
    try:
        _atomic_write_json(get_history_path(), history)
    except OSError:
        pass


def clear_history() -> None:
    try:
        _atomic_write_json(get_history_path(), [])
    except OSError:
        pass
