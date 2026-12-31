#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PureIP Studio v4.0 (Atlas) — 极致简约空间玻璃风多客户端纯净 IP 筛选桌面应用
- 默认自动检测运行中代理软件（Clash Verge Rev / Bettbox / FlClash / Clash Party / Clash Nyanpasu / Clash for Windows / 自定义目录）
- Obsidian Aether（默认曜黑玻璃）与 Alabaster Daylight（瓷白极简）双主题一键切换
- GPU 加速 60 FPS HiDPI Canvas 2D 光纤贝塞尔传输、通过双波纹+微粒迸发、淘汰虚线微震动效，固定几何 + tabular-nums 零抖动
"""

import argparse
import contextlib
import csv
import io
import json
import os
import queue
import secrets
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR

for _p in (APP_DIR, BUNDLE_DIR):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

import pure_ip_scanner as scanner
from core.diff import compute_scan_diff, write_csv_report as _write_csv_report
from core.web_assets import load_web_asset, render_studio_index

APP_TITLE = "PureIP Studio"
APP_VERSION = "6.3"
_SCHEME = "http"
_HOST = "127.0.0.1"
STUDIO_TOKEN = secrets.token_hex(24)


# =============================================================================
# 1. 多代理客户端自动检测、订阅解析与导入/原地更新适配器
# =============================================================================

PROXY_CLIENT_SPECS = [
    {
        "id": "clash_verge_rev",
        "name": "Clash Verge Rev",
        "processes": ["clash-verge.exe", "clash-verge-rev.exe"],
        "data_dirs": [os.path.join("%APPDATA%", "io.github.clash-verge-rev.clash-verge-rev")],
        "core_names": ["verge-mihomo.exe", "verge-mihomo-alpha.exe", "mihomo.exe"],
        "style": "verge",
    },
    {
        "id": "bettbox",
        "name": "Bettbox",
        "processes": ["bettbox.exe"],
        "data_dirs": [
            os.path.join("%APPDATA%", "com.bettbox", "bettbox"),
            os.path.join("%APPDATA%", "com.bettbox", "clash"),
            os.path.join("%APPDATA%", "Bettbox"),
            os.path.join("%APPDATA%", "bettbox"),
            os.path.join("%LOCALAPPDATA%", "Bettbox"),
            os.path.join("%APPDATA%", "appshubcc", "Bettbox"),
        ],
        "core_names": ["mihomo.exe", "FlClashCore.exe", "BettboxCore.exe", "clash-meta.exe"],
        "style": "flclash",
    },
    {
        "id": "flclash",
        "name": "FlClash",
        "processes": ["flclash.exe"],
        "data_dirs": [
            os.path.join("%APPDATA%", "com.follow", "clash"),
            os.path.join("%APPDATA%", "FlClash"),
        ],
        "core_names": ["FlClashCore.exe", "mihomo.exe"],
        "style": "flclash",
    },
    {
        "id": "clash_party",
        "name": "Clash Party (Mihomo Party)",
        "processes": ["mihomo-party.exe", "clash-party.exe"],
        "data_dirs": [
            os.path.join("%APPDATA%", "clash-party"),
            os.path.join("%APPDATA%", "mihomo-party"),
        ],
        "core_names": ["mihomo.exe", "mihomo-alpha.exe"],
        "style": "party",
    },
    {
        "id": "clash_nyanpasu",
        "name": "Clash Nyanpasu",
        "processes": ["clash-nyanpasu.exe"],
        "data_dirs": [
            os.path.join("%APPDATA%", "Clash Nyanpasu", "config"),
            os.path.join("%APPDATA%", "clash-nyanpasu"),
        ],
        "core_names": ["mihomo.exe", "clash-rs.exe", "clash.exe"],
        "style": "verge",
    },
    {
        "id": "clash_for_windows",
        "name": "Clash for Windows",
        "processes": ["clash for windows.exe"],
        "data_dirs": [os.path.join("%USERPROFILE%", ".config", "clash")],
        "core_names": ["clash-win64.exe", "mihomo.exe", "clash.exe"],
        "style": "cfw",
    },
]


def _expand_win_path(path_tpl: str) -> str:
    return os.path.normpath(os.path.expandvars(os.path.expanduser(path_tpl)))


def get_running_windows_processes() -> set:
    names = set()
    if os.name != "nt":
        return names
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=5,
            creationflags=flags,
        )
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line.startswith('"'):
                continue
            proc = line.split('"', 2)[1].strip().lower()
            if proc:
                names.add(proc)
    except Exception:
        pass
    return names


def _find_process_exe_dir(proc_names: list) -> str:
    if os.name != "nt" or not proc_names:
        return ""
    targets = [p[:-4] if p.lower().endswith(".exe") else p for p in proc_names]
    ps_names = ",".join(f"'{t}'" for t in targets)
    cmd = (
        f"$p = Get-Process -Name {ps_names} -ErrorAction SilentlyContinue | "
        f"Select-Object -First 1 -ExpandProperty Path; if ($p) {{ Write-Output $p }}"
    )
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
            creationflags=flags,
        )
        exe_path = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
        if exe_path and os.path.isfile(exe_path):
            return os.path.dirname(exe_path)
    except Exception:
        pass
    return ""


def _probe_client_data_dir(spec: dict, exe_dir: str = "") -> str:
    candidates = [_expand_win_path(p) for p in spec["data_dirs"]]
    if exe_dir:
        candidates.extend([os.path.join(exe_dir, "data"), os.path.join(exe_dir, ".config"), exe_dir])
    appdata = os.environ.get("APPDATA", "")
    if appdata and os.path.isdir(appdata):
        kw = spec["id"].replace("_", "").lower()
        short_kw = spec["name"].split()[0].lower()
        try:
            for entry in os.listdir(appdata):
                el = entry.lower()
                if short_kw in el or kw in el:
                    full = os.path.join(appdata, entry)
                    if os.path.isdir(full):
                        candidates.append(full)
                        for sub in os.listdir(full):
                            sub_full = os.path.join(full, sub)
                            if os.path.isdir(sub_full) and (
                                os.path.isdir(os.path.join(sub_full, "profiles"))
                                or os.path.isfile(os.path.join(sub_full, "profiles.yaml"))
                                or os.path.isfile(os.path.join(sub_full, "config.json"))
                            ):
                                candidates.append(sub_full)
        except OSError:
            pass

    seen = set()
    for d in candidates:
        nd = os.path.normpath(d)
        if nd in seen or not os.path.isdir(nd):
            continue
        seen.add(nd)
        if (
            os.path.isdir(os.path.join(nd, "profiles"))
            or os.path.isfile(os.path.join(nd, "profiles.yaml"))
            or os.path.isfile(os.path.join(nd, "profile.yaml"))
            or os.path.isfile(os.path.join(nd, "config.json"))
        ):
            return nd
    for d in candidates:
        if os.path.isdir(d):
            return os.path.normpath(d)
    return ""


def detect_proxy_clients(custom_dir: str = "") -> list:
    running_procs = get_running_windows_processes()
    detected = []
    for spec in PROXY_CLIENT_SPECS:
        is_running = any(p.lower() in running_procs for p in spec["processes"])
        exe_dir = _find_process_exe_dir(spec["processes"]) if is_running else ""
        data_dir = _probe_client_data_dir(spec, exe_dir=exe_dir)
        installed = bool(data_dir)
        if is_running or installed:
            detected.append({
                "id": spec["id"],
                "name": spec["name"],
                "style": spec["style"],
                "running": is_running,
                "installed": installed,
                "data_dir": data_dir,
                "exe_dir": exe_dir,
                "core_names": spec["core_names"],
            })

    default_dir = scanner.detect_default_clash_dir(APP_DIR)
    if default_dir and os.path.isdir(default_dir):
        if not any(os.path.normcase(c["data_dir"]) == os.path.normcase(default_dir) for c in detected if c["data_dir"]):
            detected.append({
                "id": "clash_verge_rev",
                "name": "Clash Verge Rev",
                "style": "verge",
                "running": scanner.is_clash_verge_running(),
                "installed": True,
                "data_dir": default_dir,
                "exe_dir": "",
                "core_names": ["verge-mihomo.exe", "mihomo.exe"],
            })

    if custom_dir and os.path.isdir(custom_dir):
        detected.append({
            "id": "custom",
            "name": "自定义代理目录",
            "style": "generic",
            "running": False,
            "installed": True,
            "data_dir": os.path.normpath(custom_dir),
            "exe_dir": "",
            "core_names": ["verge-mihomo.exe", "mihomo.exe", "FlClashCore.exe"],
        })

    detected.sort(key=lambda c: (0 if c["running"] else 1, 0 if c["data_dir"] else 1))
    return detected


def find_mihomo_for_client(client_info: dict = None, user_path: str = None) -> str:
    if user_path and os.path.isfile(user_path):
        return user_path
    if client_info:
        search_roots = []
        if client_info.get("exe_dir"):
            search_roots.append(client_info["exe_dir"])
        if client_info.get("data_dir"):
            search_roots.append(client_info["data_dir"])
        core_names = [n.lower() for n in client_info.get("core_names", [])]
        for root in search_roots:
            if not root or not os.path.isdir(root):
                continue
            for dirpath, _, filenames in os.walk(root):
                for fn in filenames:
                    fl = fn.lower()
                    if fl in core_names or ("mihomo" in fl and fl.endswith(".exe")) or fl == "flclashcore.exe":
                        return os.path.join(dirpath, fn)
    return scanner.find_mihomo_exe(user_path)


def _extract_subs_from_generic_client(data_dir: str) -> list:
    for idx_name in ("profiles.yaml", "profile.yaml"):
        p = os.path.join(data_dir, idx_name)
        if os.path.isfile(p):
            subs = scanner.parse_profiles_yaml(p)
            if subs:
                return subs

    cfw_list = os.path.join(data_dir, "profiles", "list.yml")
    if os.path.isfile(cfw_list):
        subs = scanner.parse_profiles_yaml(cfw_list)
        if subs:
            return subs

    url_map = {}
    proto_prefixes = (f"{_SCHEME}://", f"{_SCHEME}s://")
    for cfg_name in ("config.json", "shared_preferences.json", "profiles.json"):
        cfg_path = os.path.join(data_dir, cfg_name)
        if not os.path.isfile(cfg_path):
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8", errors="replace") as f:
                raw = json.load(f)
            stack = [raw]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    u = node.get("url")
                    pid = node.get("id") or node.get("uid")
                    label = node.get("label") or node.get("name") or ""
                    if isinstance(u, str) and u.startswith(proto_prefixes) and pid:
                        url_map[str(pid)] = {"url": u, "name": str(label or pid)}
                    for v in node.values():
                        if isinstance(v, (dict, list)):
                            stack.append(v)
                        elif isinstance(v, str) and v.startswith(("{", "[")) and _SCHEME in v:
                            try:
                                stack.append(json.loads(v))
                            except Exception:
                                pass
                elif isinstance(node, list):
                    stack.extend(node)
        except Exception:
            pass

    profiles_dir = os.path.join(data_dir, "profiles")
    subs = []
    if os.path.isdir(profiles_dir):
        for fn in sorted(os.listdir(profiles_dir)):
            if not fn.lower().endswith((".yaml", ".yml")):
                continue
            fp = os.path.join(profiles_dir, fn)
            if not os.path.isfile(fp):
                continue
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    head = f.read(4096)
            except OSError:
                continue
            if "# PureIP 动态聚合订阅" in head or fn.lower() == "pureip_aggregate.yaml":
                continue
            if "proxies:" not in head and "proxy-providers:" not in head:
                continue
            stem = os.path.splitext(fn)[0]
            meta = url_map.get(stem, {})
            subs.append({
                "uid": stem,
                "name": meta.get("name") or stem,
                "file": fn,
                "url": meta.get("url", ""),
            })
    return subs


def _find_imported_pureip_in_client(data_dir: str, style: str) -> list:
    if style == "verge":
        found = scanner.find_imported_pureip_profiles(data_dir)
        if found:
            return found
    hits = []
    seen = set()
    for sdir in (os.path.join(data_dir, "profiles"), data_dir):
        if not os.path.isdir(sdir):
            continue
        try:
            for fn in os.listdir(sdir):
                if not fn.lower().endswith((".yaml", ".yml")):
                    continue
                fp = os.path.normpath(os.path.join(sdir, fn))
                if fp in seen or not os.path.isfile(fp):
                    continue
                seen.add(fp)
                try:
                    with open(fp, "r", encoding="utf-8", errors="replace") as f:
                        head = f.read(1024)
                except OSError:
                    continue
                if "# PureIP 动态聚合订阅" in head or fn.lower() == "pureip_aggregate.yaml":
                    hits.append({"uid": os.path.splitext(fn)[0], "name": fn, "path": fp})
        except OSError:
            pass
    return hits


def import_or_update_for_client(output_yaml: str, client_info: dict) -> dict:
    data_dir = client_info.get("data_dir", "") if client_info else ""
    style = client_info.get("style", "generic") if client_info else "generic"
    cname = client_info.get("name", "本地目录") if client_info else "本地目录"

    if not data_dir or not os.path.isdir(data_dir):
        return {
            "status": "saved",
            "message": f"配置已生成至 {output_yaml}（未检测到客户端数据目录，可手动导入）",
            "targets": [output_yaml],
        }

    if style == "verge" and os.path.isfile(os.path.join(data_dir, "profiles.yaml")):
        imported = scanner.find_imported_pureip_profiles(data_dir)
        if imported:
            updated_paths = []
            for item in imported:
                try:
                    scanner._atomic_copy_file(output_yaml, item["path"])
                    updated_paths.append(item["path"])
                except Exception:
                    pass
            if updated_paths:
                reloaded = False
                if client_info.get("running"):
                    reloaded = scanner.trigger_mihomo_hot_reload(data_dir, updated_paths[0])
                reload_note = "并已热重载生效" if reloaded else ""
                return {
                    "status": "updated",
                    "message": f"已原地更新 {cname} 中的 {len(updated_paths)} 个已导入聚合配置{reload_note}",
                    "targets": updated_paths,
                }
        if not client_info.get("running"):
            scanner.install_to_clash_verge(data_dir, output_yaml, silent=True)
            return {
                "status": "registered",
                "message": f"已自动注册为 {cname} 本地订阅「纯净IP动态聚合」",
                "targets": [os.path.join(data_dir, "profiles", "LPureIPAggr1.yaml")],
            }
        return {
            "status": "saved",
            "message": f"{cname} 正在运行且尚未首次导入：请将 PureIP_Aggregate.yaml 拖入订阅列表，后续将自动原地更新",
            "targets": [output_yaml],
        }

    existing = _find_imported_pureip_in_client(data_dir, style)
    if existing:
        updated_paths = []
        for item in existing:
            try:
                scanner._atomic_copy_file(output_yaml, item["path"])
                updated_paths.append(item["path"])
            except Exception:
                pass
        if updated_paths:
            return {
                "status": "updated",
                "message": f"已原地覆盖更新 {cname} 中的节点配置（{os.path.basename(updated_paths[0])}）",
                "targets": updated_paths,
            }

    profiles_dir = os.path.join(data_dir, "profiles")
    if os.path.isdir(profiles_dir):
        dst = os.path.join(profiles_dir, "PureIP_Aggregate.yaml")
        try:
            scanner._atomic_copy_file(output_yaml, dst)
            return {
                "status": "saved",
                "message": f"已写入 {cname} 配置目录（PureIP_Aggregate.yaml），导入后再次筛选将自动原地更新",
                "targets": [dst],
            }
        except Exception:
            pass

    return {
        "status": "saved",
        "message": f"已生成 {output_yaml}，请在 {cname} 中导入本地文件",
        "targets": [output_yaml],
    }


# =============================================================================
# 2. 扫描引擎状态管理与 SSE 事件总线
# =============================================================================

def _pick_free_port(preferred: int = 0) -> int:
    return scanner.pick_free_port(preferred, host=_HOST)


def _pick_free_ports(count: int, start_hint: int = 17900, exclude=None) -> list:
    return scanner.pick_free_ports(count, start_hint=start_hint, host=_HOST, exclude=exclude)


# _write_csv_report 与 compute_scan_diff 已抽取至 core.diff


def _stop_mihomo_safely(proc, temp_dir: str):
    if proc:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if temp_dir and os.path.isdir(temp_dir):
        shutil.rmtree(temp_dir, ignore_errors=True)


class StudioController:
    def __init__(self):
        self.lock = threading.Lock()
        self.subscribers = []
        self.running = False
        self.cancel_event = threading.Event()
        self.last_heartbeat = time.time()
        self.custom_dir = ""

        self.clients = detect_proxy_clients()
        self.selected_client_id = "auto"
        self.ip_cache = scanner.IPPurityCache(cache_path=os.path.join(APP_DIR, "ip_purity_cache.json"))

        self.prev_results = []
        self.snapshot_path = os.path.join(APP_DIR, "last_scan_snapshot.json")
        self.history_path = os.path.join(APP_DIR, "scan_history.json")
        self.state = {
            "phase": "idle",
            "status_text": "就绪 · 点击右上角「开始筛选」启动全自动纯净度实测",
            "total": 0,
            "done": 0,
            "passed": 0,
            "failed": 0,
            "saved_at": "",
            "active_client": self.resolve_active_client(),
            "output_yaml": os.path.join(APP_DIR, "PureIP_Aggregate.yaml"),
            "output_csv": os.path.join(APP_DIR, "purity_report.csv"),
            "import_result": None,
            "diff": None,
            "results": [],
        }
        self._load_snapshot()

    def _save_snapshot(self):
        try:
            with self.lock:
                results = list(self.state.get("results", []))
                if not results:
                    return
                ts = time.strftime("%Y-%m-%d %H:%M")
                self.state["saved_at"] = ts
                payload = {
                    "saved_at": ts,
                    "total": self.state.get("total", len(results)),
                    "done": self.state.get("done", len(results)),
                    "passed": self.state.get("passed", 0),
                    "failed": self.state.get("failed", 0),
                    "status_text": self.state.get("status_text", ""),
                    "diff": self.state.get("diff"),
                    "results": results,
                }
            with open(self.snapshot_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            # v5.2: 追加滚动扫描历史记录（保留最近 12 次）
            self._append_history(payload)
        except Exception:
            pass

    def _append_history(self, snap: dict):
        try:
            hist = self.load_history()
            results = snap.get("results") or []
            delays = [int(r.get("delay", 0)) for r in results if r.get("passed") and int(r.get("delay", 0) or 0) > 0]
            ips = {r.get("ip") for r in results if r.get("passed") and r.get("ip") and r.get("ip") != "-"}
            entry = {
                "saved_at": snap.get("saved_at", ""),
                "total": len(results),
                "passed": int(snap.get("passed", 0)),
                "unique_ips": len(ips),
                "avg_delay": int(sum(delays) / len(delays)) if delays else 0,
                "best_delay": min(delays) if delays else 0,
                "mode": getattr(self, "last_scan_params", {}).get("mode", "standard"),
            }
            if hist and hist[-1].get("saved_at") == entry["saved_at"] and hist[-1].get("total") == entry["total"]:
                hist[-1] = entry
            else:
                hist.append(entry)
            hist = hist[-12:]
            with open(self.history_path, "w", encoding="utf-8") as f:
                json.dump(hist, f, ensure_ascii=False)
        except Exception:
            pass

    def load_history(self) -> list:
        if not os.path.isfile(self.history_path):
            return []
        try:
            with open(self.history_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def get_health_info(self) -> dict:
        with self.lock:
            active = self.resolve_active_client()
            saved_at = self.state.get("saved_at", "")
        mihomo_ok = False
        try:
            mihomo_ok = bool(find_mihomo_for_client(active))
        except Exception:
            pass
        subs_cnt = len(self.list_active_subs())
        ep_ok = False
        try:
            ns = argparse.Namespace(purity_api=None, fallback_api=None, delay_url=None)
            p_api, f_api, _, _ = scanner.load_endpoints(APP_DIR, ns)
            if not p_api and BUNDLE_DIR != APP_DIR:
                p_api, f_api, _, _ = scanner.load_endpoints(BUNDLE_DIR, ns)
            ep_ok = bool(p_api or f_api)
        except Exception:
            pass
        return {
            "client_ok": bool(active and active.get("data_dir") and os.path.isdir(active.get("data_dir"))),
            "client_name": active.get("name", "未检测") if active else "未检测",
            "mihomo_ok": mihomo_ok,
            "subs_count": subs_cnt,
            "endpoints_ok": ep_ok,
            "saved_at": saved_at,
        }

    def _load_snapshot(self):
        if not os.path.isfile(self.snapshot_path):
            return
        try:
            with open(self.snapshot_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            results = data.get("results") or []
            if not isinstance(results, list) or not results:
                return
            saved_at = str(data.get("saved_at", ""))
            passed = sum(1 for r in results if r.get("passed"))
            total = int(data.get("total") or len(results))
            self.state.update({
                "phase": "idle",
                "saved_at": saved_at,
                "total": max(total, len(results)),
                "done": len(results),
                "passed": passed,
                "failed": len(results) - passed,
                "diff": data.get("diff"),
                "results": results,
                "status_text": f"已恢复上次快照（{saved_at} · {passed}/{len(results)} 纯净）· 点击右上角「开始筛选」刷新",
            })
        except Exception:
            pass

    def resolve_active_client(self) -> dict:
        if self.selected_client_id == "auto":
            return self.clients[0] if self.clients else {
                "id": "none", "name": "未检测到代理客户端", "style": "generic",
                "running": False, "installed": False, "data_dir": "", "exe_dir": "", "core_names": [],
            }
        for c in self.clients:
            if c["id"] == self.selected_client_id:
                return c
        return self.clients[0] if self.clients else {
            "id": "none", "name": "未检测到代理客户端", "style": "generic",
            "running": False, "installed": False, "data_dir": "", "exe_dir": "", "core_names": [],
        }

    def refresh_clients(self, custom_dir: str = None):
        with self.lock:
            if custom_dir is not None:
                self.custom_dir = custom_dir.strip()
            self.clients = detect_proxy_clients(self.custom_dir)
            if self.custom_dir and any(c["id"] == "custom" for c in self.clients):
                self.selected_client_id = "custom"
            self.state["active_client"] = self.resolve_active_client()
        self.broadcast("clients", {
            "clients": self.clients,
            "selected_client_id": self.selected_client_id,
            "active_client": self.state["active_client"],
        })

    def select_client(self, client_id: str):
        with self.lock:
            self.selected_client_id = client_id
            self.state["active_client"] = self.resolve_active_client()
        self.broadcast("clients", {
            "clients": self.clients,
            "selected_client_id": self.selected_client_id,
            "active_client": self.state["active_client"],
        })

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=400)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def broadcast(self, event_type: str, data: dict):
        payload = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
        with self.lock:
            for q in list(self.subscribers):
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(payload)
                    except Exception:
                        pass

    def list_active_subs(self) -> list:
        with self.lock:
            active = self.resolve_active_client()
        data_dir = active.get("data_dir", "") if isinstance(active, dict) else ""
        if not data_dir or not os.path.isdir(data_dir):
            return []
        try:
            subs = _extract_subs_from_generic_client(data_dir)
            return [{"name": s.get("name", ""), "type": s.get("type", "remote")} for s in subs if s.get("name")]
        except Exception:
            return []

    def start_scan(self, params: dict) -> tuple:
        with self.lock:
            if self.running:
                return False, "扫描正在进行中"
            self.running = True
            self.cancel_event.clear()
            self.clients = detect_proxy_clients(self.custom_dir)
            active_client = self.resolve_active_client()
            self.last_scan_params = dict(params)
            if self.state.get("results"):
                self.prev_results = list(self.state["results"])
            self.state.update({
                "phase": "preparing",
                "status_text": f"正在准备 {active_client['name']} 环境...",
                "total": 0, "done": 0, "passed": 0, "failed": 0,
                "active_client": active_client,
                "import_result": None,
                "results": [],
            })

        self.broadcast("scan_start", {
            "active_client": active_client,
            "workers": int(params.get("workers", 8)),
            "mode": params.get("mode", "standard"),
        })
        t = threading.Thread(target=self._run_scan_worker, args=(params, active_client), daemon=True)
        t.start()
        return True, "started"

    def start_retry_scan(self, targets: list, override_params: dict = None) -> tuple:
        clean_targets = []
        seen = set()
        for it in (targets or []):
            sub = str(it.get("sub") or "").strip()
            node = str(it.get("node") or "").strip()
            if sub and node and (sub, node) not in seen:
                seen.add((sub, node))
                clean_targets.append((sub, node))
        if not clean_targets:
            return False, "没有可复测的目标节点"

        with self.lock:
            if self.running:
                return False, "扫描正在进行中，请稍候"
            self.running = True
            self.cancel_event.clear()
            self.clients = detect_proxy_clients(self.custom_dir)
            active_client = self.resolve_active_client()
            base_params = dict(getattr(self, "last_scan_params", {}) or {})
            if override_params:
                for k in ("mode", "max_risk", "max_delay", "workers", "auto_import", "dedup_ip", "probe_unlock", "use_cache"):
                    if k in override_params and override_params[k] is not None:
                        base_params[k] = override_params[k]
            self.state["phase"] = "preparing"
            self.state["status_text"] = f"正在准备复测 {len(clean_targets)} 个目标节点..."
            self.state["active_client"] = active_client

        self.broadcast("retry_start", {"count": len(clean_targets)})
        t = threading.Thread(
            target=self._run_retry_worker,
            args=(base_params, active_client, clean_targets),
            daemon=True,
        )
        t.start()
        return True, "started"

    def _run_retry_worker(self, params: dict, client_info: dict, targets: list):
        mihomo_proc = None
        temp_dir = None
        try:
            mode = params.get("mode", "standard")
            max_risk = float(params.get("max_risk", 0.01))
            max_delay = int(params.get("max_delay", 5000))
            workers = max(1, min(16, int(params.get("workers", 8)), len(targets)))
            auto_import = bool(params.get("auto_import", True))
            data_dir = client_info.get("data_dir", "")

            if not data_dir or not os.path.isdir(data_dir):
                raise RuntimeError(f"未找到 {client_info.get('name', '代理客户端')} 的数据目录")

            ns = argparse.Namespace(purity_api=None, fallback_api=None, delay_url=None)
            primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(APP_DIR, ns)
            if not primary_api and BUNDLE_DIR != APP_DIR:
                primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(BUNDLE_DIR, ns)

            all_subs = _extract_subs_from_generic_client(data_dir)
            need_subs = {s for s, _ in targets}
            subs = [s for s in all_subs if s.get("name") in need_subs]
            if not subs:
                raise RuntimeError("未找到待复测节点所属的订阅源")

            mihomo_exe = find_mihomo_for_client(client_info)
            if not mihomo_exe:
                raise RuntimeError("未找到 Mihomo 内核可执行文件")

            profiles_dir = os.path.join(data_dir, "profiles")
            if not os.path.isdir(profiles_dir):
                profiles_dir = data_dir

            temp_dir = tempfile.mkdtemp(prefix="pureip_retry_")
            api_port = _pick_free_port(19098)
            secret = "pureip-studio-secret"
            worker_ports = _pick_free_ports(workers, 18000)

            self._emit_status(f"正在拉起复测内核（{len(targets)} 个节点，{workers} 通道）...", "preparing")
            cfg_yaml, prov_keys = scanner.build_temp_mihomo_config(
                subs, profiles_dir, temp_dir, api_port, secret, worker_ports, delay_url
            )
            cfg_path = os.path.join(temp_dir, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(cfg_yaml)

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            mihomo_proc = subprocess.Popen(
                [mihomo_exe, "-d", temp_dir, "-f", cfg_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )

            ready = False
            for _ in range(45):
                if self.cancel_event.is_set():
                    raise InterruptedError("用户已停止复测")
                if mihomo_proc.poll() is not None:
                    raise RuntimeError("复测临时内核异常退出")
                try:
                    scanner.api_request(api_port, secret, "GET", "/version", timeout=2.0)
                    ready = True
                    break
                except Exception:
                    time.sleep(0.3)
            if not ready:
                raise RuntimeError("等待复测内核控制接口就绪超时")

            target_set = set(targets)
            retry_nodes = []
            for key_name, sub_obj in prov_keys:
                sub_name = sub_obj["name"]
                prefix = f"[{sub_name}] "
                q_key = urllib.parse.quote(key_name)
                try:
                    pdata = scanner.api_request(api_port, secret, "GET", f"/providers/proxies/{q_key}", timeout=10.0)
                except Exception:
                    continue
                if not isinstance(pdata, dict):
                    continue
                for pr in pdata.get("proxies", []):
                    pname = pr.get("name", "")
                    orig_name = pname[len(prefix):] if pname.startswith(prefix) else pname
                    if (sub_name, orig_name) in target_set:
                        retry_nodes.append({
                            "sub_key": key_name, "sub_name": sub_name,
                            "name": pname, "orig_name": orig_name,
                        })

            if not retry_nodes:
                raise RuntimeError("在当前订阅中未匹配到待复测节点（订阅可能已更新）")

            self._emit_status(f"正在复测 {len(retry_nodes)} 个节点出口 IP 纯净度...", "scanning")
            slot_q = queue.Queue()
            for idx in range(workers):
                slot_q.put(idx)

            def _retry_one(node):
                if self.cancel_event.is_set():
                    return None
                slot = slot_q.get()
                try:
                    if self.cancel_event.is_set():
                        return None
                    port = worker_ports[slot]
                    group = f"W{slot}"
                    self.broadcast("slot_start", {
                        "slot": slot, "node": node["orig_name"],
                        "sub": node["sub_name"], "delay": 0, "retest": True,
                    })
                    t0 = time.time()
                    try:
                        scanner.api_request(api_port, secret, "PUT", f"/proxies/{group}", body={"name": node["name"]}, timeout=5.0)
                    except Exception:
                        row = {
                            "sub": node["sub_name"], "sub_key": node["sub_key"],
                            "node": node["orig_name"], "orig_name": node["orig_name"],
                            "delay": 0, "ip": "-", "country": "-", "isp": "-",
                            "risk": "-", "passed": False, "reason": "内核切换失败",
                        }
                        self._upsert_row(slot, row)
                        return row

                    info = scanner.check_ip_purity_via_worker(port, primary_api, fallback_api, timeout=10.0)
                    elapsed_ms = int((time.time() - t0) * 1000)
                    if not info:
                        row = {
                            "sub": node["sub_name"], "sub_key": node["sub_key"],
                            "node": node["orig_name"], "orig_name": node["orig_name"],
                            "delay": elapsed_ms, "ip": "-", "country": "-", "isp": "-",
                            "risk": "-", "passed": False, "reason": "出口探针超时",
                        }
                        self._upsert_row(slot, row)
                        return row

                    passed, reason = scanner.evaluate_purity(info, mode, max_risk)
                    unlocks = None
                    if passed and bool(params.get("probe_unlock", False)):
                        try:
                            unlocks = scanner.probe_unlocks_via_worker(port, exit_ip=info.get("ip", ""), timeout=5.0)
                        except Exception:
                            unlocks = None
                    risk_val = info.get("risk_score", 0.0)
                    row = {
                        "sub": node["sub_name"], "sub_key": node["sub_key"],
                        "node": node["orig_name"], "orig_name": node["orig_name"],
                        "delay": elapsed_ms,
                        "ip": info.get("ip", "-"),
                        "country": info.get("country", "-"),
                        "isp": info.get("isp") or info.get("org") or "-",
                        "risk": f"{risk_val:.4f}" if isinstance(risk_val, (int, float)) else str(risk_val),
                        "unlocks": unlocks,
                        "unlock_tags": scanner.format_unlock_tags(unlocks),
                        "passed": passed,
                        "reason": "纯净通过" if passed else reason,
                    }
                    self._upsert_row(slot, row)
                    return row
                finally:
                    slot_q.put(slot)

            retested = []
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_retry_one, n) for n in retry_nodes]
                for f in as_completed(futs):
                    r = f.result()
                    if r:
                        retested.append(r)

            with self.lock:
                all_results = list(self.state["results"])
                total_passed = sum(1 for x in all_results if x.get("passed"))
                total_all = len(all_results)

            # 更新报告与聚合配置
            csv_path = os.path.join(APP_DIR, "purity_report.csv")
            _write_csv_report(csv_path, all_results)

            yaml_path = os.path.join(APP_DIR, "PureIP_Aggregate.yaml")
            import_res = None
            dedup_ip = max(0, int(params.get("dedup_ip", 0) or 0))
            passed_by_sub_all, _ = scanner.deduplicate_passed_rows(all_results, max_per_ip=dedup_ip)
            ai_nodes, media_nodes = scanner.collect_unlock_node_sets(all_results, allowed_by_sub=passed_by_sub_all)

            if total_passed > 0 and all_subs:
                _, full_prov_keys = scanner.build_temp_mihomo_config(
                    all_subs, profiles_dir, temp_dir, api_port, secret, worker_ports[:1], delay_url
                )
                studio_settings = scanner.load_studio_settings(APP_DIR)
                scanner.generate_aggregate_yaml(
                    yaml_path, full_prov_keys, passed_by_sub_all, delay_url,
                    profiles_dir=profiles_dir, ai_nodes=ai_nodes, media_nodes=media_nodes,
                    rule_options=studio_settings,
                )
                if auto_import:
                    import_res = import_or_update_for_client(yaml_path, client_info)

            new_pass = sum(1 for x in retested if x.get("passed"))
            final_msg = f"复测完成 · {len(retested)} 个节点中 {new_pass} 个转为纯净（累计 {total_passed}/{total_all}）"
            self._emit_status(final_msg, "done")
            self._save_snapshot()
            self.broadcast("scan_done", {
                "phase": "done", "passed": total_passed, "total": total_all,
                "import_result": import_res, "output_yaml": yaml_path, "retest": True,
            })
        except InterruptedError:
            self._emit_status("复测已停止", "cancelled")
            self.broadcast("scan_done", {"phase": "cancelled", "import_result": None, "retest": True})
        except Exception as e:
            self._emit_status(f"复测失败：{e}", "error")
            self.broadcast("scan_done", {"phase": "error", "error": str(e), "retest": True})
        finally:
            _stop_mihomo_safely(mihomo_proc, temp_dir)
            with self.lock:
                self.running = False

    def _upsert_row(self, slot: int, row: dict):
        with self.lock:
            replaced = False
            for idx, old in enumerate(self.state["results"]):
                if old.get("sub") == row.get("sub") and old.get("node") == row.get("node"):
                    if row.get("delay", 0) == 0 and old.get("delay", 0):
                        row["delay"] = old["delay"]
                    self.state["results"][idx] = row
                    replaced = True
                    break
            if not replaced:
                self.state["results"].append(row)
            passed_cnt = sum(1 for x in self.state["results"] if x.get("passed"))
            total_cnt = len(self.state["results"])
            self.state["passed"] = passed_cnt
            self.state["failed"] = total_cnt - passed_cnt
            self.state["done"] = total_cnt
            self.state["total"] = max(self.state["total"], total_cnt)
            counts = {
                "total": self.state["total"],
                "done": self.state["done"],
                "passed": self.state["passed"],
                "failed": self.state["failed"],
            }
        self.broadcast("slot_result", {"slot": slot, "row": row, "counts": counts, "retest": True})

    def stop_scan(self):
        self.cancel_event.set()
        self.broadcast("status", {"phase": "cancelling", "text": "正在停止并安全清理临时内核..."})

    def _emit_status(self, text: str, phase: str = None):
        with self.lock:
            self.state["status_text"] = text
            if phase:
                self.state["phase"] = phase
        self.broadcast("status", {"phase": self.state["phase"], "text": text})

    def _run_scan_worker(self, params: dict, client_info: dict):
        mihomo_proc = None
        temp_dir = None
        try:
            mode = params.get("mode", "standard")
            max_risk = float(params.get("max_risk", 0.01))
            max_delay = int(params.get("max_delay", 5000))
            workers = max(1, min(16, int(params.get("workers", 8))))
            auto_import = bool(params.get("auto_import", True))
            dedup_ip = max(0, int(params.get("dedup_ip", 0) or 0))
            use_cache = bool(params.get("use_cache", True))
            probe_unlock = bool(params.get("probe_unlock", False))
            stability_probe = bool(params.get("stability_probe", False))
            region_top_n = max(0, int(params.get("region_top_n", 0) or 0))
            studio_settings = scanner.load_studio_settings(APP_DIR)
            data_dir = client_info.get("data_dir", "")

            if not data_dir or not os.path.isdir(data_dir):
                raise RuntimeError(f"未找到 {client_info.get('name', '代理客户端')} 的数据目录，请手动选择客户端或自定义目录")

            ns = argparse.Namespace(purity_api=None, fallback_api=None, delay_url=None)
            primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(APP_DIR, ns)
            if not primary_api and BUNDLE_DIR != APP_DIR:
                primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(BUNDLE_DIR, ns)

            self._emit_status(f"正在读取 {client_info['name']} 订阅配置...", "preparing")
            subs = _extract_subs_from_generic_client(data_dir)
            selected_subs = params.get("selected_subs")
            if isinstance(selected_subs, list) and len(selected_subs) > 0:
                allow = set(str(x) for x in selected_subs)
                subs = [s for s in subs if s.get("name") in allow]
            if not subs:
                raise RuntimeError(f"在 {data_dir} 中未找到已勾选的可检测订阅配置")

            mihomo_exe = find_mihomo_for_client(client_info)
            if not mihomo_exe:
                raise RuntimeError("未找到 Mihomo 内核可执行文件（verge-mihomo.exe / mihomo.exe / FlClashCore.exe）")

            profiles_dir = os.path.join(data_dir, "profiles")
            if not os.path.isdir(profiles_dir):
                profiles_dir = data_dir

            temp_dir = tempfile.mkdtemp(prefix="pureip_studio_")
            api_port = _pick_free_port(19097)
            secret = "pureip-studio-secret"
            worker_ports = _pick_free_ports(workers, 17900)

            self._emit_status(f"正在拉起独立临时 Mihomo 内核（{len(subs)} 个订阅，{workers} 通道）...", "preparing")
            cfg_yaml, prov_keys = scanner.build_temp_mihomo_config(
                subs, profiles_dir, temp_dir, api_port, secret, worker_ports, delay_url
            )
            cfg_path = os.path.join(temp_dir, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(cfg_yaml)

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            mihomo_proc = subprocess.Popen(
                [mihomo_exe, "-d", temp_dir, "-f", cfg_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )

            ready = False
            for _ in range(45):
                if self.cancel_event.is_set():
                    raise InterruptedError("用户已停止扫描")
                if mihomo_proc.poll() is not None:
                    raise RuntimeError("临时 Mihomo 内核启动异常退出，请检查端口 19097 是否被占用")
                try:
                    scanner.api_request(api_port, secret, "GET", "/version", timeout=2.0)
                    ready = True
                    break
                except Exception:
                    time.sleep(0.3)
            if not ready:
                raise RuntimeError("等待临时 Mihomo 控制接口就绪超时")

            self._emit_status("正在并发执行节点连通性初筛（204 延迟测速）...", "preparing")
            encoded_delay_url = urllib.parse.quote(delay_url, safe="")
            all_nodes = []
            delay_total_est = 0
            delay_done_cnt = 0
            delay_ok_cnt = 0
            for key_name, sub_obj in prov_keys:
                if self.cancel_event.is_set():
                    raise InterruptedError("用户已停止扫描")
                sub_name = sub_obj["name"]
                prefix = f"[{sub_name}] "
                q_key = urllib.parse.quote(key_name)

                # 先拉取节点列表，让世界地图在延迟测速一开始就实时发射探测弧线
                pre_names = []
                try:
                    pre_data = scanner.api_request(
                        api_port, secret, "GET",
                        f"/providers/proxies/{q_key}",
                        timeout=10.0,
                    )
                    if isinstance(pre_data, dict):
                        for pr in pre_data.get("proxies", []):
                            pname = pr.get("name", "")
                            orig = pname[len(prefix):] if pname.startswith(prefix) else pname
                            if orig and not scanner.JUNK_NODE_RE.search(orig):
                                pre_names.append(orig)
                except Exception:
                    pass

                if pre_names:
                    delay_total_est += len(pre_names)
                    self._emit_status(
                        f"正在并发测速：{sub_name}（{len(pre_names)} 个节点，204 连通性探测）...",
                        "preparing",
                    )
                    self.broadcast("delay_start", {
                        "sub": sub_name,
                        "nodes": pre_names,
                        "total": delay_total_est,
                    })

                # 后台执行 healthcheck，同时每 0.25s 轮询已返回延迟的节点并实时推给地图
                hc_done = threading.Event()
                hc_timeout = max(60.0, min(180.0, len(pre_names) * 0.4 + 30.0))
                def _run_hc(qk=q_key, ht=hc_timeout):
                    try:
                        scanner.api_request(
                            api_port, secret, "GET",
                            f"/providers/proxies/{qk}/healthcheck?timeout={max_delay}&url={encoded_delay_url}",
                            timeout=ht,
                        )
                    except Exception:
                        pass
                    finally:
                        hc_done.set()

                hc_thread = threading.Thread(target=_run_hc, daemon=True)
                hc_thread.start()

                seen_delay = set()
                while not hc_done.is_set():
                    if self.cancel_event.is_set():
                        raise InterruptedError("用户已停止扫描")
                    hc_done.wait(0.28)
                    if hc_done.is_set():
                        break
                    try:
                        poll_data = scanner.api_request(
                            api_port, secret, "GET",
                            f"/providers/proxies/{q_key}",
                            timeout=4.0,
                        )
                    except Exception:
                        continue
                    if not isinstance(poll_data, dict):
                        continue
                    batch = []
                    for pr in poll_data.get("proxies", []):
                        pname = pr.get("name", "")
                        if not pname or pname in seen_delay:
                            continue
                        hist = pr.get("history") or []
                        if not hist:
                            continue
                        orig_name = pname[len(prefix):] if pname.startswith(prefix) else pname
                        if scanner.JUNK_NODE_RE.search(orig_name):
                            seen_delay.add(pname)
                            continue
                        delay = int(hist[-1].get("delay", 0) or 0)
                        seen_delay.add(pname)
                        ok = 0 < delay <= max_delay
                        delay_done_cnt += 1
                        if ok:
                            delay_ok_cnt += 1
                        batch.append({"node": orig_name, "delay": delay, "ok": ok})
                    if batch:
                        self.broadcast("delay_results", {
                            "sub": sub_name,
                            "items": batch,
                            "done": delay_done_cnt,
                            "ok": delay_ok_cnt,
                            "total": max(delay_total_est, delay_done_cnt),
                        })

                try:
                    pdata = scanner.api_request(
                        api_port, secret, "GET",
                        f"/providers/proxies/{q_key}",
                        timeout=10.0,
                    )
                except Exception:
                    continue
                if not isinstance(pdata, dict):
                    continue
                tail_batch = []
                for pr in pdata.get("proxies", []):
                    pname = pr.get("name", "")
                    if not pname:
                        continue
                    orig_name = pname[len(prefix):] if pname.startswith(prefix) else pname
                    if scanner.JUNK_NODE_RE.search(orig_name):
                        continue
                    hist = pr.get("history") or []
                    delay = int(hist[-1].get("delay", 0) or 0) if hist else 0
                    ok = 0 < delay <= max_delay
                    if pname not in seen_delay:
                        seen_delay.add(pname)
                        delay_done_cnt += 1
                        if ok:
                            delay_ok_cnt += 1
                        tail_batch.append({"node": orig_name, "delay": delay, "ok": ok})
                    if ok:
                        all_nodes.append({
                            "sub_key": key_name,
                            "sub_name": sub_name,
                            "name": pname,
                            "orig_name": orig_name,
                            "delay": delay,
                        })
                if tail_batch:
                    self.broadcast("delay_results", {
                        "sub": sub_name,
                        "items": tail_batch,
                        "done": delay_done_cnt,
                        "ok": delay_ok_cnt,
                        "total": max(delay_total_est, delay_done_cnt),
                    })

            if not all_nodes:
                raise RuntimeError("所有节点初筛测速均超时，请检查本地网络或适当调大超时毫秒数")

            total = len(all_nodes)
            with self.lock:
                self.state["total"] = total
                self.state["phase"] = "scanning"
            self.broadcast("scan_ready", {"total": total, "workers": workers})
            self._emit_status(f"初筛通过 {total} 个可用节点，正在通过 {workers} 条并行光纤通道实测出口 IP...", "scanning")

            slot_q = queue.Queue()
            for idx in range(workers):
                slot_q.put(idx)

            results = []
            passed_by_sub = {sub_obj["name"]: [] for _, sub_obj in prov_keys}

            def test_one(node):
                if self.cancel_event.is_set():
                    return None
                slot = slot_q.get()
                try:
                    if self.cancel_event.is_set():
                        return None
                    port = worker_ports[slot]
                    group = f"W{slot}"
                    self.broadcast("slot_start", {
                        "slot": slot,
                        "node": node["orig_name"],
                        "sub": node["sub_name"],
                        "delay": node["delay"],
                    })
                    try:
                        scanner.api_request(
                            api_port, secret, "PUT",
                            f"/proxies/{group}",
                            body={"name": node["name"]},
                            timeout=5.0,
                        )
                    except Exception:
                        row = {
                            "sub": node["sub_name"], "sub_key": node["sub_key"],
                            "node": node["orig_name"], "orig_name": node["orig_name"],
                            "delay": node["delay"], "ip": "-", "country": "-", "isp": "-",
                            "risk": "-", "passed": False, "reason": "内核切换失败",
                        }
                        self._record_row(slot, row)
                        return row

                    active_cache = self.ip_cache if use_cache else None
                    info = scanner.check_ip_purity_via_worker(port, primary_api, fallback_api, timeout=8.0, ip_cache=active_cache)
                    if not info:
                        row = {
                            "sub": node["sub_name"], "sub_key": node["sub_key"],
                            "node": node["orig_name"], "orig_name": node["orig_name"],
                            "delay": node["delay"], "ip": "-", "country": "-", "isp": "-",
                            "risk": "-", "passed": False, "reason": "出口探针超时", "cache_hit": False,
                        }
                        self._record_row(slot, row)
                        return row

                    isp_val = info.get("isp") or info.get("org") or "-"
                    passed, reason = scanner.evaluate_purity(info, mode, max_risk)
                    if passed:
                        bl_reason = scanner.match_blacklist(node["orig_name"], isp_val, studio_settings)
                        if bl_reason:
                            passed, reason = False, bl_reason
                    unlocks = None
                    if passed and probe_unlock:
                        try:
                            unlocks = scanner.probe_unlocks_via_worker(port, exit_ip=info.get("ip", ""), timeout=5.0)
                        except Exception:
                            unlocks = None
                    eff_delay = node["delay"]
                    jitter_ms = 0
                    loss_pct = 0
                    if passed and stability_probe:
                        try:
                            avg_d, jit_d, loss_d = scanner.probe_node_stability_via_worker(
                                api_port, secret, node["full_name"], delay_url, rounds=3, timeout_ms=max_delay
                            )
                            if avg_d > 0:
                                eff_delay = avg_d
                            jitter_ms, loss_pct = jit_d, loss_d
                        except Exception:
                            pass
                    risk_val = info.get("risk_score", 0.0)
                    quality_score = scanner.compute_node_quality_score(
                        eff_delay, risk_val, jitter_ms=jitter_ms, unlocks=unlocks, passed=passed, loss_pct=loss_pct
                    )
                    row = {
                        "sub": node["sub_name"], "sub_key": node["sub_key"],
                        "node": node["orig_name"], "orig_name": node["orig_name"],
                        "delay": eff_delay,
                        "jitter": jitter_ms,
                        "loss": loss_pct,
                        "score": quality_score,
                        "ip": info.get("ip", "-"),
                        "country": info.get("country", "-"),
                        "isp": isp_val,
                        "risk": f"{risk_val:.4f}" if isinstance(risk_val, (int, float)) else str(risk_val),
                        "unlocks": unlocks,
                        "unlock_tags": scanner.format_unlock_tags(unlocks),
                        "passed": passed,
                        "reason": "纯净通过" if passed else reason,
                        "cache_hit": bool(info.get("cache_hit", False)),
                    }
                    self._record_row(slot, row)
                    return row
                finally:
                    slot_q.put(slot)

            cache_hits_before = self.ip_cache.hits
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(test_one, n) for n in all_nodes]
                for f in as_completed(futs):
                    r = f.result()
                    if r:
                        results.append(r)
            if use_cache:
                self.ip_cache.save()

            if self.cancel_event.is_set():
                self._emit_status("扫描已手动停止", "cancelled")
                self.broadcast("scan_done", {"phase": "cancelled", "import_result": None})
                return

            csv_path = os.path.join(APP_DIR, "purity_report.csv")
            _write_csv_report(csv_path, results)

            studio_settings = scanner.load_studio_settings(APP_DIR)
            passed_by_sub, dedup_dropped = scanner.deduplicate_passed_rows(results, max_per_ip=dedup_ip)
            eff_top_n = region_top_n if region_top_n > 0 else int(studio_settings.get("region_top_n", 0) or 0)
            passed_by_sub, topn_dropped = scanner.select_top_per_region(results, passed_by_sub, top_n=eff_top_n)
            ai_nodes, media_nodes = scanner.collect_unlock_node_sets(results, allowed_by_sub=passed_by_sub)
            scan_diff = compute_scan_diff(self.prev_results, results)
            total_passed = sum(len(v) for v in passed_by_sub.values())
            yaml_path = os.path.join(APP_DIR, "PureIP_Aggregate.yaml")
            import_res = None
            run_cache_hits = max(0, self.ip_cache.hits - cache_hits_before)
            extra_notes = []
            if run_cache_hits > 0:
                extra_notes.append(f"缓存命中 {run_cache_hits}")
            if dedup_dropped > 0:
                extra_notes.append(f"IP去重 -{dedup_dropped}")
            if topn_dropped > 0:
                extra_notes.append(f"地区Top{eff_top_n} -{topn_dropped}")
            if probe_unlock:
                extra_notes.append(f"AI解锁 {len(ai_nodes)} · 流媒体 {len(media_nodes)}")
            note_suffix = (" · " + " / ".join(extra_notes)) if extra_notes else ""

            if total_passed > 0:
                self._emit_status(f"正在生成纯净聚合配置（{total_passed} 个纯净节点）...", "preparing")
                scanner.generate_aggregate_yaml(
                    yaml_path, prov_keys, passed_by_sub, delay_url,
                    profiles_dir=profiles_dir, ai_nodes=ai_nodes, media_nodes=media_nodes,
                    rule_options=studio_settings,
                    starred_nodes=studio_settings.get("starred_nodes"),
                )
                if auto_import:
                    import_res = import_or_update_for_client(yaml_path, client_info)
                    final_msg = f"筛选完成 · {total_passed}/{total} 通过{note_suffix} · {import_res['message']}"
                else:
                    final_msg = f"筛选完成 · {total_passed}/{total} 通过{note_suffix} · 已保存至 PureIP_Aggregate.yaml"
            else:
                final_msg = f"筛选完成 · 0/{total} 通过（可适当放宽风险阈值或切换标准模式）"

            with self.lock:
                self.state["import_result"] = import_res
                self.state["output_yaml"] = yaml_path
                self.state["output_csv"] = csv_path
                self.state["diff"] = scan_diff
            self._emit_status(final_msg, "done")
            self._save_snapshot()
            self.broadcast("scan_done", {
                "phase": "done", "passed": total_passed, "total": total,
                "import_result": import_res, "output_yaml": yaml_path, "diff": scan_diff,
            })

            alert_min = int(studio_settings.get("alert_min_passed", 0) or 0)
            is_alert = alert_min > 0 and total_passed < alert_min
            if studio_settings.get("toast_notify") or (studio_settings.get("webhook_url") or "").strip():
                notify_title = (
                    f"PureIP 节点数告警（仅 {total_passed} 个，低于阈值 {alert_min}）"
                    if is_alert else f"PureIP 筛选完成（{total_passed}/{total} 通过）"
                )
                threading.Thread(
                    target=scanner.send_scan_notification,
                    args=(notify_title, final_msg, studio_settings, is_alert),
                    daemon=True,
                ).start()

        except InterruptedError:
            self._emit_status("扫描已停止", "cancelled")
            self.broadcast("scan_done", {"phase": "cancelled", "import_result": None})
        except Exception as e:
            self._emit_status(f"运行失败：{e}", "error")
            self.broadcast("scan_done", {"phase": "error", "error": str(e)})
        finally:
            _stop_mihomo_safely(mihomo_proc, temp_dir)
            with self.lock:
                self.running = False

    def _record_row(self, slot: int, row: dict):
        with self.lock:
            self.state["done"] += 1
            if row["passed"]:
                self.state["passed"] += 1
            else:
                self.state["failed"] += 1
            self.state["results"].append(row)
            counts = {
                "total": self.state["total"],
                "done": self.state["done"],
                "passed": self.state["passed"],
                "failed": self.state["failed"],
            }
        self.broadcast("slot_result", {"slot": slot, "row": row, "counts": counts})


# =============================================================================
# 3. PureIP Studio v5.6 — "Aether" 极致简约空间玻璃风界面
# =============================================================================

STUDIO_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>PureIP Studio · v6.3</title>
<link rel="stylesheet" href="/static/custom.css" />
<script src="/static/globe_radar.js?v=632"></script>
<script>
  (function() {
    var mode = "system";
    try { mode = localStorage.getItem("pureip_theme_mode_v6") || "system"; } catch (e) {}
    var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    var resolved = mode === "system" ? (dark ? "dark" : "light") : (mode === "light" ? "light" : "dark");
    document.documentElement.setAttribute("data-theme", resolved);
  })();
</script>
<style>
  :root, [data-theme="dark"] {
    --bg: #06080D;
    --mesh-1: radial-gradient(840px 420px at 16% -10%, rgba(56, 189, 248, 0.10), transparent 65%);
    --mesh-2: radial-gradient(840px 420px at 84% -8%, rgba(16, 185, 129, 0.085), transparent 65%);
    --surface: rgba(15, 18, 27, 0.80);
    --surface-solid: #0F121B;
    --surface-elev: rgba(23, 28, 42, 0.86);
    --surface-hover: rgba(255, 255, 255, 0.045);
    --hairline: rgba(255, 255, 255, 0.075);
    --hairline-top: rgba(255, 255, 255, 0.13);
    --hairline-strong: rgba(255, 255, 255, 0.17);
    --text: #F8FAFC;
    --text-2: #94A3B8;
    --text-3: #5B667B;
    --cta-bg: linear-gradient(180deg, #FFFFFF 0%, #E2E8F0 100%);
    --cta-fg: #06080D;
    --cta-shadow: 0 1px 0 rgba(255,255,255,0.85) inset, 0 8px 24px -6px rgba(255,255,255,0.28);
    --accent: #38BDF8;
    --accent-indigo: #818CF8;
    --accent-soft: rgba(56, 189, 248, 0.13);
    --pass: #10B981;
    --pass-bright: #34D399;
    --pass-soft: rgba(16, 185, 129, 0.14);
    --fail: #F43F5E;
    --fail-bright: #FB7185;
    --fail-soft: rgba(244, 63, 94, 0.13);
    --warn: #FBBF24;
    --shadow-card: 0 1px 0 var(--hairline-top) inset, 0 24px 48px -24px rgba(0, 0, 0, 0.78);
    --shadow-pop: 0 1px 0 var(--hairline-top) inset, 0 28px 60px -12px rgba(0, 0, 0, 0.88);
    --font-sans: 'Inter', 'SF Pro Display', 'Segoe UI Variable', 'Microsoft YaHei UI', system-ui, -apple-system, sans-serif;
    --font-mono: 'JetBrains Mono', 'Cascadia Code', 'SF Mono', 'Consolas', monospace;
  }

  [data-theme="light"] {
    --bg: #F3F5F9;
    --mesh-1: radial-gradient(840px 420px at 16% -10%, rgba(37, 99, 235, 0.065), transparent 65%);
    --mesh-2: radial-gradient(840px 420px at 84% -8%, rgba(16, 185, 129, 0.065), transparent 65%);
    --surface: rgba(255, 255, 255, 0.86);
    --surface-solid: #FFFFFF;
    --surface-elev: #F8FAFC;
    --surface-hover: rgba(15, 23, 42, 0.036);
    --hairline: rgba(15, 23, 42, 0.075);
    --hairline-top: rgba(255, 255, 255, 0.96);
    --hairline-strong: rgba(15, 23, 42, 0.14);
    --text: #0B1120;
    --text-2: #475569;
    --text-3: #94A3B8;
    --cta-bg: linear-gradient(180deg, #1E293B 0%, #0B1120 100%);
    --cta-fg: #FFFFFF;
    --cta-shadow: 0 1px 0 rgba(255,255,255,0.16) inset, 0 10px 24px -8px rgba(15,23,42,0.45);
    --accent: #2563EB;
    --accent-indigo: #4F46E5;
    --accent-soft: rgba(37, 99, 235, 0.09);
    --pass: #059669;
    --pass-bright: #059669;
    --pass-soft: rgba(16, 185, 129, 0.11);
    --fail: #E11D48;
    --fail-bright: #E11D48;
    --fail-soft: rgba(244, 63, 94, 0.10);
    --warn: #D97706;
    --shadow-card: 0 1px 0 var(--hairline-top) inset, 0 12px 32px -14px rgba(15, 23, 42, 0.08), 0 1px 2px rgba(15, 23, 42, 0.03);
    --shadow-pop: 0 22px 50px -12px rgba(15, 23, 42, 0.22), 0 2px 8px rgba(15, 23, 42, 0.06);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%;
    overflow: hidden;
    background-color: var(--bg);
    background-image: var(--mesh-1), var(--mesh-2);
    color: var(--text);
    font-family: var(--font-sans);
    font-size: 13px;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
    user-select: none;
  }

  .tabular { font-variant-numeric: tabular-nums; }
  .mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }

  .shell {
    display: grid;
    grid-template-rows: 54px 432px 1fr;
    gap: 14px;
    height: 100vh;
    padding: 14px 20px 18px;
    max-width: 1520px;
    margin: 0 auto;
    transition: grid-template-rows 0.28s cubic-bezier(0.22, 1, 0.36, 1);
  }
  .shell.stage-compact {
    grid-template-rows: 54px 156px 1fr;
  }

  .glass {
    background: var(--surface);
    backdrop-filter: blur(18px) saturate(135%);
    -webkit-backdrop-filter: blur(18px) saturate(135%);
    border: 1px solid var(--hairline);
    border-radius: 16px;
    box-shadow: var(--shadow-card);
  }

  /* ---- 1. 悬浮指令顶栏 ---- */
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 14px;
    height: 54px;
    border-radius: 15px;
    position: relative;
    z-index: 40;
  }
  .top-left, .top-center, .top-right { display: flex; align-items: center; gap: 10px; }
  .brand {
    display: flex; align-items: center; gap: 9px;
    padding-right: 11px; border-right: 1px solid var(--hairline);
  }
  .brand-orb {
    width: 26px; height: 26px; border-radius: 8px;
    background: linear-gradient(135deg, #38BDF8 0%, #6366F1 52%, #10B981 100%);
    display: grid; place-items: center; color: #fff;
    box-shadow: 0 4px 14px -2px rgba(56, 189, 248, 0.45);
  }
  .brand-name { font-size: 14.5px; font-weight: 650; letter-spacing: -0.025em; }
  .brand-sub { font-size: 11px; color: var(--text-3); font-weight: 500; letter-spacing: 0.03em; }

  .pop-anchor { position: relative; }
  .pill-btn {
    display: inline-flex; align-items: center; gap: 7px;
    height: 32px; padding: 0 11px; border-radius: 99px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text); font-size: 12px; font-weight: 500; cursor: pointer;
    transition: border-color 0.16s, background 0.16s; white-space: nowrap;
  }
  .pill-btn:hover { border-color: var(--hairline-strong); background: var(--surface-hover); }

  .beacon { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); flex-shrink: 0; }
  .beacon.live { background: var(--pass-bright); box-shadow: 0 0 0 3px var(--pass-soft), 0 0 10px var(--pass); }

  .popover {
    position: absolute; top: 40px; left: 0; width: 344px;
    background: var(--surface-solid); border: 1px solid var(--hairline-strong);
    border-radius: 16px; box-shadow: var(--shadow-pop); padding: 10px;
    z-index: 90; display: none;
  }
  .popover.right { left: auto; right: 0; width: 310px; }
  .popover.open { display: block; animation: popFade 0.14s cubic-bezier(0.16, 1, 0.3, 1); }
  @keyframes popFade { from { opacity: 0; transform: translateY(-5px) scale(0.985); } to { opacity: 1; transform: translateY(0) scale(1); } }
  .pop-title {
    display: flex; align-items: center; justify-content: space-between;
    padding: 2px 6px 8px; font-size: 11px; font-weight: 600;
    color: var(--text-3); letter-spacing: 0.03em; text-transform: uppercase;
  }
  .client-opt {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 8px 10px; border-radius: 10px; cursor: pointer; transition: background 0.12s;
  }
  .client-opt:hover { background: var(--surface-hover); }
  .client-opt.active { background: var(--accent-soft); }
  .client-opt-l { display: flex; align-items: center; gap: 9px; min-width: 0; }
  .client-opt-name { font-size: 12.5px; font-weight: 550; }
  .client-opt-dir { font-size: 10.5px; color: var(--text-3); max-width: 200px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .mini-tag { font-size: 10px; font-weight: 600; padding: 2px 7px; border-radius: 99px; flex-shrink: 0; }
  .mini-tag.live { background: var(--pass-soft); color: var(--pass-bright); }
  .mini-tag.muted { background: var(--surface-hover); color: var(--text-2); border: 1px solid var(--hairline); }

  .custom-row { display: flex; gap: 6px; padding-top: 8px; margin-top: 6px; border-top: 1px solid var(--hairline); }
  .input-clean {
    flex: 1; height: 30px; padding: 0 10px; border: 1px solid var(--hairline);
    border-radius: 8px; background: var(--surface-elev); color: var(--text);
    font-size: 12px; outline: none; transition: border-color 0.15s;
  }
  .input-clean:focus { border-color: var(--accent); }

  .seg-pill {
    display: inline-flex; padding: 3px; border-radius: 99px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
  }
  .seg-opt {
    height: 26px; padding: 0 13px; border: none; border-radius: 99px;
    background: transparent; color: var(--text-2); font-size: 12px; font-weight: 550;
    cursor: pointer; transition: background 0.16s, color 0.16s;
  }
  .seg-opt.active { background: var(--surface-solid); color: var(--text); box-shadow: 0 1px 4px rgba(0, 0, 0, 0.22); }

  .cfg-row { display: flex; align-items: center; justify-content: space-between; padding: 7px 6px; font-size: 12px; color: var(--text-2); }
  .cfg-num {
    width: 76px; height: 28px; text-align: center; border: 1px solid var(--hairline);
    border-radius: 7px; background: var(--surface-elev); color: var(--text);
    font-family: var(--font-mono); font-size: 12px; outline: none;
  }
  .cfg-num:focus { border-color: var(--accent); }
  .cfg-check {
    display: flex; align-items: center; gap: 8px; padding: 8px 6px 2px; margin-top: 4px;
    border-top: 1px solid var(--hairline); font-size: 12px; color: var(--text-2); cursor: pointer;
  }
  .cfg-check input { accent-color: var(--accent); width: 14px; height: 14px; }

  .ghost-btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 5px;
    height: 32px; padding: 0 10px; border-radius: 9px; border: 1px solid transparent;
    background: transparent; color: var(--text-2); font-size: 12px; font-weight: 500;
    cursor: pointer; transition: background 0.14s, color 0.14s, border-color 0.14s;
  }
  .ghost-btn:hover { background: var(--surface-hover); color: var(--text); border-color: var(--hairline); }
  .ghost-icon { width: 32px; padding: 0; }

  .cta-btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 7px;
    height: 34px; min-width: 108px; padding: 0 18px; border-radius: 99px; border: none;
    background: var(--cta-bg); color: var(--cta-fg); font-size: 12.5px; font-weight: 650;
    letter-spacing: -0.01em; box-shadow: var(--cta-shadow); cursor: pointer;
    transition: transform 0.12s, filter 0.16s, box-shadow 0.2s;
  }
  .cta-btn:hover { filter: brightness(1.05); transform: translateY(-0.5px); }
  .cta-btn:active { transform: scale(0.975); }
  .cta-btn.stopping {
    background: linear-gradient(180deg, #FB7185 0%, #E11D48 100%);
    color: #fff;
    box-shadow: 0 1px 0 rgba(255,255,255,0.28) inset, 0 8px 24px -6px rgba(244,63,94,0.55);
  }

  /* ---- 2. 视觉主角：Northstar 风格 3D 全球飞行雷达指挥中心 ---- */
  .hero-stage {
    position: relative;
    display: grid;
    grid-template-columns: 1fr 276px;
    height: 100%;
    min-height: 156px;
    overflow: hidden;
    contain: strict;
  }
  .shell.stage-compact .hero-stage { grid-template-columns: 1fr; }
  .shell.stage-compact .telemetry-rail { display: none; }
  @media (max-width: 1040px) {
    .hero-stage { grid-template-columns: 1fr; }
    .telemetry-rail { display: none; }
  }

  .globe-viewport {
    position: relative;
    overflow: hidden;
    background: #02060d;
  }
  [data-theme="light"] .globe-viewport { background: #e6f0fb; }

  #globeWebGL {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
    pointer-events: none;
    z-index: 1;
  }
  #worldCanvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
    cursor: grab;
    z-index: 2;
  }
  .speed-seg {
    display: inline-flex; align-items: center; padding: 2px; border-radius: 7px;
    background: rgba(15, 23, 42, 0.55); border: 1px solid rgba(148, 163, 184, 0.16);
  }
  [data-theme="light"] .speed-seg { background: rgba(255, 255, 255, 0.72); border-color: rgba(15, 23, 42, 0.12); }
  .spd-btn {
    height: 20px; padding: 0 6px; border: none; border-radius: 5px;
    background: transparent; color: var(--text-3); font-size: 10px; font-weight: 600;
    cursor: pointer; transition: all 0.14s;
  }
  .spd-btn.active { background: rgba(16, 185, 129, 0.2); color: #34D399; }
  [data-theme="light"] .spd-btn.active { color: #059669; }

  .radar-topbar {
    position: absolute; top: 0; left: 0; right: 0; height: 42px;
    padding: 0 14px;
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    background: rgba(6, 13, 27, 0.72);
    border-bottom: 1px solid rgba(148, 163, 184, 0.14);
    backdrop-filter: blur(10px);
    z-index: 6;
  }
  [data-theme="light"] .radar-topbar {
    background: rgba(255, 255, 255, 0.82);
    border-bottom-color: rgba(15, 23, 42, 0.1);
  }
  .radar-brand { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .live-pill {
    display: inline-flex; align-items: center; gap: 5px;
    height: 20px; padding: 0 7px; border-radius: 99px;
    font-size: 9.5px; font-weight: 700; letter-spacing: 0.08em;
    background: rgba(239, 68, 68, 0.18); border: 1px solid rgba(239, 68, 68, 0.48);
    color: #FB7185; flex-shrink: 0;
  }
  .live-pill.idle {
    background: rgba(16, 185, 129, 0.14); border-color: rgba(16, 185, 129, 0.4);
    color: #34D399;
  }
  .live-dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; box-shadow: 0 0 8px currentColor; }
  .radar-title { font-size: 12px; font-weight: 700; letter-spacing: 0.02em; color: var(--text); white-space: nowrap; }
  .mission-clock { font-size: 10.5px; color: var(--text-3); white-space: nowrap; }

  .cam-presets { display: flex; align-items: center; gap: 4px; }
  .cam-btn {
    height: 24px; padding: 0 9px; border-radius: 7px;
    border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(15, 23, 42, 0.45);
    color: var(--text-2); font-size: 10.5px; font-weight: 550; cursor: pointer;
    transition: all 0.14s; white-space: nowrap;
  }
  [data-theme="light"] .cam-btn { background: rgba(255, 255, 255, 0.7); border-color: rgba(15, 23, 42, 0.12); }
  .cam-btn:hover { color: var(--text); border-color: rgba(148, 163, 184, 0.42); }
  .cam-btn.active {
    color: #34D399; background: rgba(16, 185, 129, 0.16);
    border-color: rgba(16, 185, 129, 0.58);
    box-shadow: 0 0 12px -2px rgba(16, 185, 129, 0.35);
  }
  [data-theme="light"] .cam-btn.active { color: #059669; background: rgba(16, 185, 129, 0.14); border-color: rgba(5, 150, 105, 0.5); }

  .radar-top-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
  .stage-toggle-btn {
    pointer-events: auto;
    display: inline-flex; align-items: center; gap: 5px;
    height: 24px; padding: 0 9px; border-radius: 7px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text-2); font-size: 10.5px; font-weight: 550; cursor: pointer;
    transition: background 0.14s, color 0.14s, border-color 0.14s;
    backdrop-filter: blur(8px);
  }
  .stage-toggle-btn:hover { background: var(--surface-hover); color: var(--text); border-color: var(--hairline-strong); }

  .radar-status-sub {
    position: absolute; top: 50px; left: 14px; right: 64px;
    display: flex; align-items: center; gap: 7px;
    pointer-events: none; z-index: 4;
  }
  .phase-dot {
    width: 7px; height: 7px; border-radius: 50%; background: var(--text-3);
    flex-shrink: 0; transition: background 0.2s, box-shadow 0.2s;
  }
  .phase-dot.scanning { background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft), 0 0 10px var(--accent); }
  .phase-dot.done { background: var(--pass-bright); box-shadow: 0 0 0 3px var(--pass-soft); }
  .phase-dot.error { background: var(--fail); box-shadow: 0 0 0 3px var(--fail-soft); }
  .status-line {
    font-size: 11.5px; color: var(--text-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }

  .radar-zoom-stack {
    position: absolute; right: 12px; bottom: 40px; z-index: 6;
    display: flex; flex-direction: column; gap: 5px;
  }
  .zoom-btn {
    width: 28px; height: 28px; border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.22);
    background: rgba(8, 16, 32, 0.72); color: var(--text);
    font-size: 14px; font-weight: 600; cursor: pointer;
    display: grid; place-items: center; backdrop-filter: blur(8px);
    transition: border-color 0.14s, background 0.14s, color 0.14s;
  }
  [data-theme="light"] .zoom-btn { background: rgba(255, 255, 255, 0.85); border-color: rgba(15, 23, 42, 0.14); }
  .zoom-btn:hover { border-color: rgba(16, 185, 129, 0.6); color: #34D399; }

  .hud-bottom {
    position: absolute; left: 14px; right: 14px; bottom: 10px;
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    pointer-events: none; z-index: 5; font-size: 10.5px; color: var(--text-3);
  }
  .radar-coords {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 8px; border-radius: 6px;
    background: rgba(6, 13, 27, 0.65); border: 1px solid rgba(148, 163, 184, 0.16);
    color: var(--text-2); font-size: 10.5px; white-space: nowrap;
  }
  [data-theme="light"] .radar-coords { background: rgba(255, 255, 255, 0.82); border-color: rgba(15, 23, 42, 0.1); }
  .radar-hint { opacity: 0.72; letter-spacing: 0.02em; white-space: nowrap; }
  .active-probes {
    display: flex; align-items: center; gap: 5px;
    max-width: 44%; overflow: hidden; height: 22px;
  }
  .probe-chip {
    display: inline-flex; align-items: center; gap: 5px;
    height: 20px; padding: 0 7px; border-radius: 99px;
    background: rgba(8, 16, 32, 0.72); border: 1px solid rgba(148, 163, 184, 0.2);
    color: var(--text-2); font-size: 10px; white-space: nowrap;
    max-width: 150px; overflow: hidden; text-overflow: ellipsis;
  }
  [data-theme="light"] .probe-chip { background: rgba(255, 255, 255, 0.88); }
  .probe-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--accent); flex-shrink: 0; }

  /* ---- 右侧遥测指挥栏（Northstar Flight Telemetry） ---- */
  .telemetry-rail {
    display: flex; flex-direction: column; gap: 8px;
    padding: 10px;
    background: rgba(8, 15, 30, 0.92);
    border-left: 1px solid rgba(148, 163, 184, 0.14);
    overflow: hidden;
    z-index: 5;
  }
  [data-theme="light"] .telemetry-rail {
    background: rgba(248, 250, 252, 0.96);
    border-left-color: rgba(15, 23, 42, 0.1);
  }
  .t-card {
    border-radius: 11px; padding: 9px 10px;
    background: rgba(13, 23, 42, 0.82);
    border: 1px solid rgba(148, 163, 184, 0.14);
  }
  [data-theme="light"] .t-card {
    background: rgba(255, 255, 255, 0.94);
    border-color: rgba(15, 23, 42, 0.09);
  }
  .t-card-head {
    display: flex; align-items: center; justify-content: space-between;
    margin-bottom: 7px;
  }
  .t-label {
    font-size: 9.5px; font-weight: 700; letter-spacing: 0.09em;
    text-transform: uppercase; color: var(--text-3);
  }
  .t-online {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 1px 6px; border-radius: 99px;
    font-size: 9px; font-weight: 700; letter-spacing: 0.06em;
    background: rgba(16, 185, 129, 0.15); border: 1px solid rgba(16, 185, 129, 0.4);
    color: #34D399;
  }
  #radarScopeCanvas {
    width: 100%; height: 84px; display: block;
    border-radius: 8px; margin-bottom: 8px;
    border: 1px solid rgba(16, 185, 129, 0.25);
    background: #04130f;
  }
  .t-hero-row {
    display: flex; align-items: baseline; justify-content: space-between;
    margin-bottom: 6px;
  }
  .t-hero-val {
    font-size: 24px; font-weight: 700; line-height: 1; letter-spacing: -0.02em;
    color: #34D399; transition: text-shadow 0.25s;
  }
  [data-theme="light"] .t-hero-val { color: #059669; }
  .t-hero-val.glow-pass { text-shadow: 0 0 14px rgba(16, 185, 129, 0.75); }
  .t-mini-pair { font-size: 10.5px; color: var(--text-3); display: flex; gap: 8px; }
  .t-mini-pair b { color: var(--text); font-weight: 600; }
  .t-mini-pair b.fail { color: var(--fail-bright); }
  .t-grid-2 {
    display: grid; grid-template-columns: 1fr 1fr; gap: 6px;
    padding: 6px 0; border-top: 1px solid rgba(148, 163, 184, 0.1);
    border-bottom: 1px solid rgba(148, 163, 184, 0.1);
    margin-bottom: 7px;
  }
  .t-kv-v { font-size: 14px; font-weight: 650; color: var(--text); margin-top: 1px; }
  .t-kv-v.rate { color: #38BDF8; }
  .seg-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px; }
  .seg-bar { display: grid; grid-template-columns: repeat(16, 1fr); gap: 2px; height: 7px; }
  .seg-cell { border-radius: 2px; background: rgba(148, 163, 184, 0.16); transition: background 0.2s; }
  .seg-cell.on { background: #10B981; box-shadow: 0 0 6px rgba(16, 185, 129, 0.45); }

  .t-waypoint {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
  }
  .t-wp-main { min-width: 0; }
  .t-wp-city {
    font-size: 12.5px; font-weight: 650; color: var(--text);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px;
  }
  .t-wp-eta { text-align: right; flex-shrink: 0; }
  .t-wp-eta-val { font-size: 13.5px; font-weight: 700; color: #34D399; margin-top: 1px; }
  [data-theme="light"] .t-wp-eta-val { color: #059669; }

  .t-card.priority {
    background: linear-gradient(135deg, rgba(245, 158, 11, 0.16) 0%, rgba(180, 83, 9, 0.08) 100%);
    border-color: rgba(245, 158, 11, 0.42);
  }
  .t-card.priority .t-label { color: #FBBF24; }
  [data-theme="light"] .t-card.priority .t-label { color: #B45309; }
  .t-prio-btn {
    width: 26px; height: 26px; border-radius: 7px; flex-shrink: 0;
    border: 1px solid rgba(245, 158, 11, 0.48); background: rgba(245, 158, 11, 0.15);
    color: #FBBF24; font-size: 13px; cursor: pointer; display: grid; place-items: center;
    transition: background 0.14s, transform 0.12s;
  }
  [data-theme="light"] .t-prio-btn { color: #B45309; }
  .t-prio-btn:hover { background: rgba(245, 158, 11, 0.28); transform: scale(1.05); }

  .map-tooltip {
    position: absolute; pointer-events: none; z-index: 12;
    padding: 7px 11px; border-radius: 10px;
    background: var(--surface-solid); border: 1px solid var(--hairline-strong);
    box-shadow: var(--shadow-pop); font-size: 11.5px; color: var(--text);
    white-space: nowrap; opacity: 0; transition: opacity 0.12s;
  }
  .map-tooltip.show { opacity: 1; }
  .map-tooltip-sub { font-size: 10.5px; color: var(--text-2); margin-top: 2px; }

  .stage-progress { position: absolute; left: 0; right: 0; bottom: 0; height: 2px; background: var(--hairline); z-index: 5; }
  .stage-progress-bar {
    height: 100%; width: 0%;
    background: linear-gradient(90deg, #38BDF8 0%, #818CF8 55%, #10B981 100%);
    box-shadow: 0 0 10px rgba(56, 189, 248, 0.55);
    transition: width 0.22s ease-out;
  }

  /* ---- 3. 编辑感节点检视列表 ---- */
  .inspector { display: grid; grid-template-rows: 48px 1fr; overflow: hidden; min-height: 0; }
  .ins-bar {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 0 16px; border-bottom: 1px solid var(--hairline);
  }
  .ins-left { display: flex; align-items: center; gap: 10px; min-width: 0; overflow: hidden; }
  .tabs { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
  .tab {
    display: inline-flex; align-items: center; gap: 6px;
    height: 28px; padding: 0 11px; border-radius: 99px;
    border: 1px solid transparent; background: transparent;
    color: var(--text-2); font-size: 12px; font-weight: 550; cursor: pointer;
    transition: background 0.14s, color 0.14s, border-color 0.14s;
  }
  .tab:hover { background: var(--surface-hover); color: var(--text); }
  .tab.active { background: var(--accent-soft); color: var(--accent); border-color: rgba(56, 189, 248, 0.22); }
  .tab-cnt { font-size: 11px; opacity: 0.8; }

  .region-chips {
    display: flex; align-items: center; gap: 5px;
    padding-left: 10px; border-left: 1px solid var(--hairline);
    overflow: hidden;
  }
  .region-chip {
    display: inline-flex; align-items: center; gap: 4px;
    height: 24px; padding: 0 8px; border-radius: 99px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text-2); font-size: 11px; font-weight: 550; cursor: pointer;
    transition: border-color 0.14s, color 0.14s, background 0.14s;
    white-space: nowrap;
  }
  .region-chip:hover { border-color: var(--hairline-strong); color: var(--text); }
  .region-chip.active { background: var(--pass-soft); border-color: rgba(16, 185, 129, 0.35); color: var(--pass-bright); }

  .ins-right { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
  .retry-pill {
    display: inline-flex; align-items: center; gap: 5px;
    height: 28px; padding: 0 11px; border-radius: 99px;
    border: 1px solid rgba(245, 158, 11, 0.35);
    background: rgba(245, 158, 11, 0.12);
    color: var(--warn); font-size: 11.5px; font-weight: 600;
    cursor: pointer; transition: background 0.14s, border-color 0.14s, transform 0.12s;
    white-space: nowrap;
  }
  .retry-pill:hover { background: rgba(245, 158, 11, 0.22); border-color: rgba(245, 158, 11, 0.55); }
  .retry-pill:active { transform: scale(0.97); }
  .sub-list-box {
    margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--hairline);
    display: flex; flex-direction: column; gap: 4px;
  }
  .sub-list-head {
    display: flex; align-items: center; justify-content: space-between;
    font-size: 11px; color: var(--text-3); margin-bottom: 2px;
  }
  .sub-mini-act {
    background: none; border: none; color: var(--accent); font-size: 11px;
    cursor: pointer; padding: 0 4px;
  }
  .sub-mini-act:hover { text-decoration: underline; }
  .sub-items { max-height: 128px; overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
  .sub-chk-row {
    display: flex; align-items: center; gap: 7px;
    padding: 4px 6px; border-radius: 7px; font-size: 12px; color: var(--text-2);
    cursor: pointer; user-select: none;
  }
  .sub-chk-row:hover { background: var(--surface-hover); color: var(--text); }
  .sub-chk-row input { accent-color: var(--accent); width: 13px; height: 13px; flex-shrink: 0; }
  .sub-chk-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .preset-row {
    display: flex; align-items: center; gap: 5px; margin-bottom: 10px;
  }
  .preset-chip {
    flex: 1; height: 24px; border-radius: 7px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text-2); font-size: 11px; font-weight: 550; cursor: pointer;
    transition: border-color 0.14s, color 0.14s, background 0.14s;
  }
  .preset-chip:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .cfg-select {
    height: 26px; padding: 0 8px; border-radius: 7px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text); font-size: 11.5px; outline: none; max-width: 132px;
  }
  .ins-icon-btn {
    display: inline-flex; align-items: center; gap: 5px;
    height: 28px; padding: 0 10px; border-radius: 99px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text-2); font-size: 11.5px; font-weight: 550; cursor: pointer;
    transition: color 0.14s, border-color 0.14s, background 0.14s;
    white-space: nowrap;
  }
  .ins-icon-btn:hover { color: var(--text); border-color: var(--hairline-strong); background: var(--surface-hover); }
  .menu-pop {
    position: absolute; top: 34px; right: 0; width: 196px;
    padding: 6px; border-radius: 12px;
    background: var(--surface-solid); border: 1px solid var(--hairline-strong);
    box-shadow: var(--shadow-pop); z-index: 60;
    opacity: 0; pointer-events: none; transform: translateY(-4px);
    transition: opacity 0.15s, transform 0.15s;
  }
  .menu-pop.open { opacity: 1; pointer-events: auto; transform: translateY(0); }
  .menu-item {
    width: 100%; display: flex; align-items: center; justify-content: space-between;
    padding: 7px 10px; border-radius: 8px; border: none; background: transparent;
    color: var(--text); font-size: 12px; cursor: pointer; text-align: left;
    transition: background 0.12s;
  }
  .menu-item:hover { background: var(--surface-hover); }
  .menu-item span.sub { font-size: 10.5px; color: var(--text-3); }

  /* ---- 数据洞察弹窗 ---- */
  .analytics-modal { width: 720px; max-width: calc(100vw - 32px); padding: 20px 22px; }
  .an-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 12px; }
  .an-card {
    padding: 13px 14px; border-radius: 12px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
  }
  .an-card.full { grid-column: 1 / -1; }
  .an-title { font-size: 11.5px; font-weight: 650; color: var(--text-2); margin-bottom: 10px; display: flex; justify-content: space-between; }
  .bar-row {
    display: grid; grid-template-columns: 78px 1fr 64px; align-items: center; gap: 9px;
    font-size: 11.5px; margin-bottom: 7px;
  }
  .bar-row:last-child { margin-bottom: 0; }
  .bar-row.clickable { cursor: pointer; border-radius: 6px; padding: 2px 4px; margin: 0 -4px 5px; }
  .bar-row.clickable:hover { background: var(--surface-hover); }
  .bar-track { height: 7px; border-radius: 99px; background: var(--hairline); overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 99px; transition: width 0.3s ease; }
  .bar-val { text-align: right; color: var(--text-2); font-size: 11px; }
  .sub-stat-table { width: 100%; border-collapse: collapse; font-size: 11.8px; }
  .sub-stat-table th { text-align: left; color: var(--text-3); font-weight: 600; padding: 4px 6px 6px; border-bottom: 1px solid var(--hairline); font-size: 11px; }
  .sub-stat-table td { padding: 7px 6px; border-bottom: 1px solid var(--hairline); }
  .sub-stat-table tr:last-child td { border-bottom: none; }

  /* ---- 快捷键弹窗 ---- */
  .kbd-row { display: flex; align-items: center; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid var(--hairline); font-size: 12px; color: var(--text-2); }
  .kbd-row:last-child { border-bottom: none; }
  kbd {
    display: inline-block; padding: 2px 7px; border-radius: 6px;
    background: var(--surface-elev); border: 1px solid var(--hairline-strong);
    color: var(--text); font-family: 'JetBrains Mono', Consolas, monospace; font-size: 11px;
  }
  .search-wrap { position: relative; display: flex; align-items: center; flex-shrink: 0; }
  .search-ico { position: absolute; left: 10px; color: var(--text-3); pointer-events: none; }
  .search-box {
    width: 230px; height: 30px; padding: 0 12px 0 30px; border-radius: 99px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text); font-size: 12px; outline: none; transition: border-color 0.15s, width 0.2s;
  }
  .search-box:focus { border-color: var(--accent); width: 260px; }

  .table-wrap { overflow-y: auto; overflow-x: hidden; height: 100%; contain: strict; }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  thead th {
    position: sticky; top: 0; z-index: 2; background: var(--surface-solid);
    border-bottom: 1px solid var(--hairline); color: var(--text-3);
    font-size: 11px; font-weight: 600; letter-spacing: 0.02em;
    text-align: left; padding: 9px 14px; white-space: nowrap;
    user-select: none;
  }
  thead th.sortable { cursor: pointer; transition: color 0.14s, background 0.14s; }
  thead th.sortable:hover { color: var(--text); background: var(--surface-hover); }
  thead th.sort-active { color: var(--accent); }
  .sort-ind { display: inline-block; margin-left: 4px; font-size: 10px; opacity: 0.35; }
  thead th.sort-active .sort-ind { opacity: 1; color: var(--accent); }
  tbody td {
    padding: 0 14px; height: 40px; border-bottom: 1px solid var(--hairline);
    font-size: 12.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  tbody tr { transition: background 0.12s, box-shadow 0.12s; cursor: pointer; }
  tbody tr:hover { background: var(--surface-hover); }
  tbody tr.row-selected {
    background: var(--accent-soft) !important;
    box-shadow: inset 2.5px 0 0 var(--accent);
  }

  /* ---- 节点详情侧滑抽屉 ---- */
  .drawer-mask {
    position: fixed; inset: 0; z-index: 80;
    background: rgba(2, 6, 15, 0.40);
    opacity: 0; pointer-events: none;
    transition: opacity 0.2s ease;
  }
  .drawer-mask.open { opacity: 1; pointer-events: auto; }
  .detail-drawer {
    position: fixed; top: 14px; right: 14px; bottom: 14px; width: 372px; max-width: calc(100vw - 28px);
    z-index: 85;
    display: flex; flex-direction: column;
    border-radius: 16px;
    background: var(--surface-solid);
    border: 1px solid var(--hairline-strong);
    box-shadow: 0 24px 64px -12px rgba(0, 0, 0, 0.65);
    transform: translateX(calc(100% + 28px));
    transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1);
    overflow: hidden;
  }
  .detail-drawer.open { transform: translateX(0); }
  .dw-head {
    display: flex; align-items: center; justify-content: space-between;
    padding: 15px 18px 13px; border-bottom: 1px solid var(--hairline);
  }
  .dw-title { font-size: 13px; font-weight: 650; color: var(--text); letter-spacing: -0.01em; }
  .dw-body {
    flex: 1; overflow-y: auto; padding: 16px 18px 18px;
    display: flex; flex-direction: column; gap: 14px;
  }
  .dw-node-card {
    padding: 13px 14px; border-radius: 12px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
    display: flex; flex-direction: column; gap: 8px;
  }
  .dw-node-name {
    font-size: 13.5px; font-weight: 600; color: var(--text);
    line-height: 1.45; word-break: break-word;
  }
  .dw-kv-grid {
    display: grid; grid-template-columns: 1fr 1fr; gap: 10px;
  }
  .dw-kv {
    padding: 10px 12px; border-radius: 10px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
  }
  .dw-kv.full { grid-column: 1 / -1; }
  .dw-k { font-size: 10.5px; color: var(--text-3); margin-bottom: 4px; letter-spacing: 0.02em; }
  .dw-v { font-size: 12.5px; color: var(--text); font-weight: 550; word-break: break-word; line-height: 1.38; }
  .dw-ip-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .dw-mini-btn {
    height: 24px; padding: 0 9px; border-radius: 6px;
    border: 1px solid var(--hairline); background: var(--surface);
    color: var(--text-2); font-size: 11px; cursor: pointer; flex-shrink: 0;
    transition: color 0.14s, border-color 0.14s, background 0.14s;
  }
  .dw-mini-btn:hover { color: var(--accent); border-color: var(--accent); background: var(--accent-soft); }
  .dw-risk-track { height: 6px; border-radius: 99px; background: var(--hairline); overflow: hidden; margin-top: 7px; }
  .dw-risk-fill { height: 100%; border-radius: 99px; transition: width 0.25s ease; }
  .dw-foot {
    padding: 12px 18px; border-top: 1px solid var(--hairline);
    display: flex; align-items: center; gap: 8px;
  }
  .dw-foot .pill-btn { flex: 1; justify-content: center; height: 32px; border-radius: 10px; }
  tbody tr.enter-pass { animation: enterPass 0.6s ease-out; }
  tbody tr.enter-fail { animation: enterFail 0.55s ease-out; }
  @keyframes enterPass { 0% { background: rgba(16, 185, 129, 0.22); } 100% { background: transparent; } }
  @keyframes enterFail { 0% { background: rgba(244, 63, 94, 0.16); } 100% { background: transparent; } }

  .verdict-pill {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 99px; font-size: 11px; font-weight: 600;
  }
  .verdict-pill.pass { background: var(--pass-soft); color: var(--pass-bright); }
  .verdict-pill.fail { background: var(--fail-soft); color: var(--fail-bright); }

  .ip-cell { cursor: pointer; transition: color 0.14s; }
  .ip-cell:hover { color: var(--accent); }
  .cc-pill {
    display: inline-block; padding: 1px 6px; border-radius: 5px;
    background: var(--surface-hover); border: 1px solid var(--hairline);
    font-size: 10.5px; font-weight: 600; color: var(--text-2);
  }
  .lat-good { color: var(--pass-bright); }
  .lat-mid { color: var(--warn); }
  .lat-slow { color: var(--fail-bright); }

  .risk-wrap { display: inline-flex; align-items: center; gap: 7px; }
  .risk-bar { width: 32px; height: 4px; border-radius: 99px; background: var(--hairline); overflow: hidden; }
  .risk-fill { height: 100%; border-radius: 99px; }

  .empty-box {
    display: grid; place-items: center; height: calc(100% - 36px);
    color: var(--text-3); font-size: 12.5px; letter-spacing: 0.01em;
  }

  /* 弹窗 & Toast */
  .modal-mask {
    position: fixed; inset: 0; background: rgba(4, 6, 12, 0.56);
    backdrop-filter: blur(8px); display: none; place-items: center; z-index: 120;
  }
  .modal-mask.open { display: grid; }
  .modal {
    width: 470px; background: var(--surface-solid); border: 1px solid var(--hairline-strong);
    border-radius: 18px; box-shadow: var(--shadow-pop); padding: 20px 22px;
  }
  .modal-h { font-size: 15px; font-weight: 650; margin-bottom: 12px; letter-spacing: -0.01em; }
  .modal-log {
    background: var(--surface-elev); border: 1px solid var(--hairline); border-radius: 10px;
    padding: 10px 12px; font-family: var(--font-mono); font-size: 11px; color: var(--text-2);
    max-height: 112px; overflow-y: auto; white-space: pre-wrap; margin-bottom: 14px;
  }
  .modal.modal-wide { width: min(640px, 92vw); max-height: 86vh; overflow-y: auto; }
  .set-sec { margin-bottom: 14px; padding-bottom: 12px; border-bottom: 1px solid var(--hairline); }
  .set-sec:last-of-type { border-bottom: none; margin-bottom: 10px; padding-bottom: 4px; }
  .set-sec-h { font-size: 12px; font-weight: 650; color: var(--text); margin-bottom: 8px; display: flex; align-items: center; justify-content: space-between; }
  .set-hint { font-size: 10.5px; color: var(--text-3); font-weight: 400; }
  .set-checks { display: flex; flex-wrap: wrap; gap: 14px; margin-bottom: 10px; }
  .form-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px; }
  .fld { margin-bottom: 8px; }
  .form-2 .fld { margin-bottom: 0; }
  .fld label { display: block; font-size: 11px; color: var(--text-3); margin-bottom: 5px; }
  .fld input, .fld select, .fld textarea {
    width: 100%; padding: 0 10px; border: 1px solid var(--hairline);
    border-radius: 8px; background: var(--surface-elev); color: var(--text); font-size: 12px; outline: none;
  }
  .fld input, .fld select { height: 32px; }
  .fld textarea { padding: 7px 10px; min-height: 54px; resize: vertical; font-family: var(--font-mono); font-size: 11.5px; line-height: 1.45; }
  .modal-foot { display: flex; justify-content: flex-end; align-items: center; gap: 8px; flex-wrap: wrap; }

  /* v5.0: 极简自定义滚动条 + 多尺寸屏幕响应式适配 */
  ::-webkit-scrollbar { width: 7px; height: 7px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: var(--hairline-strong); border-radius: 99px; }
  ::-webkit-scrollbar-thumb:hover { background: var(--text-3); }
  @media (max-width: 1180px) {
    .brand-sub { display: none; }
    .search-box { width: 170px; }
    .search-box:focus { width: 205px; }
    .legend-row { display: none; }
    .modal { max-width: calc(100vw - 28px); }
  }
  @media (max-width: 900px) {
    .topbar, .header-bar, header { flex-wrap: wrap; gap: 8px; }
    .hero-stage { min-height: 340px; }
    .search-box { width: 140px; }
    .search-box:focus { width: 170px; }
    .table-wrap, .tbl-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
  }
  @media (max-width: 640px) {
    .modal { width: calc(100vw - 24px) !important; max-width: calc(100vw - 24px); max-height: 90vh; overflow-y: auto; padding: 16px; }
    .modal-foot { justify-content: stretch; }
    .modal-foot .ghost-btn, .modal-foot .cta-btn { flex: 1 1 auto; min-width: 84px; }
    .form-2 { grid-template-columns: 1fr; }
    .hero-stage { min-height: 280px; }
    .batch-bar { max-width: calc(100vw - 20px); flex-wrap: wrap; justify-content: center; border-radius: 14px; }
  }

  /* v5.1: 多选框与底部悬浮批量操作条 */
  .chk-cell { width: 34px; text-align: center; padding: 0 4px !important; }
  .row-chk { accent-color: var(--accent); width: 13.5px; height: 13.5px; cursor: pointer; vertical-align: middle; }
  .batch-bar {
    position: fixed; left: 50%; bottom: 22px; transform: translate(-50%, 16px);
    display: flex; align-items: center; gap: 10px;
    padding: 8px 14px; border-radius: 99px;
    background: var(--surface-solid); border: 1px solid var(--accent);
    box-shadow: 0 18px 48px -8px rgba(0, 0, 0, 0.55);
    z-index: 75; opacity: 0; pointer-events: none;
    transition: opacity 0.18s ease, transform 0.2s cubic-bezier(0.22, 1, 0.36, 1);
  }
  .batch-bar.show { opacity: 1; pointer-events: auto; transform: translate(-50%, 0); }
  .batch-cnt { font-size: 12px; font-weight: 650; color: var(--accent); padding: 0 6px; }
  .batch-btn {
    height: 26px; padding: 0 11px; border-radius: 99px;
    border: 1px solid var(--hairline); background: var(--surface-elev);
    color: var(--text); font-size: 11.5px; font-weight: 550; cursor: pointer;
    transition: background 0.14s, border-color 0.14s, color 0.14s;
  }
  .batch-btn:hover { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }

  /* v5.3: 重复 IP 微徽章 & 去重胶囊 */
  .dup-badge {
    display: inline-block; margin-left: 5px; padding: 0 5px; border-radius: 4px;
    background: rgba(245, 158, 11, 0.14); color: var(--warn);
    font-size: 9.5px; font-weight: 650; vertical-align: middle;
  }
  .top-badge {
    display: inline-block; margin-left: 5px; padding: 0 5px; border-radius: 4px;
    background: rgba(16, 185, 129, 0.16); color: var(--pass-bright);
    font-size: 9.5px; font-weight: 650; vertical-align: middle;
  }
  .ins-icon-btn.active {
    background: var(--pass-soft); border-color: rgba(16, 185, 129, 0.40); color: var(--pass-bright);
  }

  /* v5.4: 收藏星标 */
  .star-btn {
    background: none; border: none; padding: 0 3px; cursor: pointer;
    font-size: 13px; line-height: 1; color: var(--text-3);
    transition: transform 0.14s, color 0.14s;
  }
  .star-btn:hover { transform: scale(1.18); color: #FBBF24; }
  .star-btn.on { color: #FBBF24; }

  /* v5.5: 客户端弹窗自检栏 */
  .health-strip {
    display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
    margin-top: 8px; padding: 7px 9px; border-radius: 9px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
    font-size: 10.5px; color: var(--text-2);
  }
  .hl-dot { display: inline-block; width: 6px; height: 6px; border-radius: 50%; margin-right: 4px; }
  .hl-dot.ok { background: #10B981; box-shadow: 0 0 6px #10B981; }
  .hl-dot.bad { background: #F43F5E; }

  /* v5.0: 表格底栏延迟摘要 */
  .ins-summary-chip {
    font-size: 11px; color: var(--text-3); padding-left: 10px;
    border-left: 1px solid var(--hairline); white-space: nowrap;
  }

  .toast {
    position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%) translateY(12px);
    padding: 7px 14px; border-radius: 99px; background: var(--surface-solid);
    border: 1px solid var(--hairline-strong); box-shadow: var(--shadow-pop);
    color: var(--text); font-size: 12px; font-weight: 500; opacity: 0; pointer-events: none;
    transition: opacity 0.18s, transform 0.18s; z-index: 200;
  }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

  .unlock-row { display: inline-flex; flex-wrap: wrap; gap: 4px; margin-left: 6px; vertical-align: middle; }
  .unlock-badge { display: inline-flex; align-items: center; padding: 1px 5px; border-radius: 5px; font-size: 10px; font-weight: 600; letter-spacing: 0.02em; background: rgba(56, 189, 248, 0.14); color: var(--accent); border: 1px solid rgba(56, 189, 248, 0.28); }
  .unlock-badge.media { background: rgba(16, 185, 129, 0.14); color: var(--pass-bright); border-color: rgba(16, 185, 129, 0.28); }
  .diff-summary { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 10px; }
  .diff-box { padding: 8px 10px; border-radius: 10px; background: var(--glass-soft); border: 1px solid var(--hairline); }
  .diff-box .dk { font-size: 11px; color: var(--text-3); }
  .diff-box .dv { font-size: 18px; font-weight: 650; margin-top: 2px; }
  ::-webkit-scrollbar { width: 5px; height: 5px; }
  ::-webkit-scrollbar-thumb { background: var(--hairline-strong); border-radius: 99px; }
  ::-webkit-scrollbar-track { background: transparent; }
</style>
</head>
<body>
<div class="shell">
  <!-- 1. 悬浮指令顶栏 -->
  <header class="glass topbar">
    <div class="top-left">
      <div class="brand">
        <div class="brand-orb">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M2 12h20M12 3a14.5 14.5 0 0 1 0 18M12 3a14.5 14.5 0 0 0 0 18"/></svg>
        </div>
        <span class="brand-name">PureIP</span>
        <span class="brand-sub">Atlas</span>
      </div>

      <div class="pop-anchor">
        <button class="pill-btn" id="clientBtn" type="button">
          <span class="beacon" id="clientBeacon"></span>
          <span id="clientLabel">检测代理软件...</span>
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="m6 9 6 6 6-6"/></svg>
        </button>
        <div class="popover" id="clientPop">
          <div class="pop-title">
            <span>目标代理客户端</span>
            <button class="ghost-btn" style="height:22px;padding:0 8px;font-size:11px;" id="refreshClientsBtn" type="button">重新检测</button>
          </div>
          <div id="clientList"></div>
          <div class="health-strip" id="healthStrip">正在自检本地环境...</div>
          <div class="custom-row">
            <input class="input-clean" id="customDirInput" placeholder="自定义客户端配置目录..." />
            <button class="pill-btn" style="height:30px;border-radius:8px;" id="applyCustomDirBtn" type="button">应用</button>
          </div>
        </div>
      </div>
    </div>

    <div class="top-center">
      <div class="seg-pill" id="modeSeg">
        <button class="seg-opt active" data-mode="standard" type="button">标准纯净</button>
        <button class="seg-opt" data-mode="strict" type="button">严格家宽</button>
      </div>

      <div class="pop-anchor">
        <button class="pill-btn" id="cfgBtn" type="button">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 0 1 0 4h-.09c-.66 0-1.25.4-1.51 1Z"/></svg>
          <span class="tabular" id="cfgSummary">8 通道 · ≤0.01 · 自动更新</span>
        </button>
        <div class="popover right" id="cfgPop">
          <div class="pop-title"><span>筛选引擎参数</span></div>
          <div class="preset-row">
            <button class="preset-chip" data-preset="fast" type="button" title="≤1500ms · 风险≤0.005">极速严选</button>
            <button class="preset-chip" data-preset="balanced" type="button" title="≤5000ms · 风险≤0.01">日常均衡</button>
            <button class="preset-chip" data-preset="wide" type="button" title="≤8000ms · 风险≤0.05">宽松全扫</button>
          </div>
          <div class="cfg-row"><span>并发通道数 (1–16)</span><input class="cfg-num" id="workersInput" type="number" min="1" max="16" value="8" /></div>
          <div class="cfg-row"><span>最大风控阈值</span><input class="cfg-num" id="riskInput" type="number" step="0.01" min="0" max="1" value="0.01" /></div>
          <div class="cfg-row"><span>初筛超时 (ms)</span><input class="cfg-num" id="delayInput" type="number" step="500" min="1000" max="15000" value="5000" /></div>
          <div class="cfg-row"><span title="0 表示不去重；设为 1 或 2 时，同一出口 IP 仅保留延迟最低的 N 条线路">同 IP 去重上限 (0=关)</span><input class="cfg-num" id="dedupIpInput" type="number" step="1" min="0" max="10" value="0" /></div>
          <div class="cfg-row"><span title="0 表示全保留；设为 N 时每个国家/地区仅保留综合质量分最高的 Top N 节点">每地区 Top N (0=全保留)</span><input class="cfg-num" id="regionTopNInput" type="number" step="1" min="0" max="30" value="0" /></div>
          <div class="cfg-row">
            <span>地图起点城市</span>
            <select class="cfg-select" id="originSelect">
              <option value="shanghai">上海 / 华东</option>
              <option value="beijing">北京 / 华北</option>
              <option value="guangzhou">广州 / 华南</option>
              <option value="shenzhen">深圳 / 大湾区</option>
              <option value="chengdu">成都 / 西南</option>
              <option value="hk">香港</option>
              <option value="taipei">台北</option>
              <option value="tokyo">东京</option>
              <option value="singapore">新加坡</option>
              <option value="la">洛杉矶</option>
              <option value="london">伦敦</option>
              <option value="frankfurt">法兰克福</option>
            </select>
          </div>
          <label class="cfg-check"><input type="checkbox" id="autoImportChk" /> 筛选完成后自动导入/原地更新（不勾选时弹窗询问）</label>
          <label class="cfg-check"><input type="checkbox" id="probeUnlockChk" /> 启用 AI / 流媒体真实解锁检测（仅测纯净节点）</label>
          <label class="cfg-check"><input type="checkbox" id="stabilityChk" /> 稳定性 3 次采样（测抖动、丢包与综合质量分）</label>
          <div class="cfg-row" style="margin-top:2px;">
            <label class="cfg-check" style="margin:0;"><input type="checkbox" id="useCacheChk" checked /> 启用出口 IP 6h 缓存（提速防限流）</label>
            <button class="sub-mini-act" id="clearCacheBtn" type="button">清空缓存</button>
          </div>
          <div class="sub-list-box">
            <div class="sub-list-head">
              <span>检测订阅源（默认全选）</span>
              <span>
                <button class="sub-mini-act" id="subAllBtn" type="button">全选</button>
                <button class="sub-mini-act" id="subNoneBtn" type="button">清空</button>
              </span>
            </div>
            <div class="sub-items" id="subChecklist">
              <div style="font-size:11.5px;color:var(--text-3);padding:4px 2px;">正在读取订阅列表...</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="top-right">
      <button class="ghost-btn" id="settingsBtn" type="button">配置中心</button>
      <button class="ghost-btn" id="scheduleBtn" type="button">定时任务</button>
      <button class="ghost-btn" id="openFolderBtn" type="button">输出目录</button>
      <button class="ghost-btn ghost-icon" id="kbdHelpBtn" type="button" title="键盘快捷键 (?)">?</button>
      <button class="ghost-btn ghost-icon" id="themeBtn" type="button" title="主题：跟随系统 · 点击切换">◐</button>
      <button class="cta-btn" id="scanBtn" type="button">开始筛选</button>
    </div>
  </header>

  <!-- 2. 视觉主角：Northstar 风格 3D 全球飞行雷达指挥中心 -->
  <section class="glass hero-stage" id="stageWrap">
    <div class="globe-viewport" id="globeViewport">
      <canvas id="globeWebGL"></canvas>
      <canvas id="worldCanvas"></canvas>

      <div class="radar-topbar">
        <div class="radar-brand">
          <span class="live-pill idle" id="liveBadge"><span class="live-dot"></span><span id="liveBadgeText">STANDBY</span></span>
          <span class="radar-title">PureIP Radar Command</span>
          <span class="mission-clock mono" id="missionElapsed">00:00:00</span>
        </div>
        <div class="cam-presets" id="camPresets">
          <button class="cam-btn active" data-cam="orbit" type="button">Global Orbit</button>
          <button class="cam-btn" data-cam="chase" type="button">Probe Chase</button>
          <button class="cam-btn" data-cam="polar" type="button">Polar</button>
          <button class="cam-btn" data-cam="priority" type="button">Priority Hub</button>
        </div>
        <div class="radar-top-right">
          <div class="speed-seg" id="speedSeg" title="指挥中心动效与地球自转倍速">
            <button class="spd-btn active" data-spd="1" type="button">1x</button>
            <button class="spd-btn" data-spd="3" type="button">3x</button>
            <button class="spd-btn" data-spd="6" type="button">6x</button>
          </div>
          <button class="stage-toggle-btn" id="mapModeBtn" type="button" title="切换 3D 立体地球 / 2D 平面地图">3D 地球</button>
          <button class="stage-toggle-btn" id="stageToggleBtn" type="button" title="切换地图紧凑/展开视图">收起</button>
        </div>
      </div>

      <div class="radar-status-sub">
        <span class="phase-dot" id="phaseDot"></span>
        <span class="status-line" id="statusMsg">就绪 · 点击右上角「开始筛选」在 3D 全球飞行雷达上实时追踪节点纯净度</span>
      </div>

      <div class="radar-zoom-stack">
        <button class="zoom-btn" id="zoomInBtn" type="button" title="放大">+</button>
        <button class="zoom-btn" id="zoomOutBtn" type="button" title="缩小">−</button>
        <button class="zoom-btn" id="zoomResetBtn" type="button" title="视角复位">⌖</button>
      </div>

      <div class="hud-bottom">
        <div class="radar-coords mono" id="globeCoords">⌖ 31.23°N 121.47°E</div>
        <div class="radar-hint" id="radarHint">Drag to orbit · Scroll to zoom</div>
        <div class="active-probes" id="activeProbes"></div>
      </div>

      <div class="map-tooltip" id="mapTooltip">
        <div id="ttTitle"></div>
        <div class="map-tooltip-sub" id="ttSub"></div>
      </div>
      <div class="stage-progress"><div class="stage-progress-bar" id="progressFill"></div></div>
    </div>

    <!-- 右侧 Flight Telemetry 遥测侧边栏 -->
    <aside class="telemetry-rail" id="telemetryRail">
      <div class="t-card">
        <div class="t-card-head">
          <span class="t-label">Scan Telemetry</span>
          <span class="t-online"><span class="live-dot"></span>ONLINE</span>
        </div>
        <canvas id="radarScopeCanvas" width="246" height="84"></canvas>
        <div class="t-label">Pure Nodes Verified</div>
        <div class="t-hero-row">
          <span class="t-hero-val tabular" id="kpiPass">0</span>
          <div class="t-mini-pair tabular">
            <span>待测 <b id="kpiTotal">0</b></span>
            <span>淘汰 <b class="fail" id="kpiFail">0</b></span>
          </div>
        </div>
        <div class="t-grid-2">
          <div>
            <div class="t-label">Avg Delay</div>
            <div class="t-kv-v mono" id="kpiAvgDelay">-- ms</div>
          </div>
          <div>
            <div class="t-label">Pass Rate</div>
            <div class="t-kv-v rate tabular" id="kpiRate">0%</div>
          </div>
        </div>
        <div class="seg-head">
          <span class="t-label">Scan Progress</span>
          <span class="mono" style="font-size:10px;color:var(--text-2);" id="progressText">0 / 0</span>
        </div>
        <div class="seg-bar" id="segBar"></div>
      </div>

      <div class="t-card t-waypoint">
        <div class="t-wp-main">
          <div class="t-label">▸ Active Target</div>
          <div class="t-wp-city" id="nextTargetName">待命中 · Standby</div>
        </div>
        <div class="t-wp-eta">
          <div class="t-label">Latency</div>
          <div class="t-wp-eta-val mono" id="nextTargetDelay">--</div>
        </div>
      </div>

      <div class="t-card priority t-waypoint">
        <div class="t-wp-main">
          <div class="t-label">★ Priority Node</div>
          <div class="t-wp-city" id="priorityNodeName">等待最优纯净节点...</div>
        </div>
        <button class="t-prio-btn" id="focusPriorityBtn" type="button" title="在 3D 地球上定位最优纯净节点">⌖</button>
      </div>
    </aside>
  </section>

  <!-- 3. 编辑感节点检视列表 -->
  <section class="glass inspector">
    <div class="ins-bar">
      <div class="ins-left">
        <div class="tabs" id="filterTabs">
          <button class="tab active" data-filter="all" type="button">全部 <span class="tab-cnt tabular" id="cntAll">0</span></button>
          <button class="tab" data-filter="pass" type="button">纯净通过 <span class="tab-cnt tabular" id="cntPass">0</span></button>
          <button class="tab" data-filter="fail" type="button">已淘汰 <span class="tab-cnt tabular" id="cntFail">0</span></button>
          <button class="tab" data-filter="starred" type="button">★ 收藏 <span class="tab-cnt tabular" id="cntStar">0</span></button>
        </div>
        <span class="ins-summary-chip mono" id="insLatencySummary" style="display:none;"></span>
        <div class="region-chips" id="regionChips" style="display:none;"></div>
      </div>
      <div class="ins-right">
        <button class="retry-pill" id="retryTimeoutsBtn" type="button" style="display:none;" title="仅重新探测所有超时的节点">↻ 重测超时 <span class="tabular" id="timeoutCnt">0</span></button>
        <button class="ins-icon-btn" id="uniqueIpBtn" type="button" title="去重：同出口 IP 仅保留最低延迟的一条">唯一IP</button>
        <button class="ins-icon-btn" id="analyticsBtn" type="button" title="打开延迟分布与地区纯净率洞察 (A)">洞察</button>
        <div class="pop-anchor">
          <button class="ins-icon-btn" id="exportBtn" type="button" title="批量复制或导出当前结果">导出 ▾</button>
          <div class="menu-pop" id="exportPop">
            <button class="menu-item" id="expCopyPureNames" type="button"><span>复制纯净节点名</span><span class="sub">按延迟</span></button>
            <button class="menu-item" id="expCopyStarred" type="button"><span>复制收藏节点名</span><span class="sub">★</span></button>
            <button class="menu-item" id="expCopyFiltered" type="button"><span>复制当前列表</span><span class="sub">含IP/风险</span></button>
            <button class="menu-item" id="expDownloadCsv" type="button"><span>导出筛选 CSV</span><span class="sub">.csv</span></button>
          </div>
        </div>
        <div class="search-wrap">
          <svg class="search-ico" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
          <input class="search-box" id="searchInput" placeholder="筛选节点名、出口 IP、国家或 ISP..." />
        </div>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr id="tableHeadRow">
            <th class="chk-cell"><input type="checkbox" class="row-chk" id="selectAllChk" title="全选当前筛选结果" /></th>
            <th style="width:32px;padding:0 4px;"></th>
            <th class="sortable" data-sort="passed" style="width:92px;">判定<span class="sort-ind">↕</span></th>
            <th class="sortable" data-sort="node" style="width:20%;">节点名称<span class="sort-ind">↕</span></th>
            <th class="sortable" data-sort="sub" style="width:12%;">订阅源<span class="sort-ind">↕</span></th>
            <th class="sortable" data-sort="delay" style="width:78px;">延迟<span class="sort-ind">↕</span></th>
            <th style="width:136px;">真实出口 IP</th>
            <th class="sortable" data-sort="country" style="width:72px;">地区<span class="sort-ind">↕</span></th>
            <th style="width:16%;">ISP / 组织</th>
            <th class="sortable" data-sort="risk" style="width:108px;">风控分<span class="sort-ind">↕</span></th>
            <th>说明</th>
          </tr>
        </thead>
        <tbody id="resultTbody"></tbody>
      </table>
      <div class="empty-box" id="emptyState">暂无实测记录 · 启动筛选后全球节点将在上方地图与此处实时呈现</div>
    </div>
  </section>
</div>

<!-- 定时任务弹窗 -->
<div class="modal-mask" id="scheduleModal">
  <div class="modal">
    <div class="modal-h">Windows 定时自动筛选与原地更新</div>
    <div class="modal-log" id="scheduleStatusBox">正在读取任务状态...</div>
    <div class="form-2">
      <div class="fld">
        <label>执行频率</label>
        <select id="schFreq">
          <option value="DAILY">每天 (DAILY)</option>
          <option value="HOURLY">每小时 (HOURLY)</option>
          <option value="WEEKLY">每周 (WEEKLY)</option>
        </select>
      </div>
      <div class="fld"><label>起始时间 (HH:MM)</label><input id="schTime" value="04:00" /></div>
      <div class="fld"><label>间隔步长</label><input id="schInterval" type="number" min="1" max="24" value="1" /></div>
      <div class="fld">
        <label>筛选模式</label>
        <select id="schMode">
          <option value="standard">标准纯净</option>
          <option value="strict">严格家宽</option>
        </select>
      </div>
      <div class="fld">
        <label>同 IP 去重上限 (0=关)</label>
        <input id="schDedupIp" type="number" min="0" max="10" value="0" />
      </div>
    </div>
    <label class="cfg-check" style="margin-bottom:14px;"><input type="checkbox" id="schProbeUnlock" /> 定时任务启用 AI / 流媒体真实解锁探测</label>
    <div class="modal-foot">
      <button class="ghost-btn" id="schRemoveBtn" type="button" style="color:var(--fail-bright);">删除任务</button>
      <button class="ghost-btn" id="schCloseBtn" type="button">关闭</button>
      <button class="cta-btn" style="min-width:96px;height:32px;" id="schSaveBtn" type="button">保存任务</button>
    </div>
  </div>
</div>

<!-- 配置中心弹窗（v5.9：接口 / 分流规则模板 / 通知与告警） -->
<div class="modal-mask" id="settingsModal">
  <div class="modal modal-wide">
    <div class="modal-h">配置中心 · 接口 / 规则模板 / 通知告警</div>

    <div class="set-sec">
      <div class="set-sec-h"><span>1. 检测接口（endpoints.json）</span><span class="set-hint">留空则使用默认接口</span></div>
      <div class="fld"><label>主纯净度 API（Primary API）</label><input id="setPrimaryApi" placeholder="留空则使用默认主检测接口" /></div>
      <div class="form-2">
        <div class="fld"><label>备用 API（Fallback API）</label><input id="setFallbackApi" placeholder="留空则使用默认备用接口" /></div>
        <div class="fld"><label>延迟测速 URL（Delay URL）</label><input id="setDelayUrl" placeholder="留空则使用默认测速地址" /></div>
      </div>
    </div>

    <div class="set-sec">
      <div class="set-sec-h"><span>2. 分流规则模板、黑白名单与内核选项</span><span class="set-hint">支持一键预设，逗号或换行分隔</span></div>
      <div class="preset-row" id="rulePresetRow"></div>
      <div class="set-checks">
        <label class="cfg-check"><input type="checkbox" id="setEnableIpv6" /> 启用 IPv6 代理支持</label>
        <label class="cfg-check"><input type="checkbox" id="setEnableTun" /> 写入内置 TUN 网卡配置块</label>
      </div>
      <div class="fld"><label>追加 AI 专属分流域名（走 🤖 AI 服务组）</label><textarea id="setCustomAi" placeholder="例如：perplexity.ai, cursor.sh"></textarea></div>
      <div class="form-2">
        <div class="fld"><label>自定义直连域名（DIRECT）</label><textarea id="setCustomDirect" placeholder="例如：internal.company.com"></textarea></div>
        <div class="fld"><label>自定义强制代理域名（🚀 节点选择）</label><textarea id="setCustomProxy" placeholder="例如：example.org"></textarea></div>
      </div>
      <div class="form-2" style="margin-top:8px;">
        <div class="fld"><label>节点黑名单关键词（命中自动淘汰）</label><textarea id="setBlacklistNodes" placeholder="例如：过期, 剩余流量, 官网"></textarea></div>
        <div class="fld"><label>ISP 黑名单关键词（命中自动淘汰）</label><textarea id="setBlacklistIsps" placeholder="例如：DigitalOcean, Vultr"></textarea></div>
      </div>
    </div>

    <div class="set-sec">
      <div class="set-sec-h"><span>3. 扫描完成通知与低节点告警</span><span class="set-hint">支持飞书 / 企微 / 钉钉 / Bark / Telegram / 通用 JSON</span></div>
      <div class="form-2">
        <div class="fld" style="display:flex;align-items:flex-end;padding-bottom:6px;">
          <label class="cfg-check" style="margin:0;"><input type="checkbox" id="setToastNotify" checked /> 扫描完成弹出 Windows 桌面通知</label>
        </div>
        <div class="fld"><label>低节点告警阈值（纯净数 &lt; N 触发告警，0=关）</label><input id="setAlertMin" type="number" min="0" max="999" value="0" /></div>
      </div>
      <div class="fld"><label>Webhook 推送地址（留空不推送）</label><input id="setWebhookUrl" placeholder="输入飞书 / 企微 / 钉钉 / Bark / Telegram Webhook 地址" /></div>
    </div>

    <div class="modal-foot">
      <button class="ghost-btn" id="setTestNotifyBtn" type="button" style="margin-right:auto;">发送测试通知</button>
      <button class="ghost-btn" id="setCloseBtn" type="button">关闭</button>
      <button class="cta-btn" style="min-width:96px;height:32px;" id="setSaveBtn" type="button">保存配置</button>
    </div>
  </div>
</div>

<!-- 节点详情侧滑抽屉 -->
<div class="drawer-mask" id="drawerMask"></div>
<aside class="detail-drawer" id="detailDrawer" aria-label="节点详情">
  <div class="dw-head">
    <span class="dw-title">节点实测详情</span>
    <button class="ghost-btn ghost-icon" id="dwCloseBtn" type="button" title="关闭 (ESC)" style="height:28px;width:28px;">×</button>
  </div>
  <div class="dw-body">
    <div class="dw-node-card">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <span class="verdict-pill pass" id="dwVerdict">✓ 纯净</span>
        <span class="cc-pill" id="dwCountryPill">-</span>
      </div>
      <div class="dw-node-name" id="dwNodeName">-</div>
      <div style="font-size:11.5px;color:var(--text-3);" id="dwSubName">订阅源：-</div>
    </div>
    <div class="dw-kv-grid">
      <div class="dw-kv">
        <div class="dw-k">初筛延迟</div>
        <div class="dw-v mono" id="dwDelay">-</div>
      </div>
      <div class="dw-kv">
        <div class="dw-k">归属地区</div>
        <div class="dw-v" id="dwRegionText">-</div>
      </div>
      <div class="dw-kv full">
        <div class="dw-k">真实出口 IP</div>
        <div class="dw-ip-row">
          <span class="dw-v mono" id="dwIp">-</span>
          <button class="dw-mini-btn" id="dwCopyIpInline" type="button">复制</button>
        </div>
      </div>
      <div class="dw-kv full">
        <div class="dw-k">ISP / ASN 组织</div>
        <div class="dw-v" id="dwIsp">-</div>
      </div>
      <div class="dw-kv full">
        <div style="display:flex;align-items:center;justify-content:space-between;">
          <span class="dw-k" style="margin:0;">风险评分</span>
          <span class="mono" style="font-size:12px;font-weight:600;" id="dwRiskText">-</span>
        </div>
        <div class="dw-risk-track"><div class="dw-risk-fill" id="dwRiskFill" style="width:0%;"></div></div>
      </div>
      <div class="dw-kv full" id="dwUnlockBox" style="display:none;">
        <div class="dw-k">AI / 流媒体实测解锁</div>
        <div class="unlock-row" id="dwUnlocks" style="margin-left:0;margin-top:4px;"></div>
      </div>
      <div class="dw-kv full">
        <div class="dw-k">判定说明</div>
        <div class="dw-v" id="dwReason">-</div>
      </div>
    </div>
  </div>
  <div class="dw-foot">
    <button class="pill-btn" id="dwRetestBtn" type="button" style="color:var(--accent);border-color:rgba(56,189,248,0.32);">↻ 复测此节点</button>
    <button class="pill-btn" id="dwFilterRegionBtn" type="button">筛选此地区</button>
    <button class="pill-btn" id="dwCopyNameBtn" type="button">复制节点名</button>
  </div>
</aside>

<!-- 数据洞察弹窗 -->
<div class="modal-mask" id="analyticsModal">
  <div class="modal analytics-modal">
    <div style="display:flex;align-items:center;justify-content:space-between;">
      <div class="modal-h" style="margin:0;">实测数据洞察 · 延迟分布与质量排行</div>
      <button class="ghost-btn ghost-icon" id="analyticsCloseBtn" type="button" style="height:28px;width:28px;">×</button>
    </div>
    <div class="an-grid" id="analyticsBody">
      <div class="an-card full" style="color:var(--text-3);font-size:12px;">暂无实测数据</div>
    </div>
  </div>
</div>

<!-- 快捷键说明弹窗 -->
<div class="modal-mask" id="kbdModal">
  <div class="modal" style="width:360px;">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
      <div class="modal-h" style="margin:0;">键盘快捷键</div>
      <button class="ghost-btn ghost-icon" id="kbdCloseBtn" type="button" style="height:28px;width:28px;">×</button>
    </div>
    <div>
      <div class="kbd-row"><span>聚焦节点搜索框</span><kbd>/</kbd></div>
      <div class="kbd-row"><span>开始 / 停止筛选</span><kbd>S</kbd></div>
      <div class="kbd-row"><span>展开 / 收起世界地图</span><kbd>M</kbd></div>
      <div class="kbd-row"><span>打开 / 关闭数据洞察</span><kbd>A</kbd></div>
      <div class="kbd-row"><span>切换深色 / 浅色主题</span><kbd>T</kbd></div>
      <div class="kbd-row"><span>在列表中上下切换并联动地图</span><span><kbd>↑</kbd> <kbd>↓</kbd></span></div>
      <div class="kbd-row"><span>关闭当前弹窗 / 抽屉</span><kbd>ESC</kbd></div>
    </div>
  </div>
</div>

<!-- 筛选完成：是否立即导入确认弹窗 -->
<div class="modal-mask" id="importPromptModal">
  <div class="modal" style="width:min(460px, calc(100vw - 28px));">
    <div class="modal-h">筛选完成 · 是否立即导入？</div>
    <div id="importPromptSummary" style="font-size:12.5px;color:var(--text-2);line-height:1.6;margin-bottom:10px;"></div>
    <div class="modal-log" id="importPromptPath" style="margin-bottom:14px;word-break:break-all;font-size:11.5px;min-height:auto;"></div>
    <div class="modal-foot">
      <button class="ghost-btn" id="importPromptOpenDirBtn" type="button">打开目录</button>
      <button class="ghost-btn" id="importPromptSkipBtn" type="button">暂不导入</button>
      <button class="cta-btn" style="min-width:96px;height:32px;" id="importPromptConfirmBtn" type="button">立即导入</button>
    </div>
  </div>
</div>

<!-- v5.1 悬浮批量操作条 -->
<div class="batch-bar" id="batchBar">
  <span class="batch-cnt tabular" id="batchCnt">已选 0</span>
  <button class="batch-btn" id="batchCopyNames" type="button">复制节点名</button>
  <button class="batch-btn" id="batchCopyIps" type="button">复制 IP</button>
  <button class="batch-btn" id="batchRetest" type="button" style="color:var(--accent);">↻ 批量复测</button>
  <button class="batch-btn" id="batchClear" type="button">取消</button>
</div>

<div class="toast" id="toast"></div>

<script>
window.__STUDIO_TOKEN__ = "__STUDIO_TOKEN_PLACEHOLDER__";
(() => {
  const _origFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (url.startsWith("/api/")) {
      const headers = new Headers(init.headers || {});
      if (window.__STUDIO_TOKEN__) headers.set("X-Studio-Token", window.__STUDIO_TOKEN__);
      init = Object.assign({}, init, { headers });
    }
    return _origFetch(input, init);
  };
  let isScanning = false;
  let scanMode = "standard";
  let currentFilter = "all";
  let currentRegion = "";
  let searchQuery = "";
  let sortKey = "";      // "" | "passed" | "node" | "sub" | "delay" | "country" | "risk"
  let sortDir = "asc";   // "asc" | "desc"
  let hoveredRow = null;
  let selectedRow = null;
  let allRows = [];
  let lastDiff = null;
  let sortRebuildTimer = null;
  let uniqueIpOnly = false;
  let starredKeys = new Set();
  try {
    const rawS = JSON.parse(localStorage.getItem("pureip_starred_v5") || "[]");
    if (Array.isArray(rawS)) starredKeys = new Set(rawS);
  } catch {}
  let selectedKeys = new Set();
  let ipCounts = new Map();
  let bestNodeKeys = new Set();
  let scanHistory = [];
  let clients = [];
  let selectedClientId = "auto";
  let activeClient = null;

  const $ = (id) => document.getElementById(id);
  const scanBtn = $("scanBtn");
  const statusMsg = $("statusMsg");
  const phaseDot = $("phaseDot");
  const progressFill = $("progressFill");
  const progressText = $("progressText");
  const tbody = $("resultTbody");
  const emptyState = $("emptyState");
  const activeProbesEl = $("activeProbes");
  const regionChipsEl = $("regionChips");
  const mapTooltip = $("mapTooltip");

  let toastTimer = null;
  function showToast(txt) {
    const el = $("toast");
    el.textContent = txt;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  // 主题切换（默认跟随系统深色/浅色，支持 system → light → dark 循环并实时监听系统切换）
  const themeMq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  let themeMode = localStorage.getItem("pureip_theme_mode_v6") || "system";
  if (!["system", "light", "dark"].includes(themeMode)) themeMode = "system";
  function applyTheme(mode, notify) {
    themeMode = mode;
    const sysDark = themeMq ? themeMq.matches : true;
    const resolved = mode === "system" ? (sysDark ? "dark" : "light") : mode;
    document.documentElement.setAttribute("data-theme", resolved);
    const btn = $("themeBtn");
    if (mode === "system") {
      btn.textContent = "◐";
      btn.title = `主题：跟随系统（当前${resolved === "dark" ? "深色" : "浅色"}）· 点击切换`;
    } else if (mode === "light") {
      btn.textContent = "☀";
      btn.title = "主题：浅色模式 · 点击切换";
    } else {
      btn.textContent = "☾";
      btn.title = "主题：深色模式 · 点击切换";
    }
    if (notify) {
      const label = mode === "system" ? `跟随系统（${resolved === "dark" ? "深色" : "浅色"}）` : (mode === "light" ? "浅色模式" : "深色模式");
      showToast(`主题已切换为：${label}`);
    }
  }
  applyTheme(themeMode, false);
  if (themeMq) {
    const onSysThemeChange = () => { if (themeMode === "system") applyTheme("system", false); };
    if (themeMq.addEventListener) themeMq.addEventListener("change", onSysThemeChange);
    else if (themeMq.addListener) themeMq.addListener(onSysThemeChange);
  }
  $("themeBtn").addEventListener("click", () => {
    const order = ["system", "light", "dark"];
    const next = order[(order.indexOf(themeMode) + 1) % order.length];
    localStorage.setItem("pureip_theme_mode_v6", next);
    applyTheme(next, true);
  });

  // 地图紧凑/展开视图切换
  const shellEl = document.querySelector(".shell");
  const stageToggleBtn = $("stageToggleBtn");
  function applyStageCompact(compact) {
    shellEl.classList.toggle("stage-compact", compact);
    stageToggleBtn.textContent = compact ? "展开地图" : "收起";
    stageToggleBtn.title = compact ? "展开全球点阵地图" : "收起为紧凑遥测条以展示更多列表";
    localStorage.setItem("pureip_stage_compact_v4", compact ? "1" : "0");
    // 动画过渡期间多次同步 Canvas 尺寸，保证零拉伸
    if (typeof resizeCanvas === "function") {
      setTimeout(resizeCanvas, 60);
      setTimeout(resizeCanvas, 160);
      setTimeout(resizeCanvas, 300);
    }
  }
  const savedCompact = localStorage.getItem("pureip_stage_compact_v4") === "1";
  if (savedCompact) {
    shellEl.classList.add("stage-compact");
    stageToggleBtn.textContent = "展开地图";
  }
  stageToggleBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    applyStageCompact(!shellEl.classList.contains("stage-compact"));
  });

  // 顶部 Popover 互斥
  const clientPop = $("clientPop");
  const cfgPop = $("cfgPop");
  $("clientBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    cfgPop.classList.remove("open");
    clientPop.classList.toggle("open");
  });
  $("cfgBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    clientPop.classList.remove("open");
    cfgPop.classList.toggle("open");
  });
  document.addEventListener("click", (e) => {
    if (!clientPop.contains(e.target) && e.target !== $("clientBtn")) clientPop.classList.remove("open");
    if (!cfgPop.contains(e.target) && e.target !== $("cfgBtn")) cfgPop.classList.remove("open");
  });

  let availableSubs = [];
  let selectedSubs = new Set();

  function renderSubChecklist() {
    const box = $("subChecklist");
    if (!availableSubs.length) {
      box.innerHTML = `<div style="font-size:11.5px;color:var(--text-3);padding:4px 2px;">未发现订阅源</div>`;
      return;
    }
    box.innerHTML = availableSubs.map((s) => {
      const chk = selectedSubs.has(s.name) ? "checked" : "";
      return `<label class="sub-chk-row" title="${escapeHtml(s.name)}">
        <input type="checkbox" data-sub="${escapeHtml(s.name)}" ${chk} />
        <span class="sub-chk-name">${escapeHtml(s.name)}</span>
      </label>`;
    }).join("");
  }

  async function loadSubs() {
    try {
      const res = await fetch("/api/subs");
      const j = await res.json();
      availableSubs = (j && j.subs) ? j.subs : [];
      selectedSubs = new Set(availableSubs.map((s) => s.name));
      renderSubChecklist();
      updateCfgSummary();
    } catch {}
  }

  $("subChecklist").addEventListener("change", (e) => {
    const cb = e.target.closest("input[type='checkbox']");
    if (!cb) return;
    const nm = cb.dataset.sub;
    if (cb.checked) selectedSubs.add(nm); else selectedSubs.delete(nm);
    updateCfgSummary();
  });
  $("subAllBtn").addEventListener("click", () => {
    selectedSubs = new Set(availableSubs.map((s) => s.name));
    renderSubChecklist();
    updateCfgSummary();
  });
  $("subNoneBtn").addEventListener("click", () => {
    selectedSubs.clear();
    renderSubChecklist();
    updateCfgSummary();
  });

  function updateTimeoutBtn() {
    const btn = $("retryTimeoutsBtn");
    const cnt = allRows.filter((r) => !r.passed && (String(r.reason || "").includes("超时") || String(r.reason || "").includes("切换失败"))).length;
    $("timeoutCnt").textContent = String(cnt);
    btn.style.display = (cnt > 0 && !isScanning) ? "inline-flex" : "none";
  }

  function updateCfgSummary() {
    const w = Math.max(1, Math.min(16, parseInt($("workersInput").value || "8", 10)));
    $("workersInput").value = w;
    const r = $("riskInput").value || "0.01";
    const subTag = (availableSubs.length > 0 && selectedSubs.size < availableSubs.length)
      ? ` · ${selectedSubs.size}/${availableSubs.length}订阅`
      : "";
    const imp = $("autoImportChk").checked ? "自动更新" : "完成后询问";
    $("cfgSummary").textContent = `${w} 通道 · ≤${r}${subTag} · ${imp}`;
  }
  ["workersInput", "riskInput", "delayInput", "autoImportChk"].forEach((id) => {
    $(id).addEventListener("change", updateCfgSummary);
  });

  function renderClients() {
    const beacon = $("clientBeacon");
    const label = $("clientLabel");
    if (activeClient && activeClient.id !== "none") {
      beacon.className = "beacon" + (activeClient.running ? " live" : "");
      const pfx = selectedClientId === "auto" ? "自动 · " : "";
      label.textContent = `${pfx}${activeClient.name}`;
    } else {
      beacon.className = "beacon";
      label.textContent = "未检测到客户端";
    }

    const list = $("clientList");
    list.innerHTML = "";
    const autoOpt = document.createElement("div");
    autoOpt.className = "client-opt" + (selectedClientId === "auto" ? " active" : "");
    autoOpt.innerHTML = `
      <div class="client-opt-l">
        <span class="beacon ${clients[0]?.running ? "live" : ""}"></span>
        <div>
          <div class="client-opt-name">自动优先（当前运行中）</div>
          <div class="client-opt-dir">${clients[0] ? "命中：" + escapeHtml(clients[0].name) : "未发现运行中代理软件"}</div>
        </div>
      </div>
      <span class="mini-tag muted">默认</span>`;
    autoOpt.onclick = () => selectClient("auto");
    list.appendChild(autoOpt);

    for (const c of clients) {
      const el = document.createElement("div");
      el.className = "client-opt" + (selectedClientId === c.id ? " active" : "");
      el.innerHTML = `
        <div class="client-opt-l">
          <span class="beacon ${c.running ? "live" : ""}"></span>
          <div>
            <div class="client-opt-name">${escapeHtml(c.name)}</div>
            <div class="client-opt-dir">${escapeHtml(c.data_dir || "未定位配置目录")}</div>
          </div>
        </div>
        <span class="mini-tag ${c.running ? "live" : "muted"}">${c.running ? "运行中" : "已安装"}</span>`;
      el.onclick = () => selectClient(c.id);
      list.appendChild(el);
    }
  }

  async function selectClient(cid) {
    clientPop.classList.remove("open");
    await fetch("/api/clients/select", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: cid }),
    });
  }

  $("refreshClientsBtn").addEventListener("click", async () => {
    await fetch("/api/clients/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    showToast("已重新扫描本机代理客户端");
  });
  $("applyCustomDirBtn").addEventListener("click", async () => {
    const dir = $("customDirInput").value.trim();
    if (!dir) return;
    await fetch("/api/clients/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ custom_dir: dir }),
    });
    clientPop.classList.remove("open");
  });

  $("modeSeg").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-opt");
    if (!btn) return;
    scanMode = btn.dataset.mode;
    document.querySelectorAll("#modeSeg .seg-opt").forEach((b) => b.classList.toggle("active", b === btn));
  });

  $("filterTabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".tab");
    if (!btn) return;
    currentFilter = btn.dataset.filter;
    document.querySelectorAll("#filterTabs .tab").forEach((b) => b.classList.toggle("active", b === btn));
    rebuildTable();
  });

  $("searchInput").addEventListener("input", (e) => {
    searchQuery = e.target.value.trim().toLowerCase();
    rebuildTable();
  });

  $("openFolderBtn").addEventListener("click", () => fetch("/api/open-folder", { method: "POST" }));

  scanBtn.addEventListener("click", async () => {
    if (isScanning) {
      await fetch("/api/scan/stop", { method: "POST" });
      return;
    }
    if (availableSubs.length > 0 && selectedSubs.size === 0) {
      showToast("请至少在参数设置中勾选 1 个订阅源");
      cfgPop.classList.add("open");
      return;
    }
    const payload = {
      mode: scanMode,
      workers: parseInt($("workersInput").value || "8", 10),
      max_risk: parseFloat($("riskInput").value || "0.01"),
      max_delay: parseInt($("delayInput").value || "5000", 10),
      dedup_ip: parseInt(($("dedupIpInput") && $("dedupIpInput").value) || "0", 10),
      region_top_n: parseInt(($("regionTopNInput") && $("regionTopNInput").value) || "0", 10),
      use_cache: $("useCacheChk") ? $("useCacheChk").checked : true,
      probe_unlock: $("probeUnlockChk") ? $("probeUnlockChk").checked : false,
      stability_probe: $("stabilityChk") ? $("stabilityChk").checked : false,
      auto_import: $("autoImportChk").checked,
      selected_subs: (availableSubs.length > 0 && selectedSubs.size < availableSubs.length) ? Array.from(selectedSubs) : [],
    };
    const res = await fetch("/api/scan/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const j = await res.json();
    if (!j.ok) statusMsg.textContent = j.error || "无法启动扫描";
  });

  function setScanningUI(scanning, phase = "") {
    isScanning = scanning;
    scanBtn.textContent = scanning ? "停止筛选" : "开始筛选";
    scanBtn.className = "cta-btn" + (scanning ? " stopping" : "");
    phaseDot.className = "phase-dot" + (scanning ? " scanning" : phase === "done" ? " done" : phase === "error" ? " error" : "");
    if (!scanning) {
      activeSlotMap.clear();
      renderActiveProbes();
    }
  }

  function toggleRegionFilter(code) {
    currentRegion = currentRegion === code ? "" : code;
    renderRegionChips();
    rebuildTable();
  }

  function starId(r) { return `${r.sub || ""}|${r.node || ""}`; }
  function saveStars() {
    try { localStorage.setItem("pureip_starred_v5", JSON.stringify(Array.from(starredKeys))); } catch {}
  }

  function recomputeIpMeta() {
    ipCounts.clear();
    bestNodeKeys.clear();
    const bestByCC = new Map();
    for (const r of allRows) {
      const ip = r.ip;
      if (ip && ip !== "-") ipCounts.set(ip, (ipCounts.get(ip) || 0) + 1);
      if (r.passed && r.country && r.country !== "-") {
        const cc = r.country.toUpperCase();
        const d = Number(r.delay) || 999999;
        const cur = bestByCC.get(cc);
        if (!cur || d < cur.d) bestByCC.set(cc, { d, k: starId(r) });
      }
    }
    for (const v of bestByCC.values()) bestNodeKeys.add(v.k);
  }

  function rowMatches(r) {
    if (currentFilter === "pass" && !r.passed) return false;
    if (currentFilter === "fail" && r.passed) return false;
    if (currentFilter === "starred" && !starredKeys.has(starId(r))) return false;
    if (currentRegion && (r.country || "").toUpperCase() !== currentRegion) return false;
    if (searchQuery) {
      const ut = Array.isArray(r.unlock_tags) ? r.unlock_tags.join(" ") : "";
      const hay = `${r.node} ${r.sub} ${r.ip} ${r.country} ${r.isp} ${r.reason} ${ut}`.toLowerCase();
      if (!hay.includes(searchQuery)) return false;
    }
    return true;
  }

  function renderUnlockBadges(tags) {
    if (!Array.isArray(tags) || !tags.length) return "";
    return `<span class="unlock-row">${tags.map((t) => `<span class="unlock-badge ${t === "NF" || t === "NF自制" || t === "YT" ? "media" : ""}">${escapeHtml(t)}</span>`).join("")}</span>`;
  }

  function createRowEl(r, animate) {
    const tr = document.createElement("tr");
    if (animate) tr.className = r.passed ? "enter-pass" : "enter-fail";
    const d = Number(r.delay) || 0;
    const latCls = d > 0 && d < 180 ? "lat-good" : d < 450 ? "lat-mid" : "lat-slow";
    const riskNum = parseFloat(r.risk);
    const riskPct = Number.isFinite(riskNum) ? Math.min(100, Math.max(4, riskNum * 1000)) : 0;
    const riskCol = !Number.isFinite(riskNum) ? "transparent" : riskNum <= 0.01 ? "var(--pass)" : riskNum <= 0.05 ? "var(--warn)" : "var(--fail)";

    const sid = starId(r);
    const isStar = starredKeys.has(sid);
    const isChk = selectedKeys.has(sid);
    const ipCnt = (r.ip && r.ip !== "-") ? (ipCounts.get(r.ip) || 1) : 1;
    const isBest = bestNodeKeys.has(sid);
    const unlockHtml = renderUnlockBadges(r.unlock_tags);

    tr.innerHTML = `
      <td class="chk-cell"><input type="checkbox" class="row-chk" data-chk="${escapeHtml(sid)}" ${isChk ? "checked" : ""} /></td>
      <td style="padding:0 4px;text-align:center;"><button class="star-btn ${isStar ? "on" : ""}" data-star="${escapeHtml(sid)}" type="button" title="${isStar ? "取消收藏" : "收藏此节点"}">${isStar ? "★" : "☆"}</button></td>
      <td><span class="verdict-pill ${r.passed ? "pass" : "fail"}">${r.passed ? "✓ 纯净" : "× 淘汰"}</span></td>
      <td title="${escapeHtml(r.node)}" style="font-weight:500;">${escapeHtml(r.node)}${isBest ? `<span class="top-badge" title="该地区最低延迟纯净节点">最快</span>` : ""}</td>
      <td style="color:var(--text-2);" title="${escapeHtml(r.sub)}">${escapeHtml(r.sub)}</td>
      <td class="mono ${latCls}">${escapeHtml(r.delay)}ms</td>
      <td class="mono ip-cell" data-ip="${escapeHtml(r.ip)}" title="点击复制 IP">${escapeHtml(r.ip)}${ipCnt > 1 ? `<span class="dup-badge" title="共 ${ipCnt} 个节点共用此出口 IP">×${ipCnt}</span>` : ""}</td>
      <td>${r.country && r.country !== "-" ? `<span class="cc-pill">${escapeHtml(r.country)}</span>` : "-"}</td>
      <td style="color:var(--text-2);" title="${escapeHtml(r.isp)}">${escapeHtml(r.isp)}</td>
      <td class="mono">
        <span class="risk-wrap">
          <span>${escapeHtml(r.risk)}</span>
          <span class="risk-bar"><span class="risk-fill" style="width:${riskPct}%;background:${riskCol};display:block;"></span></span>
        </span>
      </td>
      <td style="color:${r.passed ? "var(--pass-bright)" : "var(--text-2)"};" title="${escapeHtml(r.reason)}">${escapeHtml(r.reason)}${unlockHtml}</td>`;
    return tr;
  }

  function rowKey(r) {
    return `${r.sub || ""}|${r.node || ""}|${r.ip || ""}`;
  }

  function updateSortHeaders() {
    document.querySelectorAll("#tableHeadRow th.sortable").forEach((th) => {
      const k = th.dataset.sort;
      const active = sortKey === k;
      th.classList.toggle("sort-active", active);
      const ind = th.querySelector(".sort-ind");
      if (ind) ind.textContent = active ? (sortDir === "asc" ? "↑" : "↓") : "↕";
    });
  }

  $("tableHeadRow").addEventListener("click", (e) => {
    const th = e.target.closest("th.sortable");
    if (!th) return;
    const k = th.dataset.sort;
    if (sortKey !== k) {
      sortKey = k;
      sortDir = (k === "passed") ? "desc" : "asc";
    } else if (sortDir === "asc") {
      sortDir = "desc";
    } else {
      sortKey = "";
      sortDir = "asc";
    }
    updateSortHeaders();
    rebuildTable();
  });

  function compareRows(a, b) {
    const mul = sortDir === "asc" ? 1 : -1;
    if (sortKey === "passed") {
      return ((a.passed ? 1 : 0) - (b.passed ? 1 : 0)) * mul;
    }
    if (sortKey === "delay") {
      const da = Number(a.delay) || 999999;
      const db = Number(b.delay) || 999999;
      return (da - db) * mul;
    }
    if (sortKey === "risk") {
      const ra = parseFloat(a.risk);
      const rb = parseFloat(b.risk);
      const va = Number.isFinite(ra) ? ra : 999;
      const vb = Number.isFinite(rb) ? rb : 999;
      return (va - vb) * mul;
    }
    const sa = String(a[sortKey] || "").toLowerCase();
    const sb = String(b[sortKey] || "").toLowerCase();
    return sa.localeCompare(sb, "zh-CN") * mul;
  }

  // 节点详情抽屉控制
  const drawerMask = $("drawerMask");
  const detailDrawer = $("detailDrawer");
  function openDetailDrawer(r) {
    selectedRow = r;
    const key = rowKey(r);
    tbody.querySelectorAll("tr").forEach((tr) => tr.classList.toggle("row-selected", tr.dataset.rkey === key));

    const geo = resolveGeo(r.node, r.country);
    const vd = $("dwVerdict");
    vd.className = `verdict-pill ${r.passed ? "pass" : "fail"}`;
    vd.textContent = r.passed ? "✓ 纯净通过" : "× 风控淘汰";
    $("dwCountryPill").textContent = r.country && r.country !== "-" ? r.country : geo.code;
    $("dwNodeName").textContent = r.node || "-";
    $("dwSubName").textContent = `订阅源：${r.sub || "-"}`;

    const d = Number(r.delay) || 0;
    const dwDelay = $("dwDelay");
    dwDelay.textContent = d > 0 ? `${d} ms` : "-";
    dwDelay.className = "dw-v mono " + (d > 0 && d < 180 ? "lat-good" : d < 450 ? "lat-mid" : "lat-slow");

    $("dwRegionText").textContent = `${geo.zh} (${r.country && r.country !== "-" ? r.country : geo.code})`;
    $("dwIp").textContent = r.ip || "-";
    $("dwIsp").textContent = r.isp || "-";

    const riskNum = parseFloat(r.risk);
    const riskPct = Number.isFinite(riskNum) ? Math.min(100, Math.max(4, riskNum * 1000)) : 0;
    const riskCol = !Number.isFinite(riskNum) ? "var(--hairline)" : riskNum <= 0.01 ? "var(--pass)" : riskNum <= 0.05 ? "var(--warn)" : "var(--fail)";
    $("dwRiskText").textContent = r.risk ?? "-";
    $("dwRiskText").style.color = Number.isFinite(riskNum) ? riskCol : "var(--text-3)";
    const fill = $("dwRiskFill");
    fill.style.width = `${riskPct}%`;
    fill.style.background = riskCol;

    const rs = $("dwReason");
    rs.textContent = r.reason || "-";
    rs.style.color = r.passed ? "var(--pass-bright)" : "var(--text-2)";
    const uBox = $("dwUnlockBox");
    const uEl = $("dwUnlocks");
    if (uBox && uEl) {
      const tags = Array.isArray(r.unlock_tags) ? r.unlock_tags : [];
      if (tags.length) {
        uBox.style.display = "block";
        uEl.innerHTML = tags.map((t) => `<span class="unlock-badge ${t === "NF" || t === "NF自制" || t === "YT" ? "media" : ""}">${escapeHtml(t)}</span>`).join("");
      } else {
        uBox.style.display = "none";
        uEl.innerHTML = "";
      }
    }

    const cc = (r.country && r.country !== "-") ? r.country.toUpperCase() : "";
    const fBtn = $("dwFilterRegionBtn");
    fBtn.style.display = cc ? "inline-flex" : "none";
    fBtn.textContent = currentRegion === cc ? `取消筛选 ${cc}` : `筛选 ${cc} 节点`;
    fBtn.dataset.cc = cc;

    drawerMask.classList.add("open");
    detailDrawer.classList.add("open");
  }

  function closeDetailDrawer() {
    selectedRow = null;
    drawerMask.classList.remove("open");
    detailDrawer.classList.remove("open");
    tbody.querySelectorAll("tr.row-selected").forEach((tr) => tr.classList.remove("row-selected"));
  }

  $("dwCloseBtn").addEventListener("click", closeDetailDrawer);
  drawerMask.addEventListener("click", closeDetailDrawer);


  $("dwCopyIpInline").addEventListener("click", () => {
    if (!selectedRow || !selectedRow.ip || selectedRow.ip === "-") return;
    navigator.clipboard?.writeText(selectedRow.ip).then(() => showToast(`已复制出口 IP：${selectedRow.ip}`)).catch(() => {});
  });
  $("dwCopyNameBtn").addEventListener("click", () => {
    if (!selectedRow || !selectedRow.node) return;
    navigator.clipboard?.writeText(selectedRow.node).then(() => showToast("已复制节点名称")).catch(() => {});
  });
  $("dwRetestBtn").addEventListener("click", async () => {
    if (!selectedRow) return;
    if (isScanning) { showToast("当前有任务正在运行，请稍后再试"); return; }
    const res = await fetch("/api/scan/retest-node", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sub: selectedRow.sub,
        node: selectedRow.node,
        mode: scanMode,
        workers: 1,
        max_risk: parseFloat($("riskInput").value || "0.01"),
        max_delay: parseInt($("delayInput").value || "5000", 10),
        auto_import: $("autoImportChk").checked,
      }),
    });
    const j = await res.json();
    if (!j.ok) showToast(j.error || "无法启动复测");
    else showToast(`正在复测：${selectedRow.node}`);
  });

  $("retryTimeoutsBtn").addEventListener("click", async () => {
    if (isScanning) return;
    const res = await fetch("/api/scan/retry-timeouts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: scanMode,
        workers: parseInt($("workersInput").value || "8", 10),
        max_risk: parseFloat($("riskInput").value || "0.01"),
        max_delay: parseInt($("delayInput").value || "5000", 10),
        auto_import: $("autoImportChk").checked,
      }),
    });
    const j = await res.json();
    if (!j.ok) showToast(j.error || "无法重测超时节点");
    else showToast(`已启动 ${j.count || 0} 个超时节点复测`);
  });

  $("dwFilterRegionBtn").addEventListener("click", (e) => {
    const cc = e.currentTarget.dataset.cc;
    if (!cc) return;
    toggleRegionFilter(cc);
    e.currentTarget.textContent = currentRegion === cc ? `取消筛选 ${cc}` : `筛选 ${cc} 节点`;
  });

  // 列表 ↔ 地图双向联动：悬停高亮专属弧线，点击锁定并弹出详情抽屉
  tbody.addEventListener("mouseover", (e) => {
    const tr = e.target.closest("tr");
    if (!tr || !tr._rowObj) return;
    hoveredRow = tr._rowObj;
  });
  tbody.addEventListener("mouseleave", () => {
    hoveredRow = null;
  });
  tbody.addEventListener("click", (e) => {
    const chk = e.target.closest(".row-chk");
    if (chk) {
      const id = chk.dataset.chk;
      if (chk.checked) selectedKeys.add(id); else selectedKeys.delete(id);
      updateBatchBar();
      e.stopPropagation();
      return;
    }
    const sb = e.target.closest(".star-btn");
    if (sb) {
      const id = sb.dataset.star;
      if (starredKeys.has(id)) {
        starredKeys.delete(id);
        sb.classList.remove("on");
        sb.textContent = "☆";
        showToast("已取消收藏");
      } else {
        starredKeys.add(id);
        sb.classList.add("on");
        sb.textContent = "★";
        showToast("已加入 ★ 收藏");
      }
      saveStars();
      fetch("/api/stars/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ starred_nodes: Array.from(starredKeys) }),
      }).catch(() => {});
      const starEl = $("cntStar");
      if (starEl) starEl.textContent = String(allRows.filter((r) => starredKeys.has(starId(r))).length);
      if (currentFilter === "starred") rebuildTable();
      e.stopPropagation();
      return;
    }
    const td = e.target.closest(".ip-cell");
    if (td) {
      const ip = td.dataset.ip;
      if (ip && ip !== "-") {
        navigator.clipboard?.writeText(ip).then(() => showToast(`已复制出口 IP：${ip}`)).catch(() => {});
      }
      e.stopPropagation();
      return;
    }
    const tr = e.target.closest("tr");
    if (tr && tr._rowObj) {
      openDetailDrawer(tr._rowObj);
    }
  });

  function bindRowMeta(tr, r) {
    tr._rowObj = r;
    const k = rowKey(r);
    tr.dataset.rkey = k;
    if (selectedRow && rowKey(selectedRow) === k) tr.classList.add("row-selected");
    return tr;
  }

  function updateBatchBar() {
    const bar = $("batchBar");
    const cnt = selectedKeys.size;
    $("batchCnt").textContent = `已选 ${cnt}`;
    bar.classList.toggle("show", cnt > 0);
  }

  function rebuildTable() {
    recomputeIpMeta();
    tbody.innerHTML = "";
    let filtered = allRows.filter(rowMatches);
    if (uniqueIpOnly) {
      const seenIps = new Map();
      const dedup = [];
      for (const r of filtered.slice().sort((a, b) => (Number(a.delay) || 999999) - (Number(b.delay) || 999999))) {
        const ip = r.ip;
        if (!ip || ip === "-") { dedup.push(r); continue; }
        if (!seenIps.has(ip)) { seenIps.set(ip, true); dedup.push(r); }
      }
      filtered = dedup;
    }
    const list = sortKey ? filtered.slice().sort(compareRows) : filtered.slice().reverse();
    const frag = document.createDocumentFragment();
    for (let i = 0; i < list.length; i++) {
      frag.appendChild(bindRowMeta(createRowEl(list[i], false), list[i]));
    }
    tbody.appendChild(frag);
    emptyState.style.display = list.length === 0 ? "grid" : "none";

    // v5.4: 更新收藏计数
    const starEl = $("cntStar");
    if (starEl) starEl.textContent = String(allRows.filter((r) => starredKeys.has(starId(r))).length);

    // v5.0: 更新过滤结果延迟摘要
    const sumEl = $("insLatencySummary");
    if (sumEl) {
      const ds = list.map((r) => Number(r.delay) || 0).filter((d) => d > 0);
      if (ds.length > 0) {
        const best = Math.min(...ds);
        const avg = Math.round(ds.reduce((a, b) => a + b, 0) / ds.length);
        sumEl.textContent = `最低 ${best}ms · 均值 ${avg}ms`;
        sumEl.style.display = "inline";
      } else {
        sumEl.style.display = "none";
      }
    }
    updateBatchBar();
  }

  function appendRow(r) {
    allRows.push(r);
    if (!rowMatches(r)) return;
    emptyState.style.display = "none";
    if (!sortKey) {
      tbody.insertBefore(bindRowMeta(createRowEl(r, true), r), tbody.firstChild);
    } else {
      clearTimeout(sortRebuildTimer);
      sortRebuildTimer = setTimeout(rebuildTable, 180);
    }
  }

  function pulseMetric(id, cls) {
    const el = $(id);
    el.classList.add(cls);
    setTimeout(() => el.classList.remove(cls), 360);
  }

  function updateKPIs(c) {
    $("kpiTotal").textContent = c.total;
    $("kpiPass").textContent = c.passed;
    $("kpiFail").textContent = c.failed;
    $("cntAll").textContent = c.done;
    $("cntPass").textContent = c.passed;
    $("cntFail").textContent = c.failed;
    const rate = c.done > 0 ? ((c.passed / c.done) * 100).toFixed(0) : "0";
    $("kpiRate").textContent = `${rate}%`;
    const pct = c.total > 0 ? Math.min(100, (c.done / c.total) * 100) : 0;
    progressFill.style.width = `${pct.toFixed(1)}%`;
    progressText.textContent = `${c.done} / ${c.total}`;
    // 同步右侧分段块状进度条与平均延迟
    const segCells = document.querySelectorAll("#segBar .seg-cell");
    if (segCells.length) {
      const lit = Math.round((pct / 100) * segCells.length);
      segCells.forEach((el, idx) => el.classList.toggle("on", idx < lit));
    }
    const avgEl = $("kpiAvgDelay");
    if (avgEl) {
      const passedDelays = allRows.filter((r) => r.passed && Number(r.delay) > 0).map((r) => Number(r.delay));
      avgEl.textContent = passedDelays.length
        ? `${Math.round(passedDelays.reduce((a, b) => a + b, 0) / passedDelays.length)} ms`
        : "-- ms";
    }
  }

  // 定时任务弹窗
  const scheduleModal = $("scheduleModal");
  $("scheduleBtn").addEventListener("click", async () => {
    scheduleModal.classList.add("open");
    $("scheduleStatusBox").textContent = "正在读取 Windows 计划任务状态...";
    const res = await fetch("/api/schedule/status");
    const j = await res.json();
    $("scheduleStatusBox").textContent = j.output || "未配置定时任务";
  });
  $("schCloseBtn").addEventListener("click", () => scheduleModal.classList.remove("open"));
  $("schSaveBtn").addEventListener("click", async () => {
    const res = await fetch("/api/schedule/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        freq: $("schFreq").value,
        time: $("schTime").value.trim() || "04:00",
        interval: parseInt($("schInterval").value || "1", 10),
        mode: $("schMode").value,
        dedup_ip: Math.max(0, parseInt($("schDedupIp").value || "0", 10) || 0),
        probe_unlock: $("schProbeUnlock").checked,
      }),
    });
    const j = await res.json();
    $("scheduleStatusBox").textContent = j.output || (j.ok ? "定时任务已保存" : "保存失败");
  });
  $("schRemoveBtn").addEventListener("click", async () => {
    const res = await fetch("/api/schedule/remove", { method: "POST" });
    const j = await res.json();
    $("scheduleStatusBox").textContent = j.output || "已删除";
  });

  // v5.9: 配置中心弹窗（接口 / 规则模板 / 通知告警）
  const settingsModal = $("settingsModal");
  function _parseDomainLines(txt) {
    return String(txt || "").split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
  }
  let _rulePresets = [];
  let _activeRulePreset = "balanced";
  function _renderPresetChips() {
    const box = $("rulePresetRow");
    if (!box) return;
    box.innerHTML = _rulePresets.map((p) =>
      `<button class="preset-chip ${p.id === _activeRulePreset ? "active" : ""}" type="button" data-rpid="${escapeHtml(p.id)}" title="${escapeHtml(p.desc)}">${escapeHtml(p.name)}</button>`
    ).join("");
    box.querySelectorAll(".preset-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = _rulePresets.find((x) => x.id === btn.dataset.rpid);
        if (!p) return;
        _activeRulePreset = p.id;
        $("setCustomAi").value = (p.custom_ai_domains || []).join("\n");
        $("setCustomDirect").value = (p.custom_direct_domains || []).join("\n");
        $("setCustomProxy").value = (p.custom_proxy_domains || []).join("\n");
        _renderPresetChips();
        showToast(`已套用预设模板：${p.name}（点击保存生效）`);
      });
    });
  }
  $("settingsBtn").addEventListener("click", async () => {
    settingsModal.classList.add("open");
    try {
      const [res, presRes] = await Promise.all([fetch("/api/settings"), fetch("/api/presets")]);
      const j = await res.json();
      const pj = await presRes.json();
      _rulePresets = pj.presets || [];
      const ep = j.endpoints || {};
      const st = j.settings || {};
      _activeRulePreset = st.rule_preset || "balanced";
      _renderPresetChips();
      $("setPrimaryApi").value = ep.primary_api || "";
      $("setFallbackApi").value = ep.fallback_api || "";
      $("setDelayUrl").value = ep.delay_url || "";
      $("setEnableIpv6").checked = !!st.enable_ipv6;
      $("setEnableTun").checked = !!st.enable_tun;
      $("setCustomAi").value = (st.custom_ai_domains || []).join("\n");
      $("setCustomDirect").value = (st.custom_direct_domains || []).join("\n");
      $("setCustomProxy").value = (st.custom_proxy_domains || []).join("\n");
      $("setBlacklistNodes").value = (st.blacklist_nodes || []).join("\n");
      $("setBlacklistIsps").value = (st.blacklist_isps || []).join("\n");
      $("setToastNotify").checked = st.toast_notify !== false;
      $("setAlertMin").value = String(st.alert_min_passed || 0);
      $("setWebhookUrl").value = st.webhook_url || "";
    } catch (e) {
      showToast("读取配置失败：" + e);
    }
  });
  $("setCloseBtn").addEventListener("click", () => settingsModal.classList.remove("open"));
  settingsModal.addEventListener("click", (e) => {
    if (e.target === settingsModal) settingsModal.classList.remove("open");
  });
  $("setSaveBtn").addEventListener("click", async () => {
    const payload = {
      endpoints: {
        primary_api: $("setPrimaryApi").value.trim(),
        fallback_api: $("setFallbackApi").value.trim(),
        delay_url: $("setDelayUrl").value.trim(),
      },
      settings: {
        rule_preset: _activeRulePreset,
        enable_ipv6: $("setEnableIpv6").checked,
        enable_tun: $("setEnableTun").checked,
        custom_ai_domains: _parseDomainLines($("setCustomAi").value),
        custom_direct_domains: _parseDomainLines($("setCustomDirect").value),
        custom_proxy_domains: _parseDomainLines($("setCustomProxy").value),
        blacklist_nodes: _parseDomainLines($("setBlacklistNodes").value),
        blacklist_isps: _parseDomainLines($("setBlacklistIsps").value),
        toast_notify: $("setToastNotify").checked,
        alert_min_passed: Math.max(0, parseInt($("setAlertMin").value || "0", 10) || 0),
        webhook_url: $("setWebhookUrl").value.trim(),
      },
    };
    const res = await fetch("/api/settings/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const j = await res.json();
    if (j.ok) {
      showToast("配置已保存，将在下次扫描与生成配置时生效");
      settingsModal.classList.remove("open");
    } else {
      showToast("保存失败：" + (j.error || "未知错误"));
    }
  });
  $("setTestNotifyBtn").addEventListener("click", async () => {
    showToast("正在发送测试通知...");
    const res = await fetch("/api/notify/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        toast_notify: $("setToastNotify").checked,
        webhook_url: $("setWebhookUrl").value.trim(),
      }),
    });
    const j = await res.json();
    const r = j.result || {};
    const parts = [];
    if (r.toast) parts.push("Windows 通知已触发");
    if ($("setWebhookUrl").value.trim()) {
      parts.push(r.webhook ? `Webhook 成功 (${r.webhook_detail})` : `Webhook 失败 (${r.webhook_detail})`);
    }
    showToast(parts.length ? parts.join(" · ") : "未启用任何通知通道");
  });

  // =========================================================================
  // 3D 全球立体飞行雷达地球 + 2D 平面双模引擎（零外部依赖 · 低内存 · 60 FPS Canvas 2D）
  // =========================================================================
  const WORLD_COLS = 112, WORLD_ROWS = 48;
  const LON_MIN = -168.0, LON_MAX = 180.0, LAT_MIN = -56.0, LAT_MAX = 76.0;
  const DEG2RAD = Math.PI / 180;
  const WORLD_B64 = "AAAAAH//AAAAAA/gAAAAAPgAH/4AAAAD///AAD/veA8P/AAPgH/////w////54fgAD////////7////xh8AAf////////n////4HgAD////////8eD///8AAAPP//////MAAD///4AAMR//////wAAAH///wABz//////+AAAAP///AAA///////4AAAA///+AAH///////gAAAD//+AAAf//////8AAAAP//gAAHi//////EAAAAf/8AAAcBf////EgAAAB//wAAAfAf///+SAAAAD/+AAAH8B////4gAAAAH/wAAAf/3////gAAAAAPxAAAD//vf//+AAAAAA+AAAAP/++f//wAAAAAB4QAAB//9+P/+AAAAAABsAAAH///wfPAAAAAAABwAAAf//uA4eEAAAAAABgAAB///gDB4AAAAAAACMAAH///AMBgAAAAAAAF+AAP//8AAAGAAAAAAAH+AAf//wAAAAAAAAAAAf8AAB/+AAEMAAAAAAAD/4AAH/wAAZwAAAAAAAP/wAAf+AAAjCAAAAAAA//wAA/4AABADAAAAAAB//gAD/gAAAACAAAAAAH/+AAP+AAAAAAAAAAAAf/wAA/5AAAAEAAAAAAAf+AAD/kAAAB+AAAAAAA/4AAP8wAAAf4AAAAAAH/gAA/iAAAH/wAAAAAAf8AAB+IAAAf/gAAAAAB/AAAHwAAAB/+AAAAAAH8AAAfAAAAH/4AAAAAAfgAAA4AAAAffgAAAAAB8AAAAAAAAAAeAAAAAAHgAAAAAAAAAAACAAAAA8AAAAAAAAAAAAQAAAADgAAAAAAAAAAACAAAAAOAAAAAAAAAAAAAAAAAAwAAAAAAAAAAAAAAAAADAAAAAAAAAAAAAAAAAAGAAAAAAAAAAAAA";

  // 解码点阵世界地图并预计算 3D 单位球面 Float32Array（仅占 ~16KB 内存）
  const landDots = [];
  let landXYZ = new Float32Array(0);
  (() => {
    const bin = atob(WORLD_B64);
    let bitIdx = 0;
    const xyz = [];
    for (let r = 0; r < WORLD_ROWS; r++) {
      for (let c = 0; c < WORLD_COLS; c++) {
        const byte = bin.charCodeAt(bitIdx >> 3);
        const on = (byte >> (7 - (bitIdx & 7))) & 1;
        if (on) {
          const u = (c + 0.5) / WORLD_COLS;
          const v = (r + 0.5) / WORLD_ROWS;
          landDots.push({ u, v });
          const lonRad = (LON_MIN + u * (LON_MAX - LON_MIN)) * DEG2RAD;
          const latRad = (LAT_MAX - v * (LAT_MAX - LAT_MIN)) * DEG2RAD;
          const cosLat = Math.cos(latRad);
          xyz.push(cosLat * Math.sin(lonRad), Math.sin(latRad), cosLat * Math.cos(lonRad));
        }
        bitIdx++;
      }
    }
    landXYZ = new Float32Array(xyz);
  })();

  // 3D / 2D 视图模式与 3D 地球相机状态
  const MAP_MODE_KEY = "pureip_map_mode_v6";
  let mapMode = (localStorage.getItem(MAP_MODE_KEY) === "2d") ? "2d" : "3d";
  const mapModeBtn = $("mapModeBtn");
  function syncMapModeBtn() {
    if (!mapModeBtn) return;
    mapModeBtn.textContent = mapMode === "3d" ? "3D 地球" : "2D 平面";
    mapModeBtn.title = mapMode === "3d"
      ? "当前：3D 立体雷达地球（拖拽旋转 · 滚轮缩放 · 双击复位）· 点击切换 2D 平面"
      : "当前：2D 平面地图 · 点击切换 3D 立体雷达地球";
  }
  syncMapModeBtn();
  if (mapModeBtn) {
    mapModeBtn.addEventListener("click", () => {
      mapMode = mapMode === "3d" ? "2d" : "3d";
      localStorage.setItem(MAP_MODE_KEY, mapMode);
      syncMapModeBtn();
    });
  }

  const globe = {
    yaw: -115 * DEG2RAD,      // 初始面向亚太/太平洋航线主视区
    pitch: 24 * DEG2RAD,
    zoom: 1.0,
    velYaw: 0,
    velPitch: 0,
    dragging: false,
    dragMoved: false,
    lastX: 0,
    lastY: 0,
    lastInteract: 0,
    targetYaw: null,
    targetPitch: null,
    // 当前帧缓存三角函数与球心/半径
    sinY: 0, cosY: 1, sinP: 0, cosP: 1, cx: 0, cy: 0, R: 120,
  };

  function lonLatToXYZ(lon, lat) {
    const lr = lon * DEG2RAD;
    const pr = lat * DEG2RAD;
    const cp = Math.cos(pr);
    return { x: cp * Math.sin(lr), y: Math.sin(pr), z: cp * Math.cos(lr) };
  }

  function updateGlobeCamera(now) {
    if (!globe.dragging) {
      if (globe.targetYaw !== null && globe.targetPitch !== null) {
        let dy = globe.targetYaw - globe.yaw;
        while (dy > Math.PI) dy -= Math.PI * 2;
        while (dy < -Math.PI) dy += Math.PI * 2;
        const dp = globe.targetPitch - globe.pitch;
        globe.yaw += dy * 0.09;
        globe.pitch += dp * 0.09;
        if (Math.abs(dy) < 0.004 && Math.abs(dp) < 0.004) {
          globe.targetYaw = null;
          globe.targetPitch = null;
        }
      } else {
        globe.yaw += globe.velYaw;
        globe.pitch += globe.velPitch;
        globe.velYaw *= 0.92;
        globe.velPitch *= 0.92;
        // 无拖拽且未悬停信标时按当前倍速（1x/3x/6x）平滑自转
        if (!hoveredRegion && !hoveredRow && (now - globe.lastInteract > 1200)) {
          globe.yaw -= (isScanning ? 0.0028 : 0.0020) * orbitSpeedMul;
        }
      }
    }
    globe.pitch = Math.max(-1.12, Math.min(1.12, globe.pitch));
    if (globe.yaw > Math.PI) globe.yaw -= Math.PI * 2;
    if (globe.yaw < -Math.PI) globe.yaw += Math.PI * 2;

    globe.sinY = Math.sin(globe.yaw);
    globe.cosY = Math.cos(globe.yaw);
    globe.sinP = Math.sin(globe.pitch);
    globe.cosP = Math.cos(globe.pitch);
    globe.cx = cw * 0.5;
    globe.cy = ch * 0.5 + 8;
    const baseR = Math.max(92, Math.min(cw * 0.34, (ch - 56) * 0.45));
    globe.R = baseR * globe.zoom;
  }

  function projectXYZ(x, y, z, alt = 0) {
    // 绕 Y 轴（经度 yaw）再绕 X 轴（俯仰 pitch）
    const x1 = x * globe.cosY + z * globe.sinY;
    const z1 = -x * globe.sinY + z * globe.cosY;
    const y2 = y * globe.cosP - z1 * globe.sinP;
    const z2 = y * globe.sinP + z1 * globe.cosP;
    const rad = globe.R * (1 + alt);
    return {
      x: globe.cx + x1 * rad,
      y: globe.cy - y2 * rad,
      z: z2,
      visible: z2 >= -0.02,
    };
  }

  function project3D(lon, lat, alt = 0) {
    const lr = lon * DEG2RAD;
    const pr = lat * DEG2RAD;
    const cp = Math.cos(pr);
    return projectXYZ(cp * Math.sin(lr), Math.sin(pr), cp * Math.cos(lr), alt);
  }

  // 球面大圆插值点（含抛物线高空抬升），零额外数组分配
  function sampleGreatCircle3D(v0, v1, t, maxLift) {
    let dot = v0.x * v1.x + v0.y * v1.y + v0.z * v1.z;
    dot = Math.max(-0.9999, Math.min(0.9999, dot));
    const omega = Math.acos(dot);
    let sx, sy, sz;
    if (omega < 0.001) {
      sx = v0.x; sy = v0.y; sz = v0.z;
    } else {
      const sinO = Math.sin(omega);
      const w0 = Math.sin((1 - t) * omega) / sinO;
      const w1 = Math.sin(t * omega) / sinO;
      sx = v0.x * w0 + v1.x * w1;
      sy = v0.y * w0 + v1.y * w1;
      sz = v0.z * w0 + v1.z * w1;
    }
    const alt = maxLift * 4 * t * (1 - t);
    return projectXYZ(sx, sy, sz, alt);
  }

  function drawArc3D(v0, v1, frac, maxLift, strokeStyle, lineWidth, alpha, glowColor = null, glowBlur = 0, dashed = false) {
    const steps = 24;
    const maxT = Math.max(0.03, Math.min(1, frac));
    ctx.save();
    ctx.strokeStyle = strokeStyle;
    ctx.lineWidth = lineWidth;
    ctx.globalAlpha = alpha;
    ctx.lineCap = "round";
    if (dashed) ctx.setLineDash([4, 4]);
    if (glowColor && glowBlur > 0) {
      ctx.shadowColor = glowColor;
      ctx.shadowBlur = glowBlur;
    }
    let penDown = false;
    ctx.beginPath();
    for (let i = 0; i <= steps; i++) {
      const t = (i / steps) * maxT;
      const pt = sampleGreatCircle3D(v0, v1, t, maxLift);
      // 弧线高空抬升允许略微绕过球面边缘（z > -0.22 仍可见）
      const vis = pt.z > -0.18 || (pt.x - globe.cx) ** 2 + (pt.y - globe.cy) ** 2 > globe.R * globe.R * 0.96;
      if (vis) {
        if (!penDown) { ctx.moveTo(pt.x, pt.y); penDown = true; }
        else ctx.lineTo(pt.x, pt.y);
      } else {
        penDown = false;
      }
    }
    ctx.stroke();
    ctx.restore();
  }

  function focusGlobeOnGeo(lon, lat) {
    if (mapMode !== "3d" || globe.dragging) return;
    const pt = project3D(lon, lat, 0);
    if (pt.z < 0.28) {
      globe.targetYaw = -lon * DEG2RAD;
      globe.targetPitch = Math.max(-0.85, Math.min(0.85, lat * DEG2RAD * 0.72));
    }
  }

  // 全球国家 / 区域坐标字典 [lon, lat, 中文名]
  const COUNTRY_GEO = {
    HK: [114.17, 22.32, "中国香港"], TW: [121.56, 25.03, "中国台湾"], JP: [139.69, 35.69, "日本"],
    SG: [103.82, 1.35, "新加坡"], KR: [126.98, 37.57, "韩国"], US: [-118.24, 34.05, "美国"],
    CA: [-79.38, 43.65, "加拿大"], GB: [-0.13, 51.51, "英国"], UK: [-0.13, 51.51, "英国"],
    DE: [8.68, 50.11, "德国"], NL: [4.90, 52.37, "荷兰"], FR: [2.35, 48.86, "法国"],
    CH: [8.54, 47.37, "瑞士"], SE: [18.07, 59.33, "瑞典"], NO: [10.75, 59.91, "挪威"],
    FI: [24.94, 60.17, "芬兰"], IE: [-6.26, 53.35, "爱尔兰"], IT: [12.50, 41.90, "意大利"],
    ES: [-3.70, 40.42, "西班牙"], PL: [21.01, 52.23, "波兰"], UA: [30.52, 50.45, "乌克兰"],
    RU: [37.62, 55.76, "俄罗斯"], TR: [28.98, 41.01, "土耳其"], AE: [55.27, 25.20, "阿联酋"],
    IN: [72.88, 19.08, "印度"], MY: [101.69, 3.14, "马来西亚"], TH: [100.50, 13.76, "泰国"],
    VN: [106.63, 10.82, "越南"], PH: [120.98, 14.60, "菲律宾"], ID: [106.85, -6.21, "印度尼西亚"],
    AU: [151.21, -33.87, "澳大利亚"], NZ: [174.76, -36.85, "新西兰"], BR: [-46.63, -23.55, "巴西"],
    AR: [-58.38, -34.60, "阿根廷"], CL: [-70.65, -33.45, "智利"], MX: [-99.13, 19.43, "墨西哥"],
    ZA: [28.05, -26.20, "南非"], AT: [16.37, 48.21, "奥地利"], BE: [4.35, 50.85, "比利时"],
    CZ: [14.44, 50.08, "捷克"], DK: [12.57, 55.68, "丹麦"], PT: [-9.14, 38.72, "葡萄牙"],
    LU: [6.13, 49.61, "卢森堡"], IS: [-21.94, 64.15, "冰岛"], IL: [34.78, 32.09, "以色列"],
    MO: [113.54, 22.19, "中国澳门"], CN: [116.40, 39.90, "中国"],
  };

  // 从节点名预判目标地理区域（测速开始即发射精准全球弧线）
  const NAME_HINTS = [
    [/香港|hong\s*kong|\bhk\b/i, "HK", 114.17, 22.32, "中国香港"],
    [/台湾|台北|taiwan|taipei|\btw\b/i, "TW", 121.56, 25.03, "中国台湾"],
    [/东京|大阪|日本|japan|tokyo|osaka|\bjp\b/i, "JP", 139.69, 35.69, "日本"],
    [/新加坡|狮城|singapore|\bsg\b/i, "SG", 103.82, 1.35, "新加坡"],
    [/韩国|首尔|korea|seoul|\bkr\b/i, "KR", 126.98, 37.57, "韩国"],
    [/纽约|美东|华盛顿|芝加哥|迈阿密|new\s*york|virginia|ashburn/i, "US", -74.01, 40.71, "美国东岸"],
    [/洛杉矶|圣何塞|硅谷|西雅图|美西|美国|united\s*states|los\s*angeles|san\s*jose|seattle|\bus\b|\busa\b/i, "US", -118.24, 34.05, "美国"],
    [/加拿大|多伦多|温哥华|canada|toronto|vancouver|\bca\b/i, "CA", -79.38, 43.65, "加拿大"],
    [/英国|伦敦|london|united\s*kingdom|\buk\b|\bgb\b/i, "GB", -0.13, 51.51, "英国"],
    [/德国|法兰克福|germany|frankfurt|\bde\b/i, "DE", 8.68, 50.11, "德国"],
    [/荷兰|阿姆斯特丹|netherlands|amsterdam|\bnl\b/i, "NL", 4.90, 52.37, "荷兰"],
    [/法国|巴黎|france|paris|\bfr\b/i, "FR", 2.35, 48.86, "法国"],
    [/瑞士|苏黎世|switzerland|zurich|\bch\b/i, "CH", 8.54, 47.37, "瑞士"],
    [/澳大利亚|澳洲|悉尼|墨尔本|australia|sydney|\bau\b/i, "AU", 151.21, -33.87, "澳大利亚"],
    [/印度|孟买|india|mumbai|\bin\b/i, "IN", 72.88, 19.08, "印度"],
    [/俄罗斯|莫斯科|russia|moscow|\bru\b/i, "RU", 37.62, 55.76, "俄罗斯"],
    [/土耳其|伊斯坦布尔|turkey|istanbul|\btr\b/i, "TR", 28.98, 41.01, "土耳其"],
    [/马来西亚|吉隆坡|malaysia|\bmy\b/i, "MY", 101.69, 3.14, "马来西亚"],
    [/泰国|曼谷|thailand|bangkok|\bth\b/i, "TH", 100.50, 13.76, "泰国"],
    [/越南|胡志明|vietnam|\bvn\b/i, "VN", 106.63, 10.82, "越南"],
    [/菲律宾|马尼拉|philippines|\bph\b/i, "PH", 120.98, 14.60, "菲律宾"],
    [/巴西|圣保罗|brazil|\bbr\b/i, "BR", -46.63, -23.55, "巴西"],
    [/阿根廷|argentina|\bar\b/i, "AR", -58.38, -34.60, "阿根廷"],
    [/阿联酋|迪拜|dubai|\bae\b/i, "AE", 55.27, 25.20, "阿联酋"],
    [/爱尔兰|ireland|dublin|\bie\b/i, "IE", -6.26, 53.35, "爱尔兰"],
    [/意大利|米兰|italy|\bit\b/i, "IT", 12.50, 41.90, "意大利"],
    [/西班牙|马德里|spain|\bes\b/i, "ES", -3.70, 40.42, "西班牙"],
    [/瑞典|斯德哥尔摩|sweden|\bse\b/i, "SE", 18.07, 59.33, "瑞典"],
    [/波兰|华沙|poland|\bpl\b/i, "PL", 21.01, 52.23, "波兰"],
  ];

  const ORIGIN_PRESETS = {
    shanghai: { label: "上海 / 华东", lon: 121.47, lat: 31.23 },
    beijing:  { label: "北京 / 华北", lon: 116.40, lat: 39.90 },
    guangzhou:{ label: "广州 / 华南", lon: 113.26, lat: 23.13 },
    shenzhen: { label: "深圳 / 大湾区", lon: 114.06, lat: 22.54 },
    chengdu:  { label: "成都 / 西南", lon: 104.07, lat: 30.57 },
    hk:       { label: "香港", lon: 114.17, lat: 22.32 },
    taipei:   { label: "台北", lon: 121.56, lat: 25.03 },
    tokyo:    { label: "东京", lon: 139.69, lat: 35.69 },
    singapore:{ label: "新加坡", lon: 103.82, lat: 1.35 },
    la:       { label: "洛杉矶", lon: -118.24, lat: 34.05 },
    london:   { label: "伦敦", lon: -0.13, lat: 51.51 },
    frankfurt:{ label: "法兰克福", lon: 8.68, lat: 50.11 },
  };
  let savedOriginKey = localStorage.getItem("pureip_origin_v4") || "shanghai";
  if (!ORIGIN_PRESETS[savedOriginKey]) savedOriginKey = "shanghai";
  let ORIGIN_GEO = { lon: ORIGIN_PRESETS[savedOriginKey].lon, lat: ORIGIN_PRESETS[savedOriginKey].lat };

  function resolveGeo(nodeName, countryCode) {
    const cc = (countryCode || "").trim().toUpperCase();
    if (cc && COUNTRY_GEO[cc]) {
      const [lon, lat, zh] = COUNTRY_GEO[cc];
      return { code: cc === "UK" ? "GB" : cc, lon, lat, zh };
    }
    const text = String(nodeName || "");
    for (const [re, code, lon, lat, zh] of NAME_HINTS) {
      if (re.test(text)) return { code, lon, lat, zh };
    }
    return { code: "SG", lon: 103.82, lat: 1.35, zh: "全球节点" };
  }

  const canvas = $("worldCanvas");
  const ctx = canvas.getContext("2d");
  let cw = 1200, ch = 348, dpr = window.devicePixelRatio || 1;

  // 状态集合
  const activeSlotMap = new Map();  // slot -> { node, delay, geo, spreadGeo, startedAt }
  const delayProbeMap = new Map();  // node -> { node, geo, spreadGeo, startedAt }
  const regionStats = new Map();    // code -> { code, lon, lat, zh, pass, fail, bestDelay, lastPassAt }
  let activeArcs = [];              // { key, slot, geo, state:'delay'|'delay_ok'|'delay_fail'|'testing'|'pass'|'fail', born, endAt, node }
  let comets = [];                  // { geo, t, speed, color, width }
  let ripples = [];                 // { lon, lat, color, born, dur, maxR }
  let sparks = [];                  // { x, y, vx, vy, color, born, life }
  let floaters = [];                // { x, y, dy, text, color, born }
  let hoveredRegion = null;
  let currentStagePhase = "idle";   // 'idle' | 'delay' | 'scanning' | 'done'

  function hashStr(str) {
    let h = 2166136261;
    const s = String(str || "");
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  // 同地区多节点并发测试时施加轻微确定性扇形散开，避免弧线完全重叠
  function spreadGeoForNode(geo, nodeName) {
    const h = hashStr(nodeName);
    const ang = ((h % 360) * Math.PI) / 180;
    const rad = 0.7 + ((h >> 9) % 100) / 100 * 1.9;
    return {
      code: geo.code,
      zh: geo.zh,
      lon: Math.max(LON_MIN + 2, Math.min(LON_MAX - 2, geo.lon + Math.cos(ang) * rad * 1.35)),
      lat: Math.max(LAT_MIN + 2, Math.min(LAT_MAX - 2, geo.lat + Math.sin(ang) * rad * 0.85)),
    };
  }

  function renderActiveProbes() {
    if (activeSlotMap.size > 0) {
      const items = Array.from(activeSlotMap.values()).slice(0, 4);
      activeProbesEl.innerHTML = items.map((it) => `
        <span class="probe-chip">
          <span class="probe-dot"></span>
          <span>${escapeHtml(it.node)}</span>
        </span>`).join("");
      return;
    }
    if (delayProbeMap.size > 0) {
      const items = Array.from(delayProbeMap.values()).slice(0, 4);
      activeProbesEl.innerHTML = items.map((it) => `
        <span class="probe-chip">
          <span class="probe-dot" style="background:#F59E0B;box-shadow:0 0 8px #F59E0B;"></span>
          <span>测速 · ${escapeHtml(it.node)}</span>
        </span>`).join("");
      return;
    }
    activeProbesEl.innerHTML = "";
  }

  function renderRegionChips() {
    const passedRegions = Array.from(regionStats.values())
      .filter((r) => r.pass > 0)
      .sort((a, b) => b.pass - a.pass)
      .slice(0, 6);
    if (passedRegions.length === 0) {
      regionChipsEl.style.display = "none";
      regionChipsEl.innerHTML = "";
      return;
    }
    regionChipsEl.style.display = "flex";
    regionChipsEl.innerHTML = passedRegions.map((r) => `
      <button class="region-chip ${currentRegion === r.code ? "active" : ""}" data-cc="${escapeHtml(r.code)}" type="button">
        <span>${escapeHtml(r.code)}</span>
        <span class="tabular" style="opacity:0.75;">${r.pass}</span>
      </button>`).join("");
  }

  regionChipsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".region-chip");
    if (!btn) return;
    toggleRegionFilter(btn.dataset.cc);
  });

  const globeViewportEl = $("globeViewport") || $("stageWrap");
  const webglCanvas = $("globeWebGL");
  const glGlobe = (window.PureIPWebGLGlobe && webglCanvas && window.PureIPWebGLGlobe.init(webglCanvas)) ? window.PureIPWebGLGlobe : null;
  let orbitSpeedMul = 1;
  let lastFrameTs = 0;
  let simNow = 0;
  document.querySelectorAll("#speedSeg .spd-btn").forEach((b) => {
    b.addEventListener("click", () => {
      orbitSpeedMul = Number(b.dataset.spd) || 1;
      document.querySelectorAll("#speedSeg .spd-btn").forEach((x) => x.classList.toggle("active", x === b));
      // 立即生效，无需等待交互冷却
      globe.lastInteract = 0;
      if (activeCamPreset === "orbit" || activeCamPreset === "polar") {
        globe.targetYaw = null;
        globe.targetPitch = null;
      }
    });
  });
  function resizeCanvas() {
    const rect = globeViewportEl.getBoundingClientRect();
    cw = Math.max(360, rect.width);
    ch = Math.max(150, rect.height);
    dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (glGlobe) glGlobe.resize(cw, ch, dpr);
  }
  new ResizeObserver(resizeCanvas).observe(globeViewportEl);
  resizeCanvas();

  // Northstar 风格：预计算深空星空（~1.3KB）与全球主要城市暖金夜景灯光
  const starXY = new Float32Array(110 * 3);
  for (let i = 0; i < 110; i++) {
    const h1 = ((i * 2654435761) >>> 0) / 4294967295;
    const h2 = (((i + 37) * 2246822519) >>> 0) / 4294967295;
    const h3 = (((i + 91) * 3266489917) >>> 0) / 4294967295;
    starXY[i * 3] = h1;
    starXY[i * 3 + 1] = h2;
    starXY[i * 3 + 2] = 0.45 + h3 * 1.15;
  }
  const CITY_LIGHTS = [
    [139.69, 35.69, "Tokyo", true], [126.98, 37.57, "Seoul", true], [121.47, 31.23, "Shanghai", false],
    [114.17, 22.32, "Hong Kong", true], [121.56, 25.03, "Taipei", false], [103.82, 1.35, "Singapore", true],
    [151.21, -33.87, "Sydney", true], [72.88, 19.08, "Mumbai", false], [55.27, 25.20, "Dubai", true],
    [31.24, 30.04, "Cairo", false], [28.98, 41.01, "Istanbul", false], [37.62, 55.76, "Moscow", false],
    [8.68, 50.11, "Frankfurt", true], [2.35, 48.86, "Paris", true], [-0.13, 51.51, "London", true],
    [4.90, 52.37, "Amsterdam", false], [10.75, 59.91, "Oslo", false], [-21.94, 64.15, "Reykjavik", false],
    [-74.01, 40.71, "New York", true], [-79.38, 43.65, "Toronto", true], [-87.63, 41.88, "Chicago", false],
    [-118.24, 34.05, "Los Angeles", true], [-122.42, 37.77, "San Jose", false], [-123.12, 49.28, "Vancouver", false],
    [-99.13, 19.43, "Mexico City", false], [-46.63, -23.55, "Sao Paulo", false], [-58.38, -34.60, "Buenos Aires", false],
    [18.42, -33.92, "Cape Town", false], [116.40, 39.90, "Beijing", false], [135.50, 34.69, "Osaka", false],
    [100.50, 13.76, "Bangkok", false], [106.85, -6.21, "Jakarta", false],
  ];
  const cityLightXYZ = new Float32Array(CITY_LIGHTS.length * 3);
  CITY_LIGHTS.forEach((c, idx) => {
    const v = lonLatToXYZ(c[0], c[1]);
    cityLightXYZ[idx * 3] = v.x;
    cityLightXYZ[idx * 3 + 1] = v.y;
    cityLightXYZ[idx * 3 + 2] = v.z;
  });

  // 初始化右侧 16 格分段进度条
  const segBarEl = $("segBar");
  if (segBarEl && !segBarEl.children.length) {
    segBarEl.innerHTML = Array.from({ length: 16 }, () => '<span class="seg-cell"></span>').join("");
  }

  // 4 种指挥中心镜头视角：Global Orbit / Probe Chase / Polar / Priority Hub
  let activeCamPreset = "orbit";
  let missionStartAt = 0;
  let lastHudSyncAt = 0;

  function getBestPureNode() {
    let best = null;
    for (const r of allRows) {
      if (!r.passed) continue;
      const d = Number(r.delay) || 99999;
      if (!best || d < (Number(best.delay) || 99999)) best = r;
    }
    return best;
  }

  function setCameraPreset(mode) {
    activeCamPreset = mode;
    document.querySelectorAll("#camPresets .cam-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.cam === mode);
    });
    if (mapMode !== "3d") {
      mapMode = "3d";
      localStorage.setItem(MAP_MODE_KEY, "3d");
      syncMapModeBtn();
    }
    globe.velYaw = 0;
    globe.velPitch = 0;
    if (mode === "orbit") {
      globe.zoom = 1.0;
      globe.targetYaw = -ORIGIN_GEO.lon * DEG2RAD;
      globe.targetPitch = 22 * DEG2RAD;
    } else if (mode === "polar") {
      globe.zoom = 1.08;
      globe.targetYaw = -20 * DEG2RAD;
      globe.targetPitch = 1.08;
    } else if (mode === "chase") {
      globe.zoom = 1.38;
      const active = activeSlotMap.size ? Array.from(activeSlotMap.values())[0].geo
        : (delayProbeMap.size ? Array.from(delayProbeMap.values())[0].geo : null);
      const best = getBestPureNode();
      const g = active || (best ? resolveGeo(best.node, best.country) : ORIGIN_GEO);
      globe.targetYaw = -g.lon * DEG2RAD;
      globe.targetPitch = Math.max(-0.85, Math.min(0.85, g.lat * DEG2RAD * 0.8));
    } else if (mode === "priority") {
      globe.zoom = 1.32;
      const target = selectedRow || getBestPureNode();
      const g = target ? resolveGeo(target.node, target.country) : ORIGIN_GEO;
      globe.targetYaw = -g.lon * DEG2RAD;
      globe.targetPitch = Math.max(-0.85, Math.min(0.85, g.lat * DEG2RAD * 0.8));
    }
  }
  document.querySelectorAll("#camPresets .cam-btn").forEach((b) => {
    b.addEventListener("click", () => setCameraPreset(b.dataset.cam));
  });
  if ($("zoomInBtn")) $("zoomInBtn").addEventListener("click", () => { globe.zoom = Math.min(1.85, globe.zoom * 1.16); globe.lastInteract = performance.now(); });
  if ($("zoomOutBtn")) $("zoomOutBtn").addEventListener("click", () => { globe.zoom = Math.max(0.78, globe.zoom * 0.86); globe.lastInteract = performance.now(); });
  if ($("zoomResetBtn")) $("zoomResetBtn").addEventListener("click", () => setCameraPreset("orbit"));
  if ($("focusPriorityBtn")) $("focusPriorityBtn").addEventListener("click", () => setCameraPreset("priority"));

  // 左侧 2D 绿色雷达扫描窗（Northstar Scan Telemetry）
  const radarCanvas = $("radarScopeCanvas");
  const rctx = radarCanvas ? radarCanvas.getContext("2d") : null;
  function renderRadarScope(now) {
    if (!rctx || !radarCanvas) return;
    const w = radarCanvas.width, h = radarCanvas.height;
    const cx = w * 0.5, cy = h * 0.5, rad = Math.min(w, h) * 0.44;
    rctx.clearRect(0, 0, w, h);
    rctx.fillStyle = "#04130f";
    rctx.fillRect(0, 0, w, h);
    // 精细雷达方格
    rctx.strokeStyle = "rgba(16, 185, 129, 0.11)";
    rctx.lineWidth = 0.7;
    rctx.beginPath();
    for (let x = 14; x < w; x += 18) { rctx.moveTo(x, 0); rctx.lineTo(x, h); }
    for (let y = 12; y < h; y += 16) { rctx.moveTo(0, y); rctx.lineTo(w, y); }
    rctx.stroke();
    // 同心距离环 + 十字轴线
    rctx.strokeStyle = "rgba(16, 185, 129, 0.28)";
    rctx.lineWidth = 0.85;
    [0.36, 0.70, 1.0].forEach((f) => {
      rctx.beginPath(); rctx.arc(cx, cy, rad * f, 0, Math.PI * 2); rctx.stroke();
    });
    rctx.beginPath();
    rctx.moveTo(cx - rad - 6, cy); rctx.lineTo(cx + rad + 6, cy);
    rctx.moveTo(cx, cy - rad - 4); rctx.lineTo(cx, cy + rad + 4);
    rctx.stroke();
    // 旋转绿色余辉扫描扇形
    const ang = (now * (isScanning ? 0.0026 : 0.0011)) % (Math.PI * 2);
    for (let k = 0; k < 10; k++) {
      const a1 = ang - k * 0.075;
      const a2 = a1 - 0.08;
      rctx.fillStyle = `rgba(16, 185, 129, ${((1 - k / 10) * 0.24).toFixed(3)})`;
      rctx.beginPath();
      rctx.moveTo(cx, cy);
      rctx.arc(cx, cy, rad, a2, a1);
      rctx.closePath();
      rctx.fill();
    }
    rctx.strokeStyle = "#34D399";
    rctx.lineWidth = 1.2;
    rctx.beginPath(); rctx.moveTo(cx, cy); rctx.lineTo(cx + Math.cos(ang) * rad, cy + Math.sin(ang) * rad); rctx.stroke();
    // 已点亮地区映射为雷达绿色回波光点
    for (const r of regionStats.values()) {
      if (r.pass <= 0) continue;
      const br = Math.atan2(r.lat - ORIGIN_GEO.lat, r.lon - ORIGIN_GEO.lon);
      const dist = Math.min(0.92, Math.max(0.22, (Number(r.bestDelay) || 120) / 360));
      const bx = cx + Math.cos(br) * rad * dist;
      const by = cy - Math.sin(br) * rad * dist;
      rctx.fillStyle = "#34D399";
      rctx.beginPath(); rctx.arc(bx, by, 2.0, 0, Math.PI * 2); rctx.fill();
    }
    // 中心红色目标脉冲点
    const p = (now % 1400) / 1400;
    rctx.strokeStyle = `rgba(244, 63, 94, ${(1 - p) * 0.75})`;
    rctx.beginPath(); rctx.arc(cx, cy, 2.5 + p * 8, 0, Math.PI * 2); rctx.stroke();
    rctx.fillStyle = "#F43F5E";
    rctx.beginPath(); rctx.arc(cx, cy, 2.3, 0, Math.PI * 2); rctx.fill();
    // 方位字标与比例尺
    rctx.fillStyle = "rgba(52, 211, 153, 0.75)";
    rctx.font = "600 8px 'JetBrains Mono', monospace";
    rctx.textAlign = "center";
    rctx.fillText("N", cx, 9);
    rctx.fillText("S", cx, h - 3);
    rctx.textAlign = "left";
    rctx.fillText("W", cx - rad - 13, cy + 3);
    rctx.fillText("E", cx + rad + 6, cy + 3);
    rctx.fillStyle = "rgba(148, 163, 184, 0.65)";
    rctx.fillText("500 ms", 6, h - 5);
  }

  function updateTelemetryHUD(now) {
    if (now - lastHudSyncAt < 200) return;
    lastHudSyncAt = now;
    const liveBadge = $("liveBadge");
    const liveText = $("liveBadgeText");
    if (liveBadge && liveText) {
      liveBadge.classList.toggle("idle", !isScanning);
      liveText.textContent = isScanning ? "LIVE" : "STANDBY";
    }
    if (isScanning && !missionStartAt) missionStartAt = now;
    if (!isScanning && currentStagePhase === "idle") missionStartAt = 0;
    const clockEl = $("missionElapsed");
    if (clockEl) {
      const sec = missionStartAt ? Math.max(0, Math.floor((now - missionStartAt) / 1000)) : 0;
      const hh = String(Math.floor(sec / 3600)).padStart(2, "0");
      const mm = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
      const ss = String(sec % 60).padStart(2, "0");
      clockEl.textContent = `${hh}:${mm}:${ss}`;
    }
    const coordEl = $("globeCoords");
    if (coordEl) {
      let lon = -globe.yaw / DEG2RAD;
      while (lon > 180) lon -= 360;
      while (lon < -180) lon += 360;
      const lat = globe.pitch / DEG2RAD;
      coordEl.textContent = `⌖ ${Math.abs(lat).toFixed(2)}°${lat >= 0 ? "N" : "S"} ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? "E" : "W"}`;
    }
    const nextNameEl = $("nextTargetName");
    const nextDelayEl = $("nextTargetDelay");
    if (nextNameEl && nextDelayEl) {
      if (activeSlotMap.size > 0) {
        const it = Array.from(activeSlotMap.values())[0];
        nextNameEl.textContent = `${it.geo.zh} · ${it.node}`;
        nextDelayEl.textContent = it.delay ? `${it.delay} ms` : "探测中";
      } else if (delayProbeMap.size > 0) {
        const it = Array.from(delayProbeMap.values())[0];
        nextNameEl.textContent = `测速 · ${it.geo.zh}`;
        nextDelayEl.textContent = "PING";
      } else {
        nextNameEl.textContent = allRows.length ? "扫描完成 · Ready" : "待命中 · Standby";
        nextDelayEl.textContent = "--";
      }
    }
    const prioEl = $("priorityNodeName");
    if (prioEl) {
      const best = getBestPureNode();
      if (best) {
        const g = resolveGeo(best.node, best.country);
        prioEl.textContent = `${g.code} · ${best.node} · ${best.delay ? best.delay + "ms" : "PURE"}`;
      } else {
        prioEl.textContent = "等待最优纯净节点...";
      }
    }
  }

  function getMapBox() {
    const padTop = 44, padBot = 30;
    const availH = ch - padTop - padBot;
    const aspect = 2.48;
    let mw = Math.min(cw - 44, availH * aspect);
    let mh = mw / aspect;
    if (mh > availH) { mh = availH; mw = mh * aspect; }
    const mx = (cw - mw) * 0.5;
    const my = padTop + (availH - mh) * 0.5;
    return { mx, my, mw, mh };
  }

  function project(lon, lat, box) {
    const u = (lon - LON_MIN) / (LON_MAX - LON_MIN);
    const v = (LAT_MAX - lat) / (LAT_MAX - LAT_MIN);
    return { x: box.mx + u * box.mw, y: box.my + v * box.mh };
  }

  function arcCtrl(p0, p2) {
    const dx = p2.x - p0.x, dy = p2.y - p0.y;
    const dist = Math.hypot(dx, dy);
    const lift = Math.min(112, Math.max(26, dist * 0.30));
    return { x: (p0.x + p2.x) * 0.5, y: Math.min(p0.y, p2.y) - lift };
  }

  function quadPt(p0, p1, p2, t) {
    const u = 1 - t;
    return {
      x: u*u*p0.x + 2*u*t*p1.x + t*t*p2.x,
      y: u*u*p0.y + 2*u*t*p1.y + t*t*p2.y,
    };
  }

  // 绘制从 0 到 frac (0..1) 的平滑子贝塞尔弧线，实现发射生长动效
  function traceSubQuad(p0, p1, p2, frac) {
    const t = Math.max(0.02, Math.min(1, frac));
    if (t >= 0.999) {
      ctx.moveTo(p0.x, p0.y);
      ctx.quadraticCurveTo(p1.x, p1.y, p2.x, p2.y);
      return;
    }
    const q1x = p0.x + (p1.x - p0.x) * t;
    const q1y = p0.y + (p1.y - p0.y) * t;
    const end = quadPt(p0, p1, p2, t);
    ctx.moveTo(p0.x, p0.y);
    ctx.quadraticCurveTo(q1x, q1y, end.x, end.y);
  }

  function drawRoundRect(x, y, w, h, r) {
    if (typeof ctx.roundRect === "function") {
      ctx.roundRect(x, y, w, h, r);
      return;
    }
    const rr = Math.min(r, w * 0.5, h * 0.5);
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  }

  function spawnComet(geo, color, speedMul = 1, width = 2.8) {
    if (comets.length > 72) comets.shift();
    comets.push({
      geo, t: 0,
      speed: (0.017 + Math.random() * 0.010) * speedMul,
      color,
      width,
    });
  }

  function spawnSparks(lon, lat, color, count = 8) {
    const now = performance.now();
    const pt = mapMode === "3d" ? project3D(lon, lat, 0) : project(lon, lat, getMapBox());
    if (mapMode === "3d" && !pt.visible) return;
    for (let i = 0; i < count; i++) {
      const ang = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.45;
      const spd = 0.85 + Math.random() * 1.6;
      sparks.push({ x: pt.x, y: pt.y, vx: Math.cos(ang) * spd, vy: Math.sin(ang) * spd, color, born: now, life: 520 + Math.random() * 240 });
    }
  }

  // 地图交互：3D 拖拽旋转 / 滚轮缩放 / 双击复位 + 悬停提示 + 点击按国家筛选
  canvas.addEventListener("mousedown", (e) => {
    if (mapMode !== "3d" || e.button !== 0) return;
    globe.dragging = true;
    globe.dragMoved = false;
    globe.lastX = e.clientX;
    globe.lastY = e.clientY;
    globe.velYaw = 0;
    globe.velPitch = 0;
    globe.targetYaw = null;
    globe.targetPitch = null;
    globe.lastInteract = performance.now();
    canvas.style.cursor = "grabbing";
  });
  window.addEventListener("mouseup", () => {
    if (!globe.dragging) return;
    globe.dragging = false;
    globe.lastInteract = performance.now();
    canvas.style.cursor = hoveredRegion ? "pointer" : (mapMode === "3d" ? "grab" : "default");
  });
  canvas.addEventListener("wheel", (e) => {
    if (mapMode !== "3d") return;
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.08 : 0.92;
    globe.zoom = Math.max(0.78, Math.min(1.85, globe.zoom * factor));
    globe.lastInteract = performance.now();
  }, { passive: false });
  canvas.addEventListener("dblclick", () => {
    if (mapMode !== "3d") return;
    globe.targetYaw = -ORIGIN_GEO.lon * DEG2RAD;
    globe.targetPitch = Math.max(-0.85, Math.min(0.85, ORIGIN_GEO.lat * DEG2RAD * 0.72));
    globe.zoom = 1.0;
    globe.velYaw = 0;
    globe.velPitch = 0;
  });

  canvas.addEventListener("mousemove", (e) => {
    if (mapMode === "3d" && globe.dragging) {
      const dx = e.clientX - globe.lastX;
      const dy = e.clientY - globe.lastY;
      if (Math.abs(dx) + Math.abs(dy) > 2) globe.dragMoved = true;
      globe.lastX = e.clientX;
      globe.lastY = e.clientY;
      const sens = 0.0068 / Math.max(0.75, globe.zoom);
      globe.yaw += dx * sens;
      globe.pitch += dy * sens;
      globe.velYaw = dx * sens * 0.45;
      globe.velPitch = dy * sens * 0.45;
      globe.lastInteract = performance.now();
      mapTooltip.classList.remove("show");
      return;
    }
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const box = mapMode === "2d" ? getMapBox() : null;
    let hit = null, bestD = 18;
    for (const r of regionStats.values()) {
      if (r.pass <= 0) continue;
      const pt = mapMode === "3d" ? project3D(r.lon, r.lat, 0) : project(r.lon, r.lat, box);
      if (mapMode === "3d" && !pt.visible) continue;
      const d = Math.hypot(pt.x - mx, pt.y - my);
      if (d < bestD) { bestD = d; hit = { r, pt }; }
    }
    hoveredRegion = hit ? hit.r.code : null;
    canvas.style.cursor = hit ? "pointer" : (mapMode === "3d" ? "grab" : "default");
    if (hit) {
      $("ttTitle").textContent = `${hit.r.zh} (${hit.r.code}) · ${hit.r.pass} 个纯净节点`;
      $("ttSub").textContent = `最低延迟 ${hit.r.bestDelay}ms · 点击筛选下方列表`;
      const left = Math.min(cw - 220, Math.max(14, hit.pt.x + 12));
      const top = Math.max(48, hit.pt.y - 44);
      mapTooltip.style.left = `${left}px`;
      mapTooltip.style.top = `${top}px`;
      mapTooltip.classList.add("show");
    } else {
      mapTooltip.classList.remove("show");
    }
  });
  canvas.addEventListener("mouseleave", () => {
    hoveredRegion = null;
    mapTooltip.classList.remove("show");
  });
  canvas.addEventListener("click", () => {
    if (mapMode === "3d" && globe.dragMoved) { globe.dragMoved = false; return; }
    if (hoveredRegion) toggleRegionFilter(hoveredRegion);
  });

  let lastAmbientSpawn = 0;
  let lastFocusedKey = "";

  function renderGlobe3D(now, dark, C) {
    // Probe Chase 模式下自动平滑追踪当前探测目标
    if (activeCamPreset === "chase" && !globe.dragging) {
      const active = activeSlotMap.size ? Array.from(activeSlotMap.values())[0].geo : null;
      if (active) {
        globe.targetYaw = -active.lon * DEG2RAD;
        globe.targetPitch = Math.max(-0.85, Math.min(0.85, active.lat * DEG2RAD * 0.78));
      }
    }
    updateGlobeCamera(now);
    renderRadarScope(simNow);
    updateTelemetryHUD(now);
    const { cx, cy, R } = globe;
    const originVec = lonLatToXYZ(ORIGIN_GEO.lon, ORIGIN_GEO.lat);
    const originPt = projectXYZ(originVec.x, originVec.y, originVec.z, 0);

    // 优先使用原生 WebGL 3D 夜景地球（2048x1024 实心大陆/万家灯火/菲涅尔大气/3D 极光帷幕）
    const glOk = glGlobe ? glGlobe.render(globe, cw, ch, simNow, dark) : false;

    // 0. 深空星野（仅在球体外侧深空区域绘制，避免遮挡 WebGL 地球）
    if (dark) {
      ctx.save();
      const rSq = (R + 2) * (R + 2);
      for (let i = 0; i < starXY.length; i += 3) {
        const sx = starXY[i] * cw;
        const sy = starXY[i + 1] * ch;
        const dx = sx - cx, dy = sy - cy;
        if (dx * dx + dy * dy < rSq) continue;
        const sr = starXY[i + 2];
        const tw = 0.35 + 0.5 * Math.sin(now * 0.0014 + i);
        ctx.fillStyle = i % 9 === 0 ? `rgba(147,197,253,${tw.toFixed(2)})` : `rgba(255,255,255,${(tw * 0.82).toFixed(2)})`;
        ctx.fillRect(sx, sy, sr, sr);
      }
      ctx.restore();
    }

    // 1. 外层青蓝菲涅尔大气光环（仅在球体外缘向外漫射，绝不覆盖 WebGL 地球表面）
    ctx.save();
    const halo = ctx.createRadialGradient(cx, cy, R * 0.98, cx, cy, R * 1.24);
    if (dark) {
      halo.addColorStop(0, "rgba(56, 189, 248, 0.36)");
      halo.addColorStop(0.32, "rgba(37, 99, 235, 0.14)");
      halo.addColorStop(1, "rgba(14, 165, 233, 0)");
    } else {
      halo.addColorStop(0, "rgba(37, 99, 235, 0.18)");
      halo.addColorStop(0.5, "rgba(59, 130, 246, 0.05)");
      halo.addColorStop(1, "rgba(59, 130, 246, 0)");
    }
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.24, 0, Math.PI * 2, false);
    ctx.arc(cx, cy, R * 0.992, 0, Math.PI * 2, true);
    ctx.fill("evenodd");
    ctx.restore();

    // 2. 若 WebGL 不可用则无缝回退至 Canvas 2D 夜景球体 + 点阵大陆
    if (!glOk) {
      ctx.save();
      const sphereGrad = ctx.createRadialGradient(cx - R * 0.30, cy - R * 0.30, R * 0.06, cx, cy, R);
      if (dark) {
        sphereGrad.addColorStop(0, "#132f5e");
        sphereGrad.addColorStop(0.52, "#091938");
        sphereGrad.addColorStop(1, "#040c1f");
      } else {
        sphereGrad.addColorStop(0, "#eff6ff");
        sphereGrad.addColorStop(1, "#bfdbfe");
      }
      ctx.fillStyle = sphereGrad;
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = dark ? "rgba(56, 189, 248, 0.45)" : "rgba(37, 99, 235, 0.3)";
      ctx.lineWidth = 1.3;
      ctx.stroke();
      ctx.restore();

      const { sinY, cosY, sinP, cosP } = globe;
      const baseDotR = Math.max(1.25, Math.min(2.3, R / 88));
      ctx.fillStyle = dark ? "rgba(125, 172, 232, 0.48)" : "rgba(30, 64, 175, 0.45)";
      ctx.beginPath();
      for (let i = 0; i < landXYZ.length; i += 3) {
        const x = landXYZ[i], y = landXYZ[i + 1], z = landXYZ[i + 2];
        const x1 = x * cosY + z * sinY;
        const z1 = -x * sinY + z * cosY;
        const y2 = y * cosP - z1 * sinP;
        const z2 = y * sinP + z1 * cosP;
        if (z2 < 0) continue;
        const sx = cx + x1 * R, sy = cy - y2 * R;
        ctx.moveTo(sx + baseDotR, sy);
        ctx.arc(sx, sy, baseDotR, 0, Math.PI * 2);
      }
      ctx.fill();
    }

    // 3. 扫描期 3D 经线雷达光束扫掠
    if (isScanning) {
      ctx.save();
      const sweepLon = ((simNow * 0.085) % 360) - 180;
      const sweepCol = currentStagePhase === "delay" ? C.delayBright : "#34D399";
      ctx.strokeStyle = sweepCol;
      ctx.lineWidth = 1.6;
      ctx.globalAlpha = 0.52;
      let down = false;
      ctx.beginPath();
      for (let lat = -75; lat <= 75; lat += 6) {
        const pt = project3D(sweepLon, lat, 0.008);
        if (pt.z >= 0) {
          if (!down) { ctx.moveTo(pt.x, pt.y); down = true; }
          else ctx.lineTo(pt.x, pt.y);
        } else down = false;
      }
      ctx.stroke();
      ctx.restore();
    }

    // 4. 全球核心枢纽城市标点与高清晰无衬线标签（Northstar 1:1 质感）
    ctx.save();
    for (let i = 0; i < CITY_LIGHTS.length; i++) {
      const [, , label, showLabel] = CITY_LIGHTS[i];
      if (!showLabel) continue;
      const x = cityLightXYZ[i * 3], y = cityLightXYZ[i * 3 + 1], z = cityLightXYZ[i * 3 + 2];
      const pt = projectXYZ(x, y, z, 0.004);
      if (pt.z < 0.24) continue;
      ctx.fillStyle = dark ? "#34D399" : "#059669";
      ctx.shadowColor = "#10B981";
      ctx.shadowBlur = 6;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 2.2, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.font = "600 9.5px 'Inter', 'Microsoft YaHei UI', sans-serif";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      if (dark) {
        ctx.fillStyle = "rgba(2, 6, 13, 0.85)";
        ctx.fillText(label, pt.x + 6.5, pt.y + 0.8);
        ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
      } else {
        ctx.fillStyle = "rgba(15, 23, 42, 0.82)";
      }
      ctx.fillText(label, pt.x + 5.5, pt.y);
    }
    ctx.restore();

    // 5. 预计算已点亮纯净区域（正面柔光）
    const litRegions = [];
    for (const r of regionStats.values()) {
      if (r.pass > 0) {
        const v = lonLatToXYZ(r.lon, r.lat);
        const pt = projectXYZ(v.x, v.y, v.z, 0);
        litRegions.push({ r, v, pt });
      }
    }
    litRegions.forEach(({ pt }) => {
      if (!pt.visible) return;
      const g = ctx.createRadialGradient(pt.x, pt.y, 1, pt.x, pt.y, 24);
      g.addColorStop(0, dark ? "rgba(16,185,129,0.34)" : "rgba(5,150,105,0.22)");
      g.addColorStop(1, "rgba(16,185,129,0)");
      ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 24, 0, Math.PI * 2); ctx.fill();
    });

    // 6. 已验证通过的 3D 大圆常驻航线（Northstar 翠绿虚线风格）+ 暖金优先最优航线
    const bestNode = getBestPureNode();
    const bestGeo = bestNode ? resolveGeo(bestNode.node, bestNode.country) : null;
    litRegions.forEach(({ r, v }) => {
      const isHi = hoveredRegion === r.code || currentRegion === r.code;
      const isPrio = bestGeo && bestGeo.code === r.code;
      const dot = Math.max(-1, Math.min(1, originVec.x * v.x + originVec.y * v.y + originVec.z * v.z));
      const lift = 0.09 + Math.acos(dot) * 0.10;
      if (isPrio) {
        // 优先最优航线：发光暖金色实线弧线 + 飞行器呼号 PROBE-01
        drawArc3D(originVec, v, 1, lift + 0.03, "#FBBF24", 2.2, 0.92, "#F59E0B", 12, false);
        const tFly = (simNow % 3400) / 3400;
        const head = sampleGreatCircle3D(originVec, v, tFly, lift + 0.03);
        if (head.z > -0.1) {
          ctx.save();
          // 金色星尘尾迹
          for (let k = 1; k <= 7; k++) {
            const tp = sampleGreatCircle3D(originVec, v, Math.max(0, tFly - k * 0.02), lift + 0.03);
            ctx.fillStyle = `rgba(251, 191, 36, ${((1 - k / 8) * 0.78).toFixed(2)})`;
            ctx.beginPath(); ctx.arc(tp.x, tp.y, Math.max(1.0, 2.5 - k * 0.25), 0, Math.PI * 2); ctx.fill();
          }
          // 领航红金核心 + 深红呼号胶囊 • PROBE-01
          ctx.fillStyle = "#EF4444";
          ctx.shadowColor = "#FBBF24";
          ctx.shadowBlur = 12;
          ctx.beginPath(); ctx.arc(head.x, head.y, 3.6, 0, Math.PI * 2); ctx.fill();
          ctx.shadowBlur = 0;
          const callsign = `• PROBE-${bestGeo.code}`;
          ctx.font = "700 9px 'JetBrains Mono', monospace";
          const cwPill = ctx.measureText(callsign).width + 10;
          ctx.fillStyle = "rgba(127, 29, 29, 0.88)";
          ctx.strokeStyle = "rgba(248, 113, 113, 0.75)";
          ctx.lineWidth = 1;
          ctx.beginPath(); drawRoundRect(head.x + 8, head.y - 9, cwPill, 16, 8); ctx.fill(); ctx.stroke();
          ctx.fillStyle = "#FECACA";
          ctx.textBaseline = "middle";
          ctx.textAlign = "left";
          ctx.fillText(callsign, head.x + 13, head.y - 0.5);
          ctx.restore();
        }
        // 目标地金色同心圆光波 + 细金引线悬浮卡片（复刻 Northstar ★ Priority Stop）
        const dstPt = projectXYZ(v.x, v.y, v.z, 0.005);
        if (dstPt.visible && dstPt.z > 0.12) {
          ctx.save();
          const gp = (now % 1800) / 1800;
          ctx.strokeStyle = `rgba(251, 191, 36, ${((1 - gp) * 0.8).toFixed(2)})`;
          ctx.lineWidth = 1.4;
          ctx.beginPath(); ctx.ellipse(dstPt.x, dstPt.y, 4 + gp * 16, (4 + gp * 16) * Math.max(0.45, dstPt.z), 0, 0, Math.PI * 2); ctx.stroke();
          ctx.fillStyle = "#FBBF24";
          ctx.shadowColor = "#F59E0B";
          ctx.shadowBlur = 10;
          ctx.beginPath(); ctx.arc(dstPt.x, dstPt.y, 3.6, 0, Math.PI * 2); ctx.fill();
          ctx.shadowBlur = 0;
          const pTag = `★ ${bestGeo.zh} · ${bestNode.delay ? bestNode.delay + "ms" : "PURE"}`;
          ctx.font = "700 9.5px 'Inter', 'Microsoft YaHei UI', sans-serif";
          const pw = ctx.measureText(pTag).width + 14;
          const lx = Math.max(12, Math.min(cw - pw - 12, dstPt.x + 18));
          const ly = Math.max(48, dstPt.y - 28);
          ctx.strokeStyle = "rgba(251, 191, 36, 0.72)";
          ctx.lineWidth = 1;
          ctx.beginPath(); ctx.moveTo(dstPt.x, dstPt.y); ctx.lineTo(lx, ly + 10); ctx.stroke();
          ctx.fillStyle = "rgba(12, 18, 34, 0.90)";
          ctx.strokeStyle = "rgba(245, 158, 11, 0.78)";
          ctx.beginPath(); drawRoundRect(lx, ly, pw, 20, 6); ctx.fill(); ctx.stroke();
          ctx.fillStyle = "#FDE68A";
          ctx.textBaseline = "middle";
          ctx.textAlign = "left";
          ctx.fillText(pTag, lx + 7, ly + 10);
          ctx.restore();
        }
      } else {
        drawArc3D(
          originVec, v, 1, lift,
          isHi ? C.passBright : C.pass,
          isHi ? 2.1 : 1.15,
          isHi ? 0.92 : (dark ? 0.44 : 0.48),
          isHi ? C.passBright : null, isHi ? 10 : 0, true
        );
      }
    });
    if (litRegions.length > 0 && now - lastAmbientSpawn > (isScanning ? 900 : 1400)) {
      lastAmbientSpawn = now;
      const pick = litRegions[Math.floor(Math.random() * litRegions.length)].r;
      spawnComet(pick, dark ? "#34D399" : "#059669", 0.78, 2.0);
    }

    // 7. 实时 3D 高空大圆航线（测速/检测/通过/淘汰）
    activeArcs = activeArcs.filter((arc) => {
      if (now < arc.born) return true;
      if (arc.endAt && now > arc.endAt) return false;
      const v = lonLatToXYZ(arc.geo.lon, arc.geo.lat);
      const dot = Math.max(-1, Math.min(1, originVec.x * v.x + originVec.y * v.y + originVec.z * v.z));
      const lift = 0.10 + Math.acos(dot) * 0.11;
      const age = now - arc.born;
      const growDur = arc.state === "delay" ? 340 : 280;
      const frac = Math.min(1, age / growDur);
      let fade = 1;
      if (arc.endAt) {
        const rem = (arc.endAt - now) / Math.max(1, arc.endAt - arc.born);
        fade = Math.max(0, Math.min(1, rem * 1.45));
      }
      let col = C.active, lw = 1.85, glow = 8, dashed = false;
      if (arc.state === "delay") { col = C.delay; lw = 1.35; glow = 6; dashed = true; }
      else if (arc.state === "delay_ok") { col = C.delayBright; lw = 1.8; glow = 8; }
      else if (arc.state === "delay_fail") { col = C.fail; lw = 1.15; glow = 0; fade *= 0.65; }
      else if (arc.state === "testing") { col = C.active; lw = 2.0; glow = 10; }
      else if (arc.state === "pass") { col = C.passBright; lw = 2.4; glow = 12; }
      else if (arc.state === "fail") { col = C.fail; lw = 1.25; glow = 0; fade *= 0.72; }
      drawArc3D(originVec, v, frac, lift, col, lw, fade, glow > 0 ? col : null, glow, dashed);
      return true;
    });

    // 8. 3D 飞行雷达光弹（带渐隐尾迹）
    comets = comets.filter((cm) => {
      cm.t += cm.speed * orbitSpeedMul;
      if (cm.t >= 1) return false;
      const v = lonLatToXYZ(cm.geo.lon, cm.geo.lat);
      const dot = Math.max(-1, Math.min(1, originVec.x * v.x + originVec.y * v.y + originVec.z * v.z));
      const lift = 0.10 + Math.acos(dot) * 0.11;
      const head = sampleGreatCircle3D(originVec, v, cm.t, lift);
      if (head.z < -0.18) return true;
      ctx.save();
      for (let k = 1; k <= 6; k++) {
        const t1 = Math.max(0, cm.t - (k - 1) * 0.025);
        const t2 = Math.max(0, cm.t - k * 0.025);
        const pA = sampleGreatCircle3D(originVec, v, t1, lift);
        const pB = sampleGreatCircle3D(originVec, v, t2, lift);
        ctx.strokeStyle = cm.color;
        ctx.globalAlpha = (1 - k / 7) * 0.85;
        ctx.lineWidth = Math.max(0.8, cm.width * (1 - k / 8));
        ctx.beginPath(); ctx.moveTo(pA.x, pA.y); ctx.lineTo(pB.x, pB.y); ctx.stroke();
      }
      ctx.globalAlpha = 1;
      ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = cm.color;
      ctx.shadowBlur = 10;
      ctx.beginPath(); ctx.arc(head.x, head.y, Math.max(1.8, cm.width * 0.82), 0, Math.PI * 2); ctx.fill();
      ctx.restore();
      return true;
    });

    // 9. 球面雷达波纹与命中火花
    ripples = ripples.filter((rp) => {
      if (now < rp.born) return true;
      const p = (now - rp.born) / rp.dur;
      if (p >= 1) return false;
      const pt = project3D(rp.lon, rp.lat, 0.004);
      if (!pt.visible) return true;
      const rad = Math.max(1, 3 + rp.maxR * (1 - Math.pow(1 - p, 2)));
      ctx.save();
      ctx.strokeStyle = rp.color;
      ctx.globalAlpha = Math.max(0, (1 - p) * 0.82 * Math.min(1, pt.z + 0.35));
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.ellipse(pt.x, pt.y, rad, rad * Math.max(0.38, pt.z), 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
      return true;
    });

    sparks = sparks.filter((sp) => {
      const p = (now - sp.born) / sp.life;
      if (p >= 1) return false;
      sp.x += sp.vx; sp.y += sp.vy;
      sp.vx *= 0.96; sp.vy *= 0.96;
      ctx.save();
      ctx.fillStyle = sp.color;
      ctx.globalAlpha = Math.max(0, 1 - p);
      ctx.beginPath(); ctx.arc(sp.x, sp.y, Math.max(0.8, 2.0 * (1 - p)), 0, Math.PI * 2); ctx.fill();
      ctx.restore();
      return true;
    });

    // 10. 正面探测中信标（测速琥珀 / 净化青蓝）
    for (const item of delayProbeMap.values()) {
      const pt = project3D(item.spreadGeo.lon, item.spreadGeo.lat, 0.005);
      if (!pt.visible) continue;
      const pulse = 0.5 + 0.5 * Math.sin(now * 0.012);
      ctx.save();
      ctx.strokeStyle = C.delayBright;
      ctx.globalAlpha = 0.45 + pulse * 0.4;
      ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 4.5 + pulse * 3.5, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = C.delayBright;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 2.4, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    }
    for (const item of activeSlotMap.values()) {
      const pt = project3D(item.spreadGeo.lon, item.spreadGeo.lat, 0.006);
      if (!pt.visible) continue;
      const pulse = 0.5 + 0.5 * Math.sin(now * 0.014);
      ctx.save();
      ctx.strokeStyle = C.active;
      ctx.globalAlpha = 0.55 + pulse * 0.4;
      ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 5.5 + pulse * 4, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = "#FFFFFF";
      ctx.shadowColor = C.active;
      ctx.shadowBlur = 10;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, 2.8, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    }

    // 11. 已点亮纯净区域 3D 信标 + 防重叠计数徽章
    const sortedLit = litRegions.filter((x) => x.pt.visible).sort((a, b) => a.pt.z - b.pt.z);
    const placedLabels = [];
    sortedLit.forEach(({ r, pt }) => {
      const isHi = hoveredRegion === r.code || currentRegion === r.code;
      const depthAlpha = Math.max(0.45, Math.min(1, pt.z * 1.15 + 0.25));
      const dotSize = (isHi ? 4.8 : 3.4) * (0.85 + pt.z * 0.22);
      ctx.save();
      ctx.globalAlpha = depthAlpha;
      ctx.fillStyle = isHi ? C.passBright : C.pass;
      ctx.shadowColor = C.passBright;
      ctx.shadowBlur = isHi ? 14 : 8;
      ctx.beginPath(); ctx.arc(pt.x, pt.y, dotSize, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#FFFFFF";
      ctx.beginPath(); ctx.arc(pt.x, pt.y, isHi ? 1.8 : 1.25, 0, Math.PI * 2); ctx.fill();

      if (pt.z > 0.18 && (isHi || r.pass >= 1)) {
        const tag = `${r.code} ${r.pass}`;
        ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
        const tw = ctx.measureText(tag).width + 10;
        const th = 16;
        const bx = Math.max(10, Math.min(cw - tw - 10, pt.x + 8));
        const by = Math.max(44, Math.min(ch - 36, pt.y - 16));
        const overlaps = placedLabels.some((o) => !(bx + tw + 4 < o.x || bx > o.x + o.w + 4 || by + th + 3 < o.y || by > o.y + o.h + 3));
        if (!overlaps || isHi) {
          placedLabels.push({ x: bx, y: by, w: tw, h: th });
          ctx.fillStyle = C.labelBg;
          ctx.strokeStyle = isHi ? C.passBright : C.labelBorder;
          ctx.lineWidth = isHi ? 1.2 : 0.9;
          ctx.beginPath(); drawRoundRect(bx, by, tw, th, 5); ctx.fill(); ctx.stroke();
          ctx.fillStyle = C.passBright;
          ctx.textBaseline = "middle";
          ctx.fillText(tag, bx + 5, by + th * 0.5 + 0.5);
        }
      }
      ctx.restore();
    });

    // 12. 双向联动聚光大圆航线（悬停/选中下方表格行自动转正地球并高亮）
    const focusRow = hoveredRow || selectedRow;
    if (focusRow) {
      const fKey = `${focusRow.sub || ""}::${focusRow.node || ""}`;
      const fGeo = resolveGeo(focusRow.node, focusRow.country);
      if (fKey !== lastFocusedKey) {
        lastFocusedKey = fKey;
        focusGlobeOnGeo(fGeo.lon, fGeo.lat);
      }
      const fVec = lonLatToXYZ(fGeo.lon, fGeo.lat);
      const fPt = projectXYZ(fVec.x, fVec.y, fVec.z, 0.008);
      const dot = Math.max(-1, Math.min(1, originVec.x * fVec.x + originVec.y * fVec.y + originVec.z * fVec.z));
      const lift = 0.14 + Math.acos(dot) * 0.12;
      const fCol = focusRow.passed ? C.passBright : C.fail;
      drawArc3D(originVec, fVec, 1, lift, fCol, 2.7, 0.96, fCol, 14);
      const tFocus = (now % 1150) / 1150;
      const head = sampleGreatCircle3D(originVec, fVec, tFocus, lift);
      if (head.z > -0.15) {
        ctx.save();
        ctx.fillStyle = "#FFFFFF";
        ctx.shadowColor = fCol;
        ctx.shadowBlur = 12;
        ctx.beginPath(); ctx.arc(head.x, head.y, 3.2, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }
      if (fPt.visible) {
        ctx.save();
        const ringR = 8 + Math.sin(now * 0.008) * 1.8;
        ctx.strokeStyle = fCol;
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, ringR, 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = fCol;
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, 4.2, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, 1.6, 0, Math.PI * 2); ctx.fill();
        const fText = `${fGeo.zh} · ${focusRow.delay ? focusRow.delay + "ms" : "-"}`;
        ctx.font = "600 10px 'Inter', 'Microsoft YaHei UI', sans-serif";
        const fw = ctx.measureText(fText).width + 14;
        const fx = Math.max(10, Math.min(cw - fw - 10, fPt.x - fw * 0.5));
        const fy = Math.max(46, fPt.y - 30);
        ctx.fillStyle = C.labelBg;
        ctx.strokeStyle = fCol;
        ctx.lineWidth = 1.2;
        ctx.beginPath(); drawRoundRect(fx, fy, fw, 19, 6); ctx.fill(); ctx.stroke();
        ctx.fillStyle = fCol;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(fText, fx + fw * 0.5, fy + 10);
        ctx.restore();
      }
    } else {
      lastFocusedKey = "";
    }

    // 13. 本机中枢信标（正面呼吸雷达环）
    if (originPt.visible) {
      ctx.save();
      const pulse = (now % 2000) / 2000;
      const originC = currentStagePhase === "delay" ? C.delayBright : C.origin;
      ctx.strokeStyle = originC;
      ctx.globalAlpha = (1 - pulse) * (isScanning ? 0.78 : 0.42);
      ctx.lineWidth = 1.5;
      const pr = Math.max(1, 5 + pulse * (isScanning ? 24 : 15));
      ctx.beginPath(); ctx.ellipse(originPt.x, originPt.y, pr, pr * Math.max(0.45, originPt.z), 0, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = originC;
      ctx.shadowColor = originC;
      ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, 4.3, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#FFFFFF";
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, 1.6, 0, Math.PI * 2); ctx.fill();
      ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
      ctx.fillStyle = originC;
      ctx.textAlign = "center";
      ctx.fillText("LOCAL", originPt.x, originPt.y + 15);
      ctx.restore();
    }

    // 14. 3D 漂浮判定徽章（实时跟随地球自转）
    floaters = floaters.filter((fl) => {
      if (now < fl.born) return true;
      const p = (now - fl.born) / 980;
      if (p >= 1) return false;
      const pt = project3D(fl.lon, fl.lat, 0.01);
      if (!pt.visible) return true;
      const ease = 1 - Math.pow(1 - p, 2);
      ctx.save();
      ctx.globalAlpha = Math.max(0, 1 - p);
      ctx.fillStyle = fl.color;
      ctx.font = "700 10.5px 'Inter', 'Microsoft YaHei UI', sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(fl.text, pt.x, pt.y - 10 + fl.dy * ease);
      ctx.restore();
      return true;
    });
  }

  function renderFrame(now) {
    try {
      const dark = document.documentElement.getAttribute("data-theme") !== "light";
      const C = dark
        ? {
            grid: "rgba(255,255,255,0.026)",
            dot: "rgba(148,163,184,0.22)",
            origin: "#38BDF8",
            delay: "#F59E0B",
            delayBright: "#FBBF24",
            active: "#38BDF8",
            indigo: "#818CF8",
            pass: "#10B981",
            passBright: "#34D399",
            fail: "#F43F5E",
            labelBg: "rgba(11, 15, 25, 0.86)",
            labelBorder: "rgba(16, 185, 129, 0.42)",
          }
        : {
            grid: "rgba(15,23,42,0.04)",
            dot: "rgba(100,116,139,0.28)",
            origin: "#2563EB",
            delay: "#D97706",
            delayBright: "#F59E0B",
            active: "#2563EB",
            indigo: "#4F46E5",
            pass: "#059669",
            passBright: "#059669",
            fail: "#E11D48",
            labelBg: "rgba(255, 255, 255, 0.94)",
            labelBorder: "rgba(5, 150, 105, 0.35)",
          };

      const dt = lastFrameTs ? Math.min(80, Math.max(0, now - lastFrameTs)) : 16.67;
      lastFrameTs = now;
      simNow += dt * orbitSpeedMul;
      ctx.clearRect(0, 0, cw, ch);
      if (mapMode === "3d") {
        renderGlobe3D(now, dark, C);
        return;
      }
      if (glGlobe) glGlobe.clear();
      renderRadarScope(simNow);
      updateTelemetryHUD(now);
      const box = getMapBox();
      const originPt = project(ORIGIN_GEO.lon, ORIGIN_GEO.lat, box);

      // 1. 极细经纬建筑网格
      ctx.save();
      ctx.strokeStyle = C.grid;
      ctx.lineWidth = 1;
      [-30, 0, 30, 60].forEach((lat) => {
        const y = project(0, lat, box).y;
        ctx.beginPath(); ctx.moveTo(box.mx, y); ctx.lineTo(box.mx + box.mw, y); ctx.stroke();
      });
      [-120, -60, 0, 60, 120].forEach((lon) => {
        const x = project(lon, 0, box).x;
        ctx.beginPath(); ctx.moveTo(x, box.my); ctx.lineTo(x, box.my + box.mh); ctx.stroke();
      });
      ctx.restore();

      // 1.5 赤道微光地平线 + 扫描期纵向雷达光束扫掠
      const eqY = project(0, 0, box).y;
      const eqGrad = ctx.createLinearGradient(box.mx, eqY, box.mx + box.mw, eqY);
      eqGrad.addColorStop(0, "rgba(56,189,248,0)");
      eqGrad.addColorStop(0.5, dark ? "rgba(56,189,248,0.12)" : "rgba(37,99,235,0.08)");
      eqGrad.addColorStop(1, "rgba(56,189,248,0)");
      ctx.save();
      ctx.strokeStyle = eqGrad;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(box.mx, eqY); ctx.lineTo(box.mx + box.mw, eqY); ctx.stroke();
      if (isScanning) {
        const sweepP = (now % 4600) / 4600;
        const sweepX = box.mx + sweepP * box.mw;
        const sg = ctx.createLinearGradient(sweepX - 90, 0, sweepX, 0);
        sg.addColorStop(0, "rgba(56,189,248,0)");
        sg.addColorStop(1, currentStagePhase === "delay"
          ? (dark ? "rgba(245,158,11,0.10)" : "rgba(217,119,6,0.07)")
          : (dark ? "rgba(56,189,248,0.10)" : "rgba(37,99,235,0.07)"));
        ctx.fillStyle = sg;
        ctx.fillRect(Math.max(box.mx, sweepX - 90), box.my, Math.min(90, sweepX - box.mx), box.mh);
      }
      ctx.restore();

      // 2. 预计算已点亮纯净区域
      const litRegions = [];
      for (const r of regionStats.values()) {
        if (r.pass > 0) litRegions.push({ r, pt: project(r.lon, r.lat, box) });
      }

      // 3. 绘制点阵世界地图（112x48）
      const dotR = Math.max(1.25, Math.min(2.05, box.mw / 560));
      ctx.fillStyle = C.dot;
      ctx.beginPath();
      for (let i = 0; i < landDots.length; i++) {
        const d = landDots[i];
        const x = box.mx + d.u * box.mw;
        const y = box.my + d.v * box.mh;
        ctx.moveTo(x + dotR, y);
        ctx.arc(x, y, dotR, 0, Math.PI * 2);
      }
      ctx.fill();

      // 纯净区域周围柔光
      litRegions.forEach(({ pt }) => {
        const g = ctx.createRadialGradient(pt.x, pt.y, 2, pt.x, pt.y, 44);
        g.addColorStop(0, dark ? "rgba(16,185,129,0.22)" : "rgba(5,150,105,0.14)");
        g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(pt.x, pt.y, 44, 0, Math.PI * 2); ctx.fill();
      });

      // 本机起点柔光
      const hubColor = currentStagePhase === "delay" ? (dark ? "rgba(245,158,11,0.24)" : "rgba(217,119,6,0.14)") : (dark ? "rgba(56,189,248,0.24)" : "rgba(37,99,235,0.14)");
      const og = ctx.createRadialGradient(originPt.x, originPt.y, 2, originPt.x, originPt.y, 54);
      og.addColorStop(0, hubColor);
      og.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = og;
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, 54, 0, Math.PI * 2); ctx.fill();

      // 4. 持续发射高光彗星（延迟测速阶段 + 纯净实测阶段）
      if (now - lastAmbientSpawn > 110) {
        lastAmbientSpawn = now;
        if (activeSlotMap.size > 0) {
          activeSlotMap.forEach((info) => {
            if (Math.random() < 0.72) spawnComet(info.spreadGeo, C.active, 1.15, 2.8);
          });
        } else if (delayProbeMap.size > 0) {
          const vals = Array.from(delayProbeMap.values());
          const pickN = Math.min(4, vals.length);
          for (let i = 0; i < pickN; i++) {
            const it = vals[Math.floor(Math.random() * vals.length)];
            spawnComet(it.spreadGeo, C.delayBright, 1.35, 2.4);
          }
        }
      }

      // 5. 持久纯净航线（淡翠绿高空弧线 + 选中流动光束）
      litRegions.forEach(({ r, pt }) => {
        const ctrl = arcCtrl(originPt, pt);
        const isSelected = currentRegion === r.code || hoveredRegion === r.code;
        ctx.save();
        ctx.strokeStyle = isSelected
          ? C.passBright
          : (dark ? "rgba(16,185,129,0.22)" : "rgba(5,150,105,0.24)");
        ctx.lineWidth = isSelected ? 1.9 : 1.05;
        ctx.beginPath();
        ctx.moveTo(originPt.x, originPt.y);
        ctx.quadraticCurveTo(ctrl.x, ctrl.y, pt.x, pt.y);
        ctx.stroke();
        ctx.restore();
      });

      // 6. 动态弧线（延迟测速 / 延迟完成 / 纯净探测 / 纯净通过 / 风控淘汰）
      activeArcs = activeArcs.filter((a) => {
        if (a.endAt && now > a.endAt) return false;
        const pt = project(a.geo.lon, a.geo.lat, box);
        const ctrl = arcCtrl(originPt, pt);
        const age = Math.max(0, now - a.born);
        const grow = Math.min(1, age / 260);
        const easeGrow = 1 - Math.pow(1 - grow, 3);

        ctx.save();
        if (a.state === "delay") {
          // 延迟初筛：底层暖金细弧 + 流动光束虚线 + 脉冲靶点
          ctx.strokeStyle = dark ? "rgba(245,158,11,0.22)" : "rgba(217,119,6,0.22)";
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          traceSubQuad(originPt, ctrl, pt, easeGrow);
          ctx.stroke();

          ctx.strokeStyle = C.delayBright;
          ctx.globalAlpha = 0.72;
          ctx.lineWidth = 1.45;
          ctx.setLineDash([6, 10]);
          ctx.lineDashOffset = -now * 0.055;
          ctx.beginPath();
          traceSubQuad(originPt, ctrl, pt, easeGrow);
          ctx.stroke();
          ctx.setLineDash([]);

          if (grow >= 0.95) {
            const p = ((now + hashStr(a.node)) % 1100) / 1100;
            ctx.strokeStyle = C.delayBright;
            ctx.globalAlpha = (1 - p) * 0.7;
            ctx.lineWidth = 1.1;
            ctx.beginPath(); ctx.arc(pt.x, pt.y, Math.max(1, 2.5 + p * 8.5), 0, Math.PI * 2); ctx.stroke();
          }
        } else if (a.state === "delay_ok") {
          const left = Math.max(0, (a.endAt - now) / 720);
          ctx.strokeStyle = C.delayBright;
          ctx.globalAlpha = left * 0.78;
          ctx.lineWidth = 1.75;
          ctx.beginPath();
          ctx.moveTo(originPt.x, originPt.y);
          ctx.quadraticCurveTo(ctrl.x, ctrl.y, pt.x, pt.y);
          ctx.stroke();
        } else if (a.state === "delay_fail") {
          const left = Math.max(0, (a.endAt - now) / 520);
          ctx.strokeStyle = C.fail;
          ctx.globalAlpha = left * 0.45;
          ctx.lineWidth = 1.05;
          ctx.setLineDash([3, 5]);
          ctx.beginPath();
          ctx.moveTo(originPt.x, originPt.y);
          ctx.quadraticCurveTo(ctrl.x, ctrl.y, pt.x, pt.y);
          ctx.stroke();
        } else if (a.state === "testing") {
          // 纯净实测：青靛底层柔光弧 + 高速流动光纤脉冲 + 旋转靶心
          const g = ctx.createLinearGradient(originPt.x, originPt.y, pt.x, pt.y);
          g.addColorStop(0, C.active);
          g.addColorStop(1, C.indigo);
          ctx.strokeStyle = g;
          ctx.globalAlpha = 0.28;
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          traceSubQuad(originPt, ctrl, pt, easeGrow);
          ctx.stroke();

          ctx.strokeStyle = g;
          ctx.globalAlpha = 0.92;
          ctx.lineWidth = 1.9;
          ctx.setLineDash([8, 10]);
          ctx.lineDashOffset = -now * 0.068;
          ctx.beginPath();
          traceSubQuad(originPt, ctrl, pt, easeGrow);
          ctx.stroke();
          ctx.setLineDash([]);

          if (grow >= 0.95) {
            ctx.translate(pt.x, pt.y);
            ctx.rotate(now * 0.0028);
            ctx.strokeStyle = C.active;
            ctx.globalAlpha = 0.85;
            ctx.lineWidth = 1.3;
            ctx.setLineDash([3, 3]);
            ctx.beginPath(); ctx.arc(0, 0, 8.5, 0, Math.PI * 2); ctx.stroke();
          }
        } else if (a.state === "pass") {
          const left = Math.max(0, (a.endAt - now) / 1450);
          ctx.strokeStyle = C.passBright;
          ctx.globalAlpha = left * 0.94;
          ctx.lineWidth = 2.3;
          ctx.shadowColor = C.pass;
          ctx.shadowBlur = 8;
          ctx.beginPath();
          ctx.moveTo(originPt.x, originPt.y);
          ctx.quadraticCurveTo(ctrl.x, ctrl.y, pt.x, pt.y);
          ctx.stroke();
        } else {
          const left = Math.max(0, (a.endAt - now) / 950);
          ctx.strokeStyle = C.fail;
          ctx.globalAlpha = left * 0.8;
          ctx.lineWidth = 1.35;
          ctx.setLineDash([5, 5]);
          ctx.beginPath();
          ctx.moveTo(originPt.x, originPt.y);
          ctx.quadraticCurveTo(ctrl.x, ctrl.y, pt.x, pt.y);
          ctx.stroke();
        }
        ctx.restore();
        return true;
      });

      // 7. 发光彗星流光
      comets = comets.filter((cm) => {
        cm.t += cm.speed;
        if (cm.t >= 1) return false;
        const pt = project(cm.geo.lon, cm.geo.lat, box);
        const ctrl = arcCtrl(originPt, pt);
        const head = quadPt(originPt, ctrl, pt, cm.t);
        const tail = quadPt(originPt, ctrl, pt, Math.max(0, cm.t - 0.16));
        ctx.save();
        const g = ctx.createLinearGradient(tail.x, tail.y, head.x, head.y);
        g.addColorStop(0, "rgba(255,255,255,0)");
        g.addColorStop(1, cm.color);
        ctx.strokeStyle = g;
        ctx.lineWidth = cm.width || 2.6;
        ctx.lineCap = "round";
        ctx.beginPath(); ctx.moveTo(tail.x, tail.y); ctx.lineTo(head.x, head.y); ctx.stroke();
        ctx.fillStyle = "#FFFFFF";
        ctx.shadowColor = cm.color;
        ctx.shadowBlur = 10;
        ctx.beginPath(); ctx.arc(head.x, head.y, 2.3, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
        return true;
      });

      // 8. 声呐波纹扩散（安全处理延迟触发波纹，防止负半径异常）
      ripples = ripples.filter((rp) => {
        if (now < rp.born) return true;
        const p = (now - rp.born) / rp.dur;
        if (p >= 1) return false;
        const ease = 1 - Math.pow(1 - p, 3);
        const rad = Math.max(0.5, 4 + ease * rp.maxR);
        const pt = project(rp.lon, rp.lat, box);
        ctx.save();
        ctx.strokeStyle = rp.color;
        ctx.globalAlpha = Math.max(0, (1 - p) * 0.78);
        ctx.lineWidth = Math.max(0.5, 1.6 * (1 - p * 0.4));
        ctx.beginPath(); ctx.arc(pt.x, pt.y, rad, 0, Math.PI * 2); ctx.stroke();
        ctx.restore();
        return true;
      });

      // 9. 翠绿微粒迸发
      sparks = sparks.filter((sp) => {
        if (now < sp.born) return true;
        const p = (now - sp.born) / sp.life;
        if (p >= 1) return false;
        sp.x += sp.vx; sp.y += sp.vy; sp.vx *= 0.96; sp.vy *= 0.96;
        ctx.save();
        ctx.globalAlpha = Math.max(0, 1 - p);
        ctx.fillStyle = sp.color;
        ctx.shadowColor = sp.color;
        ctx.shadowBlur = 6;
        ctx.beginPath(); ctx.arc(sp.x, sp.y, Math.max(0.4, 1.8 * (1 - p * 0.45)), 0, Math.PI * 2); ctx.fill();
        ctx.restore();
        return true;
      });

      // 10. 纯净区域信标 + 防重叠碰撞避让计数徽章 + 引导线
      const labelItems = [];
      ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
      litRegions.forEach(({ r, pt }) => {
        const tag = `${r.code} ${r.pass}`;
        const tw = ctx.measureText(tag).width + 10;
        const th = 16;
        // 默认放右侧；靠右边界时放左侧
        let bx = (pt.x + 7 + tw > box.mx + box.mw - 4) ? pt.x - 7 - tw : pt.x + 7;
        let by = pt.y - th * 0.5;
        labelItems.push({ r, pt, tag, tw, th, bx, by });
      });

      // 轻量级迭代碰撞避让（解决 HK/TW/MO、SG/MY、西欧密集重叠）
      const minY = box.my + 4;
      const maxY = box.my + box.mh - 18;
      for (let iter = 0; iter < 6; iter++) {
        for (let i = 0; i < labelItems.length; i++) {
          for (let j = i + 1; j < labelItems.length; j++) {
            const a = labelItems[i], b = labelItems[j];
            const ox = Math.min(a.bx + a.tw + 3, b.bx + b.tw + 3) - Math.max(a.bx, b.bx);
            const oy = Math.min(a.by + a.th + 3, b.by + b.th + 3) - Math.max(a.by, b.by);
            if (ox > 0 && oy > 0) {
              const push = (oy * 0.5) + 0.8;
              if (a.by <= b.by) { a.by -= push; b.by += push; }
              else { a.by += push; b.by -= push; }
              // 若水平几乎重合且靠近密集区，略微左右错位
              if (Math.abs(a.bx - b.bx) < 10 && iter === 0) {
                if (a.pt.lon < b.pt.lon) a.bx -= 10; else b.bx -= 10;
              }
            }
          }
        }
        labelItems.forEach((it) => {
          it.bx = Math.max(box.mx + 4, Math.min(box.mx + box.mw - it.tw - 4, it.bx));
          it.by = Math.max(minY, Math.min(maxY, it.by));
        });
      }

      // 紧凑模式下只展示选中/悬停/前 6 地区标签，保证小视口同样清爽
      const showCompactLimit = shellEl.classList.contains("stage-compact");
      const topCodes = showCompactLimit
        ? new Set(litRegions.slice().sort((x, y) => y.r.pass - x.r.pass).slice(0, 6).map((x) => x.r.code))
        : null;

      labelItems.forEach(({ r, pt, tag, tw, th, bx, by }) => {
        const isHi = currentRegion === r.code || hoveredRegion === r.code;
        ctx.save();
        ctx.fillStyle = C.passBright;
        ctx.shadowColor = C.pass;
        ctx.shadowBlur = isHi ? 16 : 10;
        ctx.beginPath(); ctx.arc(pt.x, pt.y, isHi ? 4.8 : 3.6, 0, Math.PI * 2); ctx.fill();
        ctx.shadowBlur = 0;

        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath(); ctx.arc(pt.x, pt.y, 1.4, 0, Math.PI * 2); ctx.fill();

        const shouldDrawLabel = !topCodes || topCodes.has(r.code) || isHi;
        if (shouldDrawLabel) {
          // 若标签发生明显避让偏移，绘制一条极细引导线连回真实坐标点
          const anchorX = bx > pt.x ? bx : bx + tw;
          const anchorY = by + th * 0.5;
          const dist = Math.hypot(anchorX - pt.x, anchorY - pt.y);
          if (dist > 11) {
            ctx.strokeStyle = isHi ? C.passBright : (dark ? "rgba(52,211,153,0.42)" : "rgba(5,150,105,0.45)");
            ctx.lineWidth = 0.85;
            ctx.beginPath(); ctx.moveTo(pt.x, pt.y); ctx.lineTo(anchorX, anchorY); ctx.stroke();
          }

          ctx.fillStyle = C.labelBg;
          ctx.strokeStyle = isHi ? C.passBright : C.labelBorder;
          ctx.lineWidth = isHi ? 1.2 : 1;
          ctx.beginPath();
          drawRoundRect(bx, by, tw, th, 5);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = C.passBright;
          ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
          ctx.textBaseline = "middle";
          ctx.fillText(tag, bx + 5, by + th * 0.5 + 0.5);
        }
        ctx.restore();
      });

      // 10.5 双向联动聚光弧线（悬停/选中下方表格行时，在地图上即时高亮该节点航线）
      const focusRow = hoveredRow || selectedRow;
      if (focusRow) {
        const fGeo = resolveGeo(focusRow.node, focusRow.country);
        const fPt = project(fGeo.lon, fGeo.lat, box);
        const fCtrl = arcCtrl(originPt, fPt);
        const fCol = focusRow.passed ? C.passBright : C.fail;
        ctx.save();
        ctx.strokeStyle = fCol;
        ctx.shadowColor = fCol;
        ctx.shadowBlur = 12;
        ctx.lineWidth = 2.6;
        ctx.beginPath();
        ctx.moveTo(originPt.x, originPt.y);
        ctx.quadraticCurveTo(fCtrl.x, fCtrl.y, fPt.x, fPt.y);
        ctx.stroke();

        // 沿聚光弧线往返滑行的聚焦光点
        const tFocus = (now % 1150) / 1150;
        const head = quadPt(originPt, fCtrl, fPt, tFocus);
        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath(); ctx.arc(head.x, head.y, 3.0, 0, Math.PI * 2); ctx.fill();

        // 目标点双层聚焦准星
        const ringR = 7.5 + Math.sin(now * 0.008) * 1.8;
        ctx.shadowBlur = 0;
        ctx.strokeStyle = fCol;
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, ringR, 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = fCol;
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, 4.2, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath(); ctx.arc(fPt.x, fPt.y, 1.6, 0, Math.PI * 2); ctx.fill();

        // 简洁聚焦气泡（国家 · 延迟）
        const fText = `${fGeo.zh} · ${focusRow.delay ? focusRow.delay + "ms" : "-"}`;
        ctx.font = "600 10px 'Inter', 'Microsoft YaHei UI', sans-serif";
        const fw = ctx.measureText(fText).width + 14;
        const fx = Math.max(box.mx + 6, Math.min(box.mx + box.mw - fw - 6, fPt.x - fw * 0.5));
        const fy = Math.max(box.my + 4, fPt.y - 30);
        ctx.fillStyle = C.labelBg;
        ctx.strokeStyle = fCol;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        drawRoundRect(fx, fy, fw, 19, 6);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = fCol;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(fText, fx + fw * 0.5, fy + 10);
        ctx.restore();
      }

      // 11. 本机中枢信标（呼吸雷达环）
      ctx.save();
      const pulse = (now % 2000) / 2000;
      const originC = currentStagePhase === "delay" ? C.delayBright : C.origin;
      ctx.strokeStyle = originC;
      ctx.globalAlpha = (1 - pulse) * (isScanning ? 0.72 : 0.35);
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, Math.max(1, 5 + pulse * (isScanning ? 26 : 15)), 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = originC;
      ctx.shadowColor = originC;
      ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, 4.2, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#FFFFFF";
      ctx.beginPath(); ctx.arc(originPt.x, originPt.y, 1.6, 0, Math.PI * 2); ctx.fill();
      ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
      ctx.fillStyle = originC;
      ctx.textAlign = "center";
      ctx.fillText("LOCAL", originPt.x, originPt.y + 15);
      ctx.restore();

      // 12. 漂浮判定徽章
      floaters = floaters.filter((fl) => {
        if (now < fl.born) return true;
        const p = (now - fl.born) / 980;
        if (p >= 1) return false;
        const ease = 1 - Math.pow(1 - p, 2);
        const fpt = project(fl.lon, fl.lat, box);
        ctx.save();
        ctx.globalAlpha = Math.max(0, 1 - p);
        ctx.fillStyle = fl.color;
        ctx.font = "700 10.5px 'Inter', 'Microsoft YaHei UI', sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(fl.text, fpt.x, fpt.y - 10 + fl.dy * ease);
        ctx.restore();
        return true;
      });
    } catch (err) {
      // 保护动画主循环永不中断
    } finally {
      requestAnimationFrame(renderFrame);
    }
  }
  requestAnimationFrame(renderFrame);

  function recordRegion(geo, row) {
    let st = regionStats.get(geo.code);
    if (!st) {
      st = { code: geo.code, lon: geo.lon, lat: geo.lat, zh: geo.zh, pass: 0, fail: 0, bestDelay: 99999, lastPassAt: 0 };
      regionStats.set(geo.code, st);
    }
    if (row.passed) {
      st.pass += 1;
      const d = Number(row.delay) || 99999;
      if (d > 0 && d < st.bestDelay) st.bestDelay = d;
      st.lastPassAt = performance.now();
    } else {
      st.fail += 1;
    }
  }

  function connectSSE() {
    const es = new EventSource("/api/events");
    es.onmessage = (ev) => {
      let msg; try { msg = JSON.parse(ev.data); } catch { return; }
      const { type, data } = msg;
      if (type === "clients") {
        clients = data.clients || [];
        selectedClientId = data.selected_client_id || "auto";
        activeClient = data.active_client || null;
        renderClients();
        loadSubs();
      } else if (type === "retry_start") {
        setScanningUI(true, "scanning");
        currentStagePhase = "scanning";
        updateTimeoutBtn();
      } else if (type === "scan_start") {
        setScanningUI(true, "scanning");
        currentStagePhase = "delay";
        allRows = [];
        currentRegion = "";
        hoveredRow = null;
        closeDetailDrawer();
        regionStats.clear();
        activeSlotMap.clear();
        delayProbeMap.clear();
        activeArcs = [];
        comets = [];
        ripples = [];
        sparks = [];
        floaters = [];
        renderActiveProbes();
        renderRegionChips();
        rebuildTable();
        updateKPIs({ total: 0, done: 0, passed: 0, failed: 0 });
      } else if (type === "delay_start") {
        currentStagePhase = "delay";
        const nodes = data.nodes || [];
        const now = performance.now();
        // 最多同时展示 14 条不同区域/散开的测速弧线，保证画面清晰且富有层次
        const sample = nodes.slice(0, 14);
        sample.forEach((n, idx) => {
          const baseGeo = resolveGeo(n, "");
          const sGeo = spreadGeoForNode(baseGeo, n);
          delayProbeMap.set(n, { node: n, geo: baseGeo, spreadGeo: sGeo, startedAt: now });
          activeArcs.push({
            key: `d:${n}`, slot: -1, geo: sGeo, state: "delay",
            born: now + idx * 35, endAt: null, node: n,
          });
          if (idx < 8) spawnComet(sGeo, "#FBBF24", 1.25, 2.4);
        });
        renderActiveProbes();
        if (data.total) {
          $("kpiTotal").textContent = String(data.total);
          $("progressText").textContent = `测速 0 / ${data.total}`;
        }
      } else if (type === "delay_results") {
        const items = data.items || [];
        const now = performance.now();
        const maxVisual = Math.min(items.length, 16);
        for (let i = 0; i < items.length; i++) {
          const it = items[i];
          delayProbeMap.delete(it.node);
          activeArcs = activeArcs.filter((a) => a.key !== `d:${it.node}`);
          if (i < maxVisual) {
            const baseGeo = resolveGeo(it.node, "");
            const sGeo = spreadGeoForNode(baseGeo, it.node);
            const stagger = i * 28;
            if (it.ok) {
              activeArcs.push({ key: "", slot: -1, geo: sGeo, state: "delay_ok", born: now + stagger, endAt: now + stagger + 720, node: it.node });
              if (i < 6) spawnComet(sGeo, "#FBBF24", 1.4, 2.5);
              ripples.push({ lon: sGeo.lon, lat: sGeo.lat, color: "#F59E0B", born: now + stagger, dur: 620, maxR: 20 });
              if (i < 5) floaters.push({ lon: sGeo.lon, lat: sGeo.lat, dy: -16, text: `${it.delay}ms`, color: "#FBBF24", born: now + stagger });
            } else {
              activeArcs.push({ key: "", slot: -1, geo: sGeo, state: "delay_fail", born: now + stagger, endAt: now + stagger + 520, node: it.node });
              if (i < 4) ripples.push({ lon: sGeo.lon, lat: sGeo.lat, color: "#F43F5E", born: now + stagger, dur: 480, maxR: 13 });
            }
          }
        }
        renderActiveProbes();
        const dTot = Number(data.total || 0);
        const dDone = Number(data.done || 0);
        const dOk = Number(data.ok || 0);
        if (dTot > 0) {
          $("kpiTotal").textContent = String(dTot);
          $("progressText").textContent = `测速 ${dDone} / ${dTot} · 可用 ${dOk}`;
          $("progressFill").style.width = `${Math.min(100, Math.round((dDone / dTot) * 100))}%`;
        }
      } else if (type === "scan_ready") {
        currentStagePhase = "scanning";
        delayProbeMap.clear();
        activeArcs = activeArcs.filter((a) => a.state !== "delay");
        renderActiveProbes();
        updateKPIs({ total: data.total, done: 0, passed: 0, failed: 0 });
      } else if (type === "status") {
        statusMsg.textContent = data.text || "";
        if (data.phase === "error") {
          currentStagePhase = "idle";
          delayProbeMap.clear();
          activeSlotMap.clear();
          activeArcs = activeArcs.filter((a) => a.state !== "delay" && a.state !== "testing");
          renderActiveProbes();
          setScanningUI(false, "error");
        }
      } else if (type === "slot_start") {
        currentStagePhase = "scanning";
        const baseGeo = resolveGeo(data.node, "");
        const sGeo = spreadGeoForNode(baseGeo, data.node);
        const now = performance.now();
        activeSlotMap.set(data.slot, { node: data.node, delay: data.delay, geo: baseGeo, spreadGeo: sGeo, startedAt: now });
        renderActiveProbes();
        activeArcs = activeArcs.filter((a) => !(a.slot === data.slot && a.state === "testing"));
        activeArcs.push({ key: "", slot: data.slot, geo: sGeo, state: "testing", born: now, endAt: null, node: data.node });
        spawnComet(sGeo, "#38BDF8", 1.25, 2.8);
      } else if (type === "slot_result") {
        const r = data.row;
        const geo = resolveGeo(r.node, r.country);
        const sGeo = spreadGeoForNode(geo, r.node);
        activeSlotMap.delete(data.slot);
        renderActiveProbes();
        activeArcs = activeArcs.filter((a) => !(a.slot === data.slot && a.state === "testing"));

        const now = performance.now();

        recordRegion(geo, r);
        renderRegionChips();

        if (r.passed) {
          activeArcs.push({ key: "", slot: data.slot, geo, state: "pass", born: now, endAt: now + 1450, node: r.node });
          spawnComet(geo, "#34D399", 1.48, 3.0);
          ripples.push({ lon: geo.lon, lat: geo.lat, color: "#10B981", born: now, dur: 820, maxR: 28 });
          ripples.push({ lon: geo.lon, lat: geo.lat, color: "#34D399", born: now + 120, dur: 920, maxR: 42 });
          spawnSparks(geo.lon, geo.lat, "#34D399", 8);
          floaters.push({ lon: geo.lon, lat: geo.lat, dy: -20, text: `✓ ${geo.code}`, color: "#34D399", born: now });
          pulseMetric("kpiPass", "glow-pass");
        } else {
          activeArcs.push({ key: "", slot: data.slot, geo: sGeo, state: "fail", born: now, endAt: now + 950, node: r.node });
          ripples.push({ lon: sGeo.lon, lat: sGeo.lat, color: "#F43F5E", born: now, dur: 600, maxR: 18 });
          floaters.push({ lon: sGeo.lon, lat: sGeo.lat, dy: -12, text: "×", color: "#FB7185", born: now });
          pulseMetric("kpiFail", "glow-fail");
        }
        if (data.retest) {
          const idx = allRows.findIndex((x) => x.sub === r.sub && x.node === r.node);
          if (idx >= 0) allRows[idx] = r; else allRows.push(r);
          // 重算地图区域统计
          regionStats.clear();
          for (const item of allRows) recordRegion(resolveGeo(item.node, item.country), item);
          renderRegionChips();
          rebuildTable();
          if (selectedRow && selectedRow.sub === r.sub && selectedRow.node === r.node) {
            openDetailDrawer(r);
          }
        } else {
          appendRow(r);
        }
        updateKPIs(data.counts);
        updateTimeoutBtn();
      } else if (type === "scan_done") {
        currentStagePhase = data.phase || "done";
        if (data.diff) lastDiff = data.diff;
        delayProbeMap.clear();
        activeSlotMap.clear();
        activeArcs = activeArcs.filter((a) => a.state !== "delay" && a.state !== "testing");
        renderActiveProbes();
        setScanningUI(false, data.phase || "done");
        updateTimeoutBtn();
        if (data.phase === "done" && (data.passed || 0) > 0 && !data.import_result && data.output_yaml) {
          openImportPromptModal(data);
        }
      }
    };
    es.onerror = () => { es.close(); setTimeout(connectSSE, 1500); };
  }

  async function bootstrap() {
    const res = await fetch("/api/state");
    const st = await res.json();
    clients = st.clients || [];
    selectedClientId = st.selected_client_id || "auto";
    activeClient = st.active_client || null;
    lastDiff = st.diff || null;
    renderClients();
    statusMsg.textContent = st.status_text || "就绪";
    updateKPIs({ total: st.total || 0, done: st.done || 0, passed: st.passed || 0, failed: st.failed || 0 });
    allRows = st.results || [];
    regionStats.clear();
    for (const r of allRows) {
      recordRegion(resolveGeo(r.node, r.country), r);
    }
    renderRegionChips();
    rebuildTable();
    setScanningUI(Boolean(st.running), st.phase || "idle");
    updateTimeoutBtn();
    loadSubs();
    connectSSE();
  }
  bootstrap();

  // v4.5: 地图起点城市选择
  const originSelect = $("originSelect");
  originSelect.value = savedOriginKey;
  originSelect.addEventListener("change", () => {
    const k = originSelect.value;
    if (!ORIGIN_PRESETS[k]) return;
    savedOriginKey = k;
    ORIGIN_GEO = { lon: ORIGIN_PRESETS[k].lon, lat: ORIGIN_PRESETS[k].lat };
    localStorage.setItem("pureip_origin_v4", k);
    showToast(`地图起点已切换为：${ORIGIN_PRESETS[k].label}`);
  });

  // v4.6: 参数快捷预设 + 批量复制/CSV导出菜单
  const PRESETS = {
    fast:     { mode: "strict",   risk: "0.005", delay: "1500", label: "极速严选" },
    balanced: { mode: "standard", risk: "0.01",  delay: "5000", label: "日常均衡" },
    wide:     { mode: "standard", risk: "0.05",  delay: "8000", label: "宽松全扫" },
  };
  document.querySelectorAll(".preset-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = PRESETS[btn.dataset.preset];
      if (!p) return;
      scanMode = p.mode;
      document.querySelectorAll("#modeSeg .seg-opt").forEach((b) => b.classList.toggle("active", b.dataset.mode === p.mode));
      $("riskInput").value = p.risk;
      $("delayInput").value = p.delay;
      updateCfgSummary();
      showToast(`已应用「${p.label}」预设`);
    });
  });

  const exportPop = $("exportPop");
  $("exportBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    clientPop.classList.remove("open");
    cfgPop.classList.remove("open");
    exportPop.classList.toggle("open");
  });
  document.addEventListener("click", (e) => {
    if (!exportPop.contains(e.target) && e.target !== $("exportBtn")) exportPop.classList.remove("open");
  });

  $("expCopyPureNames").addEventListener("click", () => {
    exportPop.classList.remove("open");
    const list = allRows.filter((r) => r.passed).slice().sort((a, b) => (Number(a.delay) || 99999) - (Number(b.delay) || 99999));
    if (!list.length) { showToast("暂无纯净通过的节点"); return; }
    const txt = list.map((r) => r.node).join("\n");
    navigator.clipboard?.writeText(txt).then(() => showToast(`已复制 ${list.length} 个纯净节点名`)).catch(() => {});
  });
  $("expCopyFiltered").addEventListener("click", () => {
    exportPop.classList.remove("open");
    const list = allRows.filter(rowMatches);
    if (!list.length) { showToast("当前列表为空"); return; }
    const lines = ["判定\t节点\t延迟(ms)\t出口IP\t地区\t风控分\t说明"];
    list.forEach((r) => lines.push([r.passed ? "纯净" : "淘汰", r.node, r.delay, r.ip, r.country, r.risk, r.reason].join("\t")));
    navigator.clipboard?.writeText(lines.join("\n")).then(() => showToast(`已复制 ${list.length} 条记录`)).catch(() => {});
  });
  $("expDownloadCsv").addEventListener("click", () => {
    exportPop.classList.remove("open");
    const list = allRows.filter(rowMatches);
    if (!list.length) { showToast("当前列表为空"); return; }
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = [["判定", "订阅源", "节点名称", "延迟(ms)", "出口IP", "地区", "ISP/组织", "风险分", "说明"].map(q).join(",")];
    list.forEach((r) => {
      rows.push([r.passed ? "PASS" : "FAIL", r.sub, r.node, r.delay, r.ip, r.country, r.isp, r.risk, r.reason].map(q).join(","));
    });
    const blob = new Blob(["\uFEFF" + rows.join("\n")], { type: "text/csv;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `PureIP_Filtered_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    showToast(`已导出 ${list.length} 条筛选结果`);
  });

  // v4.7: 数据洞察分析面板（延迟直方图 / 地区纯净率 / 订阅源对比 / 风险分布）
  const analyticsModal = $("analyticsModal");
  function renderAnalytics() {
    const body = $("analyticsBody");
    if (!allRows.length) {
      body.innerHTML = `<div class="an-card full" style="color:var(--text-3);font-size:12px;">暂无实测数据 · 先运行一次筛选即可查看延迟与纯净度分析</div>`;
      return;
    }
    // 1. 延迟分布
    const bins = [
      { label: "< 100ms",  cnt: 0, col: "#10B981" },
      { label: "100–200",  cnt: 0, col: "#34D399" },
      { label: "200–400",  cnt: 0, col: "#F59E0B" },
      { label: "400ms+",   cnt: 0, col: "#F43F5E" },
    ];
    allRows.forEach((r) => {
      const d = Number(r.delay) || 0;
      if (d <= 0) bins[3].cnt++;
      else if (d < 100) bins[0].cnt++;
      else if (d < 200) bins[1].cnt++;
      else if (d < 400) bins[2].cnt++;
      else bins[3].cnt++;
    });
    const maxBin = Math.max(1, ...bins.map((b) => b.cnt));
    const latHtml = bins.map((b) => `
      <div class="bar-row">
        <span class="mono" style="color:var(--text-2);">${b.label}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${(b.cnt / maxBin) * 100}%;background:${b.col};"></div></div>
        <span class="bar-val tabular">${b.cnt} (${Math.round((b.cnt / allRows.length) * 100)}%)</span>
      </div>`).join("");

    // 2. 风险分分布
    const rBins = [
      { label: "极净 0.00", cnt: 0, col: "#10B981" },
      { label: "低危 ≤0.01", cnt: 0, col: "#38BDF8" },
      { label: "中危 ≤0.05", cnt: 0, col: "#F59E0B" },
      { label: "高危 / 超时", cnt: 0, col: "#F43F5E" },
    ];
    allRows.forEach((r) => {
      const rv = parseFloat(r.risk);
      if (!Number.isFinite(rv)) rBins[3].cnt++;
      else if (rv === 0) rBins[0].cnt++;
      else if (rv <= 0.01) rBins[1].cnt++;
      else if (rv <= 0.05) rBins[2].cnt++;
      else rBins[3].cnt++;
    });
    const maxR = Math.max(1, ...rBins.map((b) => b.cnt));
    const riskHtml = rBins.map((b) => `
      <div class="bar-row">
        <span style="color:var(--text-2);">${b.label}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${(b.cnt / maxR) * 100}%;background:${b.col};"></div></div>
        <span class="bar-val tabular">${b.cnt} (${Math.round((b.cnt / allRows.length) * 100)}%)</span>
      </div>`).join("");

    // 3. 地区纯净率 Top 8
    const byCC = new Map();
    allRows.forEach((r) => {
      const cc = (r.country && r.country !== "-") ? r.country.toUpperCase() : "未知";
      if (!byCC.has(cc)) byCC.set(cc, { cc, pass: 0, total: 0, bestDelay: 99999 });
      const st = byCC.get(cc);
      st.total++;
      if (r.passed) {
        st.pass++;
        const d = Number(r.delay) || 99999;
        if (d > 0 && d < st.bestDelay) st.bestDelay = d;
      }
    });
    const topCC = Array.from(byCC.values()).filter((x) => x.cc !== "未知").sort((a, b) => (b.pass - a.pass) || (a.bestDelay - b.bestDelay)).slice(0, 8);
    const ccHtml = topCC.length ? topCC.map((x) => {
      const rate = Math.round((x.pass / x.total) * 100);
      return `<div class="bar-row clickable" data-an-cc="${escapeHtml(x.cc)}" title="点击按 ${escapeHtml(x.cc)} 筛选">
        <span class="mono" style="font-weight:600;color:var(--text);">${escapeHtml(x.cc)}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${rate}%;background:${x.pass ? "#10B981" : "#F43F5E"};"></div></div>
        <span class="bar-val tabular">${x.pass}/${x.total} (${rate}%)</span>
      </div>`;
    }).join("") : `<div style="color:var(--text-3);font-size:11.5px;">暂无地区归属数据</div>`;

    // 4. 订阅源质量对比（含独立 IP 与 AI/流媒体解锁统计）
    const bySub = new Map();
    allRows.forEach((r) => {
      const nm = r.sub || "默认订阅";
      if (!bySub.has(nm)) bySub.set(nm, { name: nm, pass: 0, total: 0, delaySum: 0, delayCnt: 0, ips: new Set(), ai: 0, media: 0 });
      const st = bySub.get(nm);
      st.total++;
      if (r.passed) {
        st.pass++;
        if (r.ip && r.ip !== "-") st.ips.add(r.ip);
        const u = r.unlocks || {};
        if (u.chatgpt || u.claude || u.gemini) st.ai++;
        if (u.netflix === "full" || u.youtube) st.media++;
      }
      const d = Number(r.delay) || 0;
      if (d > 0) { st.delaySum += d; st.delayCnt++; }
    });
    const subRows = Array.from(bySub.values()).sort((a, b) => (b.pass / b.total) - (a.pass / a.total));
    const subTable = `<table class="sub-stat-table">
      <thead><tr><th>订阅源</th><th>纯净 / 总数</th><th>纯净率</th><th>独立 IP</th><th>平均延迟</th><th>AI / 流媒体</th></tr></thead>
      <tbody>${subRows.map((s) => {
        const rate = Math.round((s.pass / s.total) * 100);
        const avg = s.delayCnt ? `${Math.round(s.delaySum / s.delayCnt)}ms` : "-";
        return `<tr>
          <td style="max-width:190px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(s.name)}</td>
          <td class="mono">${s.pass} / ${s.total}</td>
          <td class="mono" style="color:${rate >= 40 ? "var(--pass-bright)" : rate > 0 ? "var(--warn)" : "var(--fail-bright)"};">${rate}%</td>
          <td class="mono">${s.ips.size}</td>
          <td class="mono">${avg}</td>
          <td class="mono" style="color:var(--accent);">${s.ai} / ${s.media}</td>
        </tr>`;
      }).join("")}</tbody>
    </table>`;

    // v5.8: 与上次扫描变化对比 (Diff)
    let diffHtml = `<div style="color:var(--text-3);font-size:11.5px;">连续完成 2 次扫描后将自动展示节点新增纯净、风控掉级与 IP 变更对比</div>`;
    if (lastDiff && lastDiff.has_prev) {
      const np = lastDiff.newly_passed_count ?? (lastDiff.newly_passed || []).length;
      const dg = lastDiff.degraded_count ?? (lastDiff.degraded || []).length;
      const ic = lastDiff.ip_changed_count ?? (lastDiff.ip_changed || []).length;
      const degradedRows = (lastDiff.degraded || []).slice(0, 6);
      const degTable = degradedRows.length ? `<table class="sub-stat-table"><thead><tr><th>风控掉级节点</th><th>原 IP → 现 IP</th><th>当前原因</th></tr></thead><tbody>${degradedRows.map((x) => `<tr><td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(x.node)}</td><td class="mono">${escapeHtml(x.prev_ip)} → ${escapeHtml(x.ip)}</td><td style="color:var(--fail-bright);">${escapeHtml(x.reason)}</td></tr>`).join("")}</tbody></table>` : `<div style="color:var(--pass-bright);font-size:11.5px;">本次无原纯净节点掉级 ✓</div>`;
      diffHtml = `<div class="diff-summary">
        <div class="diff-box"><div class="dk">新晋纯净</div><div class="dv mono" style="color:var(--pass-bright);">+${np}</div></div>
        <div class="diff-box"><div class="dk">风控掉级</div><div class="dv mono" style="color:${dg > 0 ? "var(--fail-bright)" : "var(--text-2)"};">-${dg}</div></div>
        <div class="diff-box"><div class="dk">落地 IP 变更</div><div class="dv mono" style="color:var(--accent);">${ic}</div></div>
      </div>${degTable}`;
    }

    // v5.6: 推荐主力节点 Top 5（纯净 + 唯一IP优先 + 低风险 + 低延迟）
    const seenBestIp = new Set();
    const topPicks = [];
    const candPure = allRows.filter((r) => r.passed).slice().sort((a, b) => {
      const ra = parseFloat(a.risk) || 0, rb = parseFloat(b.risk) || 0;
      const sa = (Number(a.delay) || 9999) + ra * 15000;
      const sb = (Number(b.delay) || 9999) + rb * 15000;
      return sa - sb;
    });
    for (const r of candPure) {
      if (r.ip && r.ip !== "-" && seenBestIp.has(r.ip)) continue;
      if (r.ip && r.ip !== "-") seenBestIp.add(r.ip);
      topPicks.push(r);
      if (topPicks.length >= 5) break;
    }
    const topPicksHtml = topPicks.length ? `<table class="sub-stat-table">
      <thead><tr><th>节点</th><th>地区</th><th>延迟</th><th>风险分</th></tr></thead>
      <tbody>${topPicks.map((r) => `
        <tr style="cursor:pointer;" data-pick-key="${escapeHtml(starId(r))}" title="点击定位详情并在地图高亮">
          <td style="max-width:290px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(r.node)}</td>
          <td class="mono">${escapeHtml(r.country)}</td>
          <td class="mono lat-good">${escapeHtml(r.delay)}ms</td>
          <td class="mono">${escapeHtml(r.risk)}</td>
        </tr>`).join("")}</tbody>
    </table>` : `<div style="color:var(--text-3);font-size:11.5px;">暂无纯净通过节点</div>`;

    // v5.2: 历史扫描趋势
    const histHtml = scanHistory.length ? `<table class="sub-stat-table">
      <thead><tr><th>时间</th><th>纯净 / 总数</th><th>唯一 IP</th><th>最低 / 均值延迟</th></tr></thead>
      <tbody>${scanHistory.slice().reverse().slice(0, 6).map((h) => `
        <tr>
          <td class="mono" style="color:var(--text-2);">${escapeHtml(h.saved_at)}</td>
          <td class="mono" style="color:var(--pass-bright);">${h.passed} / ${h.total}</td>
          <td class="mono">${h.unique_ips ?? "-"}</td>
          <td class="mono">${h.best_delay ? h.best_delay + "ms" : "-"} / ${h.avg_delay ? h.avg_delay + "ms" : "-"}</td>
        </tr>`).join("")}</tbody>
    </table>` : `<div style="color:var(--text-3);font-size:11.5px;">完成首次扫描后将自动记录历史趋势</div>`;

    body.innerHTML = `
      <div class="an-card"><div class="an-title"><span>延迟分布直方图</span><span class="mono">${allRows.length} 节点</span></div>${latHtml}</div>
      <div class="an-card"><div class="an-title"><span>风控评分分布</span><span class="mono">${allRows.filter((r) => r.passed).length} 纯净</span></div>${riskHtml}</div>
      <div class="an-card full"><div class="an-title"><span>推荐主力节点 Top 5（低风险 · 低延迟 · 唯一 IP）</span><span style="font-weight:400;color:var(--text-3);">点击直达详情与地图</span></div>${topPicksHtml}</div>
      <div class="an-card full"><div class="an-title"><span>地区纯净率排行 Top 8</span><span style="font-weight:400;color:var(--text-3);">点击条形直接筛选表格</span></div>${ccHtml}</div>
      <div class="an-card full"><div class="an-title"><span>与上次扫描变化对比 (Diff)</span></div>${diffHtml}</div>
      <div class="an-card full"><div class="an-title"><span>订阅源质量排行</span></div>${subTable}</div>
      <div class="an-card full"><div class="an-title"><span>历史扫描趋势（最近 6 次）</span></div>${histHtml}</div>`;
  }

  $("analyticsBtn").addEventListener("click", () => {
    renderAnalytics();
    analyticsModal.classList.add("open");
  });
  $("analyticsCloseBtn").addEventListener("click", () => analyticsModal.classList.remove("open"));
  analyticsModal.addEventListener("click", (e) => {
    if (e.target === analyticsModal) analyticsModal.classList.remove("open");
    const row = e.target.closest("[data-an-cc]");
    if (row) {
      analyticsModal.classList.remove("open");
      toggleRegionFilter(row.dataset.anCc);
    }
  });

  // v4.8: 键盘快捷键体系
  const kbdModal = $("kbdModal");
  $("kbdHelpBtn").addEventListener("click", () => kbdModal.classList.add("open"));
  $("kbdCloseBtn").addEventListener("click", () => kbdModal.classList.remove("open"));
  kbdModal.addEventListener("click", (e) => { if (e.target === kbdModal) kbdModal.classList.remove("open"); });

  document.addEventListener("keydown", (e) => {
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const typing = tag === "input" || tag === "textarea" || tag === "select";

    if (e.key === "Escape") {
      if (kbdModal.classList.contains("open")) { kbdModal.classList.remove("open"); return; }
      if (analyticsModal.classList.contains("open")) { analyticsModal.classList.remove("open"); return; }
      if (exportPop.classList.contains("open")) { exportPop.classList.remove("open"); return; }
      if ($("settingsModal").classList.contains("open")) { $("settingsModal").classList.remove("open"); return; }
      if ($("scheduleModal").classList.contains("open")) { $("scheduleModal").classList.remove("open"); return; }
      if (detailDrawer.classList.contains("open")) { closeDetailDrawer(); return; }
      if (typing && document.activeElement === $("searchInput")) {
        $("searchInput").value = "";
        searchQuery = "";
        rebuildTable();
        $("searchInput").blur();
      }
      return;
    }

    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "/") {
      e.preventDefault();
      $("searchInput").focus();
    } else if (e.key === "?") {
      kbdModal.classList.toggle("open");
    } else if (e.key.toLowerCase() === "s") {
      scanBtn.click();
    } else if (e.key.toLowerCase() === "m") {
      stageToggleBtn.click();
    } else if (e.key.toLowerCase() === "t") {
      $("themeBtn").click();
    } else if (e.key.toLowerCase() === "a") {
      if (analyticsModal.classList.contains("open")) analyticsModal.classList.remove("open");
      else { renderAnalytics(); analyticsModal.classList.add("open"); }
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const trs = Array.from(tbody.querySelectorAll("tr"));
      if (!trs.length) return;
      e.preventDefault();
      const curIdx = trs.findIndex((tr) => tr.classList.contains("row-selected"));
      const nextIdx = e.key === "ArrowDown"
        ? (curIdx < 0 ? 0 : Math.min(trs.length - 1, curIdx + 1))
        : (curIdx <= 0 ? 0 : curIdx - 1);
      const targetTr = trs[nextIdx];
      if (targetTr && targetTr._rowObj) {
        openDetailDrawer(targetTr._rowObj);
        targetTr.scrollIntoView({ block: "nearest" });
      }
    }
  });

  // v5.1/v5.3/v5.4/v5.5/v5.6: 批量选择、去重唯一IP、收藏导出、健康自检、历史趋势
  $("selectAllChk").addEventListener("change", (e) => {
    const checked = e.target.checked;
    tbody.querySelectorAll("input.row-chk").forEach((cb) => {
      cb.checked = checked;
      if (checked) selectedKeys.add(cb.dataset.chk);
      else selectedKeys.delete(cb.dataset.chk);
    });
    updateBatchBar();
  });
  $("batchClear").addEventListener("click", () => {
    selectedKeys.clear();
    $("selectAllChk").checked = false;
    tbody.querySelectorAll("input.row-chk").forEach((cb) => (cb.checked = false));
    updateBatchBar();
  });
  $("batchCopyNames").addEventListener("click", () => {
    const rows = allRows.filter((r) => selectedKeys.has(starId(r)));
    if (!rows.length) return;
    navigator.clipboard?.writeText(rows.map((r) => r.node).join("\n")).then(() => showToast(`已复制 ${rows.length} 个节点名`)).catch(() => {});
  });
  $("batchCopyIps").addEventListener("click", () => {
    const ips = Array.from(new Set(allRows.filter((r) => selectedKeys.has(starId(r)) && r.ip && r.ip !== "-").map((r) => r.ip)));
    if (!ips.length) { showToast("所选节点无有效出口 IP"); return; }
    navigator.clipboard?.writeText(ips.join("\n")).then(() => showToast(`已复制 ${ips.length} 个出口 IP`)).catch(() => {});
  });
  $("batchRetest").addEventListener("click", async () => {
    if (isScanning) { showToast("当前有任务正在运行"); return; }
    const targets = allRows.filter((r) => selectedKeys.has(starId(r))).map((r) => ({ sub: r.sub, node: r.node }));
    if (!targets.length) return;
    const res = await fetch("/api/scan/retry-timeouts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        targets,
        mode: scanMode,
        workers: Math.min(targets.length, parseInt($("workersInput").value || "8", 10)),
        max_risk: parseFloat($("riskInput").value || "0.01"),
        max_delay: parseInt($("delayInput").value || "5000", 10),
        auto_import: $("autoImportChk").checked,
      }),
    });
    const j = await res.json();
    if (!j.ok) showToast(j.error || "无法批量复测");
    else showToast(`已启动 ${targets.length} 个节点批量复测`);
  });

  $("uniqueIpBtn").addEventListener("click", () => {
    uniqueIpOnly = !uniqueIpOnly;
    $("uniqueIpBtn").classList.toggle("active", uniqueIpOnly);
    rebuildTable();
    showToast(uniqueIpOnly ? "已开启：同出口 IP 仅保留最低延迟" : "已关闭：显示全部节点");
  });

  $("expCopyStarred").addEventListener("click", () => {
    exportPop.classList.remove("open");
    const list = allRows.filter((r) => starredKeys.has(starId(r)));
    if (!list.length) { showToast("暂无收藏节点"); return; }
    navigator.clipboard?.writeText(list.map((r) => r.node).join("\n")).then(() => showToast(`已复制 ${list.length} 个收藏节点名`)).catch(() => {});
  });

  analyticsModal.addEventListener("click", (e) => {
    const pk = e.target.closest("[data-pick-key]");
    if (!pk) return;
    const r = allRows.find((x) => starId(x) === pk.dataset.pickKey);
    if (r) {
      analyticsModal.classList.remove("open");
      openDetailDrawer(r);
    }
  });

  async function refreshHealth() {
    try {
      const res = await fetch("/api/health");
      const j = await res.json();
      const h = j && j.health;
      if (!h) return;
      const el = $("healthStrip");
      el.innerHTML = [
        `<span><span class="hl-dot ${h.client_ok ? "ok" : "bad"}"></span>客户端目录</span>`,
        `<span><span class="hl-dot ${h.mihomo_ok ? "ok" : "bad"}"></span>Mihomo 内核</span>`,
        `<span><span class="hl-dot ${h.endpoints_ok ? "ok" : "bad"}"></span>检测接口</span>`,
        `<span class="mono" style="color:var(--text-3);">${h.subs_count} 订阅</span>`,
      ].join("");
    } catch {}
  }

  async function refreshHistory() {
    try {
      const res = await fetch("/api/history");
      const j = await res.json();
      scanHistory = (j && Array.isArray(j.history)) ? j.history : [];
    } catch {}
  }

  $("clientBtn").addEventListener("click", refreshHealth);
  $("analyticsBtn").addEventListener("click", refreshHistory);
  refreshHealth();
  refreshHistory();

  const clearCacheBtn = $("clearCacheBtn");
  if (clearCacheBtn) {
    clearCacheBtn.addEventListener("click", async () => {
      try {
        const res = await fetch("/api/cache/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const j = await res.json();
        if (j.ok) showToast("已清空出口 IP 纯净度缓存");
      } catch {}
    });
  }
  // 筛选完成：是否立即导入确认弹窗逻辑
  const importPromptModal = $("importPromptModal");
  let lastOutputYamlPath = "";
  function getParentDir(filePath) {
    if (!filePath) return "";
    const idx = Math.max(filePath.lastIndexOf("\\"), filePath.lastIndexOf("/"));
    return idx >= 0 ? filePath.slice(0, idx) : filePath;
  }
  function openImportPromptModal(data) {
    if (!importPromptModal) return;
    lastOutputYamlPath = data.output_yaml || "";
    const passed = data.passed || 0;
    const total = data.total || 0;
    const summaryEl = $("importPromptSummary");
    const pathEl = $("importPromptPath");
    if (summaryEl) {
      summaryEl.textContent = `本次筛选共通过 ${passed} / ${total} 个纯净节点，配置文件已生成，是否立即导入当前客户端？`;
    }
    if (pathEl) {
      pathEl.textContent = lastOutputYamlPath;
    }
    importPromptModal.classList.add("open");
  }
  if ($("importPromptSkipBtn")) {
    $("importPromptSkipBtn").addEventListener("click", () => {
      importPromptModal.classList.remove("open");
      const dir = getParentDir(lastOutputYamlPath);
      const msg = dir ? `未立即导入 · 已保存在目录：${dir}` : "未立即导入 · 已保存配置文件";
      statusMsg.textContent = msg;
      showToast(msg);
    });
  }
  if ($("importPromptOpenDirBtn")) {
    $("importPromptOpenDirBtn").addEventListener("click", () => {
      fetch("/api/open-folder", { method: "POST" }).catch(() => {});
    });
  }
  if ($("importPromptConfirmBtn")) {
    $("importPromptConfirmBtn").addEventListener("click", async () => {
      const btn = $("importPromptConfirmBtn");
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "导入中...";
      try {
        const res = await fetch("/api/import/now", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        const j = await res.json();
        if (j.ok && j.import_result) {
          const m = j.import_result.message || "已导入到当前客户端";
          statusMsg.textContent = m;
          showToast(m);
          importPromptModal.classList.remove("open");
        } else {
          showToast(j.error || "导入失败，请检查客户端路径");
        }
      } catch {
        showToast("导入请求失败，请重试");
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  }

  fetch("/api/heartbeat", { method: "POST" }).catch(() => {});
  setInterval(() => fetch("/api/heartbeat", { method: "POST" }).catch(() => {}), 3000);
  window.addEventListener("beforeunload", () => { try { navigator.sendBeacon("/api/bye?token=" + encodeURIComponent(window.__STUDIO_TOKEN__ || ""), ""); } catch {} });
})();
</script>
</body>
</html>
"""

