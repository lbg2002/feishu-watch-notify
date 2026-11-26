#!/usr/bin/env bash
set -euo pipefail

APP_ID="feishu-watch-notify"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

INSTALL_DIR="${HOME}/.local/share/${APP_ID}"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
SYSTEMD_DIR="${HOME}/.config/systemd/user"

echo "==> 正在安装 飞书手表通知助手 (${APP_ID})..."

# Check basic dependencies
if ! command -v python3 >/dev/null 2>&1; then
  echo "错误：未找到 python3，请先安装 Python 3。" >&2
  exit 1
fi
if ! command -v dbus-monitor >/dev/null 2>&1; then
  echo "警告：未找到 dbus-monitor，请确保系统已安装 dbus 软件包。" >&2
fi

mkdir -p "${INSTALL_DIR}" "${BIN_DIR}" "${APP_DIR}" "${ICON_DIR}" "${SYSTEMD_DIR}"

# Copy package files
rm -rf "${INSTALL_DIR}/feishu_notify"
cp -r "${SRC_DIR}/feishu_notify" "${INSTALL_DIR}/feishu_notify"

# Install icon
cp "${SRC_DIR}/assets/${APP_ID}.svg" "${ICON_DIR}/${APP_ID}.svg"

# Create CLI launchers
cat > "${BIN_DIR}/${APP_ID}" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${INSTALL_DIR}\${PYTHONPATH:+:\${PYTHONPATH}}"
exec python3 -m feishu_notify.gui "\$@"
EOF
chmod +x "${BIN_DIR}/${APP_ID}"

cat > "${BIN_DIR}/${APP_ID}-daemon" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${INSTALL_DIR}\${PYTHONPATH:+:\${PYTHONPATH}}"
exec python3 -m feishu_notify.daemon "\$@"
EOF
chmod +x "${BIN_DIR}/${APP_ID}-daemon"

# Create GNOME Desktop Entry (.desktop)
cat > "${APP_DIR}/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=飞书手表通知助手
Name[en]=Feishu Watch Notify
Comment=将 GNOME 桌面通知转发至飞书与华为 GT4 手表
Exec=${BIN_DIR}/${APP_ID}
Icon=${APP_ID}
Terminal=false
Categories=Utility;Network;
Keywords=feishu;lark;watch;gt4;notify;notification;飞书;手表;通知;
StartupNotify=true
EOF

# Create systemd user service
cat > "${SYSTEMD_DIR}/${APP_ID}.service" <<EOF
[Unit]
Description=Feishu Watch Notify - Forward GNOME notifications to Feishu / Huawei GT4
After=graphical-session.target dbus.service
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=${BIN_DIR}/${APP_ID}-daemon
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target default.target
EOF

# Refresh desktop & icon cache if tools exist
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

# Reload systemd user daemon and start service if systemd user bus is active
if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
  systemctl --user daemon-reload
  systemctl --user enable --now "${APP_ID}.service"
  echo "==> 后台监听服务已启动并设置为开机自启！"
else
  echo "==> 提示：当前环境未连接到 systemd 用户会话，安装完成后可在桌面中手动启用自启。"
fi

echo ""
echo "✅ 安装完成！"
echo "   1. 在 GNOME 应用菜单中搜索「飞书手表通知助手」点击图标即可打开可视化配置界面"
echo "   2. 或在终端直接运行：${BIN_DIR}/${APP_ID}"
