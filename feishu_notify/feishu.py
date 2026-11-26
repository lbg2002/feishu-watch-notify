"""Feishu (Lark) custom bot webhook client with optional HMAC-SHA256 signing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from typing import Any


def gen_feishu_sign(timestamp: str, secret: str) -> str:
    """Generate Feishu custom bot webhook signature.

    Per Feishu Open Platform docs:
    string_to_sign = f"{timestamp}\\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    """
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def format_notification_text(
    app_name: str,
    summary: str,
    body: str,
    prefix: str = "⌚ [电脑通知]",
    include_body: bool = True,
    max_body_length: int = 200,
) -> str:
    """Format a concise text message optimized for smartwatch display."""
    header_parts = []
    if prefix:
        header_parts.append(prefix.strip())
    if app_name:
        header_parts.append(f"【{app_name}】")
    header = " ".join(header_parts)

    lines = []
    if header:
        lines.append(header)
    if summary:
        lines.append(summary.strip())
    if include_body and body:
        clean_body = body.strip()
        if len(clean_body) > max_body_length:
            clean_body = clean_body[:max_body_length].rstrip() + "..."
        if clean_body and clean_body != summary.strip():
            lines.append(clean_body)

    return "\n".join(lines) if lines else "收到一条新的桌面通知"


def send_feishu_text(
    webhook_url: str,
    text: str,
    secret: str = "",
    timeout: float = 8.0,
) -> tuple[bool, str]:
    """Send a plain text message to Feishu custom bot webhook.

    Plain text is preferred over interactive cards so Huawei GT4 displays the
    actual notification text instead of '[卡片消息]'.
    """
    url = webhook_url.strip()
    if not url:
        return False, "未配置飞书 Webhook 地址"
    if not (url.startswith("https://") or url.startswith("http://")):
        return False, "Webhook 地址格式无效，必须以 https:// 开头"

    payload: dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": text},
    }

    if secret.strip():
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = gen_feishu_sign(ts, secret.strip())

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                res = json.loads(raw)
            except json.JSONDecodeError:
                return resp.status == 200, f"HTTP {resp.status}: {raw[:120]}"

            # Feishu v2 API returns {"code": 0, "msg": "success"} or {"StatusCode": 0}
            code = res.get("code", res.get("StatusCode", 0))
            if code == 0:
                return True, "发送成功"
            msg = res.get("msg", res.get("StatusMessage", raw))
            return False, f"飞书返回错误 (code={code}): {msg}"
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return False, f"HTTP 错误 {e.code}: {err_body or e.reason}"
    except urllib.error.URLError as e:
        return False, f"网络请求失败: {e.reason}"
    except Exception as e:
        return False, f"发送异常: {e}"