# =============================================================================
# 4. 本地 HTTP + SSE 服务与桌面原生窗体启动器
# =============================================================================

CONTROLLER = StudioController()
SHUTDOWN_EVENT = threading.Event()


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, obj, code=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _check_auth(self, parsed) -> bool:
        token = self.headers.get("X-Studio-Token", "")
        if not token:
            qs = urllib.parse.parse_qs(parsed.query)
            token = (qs.get("token") or [""])[0]
        if not secrets.compare_digest(token, STUDIO_TOKEN):
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if 0 < length <= 1048576:
                    self.rfile.read(length)
            except Exception:
                pass
            self._send_json({"ok": False, "error": "forbidden"}, code=403)
            return False
        return True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            CONTROLLER.last_heartbeat = time.time()
            raw = render_studio_index((BUNDLE_DIR, APP_DIR), STUDIO_TOKEN, STUDIO_HTML)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return

        if parsed.path.startswith("/static/"): 
            rel = parsed.path[len("/static/"):]
            raw, ctype = load_web_asset((BUNDLE_DIR, APP_DIR), rel)
            if raw is not None:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_error(404)
            return

        if parsed.path == "/api/state":
            with CONTROLLER.lock:
                st = dict(CONTROLLER.state)
                st["running"] = CONTROLLER.running
                st["clients"] = CONTROLLER.clients
                st["selected_client_id"] = CONTROLLER.selected_client_id
            self._send_json(st)
            return

        if parsed.path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = CONTROLLER.subscribe()
            try:
                while not SHUTDOWN_EVENT.is_set():
                    try:
                        payload = q.get(timeout=15.0)
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                CONTROLLER.unsubscribe(q)
            return

        if parsed.path == "/api/subs":
            self._send_json({"ok": True, "subs": CONTROLLER.list_active_subs()})
            return

        if parsed.path == "/api/history":
            self._send_json({"ok": True, "history": CONTROLLER.load_history()})
            return

        if parsed.path == "/api/health":
            with CONTROLLER.lock:
                cur_rows = list(CONTROLLER.state.get("results", []))
            self._send_json({
                "ok": True,
                "health": CONTROLLER.get_health_info(),
                "sub_health": scanner.evaluate_subscription_health(cur_rows),
            })
            return

        if parsed.path == "/api/presets":
            self._send_json({"ok": True, "presets": scanner.list_rule_presets()})
            return

        if parsed.path == "/api/settings":
            dummy = argparse.Namespace(purity_api="", fallback_api="", delay_url="")
            p_api, f_api, d_url, _ = scanner.load_endpoints(APP_DIR, dummy)
            self._send_json({
                "ok": True,
                "endpoints": {"primary_api": p_api, "fallback_api": f_api, "delay_url": d_url},
                "settings": scanner.load_studio_settings(APP_DIR),
            })
            return

        if parsed.path == "/api/schedule/status":
            sio = io.StringIO()
            try:
                with contextlib.redirect_stdout(sio):
                    scanner.show_windows_schedule_status(APP_DIR)
            except Exception as e:
                sio.write(f"读取失败：{e}")
            self._send_json({"ok": True, "output": sio.getvalue().strip()})
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if not self._check_auth(parsed):
            return
        body = self._read_json()

        if parsed.path == "/api/stars/sync":
            stars = [str(x).strip() for x in (body.get("starred_nodes") or []) if str(x).strip()]
            saved = scanner.save_studio_settings(APP_DIR, {"starred_nodes": stars})
            self._send_json({"ok": True, "starred_nodes": saved.get("starred_nodes", [])})
            return

        if parsed.path == "/api/settings/save":
            try:
                ep = body.get("endpoints") or {}
                st = body.get("settings") or {}
                saved_ep = scanner.save_endpoints(
                    APP_DIR,
                    ep.get("primary_api", ""),
                    ep.get("fallback_api", ""),
                    ep.get("delay_url", ""),
                )
                saved_st = scanner.save_studio_settings(APP_DIR, st)
                self._send_json({"ok": True, "endpoints": saved_ep, "settings": saved_st})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)})
            return

        if parsed.path == "/api/notify/test":
            cfg = scanner.load_studio_settings(APP_DIR)
            if "toast_notify" in body:
                cfg["toast_notify"] = bool(body.get("toast_notify"))
            if "webhook_url" in body:
                cfg["webhook_url"] = str(body.get("webhook_url") or "").strip()
            res = scanner.send_scan_notification(
                "PureIP Studio 测试通知",
                "通知通道配置正常，后续扫描完成或触发低节点告警时将自动推送。",
                settings=cfg,
                is_alert=False,
            )
            self._send_json({"ok": True, "result": res})
            return

        if parsed.path == "/api/cache/clear":
            CONTROLLER.ip_cache.clear()
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/heartbeat":
            CONTROLLER.last_heartbeat = time.time()
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/bye":
            bye_ts = time.time()
            self._send_json({"ok": True})
            def _delayed_check():
                time.sleep(6.0)
                if CONTROLLER.last_heartbeat < bye_ts:
                    SHUTDOWN_EVENT.set()
            threading.Thread(target=_delayed_check, daemon=True).start()
            return

        if parsed.path == "/api/clients/refresh":
            CONTROLLER.refresh_clients(body.get("custom_dir"))
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/clients/select":
            CONTROLLER.select_client(body.get("client_id", "auto"))
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/scan/start":
            ok, msg = CONTROLLER.start_scan(body)
            self._send_json({"ok": ok, "error": "" if ok else msg})
            return

        if parsed.path == "/api/scan/stop":
            CONTROLLER.stop_scan()
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/scan/retry-timeouts":
            targets = body.get("targets") or []
            if not targets:
                with CONTROLLER.lock:
                    targets = [
                        {"sub": r.get("sub", ""), "node": r.get("node", "")}
                        for r in CONTROLLER.state.get("results", [])
                        if not r.get("passed") and ("超时" in str(r.get("reason", "")) or "切换失败" in str(r.get("reason", "")))
                    ]
            ok, msg = CONTROLLER.start_retry_scan(targets, body)
            self._send_json({"ok": ok, "error": "" if ok else msg, "count": len(targets)})
            return

        if parsed.path == "/api/scan/retest-node":
            sub = body.get("sub", "")
            node = body.get("node", "")
            ok, msg = CONTROLLER.start_retry_scan([{"sub": sub, "node": node}], body)
            self._send_json({"ok": ok, "error": "" if ok else msg})
            return

        if parsed.path == "/api/import/now":
            yaml_path = CONTROLLER.state.get("output_yaml") or os.path.join(APP_DIR, "PureIP_Aggregate.yaml")
            if not os.path.isfile(yaml_path):
                self._send_json({"ok": False, "error": "未找到可导入的聚合配置文件"})
                return
            client_info = CONTROLLER.resolve_active_client()
            import_res = import_or_update_for_client(yaml_path, client_info)
            with CONTROLLER.lock:
                CONTROLLER.state["import_result"] = import_res
            CONTROLLER._emit_status(import_res.get("message") or "已完成导入", "done")
            self._send_json({"ok": bool(import_res.get("ok", True)), "import_result": import_res, "output_yaml": yaml_path})
            return

        if parsed.path == "/api/open-folder":
            target = CONTROLLER.state.get("output_yaml", APP_DIR)
            try:
                if os.name == "nt":
                    if os.path.isfile(target):
                        subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
                    else:
                        subprocess.Popen(["explorer", os.path.normpath(APP_DIR)])
            except Exception:
                pass
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/schedule/install":
            sio = io.StringIO()
            script_path = os.path.join(APP_DIR, "pure_ip_scanner.py")
            active = CONTROLLER.resolve_active_client()
            with contextlib.redirect_stdout(sio):
                ok = scanner.install_windows_schedule(
                    script_path=script_path,
                    freq=body.get("freq", "DAILY"),
                    start_time=body.get("time", "04:00"),
                    interval=int(body.get("interval", 1)),
                    mode=body.get("mode", "standard"),
                    clash_dir=active.get("data_dir") or None,
                    dedup_ip=max(0, int(body.get("dedup_ip", 0) or 0)),
                    probe_unlock=bool(body.get("probe_unlock", False)),
                )
            self._send_json({"ok": bool(ok), "output": sio.getvalue().strip()})
            return

        if parsed.path == "/api/schedule/remove":
            sio = io.StringIO()
            with contextlib.redirect_stdout(sio):
                ok = scanner.remove_windows_schedule()
            self._send_json({"ok": bool(ok), "output": sio.getvalue().strip()})
            return

        self.send_error(404)


