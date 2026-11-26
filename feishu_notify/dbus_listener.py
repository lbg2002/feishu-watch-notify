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

    # Group lines into top-level arguments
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

    def _extract_string(idx: int) -> str:
        if idx >= len(args):
            return ""
        arg_type, raw = args[idx]
        if arg_type != "string":
            return ""
        prefix = '   string "'
        if raw.startswith(prefix) and raw.endswith('"'):
            return raw[len(prefix) : -1]
        return raw.strip()

    app_name = _extract_string(0)
    app_icon = _extract_string(2)
    summary = _extract_string(3)
    body = _extract_string(4)

    if not app_name and not summary and not body:
        return None

    return DesktopNotification(
        app_name=app_name,
        app_icon=app_icon,
        summary=summary,
        body=body,
    )


def iter_dbus_notifications(
    proc: subprocess.Popen[str],
) -> Iterator[DesktopNotification]:
    """Yield DesktopNotification objects from a running dbus-monitor stdout stream."""
    if proc.stdout is None:
        return

    current_block: list[str] = []
    in_notify = False
    arg_count = 0

    for raw_line in proc.stdout:
        line = raw_line.rstrip("\r\n")
        if _MSG_HEADER_RE.match(line):
            # Flush previous block if it was a Notify call
            if in_notify and current_block:
                notif = parse_notify_block(current_block)
                if notif is not None:
                    yield notif

            in_notify = (
                line.startswith("method call ")
                and "interface=org.freedesktop.Notifications" in line
                and "member=Notify" in line
            )
            current_block = [line] if in_notify else []
            arg_count = 0
        elif in_notify:
            current_block.append(line)
            if _ARG_START_RE.match(line):
                arg_count += 1
            # Notify has exactly 8 arguments; the 8th (index 7) is `int32 expire_timeout`.
            # Flushing immediately avoids waiting for the next D-Bus message.
            if arg_count >= 8 and line.startswith("   int32 "):
                notif = parse_notify_block(current_block)
                if notif is not None:
                    yield notif
                in_notify = False
                current_block = []
                arg_count = 0

    if in_notify and current_block:
        notif = parse_notify_block(current_block)
        if notif is not None:
            yield notif


def spawn_dbus_monitor() -> subprocess.Popen[str]:
    """Start dbus-monitor watching org.freedesktop.Notifications.Notify."""
    cmd = [
        "dbus-monitor",
        "--session",
        "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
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
