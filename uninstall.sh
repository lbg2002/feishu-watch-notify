#!/usr/bin/env bash
set -euo pipefail

APP_ID="feishu-watch-notify"

echo "==> 正在卸载 飞书手表通知助手 (${APP_ID})..."

if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
  systemctl --user disable --now "${APP_ID}.service" >/dev/null 2>&1 || true
fi

rm -f "${HOME}/.config/systemd/user/${APP_ID}.service"
rm -f "${HOME}/.local/share/applications/${APP_ID}.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
rm -f "${HOME}/.local/bin/${APP_ID}"
rm -f "${HOME}/.local/bin/${APP_ID}-daemon"
rm -rf "${HOME}/.local/share/${APP_ID}"

if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
  systemctl --user daemon-reload || true
fi

echo "✅ 已卸载完成（你的配置文件仍保留在 ~/.config/${APP_ID}，如需彻底清理可手动删除）。"
