#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描结果 Diff 对比与 CSV 报告导出共享模块。"""

import csv


def write_csv_report(csv_path: str, rows: list) -> str:
    """统一写出 UTF-8 BOM CSV 报告文件，供 CLI / Studio / GUI 共享。"""
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["订阅", "节点", "延迟(ms)", "出口IP", "国家", "ISP/组织", "风险分", "解锁服务", "结论", "原因"])
        for r in rows:
            utags = "/".join(r.get("unlock_tags") or [])
            writer.writerow([
                r.get("sub", ""),
                r.get("node", ""),
                r.get("delay", 0),
                r.get("ip", "-"),
                r.get("country", "-"),
                r.get("isp", "-"),
                r.get("risk", "-"),
                utags,
                "PASS" if r.get("passed") else "FAIL",
                r.get("reason", ""),
            ])
    return csv_path


def compute_scan_diff(prev_results: list, curr_results: list) -> dict:
    """对比本次扫描与上次扫描结果，识别新晋纯净、风控掉级与出口 IP 变更。"""
    if not prev_results:
        return {"has_prev": False, "newly_passed": [], "degraded": [], "ip_changed": []}
    prev_map = {}
    for r in prev_results:
        k = (r.get("sub", ""), r.get("node", ""))
        if k[0] and k[1]:
            prev_map[k] = r
    newly_passed = []
    degraded = []
    ip_changed = []
    for r in curr_results:
        k = (r.get("sub", ""), r.get("node", ""))
        old = prev_map.get(k)
        curr_ok = bool(r.get("passed"))
        if old is None:
            if curr_ok:
                newly_passed.append({
                    "sub": k[0], "node": k[1],
                    "ip": r.get("ip", "-"), "country": r.get("country", "-"),
                    "delay": r.get("delay", 0), "is_new": True,
                })
            continue
        old_ok = bool(old.get("passed"))
        if not old_ok and curr_ok:
            newly_passed.append({
                "sub": k[0], "node": k[1],
                "ip": r.get("ip", "-"), "country": r.get("country", "-"),
                "delay": r.get("delay", 0), "is_new": False,
            })
        elif old_ok and not curr_ok:
            degraded.append({
                "sub": k[0], "node": k[1],
                "prev_ip": old.get("ip", "-"), "ip": r.get("ip", "-"),
                "reason": r.get("reason", ""),
            })
        elif old_ok and curr_ok:
            old_ip = (old.get("ip") or "").strip()
            new_ip = (r.get("ip") or "").strip()
            if old_ip and new_ip and old_ip != "-" and new_ip != "-" and old_ip != new_ip:
                ip_changed.append({
                    "sub": k[0], "node": k[1],
                    "old_ip": old_ip, "new_ip": new_ip,
                })
    return {
        "has_prev": True,
        "newly_passed": newly_passed[:50],
        "degraded": degraded[:50],
        "ip_changed": ip_changed[:50],
        "newly_passed_count": len(newly_passed),
        "degraded_count": len(degraded),
        "ip_changed_count": len(ip_changed),
    }
