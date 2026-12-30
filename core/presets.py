#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多场景一键预设分流模板模块（零第三方依赖）。"""

RULE_PRESETS = {
    "balanced": {
        "id": "balanced",
        "name": "均衡全能（默认）",
        "desc": "保留内置 AI / 流媒体 / Telegram / 国内直连规则，无额外覆盖域名",
        "enable_ipv6": False,
        "enable_tun": False,
        "custom_ai_domains": [],
        "custom_direct_domains": [],
        "custom_proxy_domains": [],
    },
    "ai_dev": {
        "id": "ai_dev",
        "name": "AI 开发专用",
        "desc": "追加 Cursor / Perplexity / GitHub Copilot / HuggingFace / Groq 等开发与 AI 域名走 AI 组",
        "enable_ipv6": False,
        "enable_tun": False,
        "custom_ai_domains": [
            "perplexity.ai",
            "cursor.sh",
            "cursor.com",
            "huggingface.co",
            "githubcopilot.com",
            "v0.dev",
            "groq.com",
            "mistral.ai",
            "openrouter.ai",
        ],
        "custom_direct_domains": [],
        "custom_proxy_domains": [
            "vercel.com",
            "npmjs.org",
            "pypi.org",
        ],
    },
    "streaming": {
        "id": "streaming",
        "name": "流媒体影音优先",
        "desc": "强化 Netflix / Max / Hulu / Prime Video / Twitch / TikTok 等影音域名走代理",
        "enable_ipv6": False,
        "enable_tun": False,
        "custom_ai_domains": [],
        "custom_direct_domains": [],
        "custom_proxy_domains": [
            "max.com",
            "hbomax.com",
            "hulu.com",
            "primevideo.com",
            "twitch.tv",
            "crunchyroll.com",
            "tiktok.com",
            "nflxvideo.net",
        ],
    },
    "low_latency": {
        "id": "low_latency",
        "name": "办公低延迟直连优先",
        "desc": "将微软 Office / Apple iCloud / Steam 下载等常用服务直连以降低延迟",
        "enable_ipv6": False,
        "enable_tun": False,
        "custom_ai_domains": [],
        "custom_direct_domains": [
            "office.com",
            "office365.com",
            "live.com",
            "icloud.com",
            "apple.com",
            "steamcontent.com",
        ],
        "custom_proxy_domains": [],
    },
}


def list_rule_presets() -> list:
    """返回供前端展示的预设分流模板列表。"""
    return [dict(v) for v in RULE_PRESETS.values()]


def apply_rule_preset(settings: dict, preset_id: str) -> dict:
    """将指定预设模板应用到配置字典中并返回新字典。"""
    base = dict(settings) if isinstance(settings, dict) else {}
    preset = RULE_PRESETS.get(preset_id)
    if not preset:
        return base
    base["rule_preset"] = preset["id"]
    base["custom_ai_domains"] = list(preset["custom_ai_domains"])
    base["custom_direct_domains"] = list(preset["custom_direct_domains"])
    base["custom_proxy_domains"] = list(preset["custom_proxy_domains"])
    return base
