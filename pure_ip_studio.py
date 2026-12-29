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

APP_TITLE = "PureIP Studio"
APP_VERSION = "4.0"
_SCHEME = "http"
_HOST = "127.0.0.1"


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
                return {
                    "status": "updated",
                    "message": f"已原地热更新 {cname} 中的 {len(updated_paths)} 个已导入聚合配置",
                    "targets": updated_paths,
                }
        if not client_info.get("running"):
            scanner.install_to_clash_verge(output_yaml, data_dir, open_explorer_if_running=False, silent=True)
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

        self.state = {
            "phase": "idle",
            "status_text": "就绪 · 点击右上角「开始筛选」启动全自动纯净度实测",
            "total": 0,
            "done": 0,
            "passed": 0,
            "failed": 0,
            "active_client": self.resolve_active_client(),
            "output_yaml": os.path.join(APP_DIR, "PureIP_Aggregate.yaml"),
            "output_csv": os.path.join(APP_DIR, "purity_report.csv"),
            "import_result": None,
            "results": [],
        }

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
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.remove(q)

    def start_scan(self, params: dict) -> tuple:
        with self.lock:
            if self.running:
                return False, "扫描正在进行中"
            self.running = True
            self.cancel_event.clear()
            self.clients = detect_proxy_clients(self.custom_dir)
            active_client = self.resolve_active_client()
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
            data_dir = client_info.get("data_dir", "")

            if not data_dir or not os.path.isdir(data_dir):
                raise RuntimeError(f"未找到 {client_info.get('name', '代理客户端')} 的数据目录，请手动选择客户端或自定义目录")

            ns = argparse.Namespace(purity_api=None, fallback_api=None, delay_url=None)
            primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(APP_DIR, ns)
            if not primary_api and BUNDLE_DIR != APP_DIR:
                primary_api, fallback_api, delay_url, _ = scanner.load_endpoints(BUNDLE_DIR, ns)

            self._emit_status(f"正在读取 {client_info['name']} 订阅配置...", "preparing")
            subs = _extract_subs_from_generic_client(data_dir)
            if not subs:
                raise RuntimeError(f"在 {data_dir} 中未找到可检测的 Clash/Mihomo 订阅配置")

            mihomo_exe = find_mihomo_for_client(client_info)
            if not mihomo_exe:
                raise RuntimeError("未找到 Mihomo 内核可执行文件（verge-mihomo.exe / mihomo.exe / FlClashCore.exe）")

            profiles_dir = os.path.join(data_dir, "profiles")
            if not os.path.isdir(profiles_dir):
                profiles_dir = data_dir

            temp_dir = tempfile.mkdtemp(prefix="pureip_studio_")
            api_port = 19097
            secret = "pureip-studio-secret"
            worker_ports = [17900 + i for i in range(workers)]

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
                def _run_hc(qk=q_key):
                    try:
                        scanner.api_request(
                            api_port, secret, "GET",
                            f"/providers/proxies/{qk}/healthcheck?timeout={max_delay}&url={encoded_delay_url}",
                            timeout=60.0,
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

                    info = scanner.check_ip_purity_via_worker(port, primary_api, fallback_api, timeout=8.0)
                    if not info:
                        row = {
                            "sub": node["sub_name"], "sub_key": node["sub_key"],
                            "node": node["orig_name"], "orig_name": node["orig_name"],
                            "delay": node["delay"], "ip": "-", "country": "-", "isp": "-",
                            "risk": "-", "passed": False, "reason": "出口探针超时",
                        }
                        self._record_row(slot, row)
                        return row

                    passed, reason = scanner.evaluate_purity(info, mode, max_risk)
                    risk_val = info.get("risk_score", 0.0)
                    row = {
                        "sub": node["sub_name"], "sub_key": node["sub_key"],
                        "node": node["orig_name"], "orig_name": node["orig_name"],
                        "delay": node["delay"],
                        "ip": info.get("ip", "-"),
                        "country": info.get("country", "-"),
                        "isp": info.get("isp") or info.get("org") or "-",
                        "risk": f"{risk_val:.4f}" if isinstance(risk_val, (int, float)) else str(risk_val),
                        "passed": passed,
                        "reason": "纯净通过" if passed else reason,
                    }
                    self._record_row(slot, row)
                    return row
                finally:
                    slot_q.put(slot)

            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(test_one, n) for n in all_nodes]
                for f in as_completed(futs):
                    r = f.result()
                    if r:
                        results.append(r)
                        if r["passed"]:
                            passed_by_sub[r["sub"]].append(r.get("orig_name") or r["node"])

            if self.cancel_event.is_set():
                self._emit_status("扫描已手动停止", "cancelled")
                self.broadcast("scan_done", {"phase": "cancelled", "import_result": None})
                return

            csv_path = os.path.join(APP_DIR, "purity_report.csv")
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["订阅", "节点", "延迟(ms)", "出口IP", "国家", "ISP/组织", "风险分", "结论", "原因"])
                for r in results:
                    writer.writerow([
                        r["sub"], r["node"], r["delay"], r["ip"], r["country"],
                        r["isp"], r["risk"], "PASS" if r["passed"] else "FAIL", r["reason"]
                    ])

            total_passed = sum(len(v) for v in passed_by_sub.values())
            yaml_path = os.path.join(APP_DIR, "PureIP_Aggregate.yaml")
            import_res = None

            if total_passed > 0:
                self._emit_status(f"正在生成纯净聚合配置（{total_passed} 个纯净节点）...", "preparing")
                scanner.generate_aggregate_yaml(yaml_path, prov_keys, passed_by_sub, delay_url)
                if auto_import:
                    import_res = import_or_update_for_client(yaml_path, client_info)
                    final_msg = f"筛选完成 · {total_passed}/{total} 通过 · {import_res['message']}"
                else:
                    final_msg = f"筛选完成 · {total_passed}/{total} 通过 · 已保存至 PureIP_Aggregate.yaml"
            else:
                final_msg = f"筛选完成 · 0/{total} 通过（可适当放宽风险阈值或切换标准模式）"

            with self.lock:
                self.state["import_result"] = import_res
                self.state["output_yaml"] = yaml_path
                self.state["output_csv"] = csv_path
            self._emit_status(final_msg, "done")
            self.broadcast("scan_done", {
                "phase": "done", "passed": total_passed, "total": total,
                "import_result": import_res, "output_yaml": yaml_path,
            })

        except InterruptedError:
            self._emit_status("扫描已停止", "cancelled")
            self.broadcast("scan_done", {"phase": "cancelled", "import_result": None})
        except Exception as e:
            self._emit_status(f"运行失败：{e}", "error")
            self.broadcast("scan_done", {"phase": "error", "error": str(e)})
        finally:
            if mihomo_proc:
                try:
                    mihomo_proc.terminate()
                    mihomo_proc.wait(timeout=3)
                except Exception:
                    try:
                        mihomo_proc.kill()
                    except Exception:
                        pass
            if temp_dir and os.path.isdir(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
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
# 3. PureIP Studio v3.0 — "Aether" 极致简约空间玻璃风界面
# =============================================================================

STUDIO_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>PureIP Studio</title>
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
    grid-template-rows: 54px 348px 1fr;
    gap: 14px;
    height: 100vh;
    padding: 14px 20px 18px;
    max-width: 1520px;
    margin: 0 auto;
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

  /* ---- 2. 视觉主角：全球实时点阵世界地图遥测舞台（348px 固定高度，零抖动） ---- */
  .hero-stage {
    position: relative;
    height: 348px;
    overflow: hidden;
    contain: strict;
  }
  #worldCanvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
    cursor: default;
  }

  .hud-top {
    position: absolute; top: 14px; left: 18px; right: 18px;
    display: flex; align-items: flex-start; justify-content: space-between;
    pointer-events: none; z-index: 4;
  }
  .hud-status { display: flex; align-items: center; gap: 9px; max-width: 54%; }
  .phase-dot {
    width: 8px; height: 8px; border-radius: 50%; background: var(--text-3);
    flex-shrink: 0; transition: background 0.2s, box-shadow 0.2s;
  }
  .phase-dot.scanning { background: var(--accent); box-shadow: 0 0 0 4px var(--accent-soft), 0 0 12px var(--accent); }
  .phase-dot.done { background: var(--pass-bright); box-shadow: 0 0 0 4px var(--pass-soft); }
  .phase-dot.error { background: var(--fail); box-shadow: 0 0 0 4px var(--fail-soft); }
  .status-line {
    font-size: 12.5px; color: var(--text-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }

  .hud-metrics { display: flex; align-items: baseline; gap: 22px; }
  .metric { display: flex; flex-direction: column; align-items: flex-end; min-width: 54px; }
  .metric-k { font-size: 10.5px; color: var(--text-3); letter-spacing: 0.03em; margin-bottom: 1px; }
  .metric-v { font-size: 22px; font-weight: 550; letter-spacing: -0.03em; line-height: 1.05; transition: text-shadow 0.25s; }
  .metric-v.pass { color: var(--pass-bright); }
  .metric-v.fail { color: var(--fail-bright); }
  .metric-v.rate { color: var(--accent-indigo); }
  .metric-v.glow-pass { text-shadow: 0 0 16px rgba(16, 185, 129, 0.7); }
  .metric-v.glow-fail { text-shadow: 0 0 16px rgba(244, 63, 94, 0.6); }

  .hud-bottom {
    position: absolute; left: 18px; right: 18px; bottom: 11px;
    display: flex; align-items: center; justify-content: space-between;
    pointer-events: none; z-index: 4; font-size: 11px; color: var(--text-3);
  }
  .active-probes {
    display: flex; align-items: center; gap: 6px;
    max-width: 62%; overflow: hidden; height: 22px;
  }
  .probe-chip {
    display: inline-flex; align-items: center; gap: 5px;
    height: 22px; padding: 0 8px; border-radius: 99px;
    background: var(--surface-elev); border: 1px solid var(--hairline);
    color: var(--text-2); font-size: 10.5px; white-space: nowrap;
    max-width: 170px; overflow: hidden; text-overflow: ellipsis;
  }
  .probe-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--accent); flex-shrink: 0; }

  .hud-right-foot { display: flex; align-items: center; gap: 16px; }
  .legend-row { display: flex; align-items: center; gap: 12px; }
  .legend-chip { display: inline-flex; align-items: center; gap: 5px; }
  .legend-dot { width: 6px; height: 6px; border-radius: 50%; }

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
  }
  tbody td {
    padding: 0 14px; height: 40px; border-bottom: 1px solid var(--hairline);
    font-size: 12.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  tbody tr { transition: background 0.12s; }
  tbody tr:hover { background: var(--surface-hover); }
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
  .form-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 16px; }
  .fld label { display: block; font-size: 11px; color: var(--text-3); margin-bottom: 5px; }
  .fld input, .fld select {
    width: 100%; height: 32px; padding: 0 10px; border: 1px solid var(--hairline);
    border-radius: 8px; background: var(--surface-elev); color: var(--text); font-size: 12px; outline: none;
  }
  .modal-foot { display: flex; justify-content: flex-end; gap: 8px; }

  .toast {
    position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%) translateY(12px);
    padding: 7px 14px; border-radius: 99px; background: var(--surface-solid);
    border: 1px solid var(--hairline-strong); box-shadow: var(--shadow-pop);
    color: var(--text); font-size: 12px; font-weight: 500; opacity: 0; pointer-events: none;
    transition: opacity 0.18s, transform 0.18s; z-index: 200;
  }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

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
          <div class="cfg-row"><span>并发通道数 (1–16)</span><input class="cfg-num" id="workersInput" type="number" min="1" max="16" value="8" /></div>
          <div class="cfg-row"><span>最大风控阈值</span><input class="cfg-num" id="riskInput" type="number" step="0.01" min="0" max="1" value="0.01" /></div>
          <div class="cfg-row"><span>初筛超时 (ms)</span><input class="cfg-num" id="delayInput" type="number" step="500" min="1000" max="15000" value="5000" /></div>
          <label class="cfg-check"><input type="checkbox" id="autoImportChk" checked /> 筛选完成后自动导入/原地更新配置</label>
        </div>
      </div>
    </div>

    <div class="top-right">
      <button class="ghost-btn" id="scheduleBtn" type="button">定时任务</button>
      <button class="ghost-btn" id="openFolderBtn" type="button">输出目录</button>
      <button class="ghost-btn ghost-icon" id="themeBtn" type="button" title="切换深色 / 浅色">◐</button>
      <button class="cta-btn" id="scanBtn" type="button">开始筛选</button>
    </div>
  </header>

  <!-- 2. 视觉主角：全球实时点阵世界地图遥测舞台 -->
  <section class="glass hero-stage" id="stageWrap">
    <canvas id="worldCanvas"></canvas>

    <div class="hud-top">
      <div class="hud-status">
        <span class="phase-dot" id="phaseDot"></span>
        <span class="status-line" id="statusMsg">就绪 · 点击右上角「开始筛选」在全球地图上实时追踪节点纯净度</span>
      </div>
      <div class="hud-metrics">
        <div class="metric"><span class="metric-k">待测</span><span class="metric-v tabular" id="kpiTotal">0</span></div>
        <div class="metric"><span class="metric-k">纯净通过</span><span class="metric-v pass tabular" id="kpiPass">0</span></div>
        <div class="metric"><span class="metric-k">风控淘汰</span><span class="metric-v fail tabular" id="kpiFail">0</span></div>
        <div class="metric"><span class="metric-k">通过率</span><span class="metric-v rate tabular" id="kpiRate">0%</span></div>
      </div>
    </div>

    <div class="hud-bottom">
      <div class="active-probes" id="activeProbes"></div>
      <div class="hud-right-foot">
        <div class="legend-row">
          <span class="legend-chip"><span class="legend-dot" style="background:#F59E0B;"></span>延迟测速</span>
          <span class="legend-chip"><span class="legend-dot" style="background:#38BDF8;"></span>纯净探测</span>
          <span class="legend-chip"><span class="legend-dot" style="background:#10B981;"></span>纯净信标</span>
          <span class="legend-chip"><span class="legend-dot" style="background:#F43F5E;"></span>淘汰/超时</span>
        </div>
        <span class="mono" id="progressText">0 / 0</span>
      </div>
    </div>

    <div class="map-tooltip" id="mapTooltip">
      <div id="ttTitle"></div>
      <div class="map-tooltip-sub" id="ttSub"></div>
    </div>

    <div class="stage-progress"><div class="stage-progress-bar" id="progressFill"></div></div>
  </section>

  <!-- 3. 编辑感节点检视列表 -->
  <section class="glass inspector">
    <div class="ins-bar">
      <div class="ins-left">
        <div class="tabs" id="filterTabs">
          <button class="tab active" data-filter="all" type="button">全部 <span class="tab-cnt tabular" id="cntAll">0</span></button>
          <button class="tab" data-filter="pass" type="button">纯净通过 <span class="tab-cnt tabular" id="cntPass">0</span></button>
          <button class="tab" data-filter="fail" type="button">已淘汰 <span class="tab-cnt tabular" id="cntFail">0</span></button>
        </div>
        <div class="region-chips" id="regionChips" style="display:none;"></div>
      </div>
      <div class="search-wrap">
        <svg class="search-ico" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
        <input class="search-box" id="searchInput" placeholder="筛选节点名、出口 IP、国家或 ISP..." />
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th style="width:96px;">判定</th>
            <th style="width:23%;">节点名称</th>
            <th style="width:12%;">订阅源</th>
            <th style="width:74px;">延迟</th>
            <th style="width:136px;">真实出口 IP</th>
            <th style="width:66px;">地区</th>
            <th style="width:19%;">ISP / 组织</th>
            <th style="width:104px;">风控分</th>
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
    </div>
    <div class="modal-foot">
      <button class="ghost-btn" id="schRemoveBtn" type="button" style="color:var(--fail-bright);">删除任务</button>
      <button class="ghost-btn" id="schCloseBtn" type="button">关闭</button>
      <button class="cta-btn" style="min-width:96px;height:32px;" id="schSaveBtn" type="button">保存任务</button>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
