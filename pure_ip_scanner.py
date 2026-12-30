#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Clash Verge Rev 纯净 IP 节点实测筛选与 proxy-providers 动态聚合工具
- 零第三方依赖（仅使用 Python 3 标准库）
- 自动读取 Clash Verge Rev 的 profiles.yaml 及全部远程订阅
- 启动独立临时 verge-mihomo 实例并发测速与实测出口 IP 纯净度（不干扰当前代理）
- 输出：
  1. purity_report.csv      —— 全部节点实测明细（延迟、出口IP、地区、ISP、风控属性、判定结果）
  2. PureIP_Aggregate.yaml  —— 基于 proxy-providers 的动态聚合配置（自动同步原订阅更新 + 地区分组 + 自动测速/故障转移）
"""

import argparse
import csv
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# 默认排除的无效提示节点关键词
JUNK_NODE_RE = re.compile(
    r"剩余|已用|总共|流量|到期|过期|官网|网址|重置|套餐|客服|邮箱|群|公告|更新|失效|防失联|邀请|返利|通知|建议|域名|订阅|比例|倍率说明|节点列表|使用说明",
    re.I,
)

# 地区匹配规则（与 Mihomo Go RE2 正则兼容）
REGION_SPECS = [
    ("🇺🇸 美国纯净", r"(?i)美|US|USA|United States|Los Angeles|San Jose|Seattle|Phoenix|New York|Dallas|Chicago|Silicon|Virginia|LA|🇺🇸"),
    ("🇯🇵 日本纯净", r"(?i)日|JP|Japan|Tokyo|Osaka|Saitama|IIJ|SoftBank|BIGLOBE|🇯🇵"),
    ("🇹🇼 台湾纯净", r"(?i)台|TW|Taiwan|Taipei|CHT|Hinet|🇹🇼"),
    ("🇸🇬 新加坡纯净", r"(?i)新|狮城|SG|Singapore|StarHub|🇸🇬"),
    ("🇭🇰 香港纯净", r"(?i)港|HK|Hong Kong|🇭🇰"),
]

OTHER_EXCLUDE_RE = "|".join(f"(?:{pat.replace('(?i)', '')})" for _, pat in REGION_SPECS)

PRIMARY_API_ERRORS = []
PRIMARY_ERR_LOCK = threading.Lock()
DEFAULT_CACHE_TTL_SECONDS = 6 * 3600
FALLBACK_CACHE_TTL_SECONDS = 30 * 60


def pick_free_port(preferred: int = 0, host: str = "127.0.0.1") -> int:
    """尝试优先绑定 preferred，若被占用则由系统自动分配空闲本地端口。"""
    if preferred:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((host, preferred))
                return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def pick_free_ports(count: int, start_hint: int = 17900, host: str = "127.0.0.1", exclude=None) -> list:
    """一次性分配 count 个不冲突的本地空闲端口。"""
    ports = []
    used = set(exclude or ())
    for i in range(count):
        cand = start_hint + i
        while True:
            p = pick_free_port(cand if cand not in used else 0, host=host)
            if p not in used:
                used.add(p)
                ports.append(p)
                break
            cand = 0
    return ports


class IPPurityCache:
    """按出口 IP 缓存纯净度检测结果（带 TTL、线程安全与同 IP 并发合并 Singleflight）。"""

    def __init__(self, cache_path: str = "", ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS, enabled: bool = True):
        self.cache_path = cache_path
        self.ttl_seconds = max(60, int(ttl_seconds))
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        self._inflight = {}
        self._data = {}
        self.hits = 0
        self.misses = 0
        if self.enabled and self.cache_path:
            self._load()

    def _load(self):
        if not os.path.isfile(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                now = time.time()
                for ip, entry in raw.items():
                    if isinstance(entry, dict) and entry.get("expires_at", 0) > now and isinstance(entry.get("info"), dict):
                        self._data[ip] = entry
        except Exception:
            pass

    def save(self):
        if not self.enabled or not self.cache_path:
            return
        try:
            with self._lock:
                now = time.time()
                pruned = {ip: e for ip, e in self._data.items() if e.get("expires_at", 0) > now}
            tmp_path = self.cache_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(pruned, f, ensure_ascii=False)
            os.replace(tmp_path, self.cache_path)
        except Exception:
            pass

    def clear(self):
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0
        if self.cache_path and os.path.isfile(self.cache_path):
            try:
                os.remove(self.cache_path)
            except OSError:
                pass

    def get_or_fetch(self, ip: str, fetcher):
        if not self.enabled or not ip:
            return fetcher(), False
        now = time.time()
        with self._lock:
            entry = self._data.get(ip)
            if entry and entry.get("expires_at", 0) > now:
                self.hits += 1
                info = dict(entry["info"])
                info["cache_hit"] = True
                return info, True
            evt = self._inflight.get(ip)
            if evt is None:
                evt = threading.Event()
                self._inflight[ip] = evt
                is_leader = True
            else:
                is_leader = False

        if not is_leader:
            evt.wait(timeout=15.0)
            with self._lock:
                entry = self._data.get(ip)
                if entry and entry.get("expires_at", 0) > time.time():
                    self.hits += 1
                    info = dict(entry["info"])
                    info["cache_hit"] = True
                    return info, True
            return fetcher(), False

        try:
            info = fetcher()
            if info and isinstance(info, dict):
                ttl = self.ttl_seconds if info.get("source") == "primary" else min(self.ttl_seconds, FALLBACK_CACHE_TTL_SECONDS)
                with self._lock:
                    self.misses += 1
                    self._data[ip] = {"expires_at": time.time() + ttl, "info": dict(info)}
                res = dict(info)
                res["cache_hit"] = False
                return res, False
            return info, False
        finally:
            with self._lock:
                ev = self._inflight.pop(ip, None)
                if ev:
                    ev.set()


def escape_re2(text: str) -> str:
    """将字符串转义为 Go RE2 安全的字面量正则。"""
    special = set(r"\.+*?()|[]{}^$")
    return "".join("\\" + ch if ch in special else ch for ch in text)


def parse_all_profile_items(profiles_yaml_path: str):
    """解析 Clash Verge Rev 的 profiles.yaml，返回 (current_uid, items)（无第三方依赖）。"""
    with open(profiles_yaml_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    current_uid = ""
    items = []
    cur = None
    in_items = False

    def strip_quotes(v: str) -> str:
        v = v.strip()
        if len(v) >= 2 and ((v[0] == "'" and v[-1] == "'") or (v[0] == '"' and v[-1] == '"')):
            return v[1:-1]
        return v

    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not in_items:
            if line.startswith("current:"):
                current_uid = strip_quotes(line.split(":", 1)[1])
                continue
            if line.startswith("items:"):
                in_items = True
            continue
        if line.startswith("- "):
            if cur:
                items.append(cur)
            cur = {}
            rest = line[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                cur[k.strip()] = strip_quotes(v)
        elif cur is not None and line.startswith("  ") and not line.startswith("    "):
            stripped = line.strip()
            if ":" in stripped and not stripped.startswith("- "):
                k, v = stripped.split(":", 1)
                k = k.strip()
                if k in ("uid", "type", "name", "file", "url", "home", "desc"):
                    cur[k] = strip_quotes(v)

    if cur:
        items.append(cur)
    return current_uid, items


def parse_profiles_yaml(profiles_yaml_path: str):
    """解析 Clash Verge Rev 的 profiles.yaml，提取所有 remote 订阅条目（无第三方依赖）。"""
    _, items = parse_all_profile_items(profiles_yaml_path)
    remotes = []
    for it in items:
        if it.get("type") == "remote" and it.get("url") and it.get("file"):
            remotes.append({
                "uid": it.get("uid", ""),
                "name": it.get("name") or it.get("uid", "Unnamed"),
                "file": it.get("file", ""),
                "url": it.get("url", ""),
            })
    return remotes


def find_imported_pureip_profiles(clash_dir: str, profile_uid: str = "LPureIPAggr1", target_profile_name: str = ""):
    """查找 Clash Verge Rev 中已导入的纯净 IP 本地配置文件，支持按自定义名称或文件头标识自动匹配。"""
    profiles_yaml = os.path.join(clash_dir, "profiles.yaml")
    profiles_dir = os.path.join(clash_dir, "profiles")
    if not os.path.isfile(profiles_yaml):
        return []

    _, items = parse_all_profile_items(profiles_yaml)
    matched = []
    seen_files = set()
    target_lower = target_profile_name.strip().lower()

    for it in items:
        if it.get("type") != "local":
            continue
        uid = it.get("uid", "")
        name = it.get("name", "")
        fname = it.get("file", "")
        desc = it.get("desc", "")
        if not fname or fname in seen_files:
            continue

        fpath = os.path.join(profiles_dir, fname)
        is_hit = False

        if target_lower:
            if target_lower in (uid.lower(), name.lower(), fname.lower()) or target_lower in name.lower():
                is_hit = True
        else:
            if uid == profile_uid:
                is_hit = True
            elif any(k in (name + " " + desc + " " + fname).lower() for k in ("pureip_aggregate", "纯净ip动态聚合", "pureip")):
                is_hit = True
            elif os.path.isfile(fpath):
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(256)
                    if "PureIP 动态聚合订阅" in head or "pure_ip_scanner.py" in head:
                        is_hit = True
                except Exception:
                    pass

        if is_hit:
            seen_files.add(fname)
            matched.append({
                "uid": uid,
                "name": name or uid or fname,
                "file": fname,
                "path": fpath,
            })

    return matched


def _search_mihomo_in_dir(root_dir: str) -> str:
    """在指定目录及其浅层子目录中查找 verge-mihomo.exe / mihomo.exe。"""
    if not root_dir or not os.path.isdir(root_dir):
        return ""
    targets = ("verge-mihomo.exe", "verge-mihomo-alpha.exe", "mihomo.exe", "clash-meta.exe")
    for name in targets:
        direct = os.path.join(root_dir, name)
        if os.path.isfile(direct):
            return direct
    for dirpath, dirnames, filenames in os.walk(root_dir):
        depth = dirpath[len(root_dir):].count(os.sep)
        if depth > 2:
            dirnames[:] = []
            continue
        low_map = {fn.lower(): fn for fn in filenames}
        for name in targets:
            if name in low_map:
                return os.path.join(dirpath, low_map[name])
    return ""


def find_mihomo_exe(user_path: str = None) -> str:
    """自动定位本机 verge-mihomo.exe 或 mihomo.exe（兼容服务模式、自定义盘符与中文路径）。"""
    if user_path:
        cleaned = user_path.strip().strip('"').strip("'")
        if os.path.isfile(cleaned):
            if os.path.basename(cleaned).lower().startswith("clash-verge"):
                found = _search_mihomo_in_dir(os.path.dirname(cleaned))
                if found:
                    return found
            return cleaned
        if os.path.isdir(cleaned):
            found = _search_mihomo_in_dir(cleaned)
            if found:
                return found

    # 1. 通过 PowerShell 查找运行中的内核进程或 Clash Verge 主程序进程
    ps_queries = [
        "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'mihomo|clash-verge' -and $_.ExecutablePath } | Select-Object -ExpandProperty ExecutablePath",
        "Get-Process | Where-Object { $_.ProcessName -match 'mihomo|clash-verge|Clash Verge' -and $_.Path } | Select-Object -ExpandProperty Path",
    ]
    for ps_cmd in ps_queries:
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stderr=subprocess.DEVNULL,
                timeout=8,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            paths = [line.strip() for line in out.splitlines() if line.strip()]
            for p in paths:
                if "mihomo" in os.path.basename(p).lower() and os.path.isfile(p):
                    return p
            for p in paths:
                if os.path.isfile(p):
                    found = _search_mihomo_in_dir(os.path.dirname(p))
                    if found:
                        return found
        except Exception:
            pass

    # 2. 通过注册表卸载项查找 Clash Verge 安装目录
    try:
        reg_cmd = (
            "$keys = 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
            "'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
            "'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*';"
            "Get-ItemProperty $keys -ErrorAction SilentlyContinue | "
            "Where-Object { $_.DisplayName -match 'Clash Verge' } | "
            "ForEach-Object { $_.InstallLocation; $_.DisplayIcon }"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", reg_cmd],
            stderr=subprocess.DEVNULL,
            timeout=8,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for raw in out.splitlines():
            p = raw.strip().strip('"').split(",")[0].strip()
            if not p:
                continue
            d = os.path.dirname(p) if os.path.isfile(p) else p
            found = _search_mihomo_in_dir(d)
            if found:
                return found
    except Exception:
        pass

    # 3. 检查常见安装路径
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    candidate_dirs = [
        os.path.join(prog_files, "Clash Verge"),
        os.path.join(prog_x86, "Clash Verge"),
        os.path.join(local_app, "Clash Verge"),
        os.path.join(local_app, "Programs", "Clash Verge"),
        r"D:\Clash Verge",
        r"D:\Program Files\Clash Verge",
        r"E:\Clash Verge",
    ]
    for d in candidate_dirs:
        found = _search_mihomo_in_dir(d)
        if found:
            return found

    # 4. 检查 PATH
    for exe in ("verge-mihomo.exe", "verge-mihomo-alpha.exe", "mihomo.exe"):
        found = shutil.which(exe)
        if found:
            return found

    return ""


def api_request(api_port: int, secret: str, method: str, path: str, body=None, timeout: float = 10.0):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", api_port, timeout=timeout)
    headers = {"Authorization": f"Bearer {secret}"}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status}: {raw[:200]}")
        return json.loads(raw) if raw.strip() else {}
    finally:
        conn.close()


def build_temp_mihomo_config(subs, profiles_dir: str, temp_dir: str, api_port: int, secret: str, worker_ports, delay_url: str):
    mixed_port = pick_free_port(worker_ports[0] - 1 if worker_ports[0] > 1024 else 0)
    if mixed_port in worker_ports or mixed_port == api_port:
        mixed_port = pick_free_port(0)
    lines = [
        f"mixed-port: {mixed_port}",
        "allow-lan: false",
        "mode: rule",
        "log-level: warning",
        f"external-controller: 127.0.0.1:{api_port}",
        f"secret: {json.dumps(secret)}",
        "ipv6: false",
        "unified-delay: true",
        "dns:",
        "  enable: true",
        "  ipv6: false",
        "  enhanced-mode: redir-host",
        "  default-nameserver:",
        "    - 223.5.5.5",
        "    - 223.6.6.6",
        "  nameserver:",
        "    - 223.5.5.5",
        "    - 223.6.6.6",
        "  proxy-server-nameserver:",
        "    - 223.5.5.5",
        "    - 223.6.6.6",
        "listeners:",
    ]
    for idx, port in enumerate(worker_ports):
        lines.extend([
            f"  - name: w{idx}",
            "    type: mixed",
            f"    port: {port}",
            "    listen: 127.0.0.1",
        ])

    # Mihomo 1.18+ 要求 proxy-providers 的 path 位于工作目录(-d)内部
    prov_dir = os.path.join(temp_dir, "providers")
    os.makedirs(prov_dir, exist_ok=True)

    lines.append("proxy-providers:")
    prov_keys = []
    for idx, sub in enumerate(subs):
        local_file = os.path.join(profiles_dir, sub["file"])
        if not os.path.isfile(local_file):
            continue
        key = f"sub_{idx}"
        rel_path = f"./providers/{key}.yaml"
        shutil.copy2(local_file, os.path.join(prov_dir, f"{key}.yaml"))
        prov_keys.append((key, sub))
        prefix = f"[{sub['name']}] "
        lines.extend([
            f"  {key}:",
            "    type: file",
            f"    path: {json.dumps(rel_path)}",
            "    health-check:",
            "      enable: false",
            f"      url: {json.dumps(delay_url)}",
            "      interval: 3600",
            "    override:",
            f"      additional-prefix: {json.dumps(prefix, ensure_ascii=False)}",
        ])

    use_list = "[" + ", ".join(k for k, _ in prov_keys) + "]"
    lines.append("proxy-groups:")
    for idx in range(len(worker_ports)):
        lines.extend([
            f"  - name: W{idx}",
            "    type: select",
            f"    use: {use_list}",
        ])

    lines.append("rules:")
    for idx, port in enumerate(worker_ports):
        lines.append(f"  - IN-PORT,{port},W{idx}")
    lines.append("  - MATCH,DIRECT")

    return "\n".join(lines) + "\n", prov_keys


def parse_abuser_score(score_val) -> float:
    """将风险分字符串（如 '0.0012 (Low)'）或数字解析为 float。"""
    if score_val is None:
        return 0.0
    if isinstance(score_val, (int, float)):
        return float(score_val)
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", str(score_val))
    return float(m.group(1)) if m else 0.0


def fetch_text_via_proxy(url: str, proxy_port: int, timeout: float = 8.0) -> str:
    proxy_addr = f"127.0.0.1:{proxy_port}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_addr, "https": proxy_addr})
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ClashPureIPScanner/1.0"},
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_json_via_proxy(url: str, proxy_port: int, timeout: float = 8.0):
    return json.loads(fetch_text_via_proxy(url, proxy_port, timeout=timeout))


def resolve_exit_ip_via_worker(proxy_port: int, timeout: float = 5.0) -> str:
    """通过极轻量、无配额限制的 trace 接口先获取节点真实出口 IP，用于缓存命中与去重。"""
    try:
        txt = fetch_text_via_proxy("https://www.cloudflare.com/cdn-cgi/trace", proxy_port, timeout=timeout)
        for line in txt.splitlines():
            if line.startswith("ip="):
                ip = line.split("=", 1)[1].strip()
                if ip:
                    return ip
    except Exception:
        pass
    try:
        data = fetch_json_via_proxy("https://api.ipify.org?format=json", proxy_port, timeout=timeout)
        if isinstance(data, dict) and data.get("ip"):
            return str(data["ip"]).strip()
    except Exception:
        pass
    return ""


def _query_purity_apis_via_worker(proxy_port: int, primary_api: str, fallback_api: str, timeout: float = 8.0):
    """直接请求主备 IP 纯净度接口（含 429 指数退避重试）。"""
    if primary_api:
        for attempt in range(2):
            try:
                data = fetch_json_via_proxy(primary_api, proxy_port, timeout=timeout)
                if isinstance(data, dict) and data.get("ip") and not data.get("error"):
                    company = data.get("company") or {}
                    asn = data.get("asn") or {}
                    loc = data.get("location") or {}
                    c_score = parse_abuser_score(company.get("abuser_score"))
                    a_score = parse_abuser_score(asn.get("abuser_score"))
                    risk_score = max(c_score, a_score)
                    return {
                        "source": "primary",
                        "ip": data.get("ip", ""),
                        "country": loc.get("country_code", ""),
                        "isp": company.get("name") or asn.get("org") or "",
                        "ip_type": company.get("type") or asn.get("type") or "",
                        "is_datacenter": bool(data.get("is_datacenter", False)),
                        "is_vpn": bool(data.get("is_vpn", False)),
                        "is_proxy": bool(data.get("is_proxy", False)),
                        "is_tor": bool(data.get("is_tor", False)),
                        "is_abuser": bool(data.get("is_abuser", False)),
                        "risk_score": risk_score,
                        "cache_hit": False,
                    }
                else:
                    err_text = str(data)[:160]
                    if attempt == 0 and ("429" in err_text or "limit" in err_text.lower() or "rate" in err_text.lower()):
                        time.sleep(0.8)
                        continue
                    with PRIMARY_ERR_LOCK:
                        if len(PRIMARY_API_ERRORS) < 3:
                            PRIMARY_API_ERRORS.append(err_text)
                    break
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt == 0:
                    time.sleep(0.8)
                    continue
                with PRIMARY_ERR_LOCK:
                    if len(PRIMARY_API_ERRORS) < 3:
                        PRIMARY_API_ERRORS.append(str(e)[:160])
                break
            except Exception as e:
                with PRIMARY_ERR_LOCK:
                    if len(PRIMARY_API_ERRORS) < 3:
                        PRIMARY_API_ERRORS.append(str(e)[:160])
                break

    if fallback_api:
        try:
            fb_url = fallback_api.replace(
                "fields=61439",
                "fields=status,query,countryCode,isp,org,as,mobile,proxy,hosting",
            )
            data = fetch_json_via_proxy(fb_url, proxy_port, timeout=timeout)
            if isinstance(data, dict) and data.get("status") == "success":
                is_hosting = bool(data.get("hosting", False))
                is_proxy = bool(data.get("proxy", False))
                is_mobile = bool(data.get("mobile", False))
                return {
                    "source": "fallback",
                    "ip": data.get("query", ""),
                    "country": data.get("countryCode", ""),
                    "isp": data.get("isp") or data.get("org") or "",
                    "ip_type": "mobile" if is_mobile else ("hosting" if is_hosting else "isp"),
                    "is_datacenter": is_hosting,
                    "is_vpn": False,
                    "is_proxy": is_proxy,
                    "is_tor": False,
                    "is_abuser": False,
                    "risk_score": 0.02 if (is_hosting or is_proxy) else 0.0,
                    "cache_hit": False,
                }
        except Exception:
            pass

    return None


def check_ip_purity_via_worker(
    proxy_port: int,
    primary_api: str,
    fallback_api: str,
    timeout: float = 8.0,
    ip_cache: IPPurityCache = None,
):
    """通过指定 worker 端口实测出口 IP 纯净度。启用 ip_cache 时先轻量解析出口 IP 并命中缓存/并发合并。"""
    if ip_cache is not None and ip_cache.enabled:
        exit_ip = resolve_exit_ip_via_worker(proxy_port, timeout=min(5.0, timeout))
        if exit_ip:
            info, _ = ip_cache.get_or_fetch(
                exit_ip,
                lambda: _query_purity_apis_via_worker(proxy_port, primary_api, fallback_api, timeout=timeout),
            )
            return info
    return _query_purity_apis_via_worker(proxy_port, primary_api, fallback_api, timeout=timeout)


def deduplicate_passed_rows(rows: list, max_per_ip: int = 0) -> tuple:
    """按出口 IP 去重：同一落地 IP 仅保留延迟最低的 max_per_ip 条通过节点，返回 (passed_by_sub, dropped_count)。"""
    passed_rows = [r for r in rows if r.get("passed") or r.get("verdict") == "PASS"]
    passed_rows.sort(key=lambda r: (float(r.get("risk_score") or r.get("risk") or 9.9), int(r.get("delay_ms") or r.get("delay") or 99999)))
    ip_counts = {}
    passed_by_sub = {}
    dropped = 0
    for r in passed_rows:
        sub_name = r.get("subscription") or r.get("sub") or ""
        node_name = r.get("orig_name") or r.get("node_name") or r.get("node") or ""
        ip = (r.get("exit_ip") or r.get("ip") or "").strip()
        if max_per_ip > 0 and ip and ip != "-":
            cnt = ip_counts.get(ip, 0)
            if cnt >= max_per_ip:
                dropped += 1
                continue
            ip_counts[ip] = cnt + 1
        if sub_name and node_name:
            passed_by_sub.setdefault(sub_name, []).append(node_name)
    return passed_by_sub, dropped


_AI_BLOCKED_LOCS = {"CN", "HK", "MO", "RU", "BY", "KP", "IR", "SY", "CU"}
_UNLOCK_CACHE = {}
_UNLOCK_CACHE_LOCK = threading.Lock()


def _probe_http_status_and_body(url: str, proxy_port: int, timeout: float = 5.0, max_bytes: int = 8192):
    proxy_addr = f"127.0.0.1:{proxy_port}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_addr, "https": proxy_addr})
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(max_bytes).decode("utf-8", errors="ignore")
            return int(getattr(resp, "status", 200) or 200), body, str(resp.geturl() or url)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(max_bytes).decode("utf-8", errors="ignore")
        except Exception:
            body = ""
        return int(e.code), body, str(getattr(e, "url", url) or url)
    except Exception:
        return 0, "", url


def _parse_cf_trace_loc(body: str) -> str:
    for line in body.splitlines():
        if line.startswith("loc="):
            return line.split("=", 1)[1].strip().upper()
    return ""


def probe_unlocks_via_worker(proxy_port: int, exit_ip: str = "", timeout: float = 5.0) -> dict:
    """并发探测节点对 ChatGPT / Claude / Gemini / Netflix / YouTube 的真实可用性（按出口 IP 复用缓存）。"""
    if exit_ip and exit_ip != "-":
        with _UNLOCK_CACHE_LOCK:
            cached = _UNLOCK_CACHE.get(exit_ip)
            if cached and cached.get("expires_at", 0) > time.time():
                return dict(cached["data"])

    res = {"chatgpt": False, "claude": False, "gemini": False, "netflix": "no", "youtube": False}

    def _check_chatgpt():
        st, body, _ = _probe_http_status_and_body("https://chatgpt.com/cdn-cgi/trace", proxy_port, timeout=timeout, max_bytes=2048)
        loc = _parse_cf_trace_loc(body)
        if st == 200 and loc and loc not in _AI_BLOCKED_LOCS:
            st2, body2, _ = _probe_http_status_and_body("https://api.openai.com/v1/models", proxy_port, timeout=timeout, max_bytes=2048)
            if st2 in (200, 401, 429) and "unsupported_country" not in body2.lower():
                res["chatgpt"] = True

    def _check_claude():
        st, body, _ = _probe_http_status_and_body("https://claude.ai/cdn-cgi/trace", proxy_port, timeout=timeout, max_bytes=2048)
        loc = _parse_cf_trace_loc(body)
        if st == 200 and loc and loc not in _AI_BLOCKED_LOCS:
            st2, body2, final_url = _probe_http_status_and_body("https://claude.ai/login", proxy_port, timeout=timeout, max_bytes=4096)
            low = body2.lower()
            if st2 in (200, 302, 403) and "unavailable" not in final_url.lower() and "app unavailable" not in low and "not available in your country" not in low:
                res["claude"] = True

    def _check_gemini():
        st, body, final_url = _probe_http_status_and_body("https://gemini.google.com/app", proxy_port, timeout=timeout, max_bytes=12288)
        low_url = final_url.lower()
        if st == 200 and "/faq" not in low_url and "unsupported" not in low_url and ("wiz_global_data" in body.lower() or "gemini" in body.lower()):
            res["gemini"] = True

    def _check_netflix():
        # 81280792 为非自制剧检测片目：200=全解锁，404=仅自制剧，403=封锁
        st, _, _ = _probe_http_status_and_body("https://www.netflix.com/title/81280792", proxy_port, timeout=timeout, max_bytes=2048)
        if st == 200:
            res["netflix"] = "full"
        elif st == 404:
            st_orig, _, _ = _probe_http_status_and_body("https://www.netflix.com/title/80018499", proxy_port, timeout=timeout, max_bytes=2048)
            res["netflix"] = "orig" if st_orig == 200 else "no"

    def _check_youtube():
        st, body, _ = _probe_http_status_and_body("https://www.youtube.com/premium", proxy_port, timeout=timeout, max_bytes=16384)
        if st == 200:
            low = body.lower()
            if "not available in your country" not in low and '"countrycode":"cn"' not in low:
                res["youtube"] = True

    workers = [
        threading.Thread(target=_check_chatgpt, daemon=True),
        threading.Thread(target=_check_claude, daemon=True),
        threading.Thread(target=_check_gemini, daemon=True),
        threading.Thread(target=_check_netflix, daemon=True),
        threading.Thread(target=_check_youtube, daemon=True),
    ]
    for t in workers:
        t.start()
    for t in workers:
        t.join(timeout=timeout + 2.0)

    if exit_ip and exit_ip != "-":
        with _UNLOCK_CACHE_LOCK:
            _UNLOCK_CACHE[exit_ip] = {"expires_at": time.time() + 3600, "data": dict(res)}
    return res


def format_unlock_tags(unlocks: dict) -> list:
    """将解锁探测结果转换为简洁徽章列表。"""
    if not isinstance(unlocks, dict):
        return []
    tags = []
    if unlocks.get("chatgpt"):
        tags.append("GPT")
    if unlocks.get("claude"):
        tags.append("Claude")
    if unlocks.get("gemini"):
        tags.append("Gemini")
    nf = unlocks.get("netflix")
    if nf == "full":
        tags.append("NF")
    elif nf == "orig":
        tags.append("NF自制")
    if unlocks.get("youtube"):
        tags.append("YT")
    return tags


def collect_unlock_node_sets(rows: list, allowed_by_sub: dict = None) -> tuple:
    """从通过节点中提取实测解锁 AI 与流媒体的前缀节点名列表。"""
    ai_nodes = []
    media_nodes = []
    allowed_pairs = None
    if isinstance(allowed_by_sub, dict):
        allowed_pairs = set()
        for sname, nlist in allowed_by_sub.items():
            for nn in nlist:
                allowed_pairs.add((sname, nn))
    for r in rows:
        if not (r.get("passed") or r.get("verdict") == "PASS"):
            continue
        sname = r.get("subscription") or r.get("sub") or ""
        nname = r.get("orig_name") or r.get("node_name") or r.get("node") or ""
        if allowed_pairs is not None and (sname, nname) not in allowed_pairs:
            continue
        u = r.get("unlocks")
        if not isinstance(u, dict):
            continue
        prefixed = f"[{sname}] {nname}"
        if u.get("chatgpt") or u.get("claude") or u.get("gemini"):
            ai_nodes.append(prefixed)
        if u.get("netflix") == "full" or u.get("youtube"):
            media_nodes.append(prefixed)
    return ai_nodes, media_nodes


def evaluate_purity(info: dict, mode: str, max_risk: float) -> tuple:
    """
    判定节点是否符合纯净 IP 标准，返回 (passed: bool, reason: str)。
    - strict   (严格家宽/ISP): 非机房、非VPN、非代理、非Tor、非滥用，且风险分 <= max_risk
    - standard (标准纯净):     非Tor、非滥用，且 (非机房非代理 OR 风险分极低 <= max_risk 且非公开代理)
    """
    if not info:
        return False, "IP检测失败"
    if info["is_tor"]:
        return False, "Tor节点"
    if info["is_abuser"]:
        return False, "滥用黑名单IP"

    if mode == "strict":
        if info["is_datacenter"]:
            return False, "机房/数据中心IP"
        if info["is_vpn"] or info["is_proxy"]:
            return False, "标记为VPN/代理IP"
        if info["risk_score"] > max_risk:
            return False, f"风险分过高({info['risk_score']:.4f})"
        return True, "严格纯净(家宽/ISP)"
    else:
        if info["is_proxy"]:
            return False, "标记为公开代理IP"
        if not info["is_datacenter"] and not info["is_vpn"] and info["risk_score"] <= max_risk:
            return True, "纯净住宅/ISP"
        if info["is_datacenter"] and not info["is_vpn"] and info["risk_score"] <= min(max_risk, 0.005):
            return True, "低风险原生/干净机房"
        if info["risk_score"] > max_risk:
            return False, f"风险分过高({info['risk_score']:.4f})"
        if info["is_vpn"]:
            return False, "标记为VPN IP"
        return False, "机房IP"


def generate_aggregate_yaml(output_path: str, prov_keys, passed_by_sub: dict, delay_url: str, profiles_dir: str = "", ai_nodes=None, media_nodes=None, rule_options: dict = None):
    """生成基于 proxy-providers 的动态聚合配置，包含规则模式全外网分流、实测解锁分组、地区分组、自定义规则、自动测速与故障转移。"""
    opts = rule_options if isinstance(rule_options, dict) else {}
    enable_ipv6 = bool(opts.get("enable_ipv6", False))
    enable_tun = bool(opts.get("enable_tun", False))
    custom_direct = [d.strip() for d in (opts.get("custom_direct_domains") or []) if d and d.strip()]
    custom_ai = [d.strip() for d in (opts.get("custom_ai_domains") or []) if d and d.strip()]
    custom_proxy = [d.strip() for d in (opts.get("custom_proxy_domains") or []) if d and d.strip()]

    active_providers = []
    all_passed_prefixed = []

    for key, sub in prov_keys:
        orig_names = passed_by_sub.get(sub["name"], [])
        if not orig_names:
            continue
        active_providers.append((key, sub, orig_names))
        prefix = f"[{sub['name']}] "
        for n in orig_names:
            all_passed_prefixed.append(prefix + n)

    if not active_providers:
        return False

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# PureIP 动态聚合订阅（由 pure_ip_scanner.py 自动生成于 {now_str}）",
        "# 说明：采用 proxy-providers 自动同步原订阅更新，并通过 filter 仅保留实测纯净 IP 节点",
        "",
        "mixed-port: 7900",
        "allow-lan: false",
        "mode: rule",
        "log-level: info",
        f"ipv6: {'true' if enable_ipv6 else 'false'}",
        "geodata-mode: true",
        "unified-delay: true",
        "tcp-concurrent: true",
        "find-process-mode: strict",
        "global-client-fingerprint: chrome",
        "",
        "profile:",
        "  store-selected: true",
        "  store-fake-ip: true",
        "",
        "sniffer:",
        "  enable: true",
        "  parse-pure-ip: true",
        "  sniff:",
        "    HTTP:",
        "      ports: [80, 8080-8880]",
        "      override-destination: true",
        "    TLS:",
        "      ports: [443, 8443]",
        "      override-destination: true",
        "    QUIC:",
        "      ports: [443, 8443]",
        "      override-destination: true",
        "  skip-domain:",
        "    - Mijia Cloud",
        "    - +.push.apple.com",
        "",
    ]
    if enable_tun:
        lines.extend([
            "tun:",
            "  enable: true",
            "  stack: system",
            "  auto-route: true",
            "  auto-detect-interface: true",
            "  dns-hijack:",
            "    - any:53",
            "",
        ])
    lines.append("proxy-providers:")

    active_keys = []
    out_dir = os.path.dirname(os.path.abspath(output_path))
    for key, sub, orig_names in active_providers:
        active_keys.append(key)
        prefix = f"[{sub['name']}] "
        regex_filter = "^(" + "|".join(escape_re2(n) for n in orig_names) + ")$"
        safe_filename = f"pureip_{sub['uid'] or key}.yaml"
        safe_path = f"./providers/{safe_filename}"
        sub_url = (sub.get("url") or "").strip()
        if sub_url:
            lines.extend([
                f"  {key}:",
                "    type: http",
                f"    url: {json.dumps(sub_url, ensure_ascii=False)}",
                f"    path: {json.dumps(safe_path, ensure_ascii=False)}",
                "    interval: 86400",
                "    health-check:",
                "      enable: true",
                f"      url: {json.dumps(delay_url)}",
                "      interval: 300",
                "    override:",
                f"      additional-prefix: {json.dumps(prefix, ensure_ascii=False)}",
                f"    filter: {json.dumps(regex_filter, ensure_ascii=False)}",
            ])
        else:
            # 本地订阅无远程 URL，自动降级为 type: file 并同步快照到 providers 目录
            if profiles_dir and sub.get("file"):
                src_file = os.path.join(profiles_dir, sub["file"])
                if os.path.isfile(src_file):
                    dst_file = os.path.join(out_dir, "providers", safe_filename)
                    try:
                        _atomic_copy_file(src_file, dst_file)
                    except Exception:
                        pass
            lines.extend([
                f"  {key}:",
                "    type: file",
                f"    path: {json.dumps(safe_path, ensure_ascii=False)}",
                "    health-check:",
                "      enable: true",
                f"      url: {json.dumps(delay_url)}",
                "      interval: 300",
                "    override:",
                f"      additional-prefix: {json.dumps(prefix, ensure_ascii=False)}",
                f"    filter: {json.dumps(regex_filter, ensure_ascii=False)}",
            ])

    # 检测哪些地区组实际有匹配节点，避免 Mihomo 因空策略组报错
    active_region_groups = []
    matched_in_named_regions = set()
    for r_name, r_pat in REGION_SPECS:
        compiled = re.compile(r_pat)
        hits = [n for n in all_passed_prefixed if compiled.search(n)]
        if hits:
            active_region_groups.append((r_name, r_pat, False))
            matched_in_named_regions.update(hits)

    other_hits = [n for n in all_passed_prefixed if n not in matched_in_named_regions]
    if other_hits:
        active_region_groups.append(("🌍 其他地区纯净", f"(?i){OTHER_EXCLUDE_RE}", True))

    use_yaml = "[" + ", ".join(active_keys) + "]"
    region_names = [g[0] for g in active_region_groups]
    non_hk_regions = [r for r in region_names if "香港" not in r]

    passed_set = set(all_passed_prefixed)
    valid_ai_nodes = [n for n in (ai_nodes or []) if n in passed_set]
    valid_media_nodes = [n for n in (media_nodes or []) if n in passed_set]

    main_proxies = ["⚡ 自动测速", "🔄 故障转移"] + region_names + ["DIRECT"]
    ai_proxies = (["🤖 AI 实测解锁"] if valid_ai_nodes else []) + non_hk_regions + ["🚀 节点选择", "⚡ 自动测速", "🔄 故障转移"]
    media_proxies = (["📺 流媒体实测解锁"] if valid_media_nodes else []) + ["🚀 节点选择", "⚡ 自动测速", "🔄 故障转移"] + region_names
    tg_proxies = ["🚀 节点选择", "⚡ 自动测速", "🔄 故障转移"] + region_names
    final_proxies = ["🚀 节点选择", "⚡ 自动测速", "🔄 故障转移", "DIRECT"]

    def emit_select_group(gname, plist):
        lines.extend([
            "",
            f"  - name: {json.dumps(gname, ensure_ascii=False)}",
            "    type: select",
            "    proxies:",
        ])
        for p in plist:
            lines.append(f"      - {json.dumps(p, ensure_ascii=False)}")

    lines.extend(["", "proxy-groups:"])
    emit_select_group("🚀 节点选择", main_proxies)
    emit_select_group("🤖 AI 服务", ai_proxies)
    emit_select_group("📺 国际流媒体", media_proxies)
    emit_select_group("💬 Telegram", tg_proxies)
    emit_select_group("🐟 漏网之鱼", final_proxies)

    lines.extend([
        "",
        "  - name: ⚡ 自动测速",
        "    type: url-test",
        f"    use: {use_yaml}",
        f"    url: {json.dumps(delay_url)}",
        "    interval: 300",
        "    tolerance: 50",
        "",
        "  - name: 🔄 故障转移",
        "    type: fallback",
        f"    use: {use_yaml}",
        f"    url: {json.dumps(delay_url)}",
        "    interval: 300",
    ])

    if valid_ai_nodes:
        ai_pat = "^(" + "|".join(escape_re2(n) for n in valid_ai_nodes) + ")$"
        lines.extend([
            "",
            "  - name: 🤖 AI 实测解锁",
            "    type: url-test",
            f"    use: {use_yaml}",
            f"    url: {json.dumps(delay_url)}",
            "    interval: 300",
            "    tolerance: 50",
            f"    filter: {json.dumps(ai_pat, ensure_ascii=False)}",
        ])

    if valid_media_nodes:
        media_pat = "^(" + "|".join(escape_re2(n) for n in valid_media_nodes) + ")$"
        lines.extend([
            "",
            "  - name: 📺 流媒体实测解锁",
            "    type: url-test",
            f"    use: {use_yaml}",
            f"    url: {json.dumps(delay_url)}",
            "    interval: 300",
            "    tolerance: 50",
            f"    filter: {json.dumps(media_pat, ensure_ascii=False)}",
        ])

    for r_name, r_pat, is_exclude in active_region_groups:
        lines.extend([
            "",
            f"  - name: {json.dumps(r_name, ensure_ascii=False)}",
            "    type: url-test",
            f"    use: {use_yaml}",
            f"    url: {json.dumps(delay_url)}",
            "    interval: 300",
            "    tolerance: 50",
            f"    {'exclude-filter' if is_exclude else 'filter'}: {json.dumps(r_pat, ensure_ascii=False)}",
        ])

    custom_direct_lines = [f"  - DOMAIN-SUFFIX,{d},DIRECT" for d in custom_direct]
    custom_ai_lines = [f"  - DOMAIN-SUFFIX,{d},🤖 AI 服务" for d in custom_ai]
    custom_proxy_lines = [f"  - DOMAIN-SUFFIX,{d},🚀 节点选择" for d in custom_proxy]

    lines.extend([
        "",
        "rules:",
        "  # 1. 局域网、私有地址与自定义直连",
        "  - GEOSITE,private,DIRECT",
        "  - GEOIP,private,DIRECT,no-resolve",
    ] + custom_direct_lines + [
        "",
        "  # 2. AI 服务分流（优先实测解锁与非香港纯净节点）",
    ] + custom_ai_lines + [
        "  - GEOSITE,openai,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,openai.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,chatgpt.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,oaistatic.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,oaiusercontent.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,anthropic.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,claude.ai,🤖 AI 服务",
        "  # Gemini 桌面端进程与核心域名（配合 find-process-mode: strict，无需 TUN 即可拦截走系统代理的流量）",
        "  - PROCESS-NAME,Gemini.exe,🤖 AI 服务",
        "  - PROCESS-NAME,GoogleGemini.exe,🤖 AI 服务",
        "  - PROCESS-NAME,Gemini,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,gemini.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,gemini.google,🤖 AI 服务",
        "  - DOMAIN,gemini.gstatic.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,deepmind.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,deepmind.google,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,generativeai.google,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,ai.google.dev,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,aistudio.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,makersuite.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,bard.google.com,🤖 AI 服务",
        "  # Gemini 桌面端后端 API、OAuth 登录与附件域名（防止落入 GEOSITE,google 后走香港节点）",
        "  - DOMAIN-SUFFIX,generativelanguage.googleapis.com,🤖 AI 服务",
        "  - DOMAIN,proactivebackend-pa.googleapis.com,🤖 AI 服务",
        "  - DOMAIN,alkalimakersuite-pa.clients6.google.com,🤖 AI 服务",
        "  - DOMAIN,geller-pa.googleapis.com,🤖 AI 服务",
        "  - DOMAIN,robinfrontend-pa.googleapis.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,oauth2.googleapis.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,accounts.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,clients6.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,clients4.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,apis.google.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,googleapis.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,googleusercontent.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,perplexity.ai,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,x.ai,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,grok.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,copilot.microsoft.com,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,cursor.sh,🤖 AI 服务",
        "  - DOMAIN-SUFFIX,poe.com,🤖 AI 服务",
        "",
        "  # 3. Telegram 与国际流媒体",
        "  - GEOSITE,telegram,💬 Telegram",
        "  - GEOIP,telegram,💬 Telegram,no-resolve",
        "  - GEOSITE,youtube,📺 国际流媒体",
        "  - GEOSITE,netflix,📺 国际流媒体",
        "  - GEOIP,netflix,📺 国际流媒体,no-resolve",
        "  - GEOSITE,disney,📺 国际流媒体",
        "  - GEOSITE,spotify,📺 国际流媒体",
        "",
        "  # 4. 所有常见与非中国外网（放在 CN 规则之前，防止被误判直连）",
    ] + custom_proxy_lines + [
        "  - GEOSITE,google,🚀 节点选择",
        "  - GEOSITE,github,🚀 节点选择",
        "  - GEOSITE,twitter,🚀 节点选择",
        "  - GEOSITE,facebook,🚀 节点选择",
        "  - GEOSITE,gfw,🚀 节点选择",
        "  - GEOSITE,geolocation-!cn,🚀 节点选择",
        "",
        "  # 5. 国内直连",
        "  - GEOSITE,cn,DIRECT",
        "  - GEOIP,CN,DIRECT,no-resolve",
        "",
        "  # 6. 兜底全部走代理，确保规则模式下可访问所有外网",
        "  - MATCH,🐟 漏网之鱼",
        "",
    ])

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return True


DEFAULT_STUDIO_SETTINGS = {
    "enable_ipv6": False,
    "enable_tun": False,
    "custom_ai_domains": [],
    "custom_direct_domains": [],
    "custom_proxy_domains": [],
    "webhook_url": "",
    "toast_notify": True,
    "alert_min_passed": 0,
}


def load_studio_settings(script_dir: str) -> dict:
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
    cur = load_studio_settings(script_dir)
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
        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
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
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)[:120]


def send_scan_notification(title: str, message: str, settings: dict = None, is_alert: bool = False) -> dict:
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


def load_endpoints(script_dir: str, args):
    cfg_path = os.path.join(script_dir, "endpoints.json")
    cfg = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
        except Exception:
            cfg = {}

    primary_api = args.purity_api or cfg.get("primary_api", "")
    fallback_api = args.fallback_api or cfg.get("fallback_api", "")
    delay_url = args.delay_url or cfg.get("delay_url", "")
    return primary_api, fallback_api, delay_url, cfg_path


def is_clash_verge_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq clash-verge.exe"],
            stderr=subprocess.DEVNULL,
            timeout=5,
            text=True,
            errors="replace",
        )
        return "clash-verge.exe" in out.lower()
    except Exception:
        return False


def _atomic_copy_file(src_path: str, dst_path: str):
    """原子覆盖目标文件，避免 Clash Verge 正在读取时读到半截内容。"""
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = dst_path + ".pureip.tmp"
    shutil.copy2(src_path, tmp_path)
    os.replace(tmp_path, dst_path)


def trigger_mihomo_hot_reload(clash_dir: str, updated_yaml_path: str = "") -> bool:
    """尝试读取运行中客户端的 external-controller 配置并触发 Mihomo 无缝热重载。"""
    if not clash_dir or not os.path.isdir(clash_dir):
        return False
    controller = ""
    secret = ""
    for fname in ("clash-verge.yaml", "config.yaml", "verge.yaml"):
        fpath = os.path.join(clash_dir, fname)
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for raw in f:
                    s = raw.strip()
                    if not controller and s.startswith("external-controller:"):
                        val = s.split(":", 1)[1].strip().strip("'\"")
                        if val and ":" in val:
                            controller = val
                    elif not secret and s.startswith("secret:"):
                        secret = s.split(":", 1)[1].strip().strip("'\"")
        except OSError:
            continue
        if controller:
            break
    if not controller:
        return False
    try:
        host_part, port_part = controller.rsplit(":", 1)
        host = host_part.strip() or "127.0.0.1"
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        port = int(port_part.strip())
        import http.client
        conn = http.client.HTTPConnection(host, port, timeout=3.0)
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        if updated_yaml_path and os.path.isfile(updated_yaml_path):
            body = json.dumps({"path": os.path.abspath(updated_yaml_path)}).encode("utf-8")
            conn.request("PUT", "/configs?force=true", body=body, headers=headers)
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return 200 <= resp.status < 300
        conn.close()
    except Exception:
        return False
    return False


def install_to_clash_verge(
    clash_dir: str,
    yaml_path: str,
    profile_uid: str = "LPureIPAggr1",
    profile_name: str = "纯净IP动态聚合",
    silent: bool = False,
    target_profile_name: str = "",
):
    """优先原地更新 Clash Verge 中已导入的节点文件；若尚未导入则注册到 profiles.yaml。"""
    profiles_dir = os.path.join(clash_dir, "profiles")
    profiles_yaml = os.path.join(clash_dir, "profiles.yaml")
    verge_running = is_clash_verge_running()

    existing_profiles = find_imported_pureip_profiles(clash_dir, profile_uid, target_profile_name)
    updated_targets = []

    if existing_profiles:
        for prof in existing_profiles:
            _atomic_copy_file(yaml_path, prof["path"])
            updated_targets.append(prof)

        backup_path = None
        if not verge_running and os.path.isfile(profiles_yaml):
            now_ts = int(time.time())
            backup_path = profiles_yaml + ".bak"
            shutil.copy2(profiles_yaml, backup_path)
            with open(profiles_yaml, "r", encoding="utf-8") as f:
                p_content = f.read()
            changed = False
            for prof in updated_targets:
                uid = prof.get("uid", "")
                if uid and f"uid: {uid}" in p_content:
                    pattern = re.compile(rf"(- uid: {re.escape(uid)}\b[\s\S]*?\bupdated:\s*)\d+")
                    p_content, cnt = pattern.subn(rf"\g<1>{now_ts}", p_content, count=1)
                    if cnt > 0:
                        changed = True
            if changed:
                with open(profiles_yaml, "w", encoding="utf-8") as f:
                    f.write(p_content)

        return updated_targets, backup_path, verge_running, True

    target_file = f"{profile_uid}.yaml"
    target_path = os.path.join(profiles_dir, target_file)
    _atomic_copy_file(yaml_path, target_path)
    fallback_target = [{"uid": profile_uid, "name": profile_name, "file": target_file, "path": target_path}]

    if verge_running:
        if not silent:
            try:
                subprocess.Popen(["explorer", f"/select,{os.path.normpath(yaml_path)}"])
            except Exception:
                pass
        return fallback_target, None, True, False

    now_ts = int(time.time())
    backup_path = profiles_yaml + ".bak"
    shutil.copy2(profiles_yaml, backup_path)

    with open(profiles_yaml, "r", encoding="utf-8") as f:
        p_content = f.read()

    if f"uid: {profile_uid}" in p_content:
        pattern = re.compile(rf"(- uid: {re.escape(profile_uid)}\b[\s\S]*?\bupdated:\s*)\d+")
        new_content, count = pattern.subn(rf"\g<1>{now_ts}", p_content, count=1)
        if count > 0:
            with open(profiles_yaml, "w", encoding="utf-8") as f:
                f.write(new_content)
    else:
        entry = (
            f"\n- uid: {profile_uid}\n"
            f"  type: local\n"
            f"  name: {profile_name}\n"
            f"  file: {target_file}\n"
            f"  desc: 实测纯净IP动态聚合订阅\n"
            f"  updated: {now_ts}\n"
        )
        with open(profiles_yaml, "w", encoding="utf-8") as f:
            f.write(p_content.rstrip() + entry)

    return fallback_target, backup_path, False, False


SCHEDULE_TASK_NAME = "ClashVergePureIPScanner"


def _resolve_pythonw_exe() -> str:
    exe = sys.executable or "python"
    if exe.lower().endswith("python.exe"):
        candidate = exe[:-10] + "pythonw.exe"
        if os.path.isfile(candidate):
            return candidate
    return exe


def append_schedule_history(script_dir: str, message: str):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    hist_path = os.path.join(script_dir, "schedule_history.log")
    try:
        with open(hist_path, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def install_windows_schedule(
    script_path: str,
    freq: str = "DAILY",
    start_time: str = "04:00",
    interval: int = 1,
    mode: str = "standard",
    max_risk: float = 0.01,
    workers: int = 8,
    clash_dir: str = "",
    profile_name: str = "",
    dedup_ip: int = 0,
    probe_unlock: bool = False,
):
    """通过 Windows 计划任务（schtasks）注册定时后台静默扫描与节点文件更新。"""
    if os.name != "nt":
        print("[错误] 内置定时任务注册仅支持 Windows 系统，Linux/macOS 请使用 crontab。")
        return False

    freq_upper = freq.upper()
    if freq_upper not in ("DAILY", "HOURLY", "WEEKLY"):
        print(f"[错误] 不支持的定时频率：{freq}（可选 DAILY / HOURLY / WEEKLY）")
        return False
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", start_time):
        print(f"[错误] 时间格式无效：{start_time}（请使用 24 小时制 HH:MM，例如 04:00）")
        return False

    py_exe = _resolve_pythonw_exe()
    cmd_parts = [
        f'"{py_exe}"',
        "-X",
        "utf8",
        f'"{os.path.abspath(script_path)}"',
        "--install",
        "--silent",
        "--mode",
        mode,
        "--max-risk",
        str(max_risk),
        "--workers",
        str(workers),
    ]
    if dedup_ip and int(dedup_ip) > 0:
        cmd_parts.extend(["--dedup-ip", str(int(dedup_ip))])
    if probe_unlock:
        cmd_parts.append("--probe-unlock")
    if clash_dir:
        cmd_parts.extend(["--clash-dir", f'"{clash_dir}"'])
    if profile_name:
        cmd_parts.extend(["--profile-name", f'"{profile_name}"'])

    tr_cmd = " ".join(cmd_parts)
    schtasks_args = [
        "schtasks",
        "/Create",
        "/F",
        "/TN",
        SCHEDULE_TASK_NAME,
        "/SC",
        freq_upper,
        "/ST",
        start_time,
        "/TR",
        tr_cmd,
    ]
    if interval > 1:
        schtasks_args.extend(["/MO", str(interval)])

    res = subprocess.run(schtasks_args, capture_output=True, text=True, errors="replace")
    if res.returncode == 0:
        freq_desc = {
            "DAILY": f"每 {interval} 天" if interval > 1 else "每天",
            "HOURLY": f"每 {interval} 小时",
            "WEEKLY": f"每 {interval} 周" if interval > 1 else "每周",
        }[freq_upper]
        print(f"[成功] 已注册 Windows 定时任务「{SCHEDULE_TASK_NAME}」!")
        print(f"  - 执行计划：{freq_desc}（起始时间 {start_time}）")
        print(f"  - 筛选模式：{mode}（后台静默运行，自动原地更新已导入节点文件）")
        print(f"  - 运行日志：{os.path.join(os.path.dirname(os.path.abspath(script_path)), 'schedule_history.log')}")
        return True
    else:
        print(f"[错误] 注册定时任务失败：{res.stderr.strip() or res.stdout.strip()}")
        return False


def remove_windows_schedule():
    if os.name != "nt":
        print("[错误] 仅支持 Windows 系统。")
        return False
    res = subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", SCHEDULE_TASK_NAME],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if res.returncode == 0:
        print(f"[成功] 已删除 Windows 定时任务「{SCHEDULE_TASK_NAME}」。")
        return True
    print(f"[提示] 未能删除定时任务（可能尚未创建）：{res.stderr.strip() or res.stdout.strip()}")
    return False


def show_windows_schedule_status(script_dir: str):
    if os.name != "nt":
        print("[错误] 仅支持 Windows 系统。")
        return
    res = subprocess.run(
        ["schtasks", "/Query", "/TN", SCHEDULE_TASK_NAME, "/V", "/FO", "LIST"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if res.returncode == 0:
        print(f"=== 定时任务「{SCHEDULE_TASK_NAME}」当前状态 ===")
        for line in res.stdout.splitlines():
            if any(k in line for k in ("TaskName", "Status", "Next Run Time", "Last Run Time", "Last Result", "Schedule Type", "Start Time", "任务名", "状态", "下次运行时间", "上次运行时间", "上次结果", "计划类型", "开始时间")):
                print(" ", line.strip())
    else:
        print(f"[提示] 当前尚未注册定时任务「{SCHEDULE_TASK_NAME}」。")

    hist_path = os.path.join(script_dir, "schedule_history.log")
    if os.path.isfile(hist_path):
        try:
            with open(hist_path, "r", encoding="utf-8", errors="replace") as f:
                recent = f.readlines()[-10:]
            if recent:
                print("\n=== 最近定时执行记录 ===")
                for r in recent:
                    print(" ", r.rstrip())
        except Exception:
            pass


def interactive_schedule_menu(script_path: str, args):
    script_dir = os.path.dirname(os.path.abspath(script_path))
    while True:
        print("\n============================================================")
        print("  定时自动扫描与节点更新管理（Windows 计划任务）")
        print("============================================================")
        print("  [1] 开启/修改：每天定时自动扫描并更新已导入节点文件")
        print("  [2] 开启/修改：每隔 N 小时自动扫描并更新已导入节点文件")
        print("  [3] 查看当前定时任务状态与最近运行记录")
        print("  [4] 取消（删除）定时任务")
        print("  [0] 返回主菜单")
        try:
            sub = input("请选择 [0-4]：").strip()
        except (EOFError, KeyboardInterrupt):
            return

        if sub == "1":
            try:
                t = input("请输入每天执行时间（24小时制 HH:MM，直接回车默认 04:00）：").strip() or "04:00"
                m_in = input("请选择模式 [1] 标准纯净(默认) / [2] 严格家宽：").strip()
                pname = input("指定要更新的已导入配置名（直接回车自动识别 PureIP_Aggregate / 纯净IP动态聚合）：").strip()
            except (EOFError, KeyboardInterrupt):
                return
            mode = "strict" if m_in == "2" else "standard"
            install_windows_schedule(
                script_path,
                freq="DAILY",
                start_time=t,
                interval=1,
                mode=mode,
                max_risk=args.max_risk,
                workers=args.workers,
                clash_dir=args.clash_dir,
                profile_name=pname,
            )
        elif sub == "2":
            try:
                hrs_str = input("请输入间隔小时数（如 6 或 12，直接回车默认 12）：").strip() or "12"
                hrs = max(1, min(int(hrs_str), 23))
                t = input("请输入首次起始时间（HH:MM，直接回车默认 04:00）：").strip() or "04:00"
                m_in = input("请选择模式 [1] 标准纯净(默认) / [2] 严格家宽：").strip()
                pname = input("指定要更新的已导入配置名（直接回车自动识别）：").strip()
            except (EOFError, KeyboardInterrupt, ValueError):
                print("[提示] 输入格式无效，已取消。")
                continue
            mode = "strict" if m_in == "2" else "standard"
            install_windows_schedule(
                script_path,
                freq="HOURLY",
                start_time=t,
                interval=hrs,
                mode=mode,
                max_risk=args.max_risk,
                workers=args.workers,
                clash_dir=args.clash_dir,
                profile_name=pname,
            )
        elif sub == "3":
            show_windows_schedule_status(script_dir)
        elif sub == "4":
            remove_windows_schedule()
        elif sub == "0" or not sub:
            return


def detect_default_clash_dir(script_dir: str) -> str:
    parent = os.path.dirname(script_dir)
    if os.path.isfile(os.path.join(parent, "profiles.yaml")):
        return parent
    appdata = os.environ.get("APPDATA", "")
    default_verge = os.path.join(appdata, "io.github.clash-verge-rev.clash-verge-rev")
    if os.path.isdir(default_verge):
        return default_verge
    return parent


class _TeeStream:
    def __init__(self, orig, log_file):
        self._orig = orig
        self._log = log_file

    def write(self, data):
        try:
            self._orig.write(data)
        except Exception:
            pass
        try:
            self._log.write(data)
            self._log.flush()
        except Exception:
            pass

    def flush(self):
        try:
            self._orig.flush()
        except Exception:
            pass
        try:
            self._log.flush()
        except Exception:
            pass


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_clash_dir = detect_default_clash_dir(script_dir)

    try:
        _log_fp = open(os.path.join(script_dir, "last_run.log"), "w", encoding="utf-8")
        if isinstance(sys.stdout, _TeeStream):
            try:
                sys.stdout._log.close()
            except Exception:
                pass
            sys.stdout._log = _log_fp
            if isinstance(sys.stderr, _TeeStream):
                sys.stderr._log = _log_fp
        else:
            sys.stdout = _TeeStream(sys.stdout, _log_fp)
            sys.stderr = _TeeStream(sys.stderr, _log_fp)
    except Exception:
        pass

    with PRIMARY_ERR_LOCK:
        PRIMARY_API_ERRORS.clear()

    parser = argparse.ArgumentParser(description="Clash Verge Rev 纯净 IP 节点筛选与聚合工具")
    parser.add_argument("--clash-dir", default=default_clash_dir, help="Clash Verge 数据目录")
    parser.add_argument("--mihomo", default="", help="手动指定 verge-mihomo.exe 路径")
    parser.add_argument("--purity-api", default="", help="主 IP 纯净度检测接口 URL（如 ipapi.is 接口）")
    parser.add_argument("--fallback-api", default="", help="备用 IP 检测接口 URL（如 ip-api.com 接口）")
    parser.add_argument("--delay-url", default="", help="延迟测速 URL（如 generate_204）")
    parser.add_argument(
        "--mode",
        choices=["standard", "strict"],
        default="standard",
        help="筛选模式：standard=标准纯净(默认)，strict=严格家宽/ISP",
    )
    parser.add_argument("--max-risk", type=float, default=0.01, help="最大允许风险分 (默认 0.01)")
    parser.add_argument("--max-delay", type=int, default=5000, help="延迟测试超时毫秒数 (默认 5000)")
    parser.add_argument("--workers", type=int, default=8, help="并发检测线程数 (默认 8)")
    parser.add_argument("--dedup-ip", type=int, default=0, help="同出口 IP 去重上限（0 表示不去重，如 1 或 2 表示每个落地 IP 仅保留延迟最低的 N 条线路）")
    parser.add_argument("--probe-unlock", action="store_true", help="对通过纯净度筛选的节点追加 AI(ChatGPT/Claude/Gemini) 与流媒体(Netflix/YouTube) 真实解锁检测")
    parser.add_argument("--no-cache", action="store_true", help="禁用出口 IP 纯净度本地缓存，强制重新查询检测源")
    parser.add_argument("--cache-ttl", type=int, default=DEFAULT_CACHE_TTL_SECONDS, help="出口 IP 纯净度缓存有效期秒数 (默认 21600)")
    parser.add_argument("--out-dir", default=script_dir, help="报告与聚合配置输出目录")
    parser.add_argument("--interactive", action="store_true", help="交互式选择筛选模式")
    parser.add_argument("--install", action="store_true", help="自动更新已导入的节点文件或导入到 Clash Verge Rev")
    parser.add_argument("--silent", action="store_true", help="后台静默模式（不弹窗、不交互，适合定时任务）")
    parser.add_argument("--profile-name", default="", help="手动指定要原地更新的已导入配置名称或 UID")
    parser.add_argument("--install-schedule", action="store_true", help="注册 Windows 定时任务（后台自动扫描并更新）")
    parser.add_argument("--remove-schedule", action="store_true", help="删除已注册的 Windows 定时任务")
    parser.add_argument("--schedule-status", action="store_true", help="查看当前 Windows 定时任务状态与历史日志")
    parser.add_argument("--schedule-freq", choices=["DAILY", "HOURLY", "WEEKLY"], default="DAILY", help="定时频率（默认 DAILY）")
    parser.add_argument("--schedule-time", default="04:00", help="定时起始时间 HH:MM（默认 04:00）")
    parser.add_argument("--schedule-interval", type=int, default=1, help="定时步长（如 HOURLY 配合 12 表示每 12 小时）")
    args = parser.parse_args()

    if args.install_schedule:
        ok = install_windows_schedule(
            os.path.abspath(__file__),
            freq=args.schedule_freq,
            start_time=args.schedule_time,
            interval=max(1, args.schedule_interval),
            mode=args.mode,
            max_risk=args.max_risk,
            workers=args.workers,
            clash_dir=args.clash_dir,
            profile_name=args.profile_name,
        )
        sys.exit(0 if ok else 1)

    if args.remove_schedule:
        ok = remove_windows_schedule()
        sys.exit(0 if ok else 1)

    if args.schedule_status:
        show_windows_schedule_status(script_dir)
        sys.exit(0)

    if args.interactive and not args.silent:
        while True:
            print("============================================================")
            print("  Clash Verge Rev 纯净 IP 实测筛选与动态聚合生成工具")
            print("============================================================")
            print("请选择操作：")
            print("  [1] 立即扫描 - 标准纯净（推荐：保留家宽/ISP + 低风险原生干净节点）")
            print("  [2] 立即扫描 - 严格家宽/ISP（仅保留非机房、非VPN、极低风险住宅/ISP节点）")
            print("  [3] 定时任务管理（设置/查看/取消自动定时扫描并更新已导入节点）")
            try:
                choice = input("请输入 1 / 2 / 3（直接回车默认 1）：").strip()
            except EOFError:
                choice = "1"
            if choice == "3":
                interactive_schedule_menu(os.path.abspath(__file__), args)
                continue
            args.mode = "strict" if choice == "2" else "standard"
            print(f"\n已选择 [{args.mode}] 模式，开始检测...\n")
            break

    primary_api, fallback_api, delay_url, cfg_path = load_endpoints(script_dir, args)
    if not primary_api and not fallback_api:
        print(f"[提示] 请先在 {cfg_path} 中填写 IP 检测接口 URL（可参考 endpoints.example.json，或通过 --purity-api / --delay-url 传入）。")
        sys.exit(1)
    if not delay_url:
        print(f"[提示] 请先在 {cfg_path} 中填写 delay_url（或通过 --delay-url 传入）。")
        sys.exit(1)

    profiles_yaml = os.path.join(args.clash_dir, "profiles.yaml")
    profiles_dir = os.path.join(args.clash_dir, "profiles")
    if not os.path.isfile(profiles_yaml):
        print(f"[错误] 未找到 profiles.yaml: {profiles_yaml}")
        sys.exit(1)

    mihomo_exe = find_mihomo_exe(args.mihomo)
    if not mihomo_exe and args.interactive:
        print("[提示] 未能自动定位到 verge-mihomo.exe。")
        try:
            manual = input("请将 Clash Verge 安装目录（或 clash-verge.exe / verge-mihomo.exe）拖入此窗口后回车：").strip()
            mihomo_exe = find_mihomo_exe(manual)
        except EOFError:
            pass
    if not mihomo_exe:
        print("[错误] 未能自动找到 verge-mihomo.exe。")
        print("请先打开 Clash Verge Rev，或使用 --mihomo \"C:\\path\\to\\verge-mihomo.exe\" 指定内核路径。")
        sys.exit(1)

    subs = parse_profiles_yaml(profiles_yaml)
    print(f"[1/5] 已读取 {len(subs)} 个远程订阅，内核路径：{mihomo_exe}")

    api_port = pick_free_port(19097)
    secret = "pureip-scan-secret"
    worker_count = max(1, min(args.workers, 16))
    worker_ports = pick_free_ports(worker_count, 17900, exclude={api_port})

    temp_dir = tempfile.mkdtemp(prefix="clash_pureip_")
    temp_cfg_path = os.path.join(temp_dir, "config.yaml")
    proc = None
    mihomo_log_file = None

    try:
        cfg_text, prov_keys = build_temp_mihomo_config(
            subs, profiles_dir, temp_dir, api_port, secret, worker_ports, delay_url
        )
        with open(temp_cfg_path, "w", encoding="utf-8") as f:
            f.write(cfg_text)

        log_path = os.path.join(temp_dir, "mihomo.log")
        mihomo_log_file = open(log_path, "w", encoding="utf-8")

        print(f"[2/5] 正在启动临时 Mihomo 实例（端口 {api_port}，并发 {worker_count}）...")
        proc = subprocess.Popen(
            [mihomo_exe, "-d", temp_dir, "-f", temp_cfg_path],
            stdout=mihomo_log_file,
            stderr=subprocess.STDOUT,
        )

        ready = False
        for _ in range(40):
            if proc.poll() is not None:
                break
            try:
                api_request(api_port, secret, "GET", "/version", timeout=2.0)
                ready = True
                break
            except Exception:
                time.sleep(0.3)

        if not ready:
            try:
                mihomo_log_file.flush()
                with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
                    err_out = lf.read().strip()
            except Exception:
                err_out = ""
            print("[错误] 临时 Mihomo 启动失败或超时。")
            if err_out:
                print("--- Mihomo 日志输出 ---")
                print(err_out[-1500:])
            sys.exit(1)

        proxies_resp = api_request(api_port, secret, "GET", "/proxies", timeout=10.0)
        w0_info = proxies_resp.get("proxies", {}).get("W0", {})
        all_prefixed_nodes = w0_info.get("all", [])

        prefix_map = [(f"[{sub['name']}] ", sub["name"]) for _, sub in prov_keys]
        candidate_nodes = []
        skipped_junk = 0

        for full_name in all_prefixed_nodes:
            sub_name = "Unknown"
            orig_name = full_name
            for pfx, sname in prefix_map:
                if full_name.startswith(pfx):
                    sub_name = sname
                    orig_name = full_name[len(pfx):]
                    break
            if JUNK_NODE_RE.search(orig_name):
                skipped_junk += 1
                continue
            candidate_nodes.append((sub_name, orig_name, full_name))

        print(f"[3/5] 共发现 {len(all_prefixed_nodes)} 个节点（已过滤 {skipped_junk} 个信息提示节点），开始并发测速...")

        encoded_delay_url = urllib.parse.quote(delay_url, safe="")
        alive_nodes = []
        cand_map = {full_name: (sub_name, orig_name) for sub_name, orig_name, full_name in candidate_nodes}
        for key, sub in prov_keys:
            try:
                hc_timeout = max(45.0, min(180.0, len(candidate_nodes) * 0.4 + 25.0))
                api_request(
                    api_port,
                    secret,
                    "GET",
                    f"/providers/proxies/{key}/healthcheck?timeout={args.max_delay}&url={encoded_delay_url}",
                    timeout=hc_timeout,
                )
                pinfo = api_request(api_port, secret, "GET", f"/providers/proxies/{key}", timeout=10.0)
                for px in pinfo.get("proxies", []):
                    fname = px.get("name", "")
                    hist = px.get("history") or []
                    delay = hist[-1].get("delay", 0) if hist else 0
                    if fname in cand_map and delay and delay > 0:
                        sname, oname = cand_map[fname]
                        alive_nodes.append((sname, oname, fname, int(delay)))
            except Exception as e:
                print(f"      - Provider {sub['name']} 测速异常: {e}")

        if not alive_nodes:
            try:
                mihomo_log_file.flush()
                with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
                    mlog = lf.read().strip()
                if mlog:
                    print("    [诊断] Mihomo 运行日志：")
                    print(mlog[-1500:])
            except Exception:
                pass

        print(f"[4/5] 测速完成：{len(alive_nodes)}/{len(candidate_nodes)} 个节点连通，开始实测出口 IP 纯净度（模式：{args.mode}）...")

        ip_cache = IPPurityCache(
            cache_path=os.path.join(script_dir, "ip_purity_cache.json"),
            ttl_seconds=args.cache_ttl,
            enabled=not args.no_cache,
        )
        results = []
        results_lock = threading.Lock()
        done_count = [0]
        total_alive = len(alive_nodes)

        queue_items = list(alive_nodes)
        queue_lock = threading.Lock()

        def worker_loop(worker_idx: int):
            group_name = f"W{worker_idx}"
            port = worker_ports[worker_idx]
            while True:
                with queue_lock:
                    if not queue_items:
                        return
                    sub_name, orig_name, full_name, delay = queue_items.pop(0)

                try:
                    api_request(api_port, secret, "PUT", f"/proxies/{group_name}", {"name": full_name}, timeout=5.0)
                    info = check_ip_purity_via_worker(port, primary_api, fallback_api, timeout=8.0, ip_cache=ip_cache)
                except Exception:
                    info = None

                passed, reason = evaluate_purity(info, args.mode, args.max_risk)
                unlocks = None
                if passed and args.probe_unlock:
                    try:
                        unlocks = probe_unlocks_via_worker(port, exit_ip=(info.get("ip", "") if info else ""), timeout=5.0)
                    except Exception:
                        unlocks = None
                unlock_tags = format_unlock_tags(unlocks)
                row = {
                    "subscription": sub_name,
                    "node_name": orig_name,
                    "delay_ms": delay,
                    "exit_ip": info["ip"] if info else "",
                    "country": info["country"] if info else "",
                    "isp": info["isp"] if info else "",
                    "ip_type": info["ip_type"] if info else "",
                    "is_datacenter": info["is_datacenter"] if info else "",
                    "is_vpn": info["is_vpn"] if info else "",
                    "is_proxy": info["is_proxy"] if info else "",
                    "is_abuser": info["is_abuser"] if info else "",
                    "risk_score": f"{info['risk_score']:.4f}" if info else "",
                    "source": info["source"] if info else "",
                    "unlocks": "/".join(unlock_tags),
                    "_unlocks_obj": unlocks,
                    "verdict": "PASS" if passed else "FAIL",
                    "reason": reason,
                }
                with results_lock:
                    results.append(row)
                    done_count[0] += 1
                    if done_count[0] % 10 == 0 or done_count[0] == total_alive:
                        passed_so_far = sum(1 for x in results if x["verdict"] == "PASS")
                        print(f"    进度：{done_count[0]}/{total_alive}，当前已筛出纯净节点：{passed_so_far}")

        threads = [threading.Thread(target=worker_loop, args=(i,)) for i in range(worker_count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        ip_cache.save()
        results.sort(key=lambda r: (0 if r["verdict"] == "PASS" else 1, float(r["risk_score"] or 9.9), r["delay_ms"]))

        os.makedirs(args.out_dir, exist_ok=True)
        csv_path = os.path.join(args.out_dir, "purity_report.csv")
        fieldnames = [
            "subscription", "node_name", "delay_ms", "exit_ip", "country", "isp",
            "ip_type", "is_datacenter", "is_vpn", "is_proxy", "is_abuser",
            "risk_score", "source", "unlocks", "verdict", "reason",
        ]
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)

        passed_by_sub, dedup_dropped = deduplicate_passed_rows(results, max_per_ip=max(0, args.dedup_ip))
        for r in results:
            if r.get("_unlocks_obj") is not None:
                r["unlocks"] = r["_unlocks_obj"]
        ai_nodes, media_nodes = collect_unlock_node_sets(results, allowed_by_sub=passed_by_sub)
        total_passed = sum(len(v) for v in passed_by_sub.values())
        yaml_path = os.path.join(args.out_dir, "PureIP_Aggregate.yaml")

        cache_note = f"（缓存命中 {ip_cache.hits} 次，实时查询 {ip_cache.misses} 次）" if ip_cache.enabled else ""
        dedup_note = f"，同出口 IP 去重剔除 {dedup_dropped} 条" if dedup_dropped > 0 else ""
        unlock_note = f"，AI解锁 {len(ai_nodes)} / 流媒体解锁 {len(media_nodes)}" if args.probe_unlock else ""
        print(f"\n[5/5] 筛选完成！共筛出 {total_passed} 个纯净 IP 节点（来自 {len(passed_by_sub)} 个订阅）{cache_note}{dedup_note}{unlock_note}：")
        for sname, nodes in passed_by_sub.items():
            print(f"  - {sname}: {len(nodes)} 个")

        if PRIMARY_API_ERRORS:
            print(f"\n[提示] 主检测源部分请求回退到了备用源，示例原因：{PRIMARY_API_ERRORS[0]}")

        studio_cfg = load_studio_settings(script_dir)
        min_alert = int(studio_cfg.get("alert_min_passed", 0) or 0)
        is_low_alert = (min_alert > 0 and total_passed < min_alert) or total_passed == 0
        if args.silent:
            send_scan_notification(
                "PureIP 定时扫描完成" if not is_low_alert else "PureIP 定时扫描告警",
                f"模式 {args.mode} · 通过 {total_passed}/{len(alive_nodes)} 个纯净节点{unlock_note}",
                settings=studio_cfg,
                is_alert=is_low_alert,
            )
        if total_passed > 0:
            generate_aggregate_yaml(
                yaml_path, prov_keys, passed_by_sub, delay_url,
                profiles_dir=profiles_dir, ai_nodes=ai_nodes, media_nodes=media_nodes,
                rule_options=studio_cfg,
            )
            print(f"\n[完成] 动态聚合配置已生成：{yaml_path}")
            print(f"[完成] 实测明细报告已生成：{csv_path}")
            if args.install:
                updated_targets, backup_path, verge_running, updated_existing = install_to_clash_verge(
                    args.clash_dir,
                    yaml_path,
                    silent=args.silent,
                    target_profile_name=args.profile_name,
                )
                target_names = ", ".join(f"{t['name']}({t['file']})" for t in updated_targets)
                if updated_existing:
                    print(f"\n[已原地更新] 已直接覆盖 Clash Verge 中已导入的节点文件：{target_names}")
                    if backup_path:
                        print(f"[备份] 原 profiles.yaml 已备份至：{backup_path}")
                    if verge_running:
                        reloaded = trigger_mihomo_hot_reload(args.clash_dir, updated_targets[0]["path"])
                        if reloaded:
                            print("[热重载] 已通过本地控制接口自动重载 Mihomo 配置，无需手动重选订阅！")
                        else:
                            print("[提示] Clash Verge Rev 正在运行，已跳过修改 profiles.yaml 防止冲突；在「订阅」中重新点击一下该配置（或下次启动）即可加载最新节点。")
                    if args.silent:
                        append_schedule_history(
                            script_dir,
                            f"SUCCESS mode={args.mode} alive={len(alive_nodes)} passed={total_passed} updated={target_names}",
                        )
                elif verge_running:
                    print("\n[操作提示] 尚未检测到已导入的纯净 IP 配置，且 Clash Verge Rev 正在运行。")
                    if not args.silent:
                        print("已自动为你打开资源管理器并选中 PureIP_Aggregate.yaml：")
                        print("  👉 首次使用请把它拖进 Clash Verge Rev 的「订阅」页面；以后每次定时或手动扫描都会自动原地更新它！")
                    else:
                        append_schedule_history(
                            script_dir,
                            f"PENDING_IMPORT mode={args.mode} alive={len(alive_nodes)} passed={total_passed} (未检测到已导入配置，请先拖入一次 PureIP_Aggregate.yaml)",
                        )
                else:
                    print(f"[已自动导入] 已写入 Clash Verge 订阅：{target_names}")
                    print(f"[备份] 原 profiles.yaml 已备份至：{backup_path}")
                    print("\n现在打开 Clash Verge Rev，在「订阅」中切换到「纯净IP动态聚合」（规则模式）即可使用。")
                    if args.silent:
                        append_schedule_history(
                            script_dir,
                            f"SUCCESS_NEW mode={args.mode} alive={len(alive_nodes)} passed={total_passed} imported={target_names}",
                        )
            else:
                print("\n使用方法：打开 Clash Verge Rev -> 订阅(Profiles) -> 将 PureIP_Aggregate.yaml 直接拖入窗口即可启用！")
        else:
            print("\n[提示] 当前筛选条件下未命中节点，可尝试放宽 --mode standard 或调高 --max-risk 0.02 后重试。")
            print(f"[完成] 实测明细报告已生成：{csv_path}")
            if args.silent:
                append_schedule_history(
                    script_dir,
                    f"NO_MATCH mode={args.mode} alive={len(alive_nodes)} passed=0 (保留原有节点文件未覆盖)",
                )

    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if mihomo_log_file is not None:
            try:
                mihomo_log_file.close()
            except Exception:
                pass
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    if "--interactive" in sys.argv:
        while True:
            try:
                main()
            except SystemExit as e:
                if e.code not in (0, None):
                    print(f"\n[提示] 本次扫描未正常完成（退出码：{e.code}）。")
            except KeyboardInterrupt:
                print("\n[提示] 已手动中断本次扫描。")
            print("\n============================================================")
            print("  [1] 再次扫描（可重新选择标准/严格模式）")
            print("  [2] 退出程序")
            print("============================================================")
            try:
                act = input("请选择 1 或 2（直接回车默认退出）：").strip().lower()
            except (EOFError, KeyboardInterrupt):
                break
            if act in ("1", "r", "y", "yes"):
                print("\n")
                continue
            break
    else:
        main()