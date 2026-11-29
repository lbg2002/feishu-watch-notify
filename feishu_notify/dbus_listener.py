"""D-Bus notification listener and GNOME Mutter idle time reader."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Iterator

# Matches top-level dbus-monitor message headers (column 0)
_MSG_HEADER_RE = re.compile(
    r"^(method call|signal|method return|error)\s+time="
)

# Matches top-level dbus-monitor arguments (indented by exactly 3 spaces)
_ARG_START_RE = re.compile(
    r"^   (string|uint32|int32|uint64|int64|uint16|int16|byte|boolean|double|"
    r"array|struct|variant|object path|signature)\b"
)

_IDLE_MS_RE = re.compile(r"uint64\s+(\d+)")


@dataclass
class DesktopNotification:
    app_name: str
    summary: str
    body: str
    app_icon: str = ""


def _group_top_level_args(lines: list[str]) -> list[tuple[str, str]]:
    """Group dbus-monitor lines after the header into top-level arguments."""
    args: list[tuple[str, str]] = []
    cur_type: str | None = None
    cur_lines: list[str] = []

    for line in lines[1:]:
        m = _ARG_START_RE.match(line)
        if m:
            if cur_type is not None:
                args.append((cur_type, "\n".join(cur_lines)))
            cur_type = m.group(1)
            cur_lines = [line]
        elif cur_type is not None:
            cur_lines.append(line)

    if cur_type is not None:
        args.append((cur_type, "\n".join(cur_lines)))
    return args


def _unwrap_quoted(raw: str, prefix: str) -> str:
    if raw.startswith(prefix) and raw.endswith('"'):
        return raw[len(prefix) : -1]
    return raw.strip()


def _extract_string(args: list[tuple[str, str]], idx: int) -> str:
    if idx >= len(args):
        return ""
    arg_type, raw = args[idx]
    if arg_type != "string":
        return ""
    return _unwrap_quoted(raw, '   string "')


def parse_notify_block(lines: list[str]) -> DesktopNotification | None:
    """Parse a single org.freedesktop.Notifications.Notify method call block.

    Notify signature:
      0: string app_name
      1: uint32 replaces_id
      2: string app_icon
      3: string summary
      4: string body
      5: array of string actions
      6: dict hints
      7: int32 expire_timeout
    """
    if not lines:
        return None
    header = lines[0]
    if (
        "method call " not in header
        or "interface=org.freedesktop.Notifications" not in header
        or "member=Notify" not in header
    ):
        return None

    args = _group_top_level_args(lines)
    # GNOME 46+ org.gnome.Shell.Notifications relays Notify to GNOME Shell (:1.x) with x-shell-sender
    hints_raw = args[6][1] if len(args) > 6 else ""
    if "destination=:" in header and '"x-shell-sender"' in hints_raw:
        return None
    app_name = _extract_string(args, 0)
    app_icon = _extract_string(args, 2)
    summary = _extract_string(args, 3)
    body = _extract_string(args, 4)

    if not app_name and not summary and not body:
        return None

    return DesktopNotification(
        app_name=app_name,
        app_icon=app_icon,
        summary=summary,
        body=body,
    )


def parse_gtk_add_notification_block(lines: list[str]) -> DesktopNotification | None:
    """Parse an org.gtk.Notifications.AddNotification method call block.

    AddNotification signature:
      0: string app_id (e.g. "org.gnome.Ptyxis")
      1: string notification_id
      2: array of dict_entry { string key: variant value } ("title", "body", "icon")
    """
    if not lines:
        return None
    header = lines[0]
    if (
        "method call " not in header
        or "interface=org.gtk.Notifications" not in header
        or "member=AddNotification" not in header
    ):
        return None

    args = _group_top_level_args(lines)
    app_id = _extract_string(args, 0)
    app_name = app_id.split(".")[-1] if "." in app_id else app_id

    dict_raw = args[2][1] if len(args) > 2 else ""
    fields: dict[str, str] = {}
    cur_key: str | None = None
    cur_val_lines: list[str] = []

    def _flush_entry() -> None:
        nonlocal cur_key, cur_val_lines
        if cur_key in ("title", "body") and cur_val_lines:
            joined = "\n".join(cur_val_lines)
            m_var = re.match(r'^         variant\s+string "([\s\S]*)"$', joined)
            if m_var:
                fields[cur_key] = m_var.group(1)
        cur_key = None
        cur_val_lines = []

    for line in dict_raw.splitlines():
        if line == "      dict entry(":
            _flush_entry()
            cur_val_lines = []
        elif line == "      )":
            _flush_entry()
        elif line.startswith('         string "') and line.endswith('"') and cur_key is None:
            cur_key = line[len('         string "') : -1]
        elif cur_key is not None:
            cur_val_lines.append(line)
    _flush_entry()

    summary = fields.get("title", "")
    body = fields.get("body", "")
    if not app_name and not summary and not body:
        return None

    return DesktopNotification(
        app_name=app_name,
        summary=summary,
        body=body,
    )


def parse_liquid_shell_alert_block(lines: list[str]) -> DesktopNotification | None:
    """Parse an io.github.lbg2002.LiquidShell.Island.AlertReceived signal block.

    AlertReceived signature:
      0: string appName
      1: string title
      2: string body
      3: uint32 serial
    """
    if not lines:
        return None
    header = lines[0]
    if (
        "signal " not in header
        or "interface=io.github.lbg2002.LiquidShell.Island" not in header
        or "member=AlertReceived" not in header
    ):
        return None

    args = _group_top_level_args(lines)
    app_name = _extract_string(args, 0)
    summary = _extract_string(args, 1)
    body = _extract_string(args, 2)

    if not app_name and not summary and not body:
        return None

    return DesktopNotification(
        app_name=app_name,
        summary=summary,
        body=body,
    )


def _classify_header(line: str) -> str | None:
    if (
        line.startswith("method call ")
        and "interface=org.freedesktop.Notifications" in line
        and "member=Notify" in line
    ):
        return "notify"
    if (
        line.startswith("method call ")
        and "interface=org.gtk.Notifications" in line
        and "member=AddNotification" in line
    ):
        return "gtk_add"
    if (
        line.startswith("signal ")
        and "interface=io.github.lbg2002.LiquidShell.Island" in line
        and "member=AlertReceived" in line
    ):
        return "island_alert"
    return None


def _parse_classified_block(msg_kind: str | None, lines: list[str]) -> DesktopNotification | None:
    if msg_kind == "notify":
        return parse_notify_block(lines)
    if msg_kind == "gtk_add":
        return parse_gtk_add_notification_block(lines)
    if msg_kind == "island_alert":
        return parse_liquid_shell_alert_block(lines)
    return None


def iter_dbus_notifications(
    proc: subprocess.Popen[str],
) -> Iterator[DesktopNotification]:
    """Yield DesktopNotification objects from a running dbus-monitor stdout stream."""
    if proc.stdout is None:
        return

    current_block: list[str] = []
    msg_kind: str | None = None
    arg_count = 0

    for raw_line in proc.stdout:
        line = raw_line.rstrip("\r\n")
        if _MSG_HEADER_RE.match(line):
            if msg_kind is not None and current_block:
                notif = _parse_classified_block(msg_kind, current_block)
                if notif is not None:
                    yield notif

            msg_kind = _classify_header(line)
            current_block = [line] if msg_kind is not None else []
            arg_count = 0
        elif msg_kind is not None:
            current_block.append(line)
            if _ARG_START_RE.match(line):
                arg_count += 1
            should_flush = (
                (msg_kind == "notify" and arg_count >= 8 and line.startswith("   int32 "))
                or (msg_kind == "gtk_add" and arg_count >= 3 and line == "   ]")
                or (msg_kind == "island_alert" and arg_count >= 4 and line.startswith("   uint32 "))
            )
            if should_flush:
                notif = _parse_classified_block(msg_kind, current_block)
                if notif is not None:
                    yield notif
                msg_kind = None
                current_block = []
                arg_count = 0

    if msg_kind is not None and current_block:
        notif = _parse_classified_block(msg_kind, current_block)
        if notif is not None:
            yield notif


def spawn_dbus_monitor() -> subprocess.Popen[str]:
    """Start dbus-monitor watching Freedesktop, GTK, and Liquid Shell alert streams."""
    cmd = [
        "dbus-monitor",
        "--session",
        "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
        "type='method_call',interface='org.gtk.Notifications',member='AddNotification'",
        "type='signal',interface='io.github.lbg2002.LiquidShell.Island',member='AlertReceived'",
    ]
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


def get_gnome_idle_seconds() -> float | None:
    """Query GNOME Mutter IdleMonitor over D-Bus (works on GNOME Wayland & X11).

    Returns idle time in seconds, or None if unavailable.
    """
    try:
        res = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.gnome.Mutter.IdleMonitor",
                "--object-path",
                "/org/gnome/Mutter/IdleMonitor/Core",
                "--method",
                "org.gnome.Mutter.IdleMonitor.GetIdletime",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0:
            m = _IDLE_MS_RE.search(res.stdout)
            if m:
                return int(m.group(1)) / 1000.0
    except Exception:
        pass
    return None
