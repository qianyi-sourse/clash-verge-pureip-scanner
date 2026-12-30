#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PureIP Scanner 核心共享模块包（零第三方依赖）
- core.settings:   endpoints.json 与 studio_settings.json 配置与黑白名单读写
- core.notify:     Windows 桌面气泡通知与多平台 Webhook 推送
- core.diff:       扫描结果 Diff 对比与 UTF-8 BOM CSV 报告写出
- core.scoring:    节点综合质量分、抖动统计、地区 Top N 精简与订阅健康体检
- core.presets:    多场景一键预设分流模板
- core.web_assets: Studio 静态前端资源加载器
"""

from .settings import (
    DEFAULT_STUDIO_SETTINGS,
    load_endpoints,
    load_studio_settings,
    match_blacklist,
    save_endpoints,
    save_studio_settings,
)
from .notify import (
    send_scan_notification,
    send_webhook_notification,
    send_windows_toast,
)
from .diff import (
    compute_scan_diff,
    write_csv_report,
)
from .scoring import (
    compute_jitter_ms,
    compute_node_quality_score,
    evaluate_subscription_health,
    select_top_per_region,
)
from .presets import (
    RULE_PRESETS,
    apply_rule_preset,
    list_rule_presets,
)
from .web_assets import (
    load_web_asset,
    render_studio_index,
)

__all__ = [
    "DEFAULT_STUDIO_SETTINGS",
    "load_endpoints",
    "load_studio_settings",
    "match_blacklist",
    "save_endpoints",
    "save_studio_settings",
    "send_scan_notification",
    "send_webhook_notification",
    "send_windows_toast",
    "compute_scan_diff",
    "write_csv_report",
    "compute_jitter_ms",
    "compute_node_quality_score",
    "evaluate_subscription_health",
    "select_top_per_region",
    "RULE_PRESETS",
    "apply_rule_preset",
    "list_rule_presets",
    "load_web_asset",
    "render_studio_index",
]