def _find_edge_or_chrome() -> str:
    if os.name != "nt":
        return ""
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return shutil.which("msedge") or shutil.which("chrome") or ""


def _create_studio_server(preferred_port: int):
    """优先绑定固定端口（默认 18888），若已被占用则自动回退到随机空闲端口。"""
    if preferred_port > 0:
        try:
            return ThreadingHTTPServer((_HOST, preferred_port), StudioHandler)
        except OSError:
            pass
    return ThreadingHTTPServer((_HOST, 0), StudioHandler)


def launch_desktop_window(url: str, ui_mode: str = "tab"):
    """启动前端界面。
    - tab（默认，最省内存）：复用系统默认浏览器标签页，不拉起独立浏览器进程组。
    - app（可选）：保留独立桌面窗口外观，并附加 Edge/Chrome 瘦身参数降低内存占用。
    """
    if ui_mode == "app":
        try:
            import webview  # type: ignore
            webview.create_window(APP_TITLE, url, width=1320, height=860, min_size=(1060, 700))
            webview.start()
            SHUTDOWN_EVENT.set()
            return
        except Exception:
            pass

        browser = _find_edge_or_chrome()
        if browser:
            profile_dir = os.path.join(tempfile.gettempdir(), "PureIP_Studio_EdgeProfile")
            os.makedirs(profile_dir, exist_ok=True)
            try:
                proc = subprocess.Popen([
                    browser,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1320,860",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-sync",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-features=msEdgeSidebarV2,Translate",
                    "--renderer-process-limit=1",
                    "--js-flags=--max-old-space-size=128",
                ])
                while not SHUTDOWN_EVENT.is_set():
                    if proc.poll() is not None and time.time() - CONTROLLER.last_heartbeat > 4.0:
                        break
                    time.sleep(0.5)
                return
            except Exception:
                pass

    print(f"PureIP Studio running at {url}")
    webbrowser.open(url)
    try:
        while not SHUTDOWN_EVENT.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass


def main():
    parser = argparse.ArgumentParser(description="PureIP Studio Desktop App")
    parser.add_argument("--no-browser", action="store_true", help="仅启动本地服务不自动弹窗")
    parser.add_argument("--port", type=int, default=18888, help="指定本地服务端口（默认 18888，占用时自动分配）")
    parser.add_argument("--ui", choices=("tab", "app"), default="tab", help="界面模式：tab 复用默认浏览器最省内存（默认），app 独立瘦身窗口")
    args = parser.parse_args()

    server = _create_studio_server(args.port)
    port = server.server_address[1]
    url = f"{_SCHEME}://{_HOST}:{port}/"

    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    if args.no_browser:
        print(f"PureIP Studio running at {url}")
        try:
            while not SHUTDOWN_EVENT.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    else:
        launch_desktop_window(url, ui_mode=args.ui)

    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()