#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""节点综合质量评分、抖动统计、地区 Top N 精简与订阅健康体检模块（零第三方依赖）。"""


def compute_jitter_ms(samples: list) -> tuple:
    """
    根据多轮测速样本计算 (avg_delay_ms, jitter_ms, loss_pct)。
    样本中 <= 0 视为该轮超时/丢包。
    """
    if not samples:
        return 0, 0, 100
    total = len(samples)
    valid = [int(x) for x in samples if isinstance(x, (int, float)) and x > 0]
    if not valid:
        return 0, 0, 100
    avg_delay = round(sum(valid) / len(valid))
    if len(valid) >= 2:
        diffs = [abs(valid[i] - valid[i - 1]) for i in range(1, len(valid))]
        jitter = round(sum(diffs) / len(diffs))
    else:
        jitter = 0
    loss_pct = round(((total - len(valid)) / total) * 100)
    return avg_delay, jitter, loss_pct


def compute_node_quality_score(
    delay_ms: int,
    risk_score,
    jitter_ms: int = 0,
    unlocks: dict = None,
    passed: bool = True,
    loss_pct: int = 0,
) -> int:
    """
    计算节点综合健康质量分（0–100）：
    - 纯净通过节点基准分 88，按延迟、抖动、丢包、风险分扣分，按 AI/流媒体真实解锁加分（封顶 100）
    - 未通过节点封顶 30 分，便于区分与排序
    """
    try:
        d = max(0, int(delay_ms or 0))
    except Exception:
        d = 0
    try:
        risk = float(risk_score)
    except Exception:
        risk = 0.05
    j = max(0, int(jitter_ms or 0))
    loss = max(0, min(100, int(loss_pct or 0)))

    if not passed:
        base = 25
        if d <= 0:
            return 0
        pen = min(20, d // 80) + min(5, int(risk * 10))
        return max(1, base - pen)

    score = 88.0
    # 延迟扣分：<=80ms 不扣分，80~300ms 温和扣分，>300ms 加速扣分
    if d > 80:
        if d <= 300:
            score -= (d - 80) * 0.08
        else:
            score -= 17.6 + (d - 300) * 0.06
    # 抖动与丢包扣分
    if j > 15:
        score -= min(18.0, (j - 15) * 0.15)
    if loss > 0:
        score -= min(25.0, loss * 0.35)
    # 风险分扣分（0.000 为满分，0.01 约扣 4 分）
    if risk > 0:
        score -= min(15.0, risk * 400.0)

    # 真实解锁加分（最高 +12）
    if isinstance(unlocks, dict):
        bonus = 0
        if unlocks.get("chatgpt"):
            bonus += 4
        if unlocks.get("claude"):
            bonus += 3
        if unlocks.get("gemini"):
            bonus += 3
        if unlocks.get("netflix") == "full":
            bonus += 3
        elif unlocks.get("netflix") == "orig":
            bonus += 1
        if unlocks.get("youtube"):
            bonus += 2
        score += min(12, bonus)

    return max(1, min(100, int(round(score))))


def select_top_per_region(rows: list, allowed_by_sub: dict, top_n: int = 0) -> tuple:
    """
    按国家/地区保留综合质量分最高（同分按延迟最低）的 Top N 纯净节点。
    返回 (filtered_by_sub, dropped_count)。
    """
    n = int(top_n or 0)
    if n <= 0 or not isinstance(allowed_by_sub, dict):
        return allowed_by_sub, 0

    allowed_pairs = set()
    for sname, nlist in allowed_by_sub.items():
        for nn in nlist:
            allowed_pairs.add((sname, nn))

    candidates = []
    for r in rows:
        if not (r.get("passed") or r.get("verdict") == "PASS"):
            continue
        sname = r.get("subscription") or r.get("sub") or ""
        nname = r.get("orig_name") or r.get("node_name") or r.get("node") or ""
        if (sname, nname) not in allowed_pairs:
            continue
        score = r.get("score")
        if score is None:
            score = compute_node_quality_score(
                r.get("delay_ms") or r.get("delay") or 0,
                r.get("risk_score") if r.get("risk_score") is not None else r.get("risk", 0),
                r.get("jitter") or 0,
                r.get("unlocks"),
                passed=True,
            )
        cc = (r.get("country") or "UNKNOWN").strip().upper() or "UNKNOWN"
        delay = int(r.get("delay_ms") or r.get("delay") or 99999)
        candidates.append((cc, -int(score), delay, sname, nname))

    candidates.sort()
    region_counts = {}
    filtered_by_sub = {}
    dropped = 0
    for cc, _neg_score, _delay, sname, nname in candidates:
        cnt = region_counts.get(cc, 0)
        if cnt >= n:
            dropped += 1
            continue
        region_counts[cc] = cnt + 1
        filtered_by_sub.setdefault(sname, []).append(nname)
    return filtered_by_sub, dropped


def evaluate_subscription_health(rows: list) -> list:
    """
    订阅源健康体检：统计各订阅的节点总数、通过率、唯一出口 IP、IP 复用率、平均质量分与健康评级（A/B/C/D）。
    """
    buckets = {}
    for r in rows:
        sname = r.get("subscription") or r.get("sub") or "未命名订阅"
        b = buckets.setdefault(
            sname,
            {
                "sub": sname,
                "total": 0,
                "passed": 0,
                "timeouts": 0,
                "ips": set(),
                "passed_ips": set(),
                "delays": [],
                "scores": [],
            },
        )
        b["total"] += 1
        ok = bool(r.get("passed") or r.get("verdict") == "PASS")
        ip = (r.get("exit_ip") or r.get("ip") or "").strip()
        if ip and ip != "-":
            b["ips"].add(ip)
        if ok:
            b["passed"] += 1
            if ip and ip != "-":
                b["passed_ips"].add(ip)
            d = int(r.get("delay_ms") or r.get("delay") or 0)
            if d > 0:
                b["delays"].append(d)
            sc = r.get("score")
            if sc is None:
                sc = compute_node_quality_score(
                    d,
                    r.get("risk_score") if r.get("risk_score") is not None else r.get("risk", 0),
                    r.get("jitter") or 0,
                    r.get("unlocks"),
                    passed=True,
                )
            b["scores"].append(int(sc))
        else:
            reason = str(r.get("reason") or "")
            if "超时" in reason or "失败" in reason:
                b["timeouts"] += 1

    report = []
    for sname, b in buckets.items():
        total = b["total"]
        passed = b["passed"]
        pass_rate = round((passed / total) * 100, 1) if total > 0 else 0.0
        unique_ips = len(b["passed_ips"])
        ip_reuse_rate = round((1.0 - unique_ips / passed) * 100, 1) if passed > 0 and unique_ips > 0 else 0.0
        avg_delay = round(sum(b["delays"]) / len(b["delays"])) if b["delays"] else 0
        avg_score = round(sum(b["scores"]) / len(b["scores"])) if b["scores"] else 0

        warnings = []
        if total > 0 and b["timeouts"] == total:
            warnings.append("全部超时/可能已过期")
        elif total > 0 and pass_rate < 15.0:
            warnings.append("纯净通过率偏低")
        if passed >= 3 and ip_reuse_rate >= 60.0:
            warnings.append(f"同IP复用偏高({ip_reuse_rate:.0f}%)")

        if passed == 0:
            grade = "D"
        elif pass_rate >= 50.0 and avg_score >= 78 and ip_reuse_rate < 50.0:
            grade = "A"
        elif pass_rate >= 25.0 and avg_score >= 65:
            grade = "B"
        else:
            grade = "C"

        report.append({
            "sub": sname,
            "total": total,
            "passed": passed,
            "pass_rate": pass_rate,
            "unique_ips": unique_ips,
            "ip_reuse_rate": ip_reuse_rate,
            "avg_delay": avg_delay,
            "avg_score": avg_score,
            "grade": grade,
            "warnings": warnings,
        })

    report.sort(key=lambda x: ({"A": 0, "B": 1, "C": 2, "D": 3}[x["grade"]], -x["passed"], -x["avg_score"]))
    return report
