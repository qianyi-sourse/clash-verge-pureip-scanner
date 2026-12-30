#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通知与告警模块：Windows 桌面通知 + 多平台 Webhook 自动适配推送。"""

import json
import os
import subprocess
import urllib.parse
import urllib.request


def send_windows_toast(title: str, message: str) -> bool:
    """零第三方依赖发送 Windows 系统通知气泡（后台非阻塞）。"""
    if os.name != "nt":
        return False
    try:
        t_esc = str(title).replace("'", "''")[:120]
        m_esc = str(message).replace("'", "''")[:240]
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; "
            f"$n.ShowBalloonTip(5000, '{t_esc}', '{m_esc}', [System.Windows.Forms.ToolTipIcon]::Info); "
            "Start-Sleep -Seconds 6; $n.Dispose()"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        return True
    except Exception:
        return False


def send_webhook_notification(webhook_url: str, title: str, message: str, is_alert: bool = False) -> tuple:
    """自动识别飞书 / 企微 / 钉钉 / Bark / Telegram / 通用 JSON Webhook 并推送结果。"""
    url = (webhook_url or "").strip()
    if not url:
        return False, "未配置 Webhook"
    prefix = "⚠️ [告警] " if is_alert else "✅ "
    full_text = f"{prefix}{title}\n{message}"
    low = url.lower()
    try:
        if "api.day.app" in low or "/bark/" in low:
            q_title = urllib.parse.quote(prefix + title, safe="")
            q_msg = urllib.parse.quote(message, safe="")
            sep = "" if url.endswith("/") else "/"
            req = urllib.request.Request(f"{url}{sep}{q_title}/{q_msg}", method="GET")
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                return 200 <= resp.status < 300, f"HTTP {resp.status}"
        if "open.feishu.cn" in low or "larksuite.com" in low:
            payload = {"msg_type": "text", "content": {"text": full_text}}
        elif "qyapi.weixin.qq.com" in low or "oapi.dingtalk.com" in low:
            payload = {"msgtype": "text", "text": {"content": full_text}}
        elif "api.telegram.org" in low:
            payload = {"text": full_text}
        else:
            payload = {"title": prefix + title, "message": message, "is_alert": is_alert}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)[:120]


def send_scan_notification(title: str, message: str, settings: dict = None, is_alert: bool = False) -> dict:
    """按配置触发 Windows 通知与 Webhook 推送。"""
    cfg = settings if isinstance(settings, dict) else {}
    out = {"toast": False, "webhook": False, "webhook_detail": ""}
    if cfg.get("toast_notify", False):
        out["toast"] = send_windows_toast(title, message)
    wh = (cfg.get("webhook_url") or "").strip()
    if wh:
        ok, detail = send_webhook_notification(wh, title, message, is_alert=is_alert)
        out["webhook"] = ok
        out["webhook_detail"] = detail
    return out
