#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Studio 静态前端资源加载器：优先读取 web/ 外部文件，缺失时回退内置模板。"""

import os

_MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def load_web_asset(base_dirs, rel_path: str):
    """从候选目录中的 web/ 安全读取静态资源，返回 (bytes, content_type) 或 (None, None)。"""
    clean = rel_path.lstrip("/").replace("\\", "/")
    if ".." in clean.split("/"):
        return None, None
    for base in base_dirs:
        if not base:
            continue
        full = os.path.normpath(os.path.join(base, "web", clean))
        web_root = os.path.normpath(os.path.join(base, "web"))
        if not full.startswith(web_root):
            continue
        if os.path.isfile(full):
            with open(full, "rb") as f:
                data = f.read()
            ext = os.path.splitext(full)[1].lower()
            return data, _MIME_MAP.get(ext, "application/octet-stream")
    return None, None


def render_studio_index(base_dirs, studio_token: str, fallback_html: str) -> bytes:
    """加载 web/index.html（若存在）或回退内置 HTML，并注入本次会话的 STUDIO_TOKEN。"""
    raw_bytes, _ = load_web_asset(base_dirs, "index.html")
    html = raw_bytes.decode("utf-8") if raw_bytes is not None else fallback_html
    return html.replace("__STUDIO_TOKEN_PLACEHOLDER__", studio_token, 1).encode("utf-8")