(() => {
  let isScanning = false;
  let scanMode = "standard";
  let currentFilter = "all";
  let currentRegion = "";
  let searchQuery = "";
  let allRows = [];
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

  // 主题切换（默认曜黑）
  const savedTheme = localStorage.getItem("pureip_theme_v4") || "dark";
  document.documentElement.setAttribute("data-theme", savedTheme);
  $("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("pureip_theme_v4", next);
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

  function updateCfgSummary() {
    const w = Math.max(1, Math.min(16, parseInt($("workersInput").value || "8", 10)));
    $("workersInput").value = w;
    const r = $("riskInput").value || "0.01";
    const imp = $("autoImportChk").checked ? "自动更新" : "仅保存";
    $("cfgSummary").textContent = `${w} 通道 · ≤${r} · ${imp}`;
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
    const payload = {
      mode: scanMode,
      workers: parseInt($("workersInput").value || "8", 10),
      max_risk: parseFloat($("riskInput").value || "0.01"),
      max_delay: parseInt($("delayInput").value || "5000", 10),
      auto_import: $("autoImportChk").checked,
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

  function rowMatches(r) {
    if (currentFilter === "pass" && !r.passed) return false;
    if (currentFilter === "fail" && r.passed) return false;
    if (currentRegion && (r.country || "").toUpperCase() !== currentRegion) return false;
    if (searchQuery) {
      const hay = `${r.node} ${r.sub} ${r.ip} ${r.country} ${r.isp} ${r.reason}`.toLowerCase();
      if (!hay.includes(searchQuery)) return false;
    }
    return true;
  }

  function createRowEl(r, animate) {
    const tr = document.createElement("tr");
    if (animate) tr.className = r.passed ? "enter-pass" : "enter-fail";
    const d = Number(r.delay) || 0;
    const latCls = d > 0 && d < 180 ? "lat-good" : d < 450 ? "lat-mid" : "lat-slow";
    const riskNum = parseFloat(r.risk);
    const riskPct = Number.isFinite(riskNum) ? Math.min(100, Math.max(4, riskNum * 1000)) : 0;
    const riskCol = !Number.isFinite(riskNum) ? "transparent" : riskNum <= 0.01 ? "var(--pass)" : riskNum <= 0.05 ? "var(--warn)" : "var(--fail)";

    tr.innerHTML = `
      <td><span class="verdict-pill ${r.passed ? "pass" : "fail"}">${r.passed ? "✓ 纯净" : "× 淘汰"}</span></td>
      <td title="${escapeHtml(r.node)}" style="font-weight:500;">${escapeHtml(r.node)}</td>
      <td style="color:var(--text-2);" title="${escapeHtml(r.sub)}">${escapeHtml(r.sub)}</td>
      <td class="mono ${latCls}">${escapeHtml(r.delay)}ms</td>
      <td class="mono ip-cell" data-ip="${escapeHtml(r.ip)}" title="点击复制 IP">${escapeHtml(r.ip)}</td>
      <td>${r.country && r.country !== "-" ? `<span class="cc-pill">${escapeHtml(r.country)}</span>` : "-"}</td>
      <td style="color:var(--text-2);" title="${escapeHtml(r.isp)}">${escapeHtml(r.isp)}</td>
      <td class="mono">
        <span class="risk-wrap">
          <span>${escapeHtml(r.risk)}</span>
          <span class="risk-bar"><span class="risk-fill" style="width:${riskPct}%;background:${riskCol};display:block;"></span></span>
        </span>
      </td>
      <td style="color:${r.passed ? "var(--pass-bright)" : "var(--text-2)"};" title="${escapeHtml(r.reason)}">${escapeHtml(r.reason)}</td>`;
    return tr;
  }

  tbody.addEventListener("click", (e) => {
    const td = e.target.closest(".ip-cell");
    if (!td) return;
    const ip = td.dataset.ip;
    if (ip && ip !== "-") {
      navigator.clipboard?.writeText(ip).then(() => showToast(`已复制出口 IP：${ip}`)).catch(() => {});
    }
  });

  function rebuildTable() {
    tbody.innerHTML = "";
    const frag = document.createDocumentFragment();
    let visible = 0;
    for (let i = allRows.length - 1; i >= 0; i--) {
      if (rowMatches(allRows[i])) {
        frag.appendChild(createRowEl(allRows[i], false));
        visible++;
      }
    }
    tbody.appendChild(frag);
    emptyState.style.display = visible === 0 ? "grid" : "none";
  }

  function appendRow(r) {
    allRows.push(r);
    if (rowMatches(r)) {
      emptyState.style.display = "none";
      tbody.insertBefore(createRowEl(r, true), tbody.firstChild);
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

  // =========================================================================
  // 全球点阵世界地图 + 实时高空贝塞尔航线动效引擎（60 FPS HiDPI Canvas 2D）
  // =========================================================================
  const WORLD_COLS = 112, WORLD_ROWS = 48;
  const LON_MIN = -168.0, LON_MAX = 180.0, LAT_MIN = -56.0, LAT_MAX = 76.0;
  const WORLD_B64 = "AAAAAH//AAAAAA/gAAAAAPgAH/4AAAAD///AAD/veA8P/AAPgH/////w////54fgAD////////7////xh8AAf////////n////4HgAD////////8eD///8AAAPP//////MAAD///4AAMR//////wAAAH///wABz//////+AAAAP///AAA///////4AAAA///+AAH///////gAAAD//+AAAf//////8AAAAP//gAAHi//////EAAAAf/8AAAcBf////EgAAAB//wAAAfAf///+SAAAAD/+AAAH8B////4gAAAAH/wAAAf/3////gAAAAAPxAAAD//vf//+AAAAAA+AAAAP/++f//wAAAAAB4QAAB//9+P/+AAAAAABsAAAH///wfPAAAAAAABwAAAf//uA4eEAAAAAABgAAB///gDB4AAAAAAACMAAH///AMBgAAAAAAAF+AAP//8AAAGAAAAAAAH+AAf//wAAAAAAAAAAAf8AAB/+AAEMAAAAAAAD/4AAH/wAAZwAAAAAAAP/wAAf+AAAjCAAAAAAA//wAA/4AABADAAAAAAB//gAD/gAAAACAAAAAAH/+AAP+AAAAAAAAAAAAf/wAA/5AAAAEAAAAAAAf+AAD/kAAAB+AAAAAAA/4AAP8wAAAf4AAAAAAH/gAA/iAAAH/wAAAAAAf8AAB+IAAAf/gAAAAAB/AAAHwAAAB/+AAAAAAH8AAAfAAAAH/4AAAAAAfgAAA4AAAAffgAAAAAB8AAAAAAAAAAeAAAAAAHgAAAAAAAAAAACAAAAA8AAAAAAAAAAAAQAAAADgAAAAAAAAAAACAAAAAOAAAAAAAAAAAAAAAAAAwAAAAAAAAAAAAAAAAADAAAAAAAAAAAAAAAAAAGAAAAAAAAAAAAA";

  // 解码点阵世界地图（零外部依赖，离线秒开）
  const landDots = [];
  (() => {
    const bin = atob(WORLD_B64);
    let bitIdx = 0;
    for (let r = 0; r < WORLD_ROWS; r++) {
      for (let c = 0; c < WORLD_COLS; c++) {
        const byte = bin.charCodeAt(bitIdx >> 3);
        const on = (byte >> (7 - (bitIdx & 7))) & 1;
        if (on) {
          landDots.push({
            u: (c + 0.5) / WORLD_COLS,
            v: (r + 0.5) / WORLD_ROWS,
          });
        }
        bitIdx++;
      }
    }
  })();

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

  const ORIGIN_GEO = { lon: 118.8, lat: 32.0 };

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

  function resizeCanvas() {
    const rect = $("stageWrap").getBoundingClientRect();
    cw = Math.max(520, rect.width);
    ch = Math.max(260, rect.height);
    dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  new ResizeObserver(resizeCanvas).observe($("stageWrap"));
  resizeCanvas();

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

  function spawnSparks(x, y, color, count = 8) {
    const now = performance.now();
    for (let i = 0; i < count; i++) {
      const ang = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.45;
      const spd = 0.85 + Math.random() * 1.6;
      sparks.push({ x, y, vx: Math.cos(ang) * spd, vy: Math.sin(ang) * spd, color, born: now, life: 520 + Math.random() * 240 });
    }
  }

  // 地图交互：悬停提示 + 点击按国家筛选
  canvas.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const box = getMapBox();
    let hit = null, bestD = 16;
    for (const r of regionStats.values()) {
      if (r.pass <= 0) continue;
      const pt = project(r.lon, r.lat, box);
      const d = Math.hypot(pt.x - mx, pt.y - my);
      if (d < bestD) { bestD = d; hit = { r, pt }; }
    }
    hoveredRegion = hit ? hit.r.code : null;
    canvas.style.cursor = hit ? "pointer" : "default";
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
    if (hoveredRegion) toggleRegionFilter(hoveredRegion);
  });

  let lastAmbientSpawn = 0;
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

      ctx.clearRect(0, 0, cw, ch);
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

      // 10. 纯净区域信标 + 计数徽章
      litRegions.forEach(({ r, pt }) => {
        const isHi = currentRegion === r.code || hoveredRegion === r.code;
        ctx.save();
        ctx.fillStyle = C.passBright;
        ctx.shadowColor = C.pass;
        ctx.shadowBlur = isHi ? 16 : 10;
        ctx.beginPath(); ctx.arc(pt.x, pt.y, isHi ? 4.8 : 3.6, 0, Math.PI * 2); ctx.fill();
        ctx.shadowBlur = 0;

        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath(); ctx.arc(pt.x, pt.y, 1.4, 0, Math.PI * 2); ctx.fill();

        const tag = `${r.code} ${r.pass}`;
        ctx.font = "600 9.5px 'JetBrains Mono', 'Consolas', monospace";
        const tw = ctx.measureText(tag).width + 10;
        const bx = pt.x + 7, by = pt.y - 9;
        ctx.fillStyle = C.labelBg;
        ctx.strokeStyle = isHi ? C.passBright : C.labelBorder;
        ctx.lineWidth = 1;
        ctx.beginPath();
        drawRoundRect(bx, by, tw, 16, 5);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = C.passBright;
        ctx.textBaseline = "middle";
        ctx.fillText(tag, bx + 5, by + 8.5);
        ctx.restore();
      });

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
        ctx.save();
        ctx.globalAlpha = Math.max(0, 1 - p);
        ctx.fillStyle = fl.color;
        ctx.font = "700 10.5px 'Inter', 'Microsoft YaHei UI', sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(fl.text, fl.x, fl.y + fl.dy * ease);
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
      } else if (type === "scan_start") {
        setScanningUI(true, "scanning");
        currentStagePhase = "delay";
        allRows = [];
        currentRegion = "";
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
        const box = getMapBox();
        const maxVisual = Math.min(items.length, 16);
        for (let i = 0; i < items.length; i++) {
          const it = items[i];
          delayProbeMap.delete(it.node);
          activeArcs = activeArcs.filter((a) => a.key !== `d:${it.node}`);
          if (i < maxVisual) {
            const baseGeo = resolveGeo(it.node, "");
            const sGeo = spreadGeoForNode(baseGeo, it.node);
            const pt = project(sGeo.lon, sGeo.lat, box);
            const stagger = i * 28;
            if (it.ok) {
              activeArcs.push({ key: "", slot: -1, geo: sGeo, state: "delay_ok", born: now + stagger, endAt: now + stagger + 720, node: it.node });
              if (i < 6) spawnComet(sGeo, "#FBBF24", 1.4, 2.5);
              ripples.push({ lon: sGeo.lon, lat: sGeo.lat, color: "#F59E0B", born: now + stagger, dur: 620, maxR: 20 });
              if (i < 5) floaters.push({ x: pt.x, y: pt.y - 10, dy: -16, text: `${it.delay}ms`, color: "#FBBF24", born: now + stagger });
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
        const box = getMapBox();
        const pt = project(geo.lon, geo.lat, box);

        recordRegion(geo, r);
        renderRegionChips();

        if (r.passed) {
          activeArcs.push({ key: "", slot: data.slot, geo, state: "pass", born: now, endAt: now + 1450, node: r.node });
          spawnComet(geo, "#34D399", 1.48, 3.0);
          ripples.push({ lon: geo.lon, lat: geo.lat, color: "#10B981", born: now, dur: 820, maxR: 28 });
          ripples.push({ lon: geo.lon, lat: geo.lat, color: "#34D399", born: now + 120, dur: 920, maxR: 42 });
          spawnSparks(pt.x, pt.y, "#34D399", 8);
          floaters.push({ x: pt.x, y: pt.y - 12, dy: -20, text: `✓ ${geo.code}`, color: "#34D399", born: now });
          pulseMetric("kpiPass", "glow-pass");
        } else {
          activeArcs.push({ key: "", slot: data.slot, geo: sGeo, state: "fail", born: now, endAt: now + 950, node: r.node });
          ripples.push({ lon: sGeo.lon, lat: sGeo.lat, color: "#F43F5E", born: now, dur: 600, maxR: 18 });
          floaters.push({ x: pt.x, y: pt.y - 8, dy: -12, text: "×", color: "#FB7185", born: now });
          pulseMetric("kpiFail", "glow-fail");
        }
        appendRow(r);
        updateKPIs(data.counts);
      } else if (type === "scan_done") {
        currentStagePhase = data.phase || "done";
        delayProbeMap.clear();
        activeSlotMap.clear();
        activeArcs = activeArcs.filter((a) => a.state !== "delay" && a.state !== "testing");
        renderActiveProbes();
        setScanningUI(false, data.phase || "done");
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
    connectSSE();
  }
  bootstrap();

  setInterval(() => fetch("/api/heartbeat", { method: "POST" }).catch(() => {}), 3000);
  window.addEventListener("beforeunload", () => { try { navigator.sendBeacon("/api/bye", ""); } catch {} });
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

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            raw = STUDIO_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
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
        body = self._read_json()

        if parsed.path == "/api/heartbeat":
            CONTROLLER.last_heartbeat = time.time()
            self._send_json({"ok": True})
            return

        if parsed.path == "/api/bye":
            self._send_json({"ok": True})
            def _delayed_check():
                time.sleep(1.5)
                if time.time() - CONTROLLER.last_heartbeat > 1.4:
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


def launch_desktop_window(url: str):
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
            ])
            while not SHUTDOWN_EVENT.is_set():
                if proc.poll() is not None and time.time() - CONTROLLER.last_heartbeat > 4.0:
                    break
                time.sleep(0.5)
            return
        except Exception:
            pass

    webbrowser.open(url)
    while not SHUTDOWN_EVENT.is_set():
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description="PureIP Studio Desktop App")
    parser.add_argument("--no-browser", action="store_true", help="仅启动本地服务不自动弹窗")
    parser.add_argument("--port", type=int, default=0, help="指定本地服务端口（默认自动分配）")
    args = parser.parse_args()

    server = ThreadingHTTPServer((_HOST, args.port), StudioHandler)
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
        launch_desktop_window(url)

    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()