# 飞书手表通知助手 (Feishu Watch Notify)

将 Linux (GNOME 50 / Wayland / X11) 桌面通知实时转发到**飞书自定义机器人**，配合手机端「华为运动健康」通知同步，实现 **Antigravity / ChatGPT / zcode 等任务完成后自动震动提醒华为 GT4 手表**。

- **手表端零开发**：无需在 GT4 上安装任何应用。
- **零第三方 Python 依赖**：仅使用 Python 3 标准库 + Linux 系统自带的 `dbus-monitor` / `gdbus` / `systemctl`。
- **GNOME 桌面图标 + 可视化配置界面**：支持应用白名单/黑名单、关键词过滤、一键捕获真实应用名、离开电脑自动推送（GNOME Mutter IdleMonitor）、夜间勿扰、开机自启开关。

## 快速安装

```bash
chmod +x install.sh uninstall.sh
./install.sh
```

安装完成后：
1. 按下 `Super` 键，在 GNOME 应用列表搜索 **「飞书手表通知助手」** 并点击图标打开配置界面（也可在终端运行 `~/.local/bin/feishu-watch-notify`）。
2. 在飞书群 → **群设置 → 群机器人 → 添加自定义机器人**，复制 Webhook 地址填入界面并点击 **「发送飞书测试消息」**。
3. 在安卓手机打开 **「华为运动健康」App → 设备 → 华为 GT4 → 消息通知 → 开启「飞书」**。
4. 在配置界面的 **「最近捕获的桌面通知」** 中，可实时看到 Antigravity / Chrome / zcode 发出的真实应用名，点击 **「+ 白名单」** 并保存即可。

## 常用运维命令

```bash
# 查看后台监听日志
journalctl --user -u feishu-watch-notify -f

# 手动打开配置界面
~/.local/bin/feishu-watch-notify

# 卸载
./uninstall.sh
```
