#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置持久化模块：统一管理 endpoints.json 与 studio_settings.json。"""

import json
import os

DEFAULT_STUDIO_SETTINGS = {
    "enable_ipv6": False,
    "enable_tun": False,
    "rule_preset": "balanced",
    "custom_ai_domains": [],
    "custom_direct_domains": [],
    "custom_proxy_domains": [],
    "starred_nodes": [],
    "blacklist_nodes": [],
    "blacklist_isps": [],
    "region_top_n": 0,
    "webhook_url": "",
    "toast_notify": True,
    "alert_min_passed": 0,
}


def load_studio_settings(script_dir: str) -> dict:
    """读取 studio_settings.json，缺失字段自动用默认值补齐。"""
    cfg = dict(DEFAULT_STUDIO_SETTINGS)
    path = os.path.join(script_dir, "studio_settings.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            if isinstance(raw, dict):
                for k in DEFAULT_STUDIO_SETTINGS:
                    if k in raw:
                        cfg[k] = raw[k]
        except Exception:
            pass
    return cfg


def save_studio_settings(script_dir: str, data: dict) -> dict:
    """原子保存 studio_settings.json。"""
    cur = load_studio_settings(script_dir)
    if isinstance(data, dict):
        for k in DEFAULT_STUDIO_SETTINGS:
            if k in data:
                cur[k] = data[k]
    path = os.path.join(script_dir, "studio_settings.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return cur


def save_endpoints(script_dir: str, primary_api: str, fallback_api: str, delay_url: str) -> dict:
    """原子保存 endpoints.json。"""
    payload = {
        "primary_api": (primary_api or "").strip(),
        "fallback_api": (fallback_api or "").strip(),
        "delay_url": (delay_url or "").strip(),
    }
    path = os.path.join(script_dir, "endpoints.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return payload


def load_endpoints(script_dir: str, args=None):
    """读取 endpoints.json，命令行参数优先覆盖文件配置。"""
    cfg_path = os.path.join(script_dir, "endpoints.json")
    cfg = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
        except Exception:
            cfg = {}

    arg_primary = getattr(args, "purity_api", "") if args is not None else ""
    arg_fallback = getattr(args, "fallback_api", "") if args is not None else ""
    arg_delay = getattr(args, "delay_url", "") if args is not None else ""

    primary_api = arg_primary or cfg.get("primary_api", "")
    fallback_api = arg_fallback or cfg.get("fallback_api", "")
    delay_url = arg_delay or cfg.get("delay_url", "")
    return primary_api, fallback_api, delay_url, cfg_path


def match_blacklist(node_name: str, isp: str = "", settings: dict = None) -> str:
    """检查节点名或 ISP 是否命中黑名单关键词，命中则返回原因字符串，否则返回空串。"""
    if not isinstance(settings, dict):
        return ""
    n_low = (node_name or "").lower()
    for kw in (settings.get("blacklist_nodes") or []):
        k = str(kw or "").strip()
        if k and k.lower() in n_low:
            return f"命中节点黑名单({k})"
    i_low = (isp or "").lower()
    if i_low and i_low != "-":
        for kw in (settings.get("blacklist_isps") or []):
            k = str(kw or "").strip()
            if k and k.lower() in i_low:
                return f"命中ISP黑名单({k})"
    return ""
