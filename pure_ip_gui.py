#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Clash Verge Rev 纯净 IP 筛选器 — 简约风原生桌面 GUI
- 零第三方依赖（仅使用 Python 3 标准库 tkinter，无需浏览器或本地端口）
- 60 FPS 贝塞尔曲线连线传输动效 + 节点筛选通过（翠绿波纹）与淘汰（红线断连抖动）动效
- 复用 pure_ip_scanner.py 核心引擎，支持原地更新已导入配置与 Windows 定时任务管理
"""

import csv
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import urllib.parse

import pure_ip_scanner as scanner


# Windows HiDPI 清晰字体支持
if os.name == "nt":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


# 简约风配色系统
PALETTE = {
    "bg": "#F6F7F9",
    "surface": "#FFFFFF",
    "subtle": "#FAFBFC",
    "border": "#E5E7EB",
    "text": "#111827",
    "secondary": "#6B7280",
    "muted": "#9CA3AF",
    "accent": "#2563EB",
    "accent_soft": "#EFF6FF",
    "accent_border": "#93C5FD",
    "pass": "#10B981",
    "pass_dark": "#059669",
    "pass_soft": "#ECFDF5",
    "pass_border": "#6EE7B7",
    "fail": "#EF4444",
    "fail_dark": "#DC2626",
    "fail_soft": "#FEF2F2",
    "fail_border": "#FCA5A5",
    "line_idle": "#E2E6EF",
}

FONT_FAMILY = "Microsoft YaHei UI" if os.name == "nt" else "PingFang SC"


def cubic_bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    tt = t * t
    uu = u * u
    uuu = uu * u
    ttt = tt * t
    x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0]
    y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1]
    return x, y


def sample_bezier(p0, p1, p2, p3, steps=22):
    pts = []
    for i in range(steps + 1):
        x, y = cubic_bezier(p0, p1, p2, p3, i / steps)
        pts.extend((x, y))
    return pts


def draw_rounded_rect(canvas, x1, y1, x2, y2, r=10, **kwargs):
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=16, **kwargs)


class PureIPApp:
    SLOT_COUNT = 8

    def __init__(self, root: tk.Tk):
        self.root = root
        self.script_dir = os.path.dirname(os.path.abspath(__file__))
        self.scanner_script = os.path.join(self.script_dir, "pure_ip_scanner.py")
        self.clash_dir = scanner.detect_default_clash_dir(self.script_dir)

        self.root.title("PureIP Scanner · Clash Verge Rev")
        self.root.geometry("1160x800")
        self.root.minsize(960, 680)
        self.root.configure(bg=PALETTE["bg"])

        self.mode_var = tk.StringVar(value="standard")
        self.workers_var = tk.IntVar(value=8)
        self.risk_var = tk.DoubleVar(value=0.01)
        self.filter_var = tk.StringVar(value="ALL")
        self.search_var = tk.StringVar(value="")

        self.is_scanning = False
        self.stop_event = threading.Event()
        self.event_queue = queue.Queue()

        self.counts = {"total": 0, "alive": 0, "pass": 0, "fail": 0}
        self.all_rows = []

        self.slots = [
            {
                "idx": i,
                "state": "idle",
                "label": f"通道 {i + 1}",
                "state_at": 0.0,
                "shake": 0.0,
            }
            for i in range(self.SLOT_COUNT)
        ]
        self.packets = []
        self.ripples = []
        self.floats = []
        self.last_ambient = 0.0

        self._setup_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._poll_events()
        self._animate_frame()

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Minimal.Treeview",
            background=PALETTE["surface"],
            fieldbackground=PALETTE["surface"],
            foreground=PALETTE["text"],
            rowheight=28,
            borderwidth=0,
            font=(FONT_FAMILY, 9),
        )
        style.configure(
            "Minimal.Treeview.Heading",
            background=PALETTE["subtle"],
            foreground=PALETTE["secondary"],
            relief="flat",
            font=(FONT_FAMILY, 9, "bold"),
            padding=(8, 6),
        )
        style.map(
            "Minimal.Treeview",
            background=[("selected", PALETTE["accent_soft"])],
            foreground=[("selected", PALETTE["text"])],
        )

    def _build_ui(self):
        container = tk.Frame(self.root, bg=PALETTE["bg"])
        container.pack(fill="both", expand=True, padx=22, pady=18)

        header = tk.Frame(container, bg=PALETTE["bg"])
        header.pack(fill="x", pady=(0, 14))

        brand = tk.Frame(header, bg=PALETTE["bg"])
        brand.pack(side="left")
        logo = tk.Label(
            brand,
            text="IP",
            bg=PALETTE["text"],
            fg="#FFFFFF",
            font=(FONT_FAMILY, 11, "bold"),
            width=3,
            pady=4,
        )
        logo.pack(side="left", padx=(0, 10))
        title_box = tk.Frame(brand, bg=PALETTE["bg"])
        title_box.pack(side="left")
        tk.Label(
            title_box,
            text="PureIP Scanner",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=(FONT_FAMILY, 13, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="Clash Verge Rev 纯净节点实测与动态聚合",
            bg=PALETTE["bg"],
            fg=PALETTE["secondary"],
            font=(FONT_FAMILY, 8),
        ).pack(anchor="w")

        ctrl = tk.Frame(header, bg=PALETTE["bg"])
        ctrl.pack(side="right")

        seg_wrap = tk.Frame(ctrl, bg=PALETTE["surface"], highlightbackground=PALETTE["border"], highlightthickness=1)
        seg_wrap.pack(side="left", padx=(0, 8))
        self.btn_std = tk.Button(
            seg_wrap,
            text="标准纯净",
            bd=0,
            padx=11,
            pady=5,
            cursor="hand2",
            font=(FONT_FAMILY, 9),
            command=lambda: self._set_mode("standard"),
        )
        self.btn_std.pack(side="left", padx=2, pady=2)
        self.btn_strict = tk.Button(
            seg_wrap,
            text="严格家宽",
            bd=0,
            padx=11,
            pady=5,
            cursor="hand2",
            font=(FONT_FAMILY, 9),
            command=lambda: self._set_mode("strict"),
        )
        self.btn_strict.pack(side="left", padx=2, pady=2)
        self._refresh_mode_buttons()

        param_box = tk.Frame(ctrl, bg=PALETTE["surface"], highlightbackground=PALETTE["border"], highlightthickness=1)
        param_box.pack(side="left", padx=(0, 8))
        tk.Label(param_box, text="并发", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 9)).pack(side="left", padx=(8, 2), pady=5)
        tk.Spinbox(
            param_box,
            from_=1,
            to=12,
            width=3,
            textvariable=self.workers_var,
            bd=0,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            font=(FONT_FAMILY, 9, "bold"),
            justify="center",
        ).pack(side="left", padx=(0, 8))
        tk.Label(param_box, text="风控≤", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 9)).pack(side="left", padx=(2, 2))
        tk.Entry(
            param_box,
            width=5,
            textvariable=self.risk_var,
            bd=0,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            font=(FONT_FAMILY, 9, "bold"),
            justify="center",
        ).pack(side="left", padx=(0, 8))

        self.schedule_btn = tk.Button(
            ctrl,
            text="定时任务",
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            activebackground=PALETTE["subtle"],
            bd=0,
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=13,
            pady=6,
            cursor="hand2",
            font=(FONT_FAMILY, 9),
            command=self._open_schedule_dialog,
        )
        self.schedule_btn.pack(side="left", padx=(0, 8))

        self.start_btn = tk.Button(
            ctrl,
            text="开始扫描",
            bg=PALETTE["text"],
            fg="#FFFFFF",
            activebackground="#1F2937",
            activeforeground="#FFFFFF",
            bd=0,
            padx=16,
            pady=6,
            cursor="hand2",
            font=(FONT_FAMILY, 9, "bold"),
            command=self._toggle_scan,
        )
        self.start_btn.pack(side="left")

        stats_row = tk.Frame(container, bg=PALETTE["bg"])
        stats_row.pack(fill="x", pady=(0, 12))
        for i in range(4):
            stats_row.columnconfigure(i, weight=1, uniform="stat")

        self.stat_cards = {}
        stat_defs = [
            ("total", "候选节点", PALETTE["text"]),
            ("alive", "连通测速", PALETTE["accent"]),
            ("pass", "纯净通过", PALETTE["pass"]),
            ("fail", "已淘汰", PALETTE["fail"]),
        ]
        for idx, (key, title, color) in enumerate(stat_defs):
            card = tk.Frame(
                stats_row,
                bg=PALETTE["surface"],
                highlightbackground=PALETTE["border"],
                highlightthickness=1,
                padx=14,
                pady=10,
            )
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 6, 0 if idx == 3 else 6))
            tk.Label(card, text=title, bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).pack(anchor="w")
            val_lbl = tk.Label(card, text="0", bg=PALETTE["surface"], fg=color, font=(FONT_FAMILY, 17, "bold"))
            val_lbl.pack(anchor="w", pady=(2, 0))
            self.stat_cards[key] = (card, val_lbl)

        topo_card = tk.Frame(
            container,
            bg=PALETTE["surface"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        topo_card.pack(fill="x", pady=(0, 12))

        topo_head = tk.Frame(topo_card, bg=PALETTE["surface"], padx=14, pady=9)
        topo_head.pack(fill="x")

        self.stage_lbl = tk.Label(
            topo_head,
            text="●  就绪 · 点击右上角「开始扫描」启动节点连线探测",
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            font=(FONT_FAMILY, 9),
        )
        self.stage_lbl.pack(side="left")

        legend = tk.Frame(topo_head, bg=PALETTE["surface"])
        legend.pack(side="right")
        for color, txt in ((PALETTE["accent"], "传输检测中"), (PALETTE["pass"], "筛选通过"), (PALETTE["fail"], "风控/超时淘汰")):
            tk.Label(legend, text="●", bg=PALETTE["surface"], fg=color, font=(FONT_FAMILY, 8)).pack(side="left", padx=(10, 2))
            tk.Label(legend, text=txt, bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).pack(side="left")

        tk.Frame(topo_card, bg=PALETTE["border"], height=1).pack(fill="x")

        self.canvas = tk.Canvas(
            topo_card,
            height=290,
            bg=PALETTE["subtle"],
            highlightthickness=0,
        )
        self.canvas.pack(fill="x")

        self.progress_bg = tk.Canvas(topo_card, height=4, bg="#EEF0F4", highlightthickness=0)
        self.progress_bg.pack(fill="x")
        self.progress_rect = self.progress_bg.create_rectangle(0, 0, 0, 4, fill=PALETTE["accent"], width=0)

        table_card = tk.Frame(
            container,
            bg=PALETTE["surface"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        table_card.pack(fill="both", expand=True)

        table_head = tk.Frame(table_card, bg=PALETTE["surface"], padx=14, pady=9)
        table_head.pack(fill="x")

        self.tab_buttons = {}
        for key, label in (("ALL", "全部结果"), ("PASS", "仅看通过"), ("FAIL", "仅看失败")):
            b = tk.Button(
                table_head,
                text=label,
                bd=0,
                padx=10,
                pady=4,
                cursor="hand2",
                font=(FONT_FAMILY, 9),
                command=lambda k=key: self._set_filter(k),
            )
            b.pack(side="left", padx=(0, 6))
            self.tab_buttons[key] = b
        self._refresh_filter_buttons()

        search_box = tk.Frame(table_head, bg=PALETTE["subtle"], highlightbackground=PALETTE["border"], highlightthickness=1)
        search_box.pack(side="right")
        tk.Label(search_box, text="搜索", bg=PALETTE["subtle"], fg=PALETTE["muted"], font=(FONT_FAMILY, 8)).pack(side="left", padx=(8, 4))
        search_entry = tk.Entry(
            search_box,
            textvariable=self.search_var,
            bd=0,
            bg=PALETTE["subtle"],
            fg=PALETTE["text"],
            width=24,
            font=(FONT_FAMILY, 9),
        )
        search_entry.pack(side="left", padx=(0, 8), pady=4)
        self.search_var.trace_add("write", lambda *_: self._render_table())

        tk.Frame(table_card, bg=PALETTE["border"], height=1).pack(fill="x")

        tree_wrap = tk.Frame(table_card, bg=PALETTE["surface"])
        tree_wrap.pack(fill="both", expand=True)

        cols = ("status", "node", "sub", "delay", "ip", "loc", "risk", "reason")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", style="Minimal.Treeview")
        headers = [
            ("status", "状态", 78),
            ("node", "节点名称", 210),
            ("sub", "订阅", 120),
            ("delay", "延迟", 72),
            ("ip", "出口 IP", 125),
            ("loc", "地区 / 运营商", 175),
            ("risk", "风险分", 68),
            ("reason", "判定说明", 200),
        ]
        for cid, htext, width in headers:
            self.tree.heading(cid, text=htext, anchor="w")
            self.tree.column(cid, width=width, minwidth=55, anchor="w")

        self.tree.tag_configure("PASS", foreground=PALETTE["pass_dark"], background=PALETTE["surface"])
        self.tree.tag_configure("PASS_FLASH", foreground=PALETTE["pass_dark"], background=PALETTE["pass_soft"])
        self.tree.tag_configure("FAIL", foreground=PALETTE["secondary"], background=PALETTE["surface"])
        self.tree.tag_configure("FAIL_FLASH", foreground=PALETTE["fail_dark"], background=PALETTE["fail_soft"])

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

    def _set_mode(self, m: str):
        if self.is_scanning:
            return
        self.mode_var.set(m)
        self._refresh_mode_buttons()

    def _refresh_mode_buttons(self):
        m = self.mode_var.get()
        for btn, val in ((self.btn_std, "standard"), (self.btn_strict, "strict")):
            if m == val:
                btn.configure(bg=PALETTE["text"], fg="#FFFFFF")
            else:
                btn.configure(bg=PALETTE["surface"], fg=PALETTE["secondary"])

    def _set_filter(self, flt: str):
        self.filter_var.set(flt)
        self._refresh_filter_buttons()
        self._render_table()

    def _refresh_filter_buttons(self):
        cur = self.filter_var.get()
        for key, btn in self.tab_buttons.items():
            if key == cur:
                btn.configure(bg="#EFF1F5", fg=PALETTE["text"])
            else:
                btn.configure(bg=PALETTE["surface"], fg=PALETTE["secondary"])

    def _pulse_stat_card(self, key: str, border_color: str):
        card, _ = self.stat_cards[key]
        card.configure(highlightbackground=border_color, highlightthickness=2)
        self.root.after(360, lambda c=card: c.configure(highlightbackground=PALETTE["border"], highlightthickness=1))

    def _update_stat_labels(self):
        for k in ("total", "alive", "pass", "fail"):
            self.stat_cards[k][1].configure(text=str(self.counts[k]))
        w = max(1, self.progress_bg.winfo_width())
        tested = self.counts["pass"] + self.counts["fail"]
        if self.counts["alive"] > 0:
            pct = min(1.0, tested / self.counts["alive"])
            self.progress_bg.coords(self.progress_rect, 0, 0, int(w * pct), 4)

    def _matches_filter(self, row: dict) -> bool:
        flt = self.filter_var.get()
        if flt != "ALL" and row["verdict"] != flt:
            return False
        q = self.search_var.get().strip().lower()
        if q:
            hay = f"{row['node_name']} {row['subscription']} {row['exit_ip']} {row['country']} {row['isp']} {row['reason']}".lower()
            if q not in hay:
                return False
        return True

    def _row_to_values(self, r: dict):
        badge = "✓ 纯净" if r["verdict"] == "PASS" else "× 淘汰"
        loc = " · ".join(x for x in (r["country"], r["isp"]) if x) or "-"
        delay = f"{r['delay_ms']} ms" if r["delay_ms"] else "-"
        return (badge, r["node_name"], r["subscription"], delay, r["exit_ip"] or "-", loc, r["risk_score"] or "-", r["reason"])

    def _render_table(self):
        self.tree.delete(*self.tree.get_children())
        shown = 0
        for r in self.all_rows:
            if self._matches_filter(r):
                self.tree.insert("", "end", values=self._row_to_values(r), tags=(r["verdict"],))
                shown += 1
                if shown >= 300:
                    break

    def _prepend_row(self, r: dict):
        self.all_rows.insert(0, r)
        if not self._matches_filter(r):
            return
        flash_tag = "PASS_FLASH" if r["verdict"] == "PASS" else "FAIL_FLASH"
        final_tag = r["verdict"]
        iid = self.tree.insert("", 0, values=self._row_to_values(r), tags=(flash_tag,))
        self.root.after(650, lambda i=iid, t=final_tag: self.tree.item(i, tags=(t,)) if self.tree.exists(i) else None)
        children = self.tree.get_children()
        if len(children) > 300:
            self.tree.delete(children[-1])

    def _get_layout(self):
        w = max(600, self.canvas.winfo_width())
        h = max(240, self.canvas.winfo_height())
        left_x = max(84, w * 0.12)
        right_x = min(w - 84, w * 0.88)
        mid_x = w * 0.5
        cy = h * 0.5
        pad_y = 24
        step_y = (h - pad_y * 2) / (self.SLOT_COUNT - 1)
        slot_ys = [pad_y + i * step_y for i in range(self.SLOT_COUNT)]
        return w, h, left_x, mid_x, right_x, cy, slot_ys

    def _spawn_packets(self, slot_idx: int, color: str):
        self.packets.append({"slot": slot_idx, "seg": 0, "t": 0.0, "speed": 0.032 + random.random() * 0.015, "color": color})
        self.packets.append({"slot": slot_idx, "seg": 1, "t": 0.0, "speed": 0.028 + random.random() * 0.015, "color": color})

    def _trigger_testing(self, worker_idx: int, node_name: str):
        s = self.slots[worker_idx % self.SLOT_COUNT]
        s["state"] = "testing"
        s["label"] = node_name[:15] + "…" if len(node_name) > 16 else node_name
        s["state_at"] = time.perf_counter()
        self._spawn_packets(s["idx"], PALETTE["accent"])

    def _trigger_result(self, worker_idx: int, verdict: str):
        s = self.slots[worker_idx % self.SLOT_COUNT]
        _, _, _, mid_x, right_x, cy, slot_ys = self._get_layout()
        y = slot_ys[s["idx"]]
        is_pass = verdict == "PASS"
        s["state"] = "pass" if is_pass else "fail"
        s["state_at"] = time.perf_counter()
        s["shake"] = 0.0 if is_pass else 1.0

        color = PALETTE["pass"] if is_pass else PALETTE["fail"]
        self.ripples.append({"x": mid_x, "y": y, "r": 10.0, "max_r": 34.0 if is_pass else 24.0, "color": color})
        if is_pass:
            self.ripples.append({"x": right_x, "y": cy, "r": 18.0, "max_r": 48.0, "color": color})
            self.packets.append({"slot": s["idx"], "seg": 1, "t": 0.0, "speed": 0.048, "color": PALETTE["pass"]})
            self.floats.append({"x": mid_x + 86, "y": y, "text": "✓ 纯净", "color": PALETTE["pass_dark"], "life": 1.0})
        else:
            self.floats.append({"x": mid_x + 86, "y": y, "text": "× 淘汰", "color": PALETTE["fail_dark"], "life": 1.0})

    def _animate_frame(self):
        now = time.perf_counter()
        c = self.canvas
        c.delete("all")
        w, h, left_x, mid_x, right_x, cy, slot_ys = self._get_layout()
        pill_w, pill_h = 158, 24

        if self.is_scanning and now - self.last_ambient > 0.24:
            self.last_ambient = now
            for s in self.slots:
                if s["state"] == "testing" and random.random() < 0.65:
                    self._spawn_packets(s["idx"], PALETTE["accent"])

        for i, s in enumerate(self.slots):
            y = slot_ys[i]
            age = now - s["state_at"]
            if s["state"] in ("pass", "fail") and age > 2.0 and not self.is_scanning:
                s["state"] = "idle"

            stroke = PALETTE["line_idle"]
            width = 1.2
            dash = None
            if s["state"] == "testing":
                stroke = "#93C5FD"
                width = 1.8
            elif s["state"] == "pass":
                stroke = PALETTE["pass"] if age < 1.1 else PALETTE["pass_border"]
                width = 2.0
            elif s["state"] == "fail":
                stroke = PALETTE["fail"] if age < 0.9 else PALETTE["fail_border"]
                width = 1.4
                dash = (5, 4)

            l0 = (left_x + 48, cy)
            l3 = (mid_x - pill_w / 2, y)
            l1 = (l0[0] + (l3[0] - l0[0]) * 0.45, l0[1])
            l2 = (l3[0] - (l3[0] - l0[0]) * 0.45, l3[1])
            pts_l = sample_bezier(l0, l1, l2, l3, 18)
            c.create_line(*pts_l, fill=stroke, width=width, dash=dash, smooth=True)

            r0 = (mid_x + pill_w / 2, y)
            r3 = (right_x - 48, cy)
            r1 = (r0[0] + (r3[0] - r0[0]) * 0.45, r0[1])
            r2 = (r3[0] - (r3[0] - r0[0]) * 0.45, r3[1])
            pts_r = sample_bezier(r0, r1, r2, r3, 18)
            c.create_line(*pts_r, fill=stroke, width=width, dash=dash, smooth=True)

        alive_packets = []
        for p in self.packets:
            p["t"] += p["speed"]
            if p["t"] >= 1.0:
                continue
            y = slot_ys[p["slot"]]
            if p["seg"] == 0:
                p0, p3 = (left_x + 48, cy), (mid_x - pill_w / 2, y)
            else:
                p0, p3 = (mid_x + pill_w / 2, y), (right_x - 48, cy)
            p1 = (p0[0] + (p3[0] - p0[0]) * 0.45, p0[1])
            p2 = (p3[0] - (p3[0] - p0[0]) * 0.45, p3[1])

            x, py = cubic_bezier(p0, p1, p2, p3, p["t"])
            tx, ty = cubic_bezier(p0, p1, p2, p3, max(0.0, p["t"] - 0.09))
            c.create_line(tx, ty, x, py, fill=p["color"], width=2.8, capstyle="round")
            c.create_oval(x - 3.2, py - 3.2, x + 3.2, py + 3.2, fill=p["color"], outline="")
            alive_packets.append(p)
        self.packets = alive_packets

        alive_ripples = []
        for rp in self.ripples:
            rp["r"] += 1.6
            if rp["r"] >= rp["max_r"]:
                continue
            r = rp["r"]
            c.create_oval(rp["x"] - r, rp["y"] - r, rp["x"] + r, rp["y"] + r, outline=rp["color"], width=1.6)
            alive_ripples.append(rp)
        self.ripples = alive_ripples

        for i, s in enumerate(self.slots):
            y = slot_ys[i]
            shake_x = 0.0
            if s["shake"] > 0.03:
                shake_x = math.sin(now * 55.0) * 4.5 * s["shake"]
                s["shake"] *= 0.88
            else:
                s["shake"] = 0.0

            x1 = mid_x - pill_w / 2 + shake_x
            y1 = y - pill_h / 2
            x2 = x1 + pill_w
            y2 = y + pill_h / 2

            bg, bd, dot, txt = PALETTE["surface"], PALETTE["border"], "#CBD5E1", PALETTE["secondary"]
            if s["state"] == "testing":
                bg, bd, dot, txt = PALETTE["accent_soft"], PALETTE["accent_border"], PALETTE["accent"], "#1E3A8A"
            elif s["state"] == "pass":
                bg, bd, dot, txt = PALETTE["pass_soft"], PALETTE["pass_border"], PALETTE["pass"], "#065F46"
            elif s["state"] == "fail":
                bg, bd, dot, txt = PALETTE["fail_soft"], PALETTE["fail_border"], PALETTE["fail"], "#991B1B"

            draw_rounded_rect(c, x1, y1, x2, y2, r=11, fill=bg, outline=bd, width=1.1)
            c.create_oval(x1 + 10, y - 3.5, x1 + 17, y + 3.5, fill=dot, outline="")
            c.create_text(x1 + 24, y, text=s["label"], anchor="w", fill=txt, font=(FONT_FAMILY, 8))

        def draw_hub(cx, hy, title, sub, accent, active):
            hw, hh = 48, 34
            if active:
                pr = 44 + math.sin(now * 4.5) * 4
                c.create_oval(cx - pr, hy - pr, cx + pr, hy + pr, outline=accent, width=1.2, dash=(3, 3))
            draw_rounded_rect(c, cx - hw, hy - hh, cx + hw, hy + hh, r=12, fill=PALETTE["surface"], outline=accent if active else "#D8DDE6", width=1.6 if active else 1.1)
            c.create_text(cx, hy - 8, text=title, fill=PALETTE["text"], font=(FONT_FAMILY, 10, "bold"))
            c.create_text(cx, hy + 11, text=sub, fill=PALETTE["secondary"], font=(FONT_FAMILY, 8))

        draw_hub(left_x, cy, "Mihomo", "并发探测中" if self.is_scanning else "本地引擎", PALETTE["accent"], self.is_scanning)
        draw_hub(right_x, cy, "IP 探针", f"通过 {self.counts['pass']}", PALETTE["pass"], self.is_scanning)

        alive_floats = []
        for fl in self.floats:
            fl["y"] -= 0.7
            fl["life"] -= 0.03
            if fl["life"] <= 0:
                continue
            c.create_text(fl["x"], fl["y"], text=fl["text"], anchor="w", fill=fl["color"], font=(FONT_FAMILY, 8, "bold"))
            alive_floats.append(fl)
        self.floats = alive_floats

        self.root.after(20, self._animate_frame)

    def _toggle_scan(self):
        if self.is_scanning:
            self.stop_event.set()
            self.stage_lbl.configure(text="●  正在安全停止扫描...", fg=PALETTE["secondary"])
            return

        self.is_scanning = True
        self.stop_event.clear()
        self.all_rows.clear()
        self.tree.delete(*self.tree.get_children())
        self.counts = {"total": 0, "alive": 0, "pass": 0, "fail": 0}
        self._update_stat_labels()
        self.progress_bg.coords(self.progress_rect, 0, 0, 0, 4)
        for i, s in enumerate(self.slots):
            s["state"] = "idle"
            s["label"] = f"通道 {i + 1}"

        self.start_btn.configure(text="停止扫描", bg=PALETTE["fail"], activebackground="#DC2626")
        mode = self.mode_var.get()
        workers = max(1, min(int(self.workers_var.get() or 8), 12))
        max_risk = float(self.risk_var.get() or 0.01)

        threading.Thread(target=self._run_scan_worker, args=(mode, workers, max_risk), daemon=True).start()

    def _emit(self, payload: dict):
        self.event_queue.put(payload)

    def _run_scan_worker(self, mode: str, worker_count: int, max_risk: float):
        proc = None
        mihomo_log_file = None
        temp_dir = None
        try:
            class _DummyArgs:
                purity_api = ""
                fallback_api = ""
                delay_url = ""

            primary_api, fallback_api, delay_url, cfg_path = scanner.load_endpoints(self.script_dir, _DummyArgs())
            if not primary_api and not fallback_api:
                self._emit({"type": "error", "text": f"未配置检测接口，请先检查 {cfg_path}"})
                return
            if not delay_url:
                self._emit({"type": "error", "text": f"未配置 delay_url，请先检查 {cfg_path}"})
                return

            profiles_yaml = os.path.join(self.clash_dir, "profiles.yaml")
            profiles_dir = os.path.join(self.clash_dir, "profiles")
            if not os.path.isfile(profiles_yaml):
                self._emit({"type": "error", "text": f"未找到 Clash 配置文件：{profiles_yaml}"})
                return

            mihomo_exe = scanner.find_mihomo_exe("")
            if not mihomo_exe:
                self._emit({"type": "error", "text": "未找到 verge-mihomo.exe，请先启动一次 Clash Verge Rev"})
                return

            subs = scanner.parse_profiles_yaml(profiles_yaml)
            self._emit({"type": "stage", "text": f"[1/5] 已读取 {len(subs)} 个远程订阅，准备启动临时检测内核..."})
            if self.stop_event.is_set():
                self._emit({"type": "stopped"})
                return

            api_port = 19098
            secret = "pureip-gui-secret"
            worker_ports = [17920 + i for i in range(worker_count)]
            temp_dir = tempfile.mkdtemp(prefix="clash_pureip_gui_")
            temp_cfg_path = os.path.join(temp_dir, "config.yaml")

            cfg_text, prov_keys = scanner.build_temp_mihomo_config(
                subs, profiles_dir, temp_dir, api_port, secret, worker_ports, delay_url
            )
            with open(temp_cfg_path, "w", encoding="utf-8") as f:
                f.write(cfg_text)

            log_path = os.path.join(temp_dir, "mihomo.log")
            mihomo_log_file = open(log_path, "w", encoding="utf-8")

            self._emit({"type": "stage", "text": f"[2/5] 正在启动临时 Mihomo 实例（并发 {worker_count} 通道）..."})
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                [mihomo_exe, "-d", temp_dir, "-f", temp_cfg_path],
                stdout=mihomo_log_file,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )

            ready = False
            for _ in range(40):
                if self.stop_event.is_set():
                    self._emit({"type": "stopped"})
                    return
                if proc.poll() is not None:
                    break
                try:
                    scanner.api_request(api_port, secret, "GET", "/version", timeout=2.0)
                    ready = True
                    break
                except Exception:
                    time.sleep(0.3)

            if not ready:
                self._emit({"type": "error", "text": "临时 Mihomo 启动失败或超时，请检查端口占用"})
                return

            proxies_resp = scanner.api_request(api_port, secret, "GET", "/proxies", timeout=10.0)
            all_prefixed_nodes = proxies_resp.get("proxies", {}).get("W0", {}).get("all", [])
            prefix_map = [(f"[{sub['name']}] ", sub["name"]) for _, sub in prov_keys]
            candidate_nodes = []
            for full_name in all_prefixed_nodes:
                sub_name, orig_name = "Unknown", full_name
                for pfx, sname in prefix_map:
                    if full_name.startswith(pfx):
                        sub_name = sname
                        orig_name = full_name[len(pfx):]
                        break
                if scanner.JUNK_NODE_RE.search(orig_name):
                    continue
                candidate_nodes.append((sub_name, orig_name, full_name))

            self._emit({"type": "counts", "total": len(candidate_nodes), "alive": 0})
            self._emit({"type": "stage", "text": f"[3/5] 发现 {len(candidate_nodes)} 个有效候选节点，正在并发测速..."})

            encoded_delay_url = urllib.parse.quote(delay_url, safe="")
            alive_nodes = []
            cand_map = {full_name: (sub_name, orig_name) for sub_name, orig_name, full_name in candidate_nodes}

            for idx, (key, sub) in enumerate(prov_keys):
                if self.stop_event.is_set():
                    self._emit({"type": "stopped"})
                    return
                self._emit({"type": "testing", "worker": idx % worker_count, "node_name": f"测速 · {sub['name']}"})
                try:
                    scanner.api_request(
                        api_port,
                        secret,
                        "GET",
                        f"/providers/proxies/{key}/healthcheck?timeout=5000&url={encoded_delay_url}",
                        timeout=35.0,
                    )
                    pinfo = scanner.api_request(api_port, secret, "GET", f"/providers/proxies/{key}", timeout=10.0)
                    for px in pinfo.get("proxies", []):
                        fname = px.get("name", "")
                        hist = px.get("history") or []
                        delay = hist[-1].get("delay", 0) if hist else 0
                        if fname in cand_map and delay and delay > 0:
                            sname, oname = cand_map[fname]
                            alive_nodes.append((sname, oname, fname, int(delay)))
                    self._emit({"type": "counts", "alive": len(alive_nodes)})
                except Exception:
                    pass

            self._emit({
                "type": "stage",
                "text": f"[4/5] 测速完成：{len(alive_nodes)}/{len(candidate_nodes)} 连通，正在实测出口 IP 纯净度（{mode}）...",
            })

            results = []
            results_lock = threading.Lock()
            queue_items = list(alive_nodes)
            queue_lock = threading.Lock()

            def worker_loop(worker_idx: int):
                group_name = f"W{worker_idx}"
                port = worker_ports[worker_idx]
                while not self.stop_event.is_set():
                    with queue_lock:
                        if not queue_items:
                            return
                        sub_name, orig_name, full_name, delay = queue_items.pop(0)

                    self._emit({"type": "testing", "worker": worker_idx, "node_name": orig_name})
                    try:
                        scanner.api_request(api_port, secret, "PUT", f"/proxies/{group_name}", {"name": full_name}, timeout=5.0)
                        info = scanner.check_ip_purity_via_worker(port, primary_api, fallback_api, timeout=8.0)
                    except Exception:
                        info = None

                    passed, reason = scanner.evaluate_purity(info, mode, max_risk)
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
                        "verdict": "PASS" if passed else "FAIL",
                        "reason": reason,
                    }
                    with results_lock:
                        results.append(row)
                    self._emit({"type": "result", "worker": worker_idx, "row": row})

            threads = [threading.Thread(target=worker_loop, args=(i,)) for i in range(worker_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            if self.stop_event.is_set():
                self._emit({"type": "stopped"})
                return

            results.sort(key=lambda r: (0 if r["verdict"] == "PASS" else 1, float(r["risk_score"] or 9.9), r["delay_ms"]))
            csv_path = os.path.join(self.script_dir, "purity_report.csv")
            fieldnames = [
                "subscription", "node_name", "delay_ms", "exit_ip", "country", "isp",
                "ip_type", "is_datacenter", "is_vpn", "is_proxy", "is_abuser",
                "risk_score", "source", "verdict", "reason",
            ]
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(results)

            passed_by_sub = {}
            for r in results:
                if r["verdict"] == "PASS":
                    passed_by_sub.setdefault(r["subscription"], []).append(r["node_name"])
            total_passed = sum(len(v) for v in passed_by_sub.values())

            yaml_path = os.path.join(self.script_dir, "PureIP_Aggregate.yaml")
            if total_passed > 0:
                scanner.generate_aggregate_yaml(yaml_path, prov_keys, passed_by_sub, delay_url)
                updated_targets, _, verge_running, updated_existing = scanner.install_to_clash_verge(
                    self.clash_dir, yaml_path, silent=True
                )
                names = ", ".join(f"{t['name']}({t['file']})" for t in updated_targets)
                if updated_existing:
                    detail = f"已筛出 {total_passed} 个纯净节点，并自动原地更新已导入配置：{names}"
                elif verge_running:
                    detail = f"已筛出 {total_passed} 个纯净节点并生成 PureIP_Aggregate.yaml；首次使用请拖入 Clash Verge「订阅」页"
                else:
                    detail = f"已筛出 {total_passed} 个纯净节点，并自动导入 Clash Verge：{names}"
            else:
                detail = "当前筛选条件下未命中纯净节点，可尝试放宽为「标准纯净」或调高风控阈值后重试"

            self._emit({
                "type": "done",
                "passed": total_passed,
                "summary": f"[5/5] 筛选完成 · 通过 {total_passed} 个 / 连通 {len(alive_nodes)} 个",
                "detail": detail,
            })

        except Exception as e:
            self._emit({"type": "error", "text": f"扫描异常：{e}"})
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
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def _poll_events(self):
        try:
            for _ in range(30):
                ev = self.event_queue.get_nowait()
                et = ev.get("type")
                if et == "stage":
                    self.stage_lbl.configure(text=f"●  {ev['text']}", fg=PALETTE["accent"])
                elif et == "counts":
                    if "total" in ev:
                        self.counts["total"] = ev["total"]
                    if "alive" in ev:
                        self.counts["alive"] = ev["alive"]
                    self._update_stat_labels()
                elif et == "testing":
                    self._trigger_testing(ev["worker"], ev["node_name"])
                elif et == "result":
                    r = ev["row"]
                    if r["verdict"] == "PASS":
                        self.counts["pass"] += 1
                        self._pulse_stat_card("pass", PALETTE["pass"])
                    else:
                        self.counts["fail"] += 1
                        self._pulse_stat_card("fail", PALETTE["fail"])
                    self._update_stat_labels()
                    self._trigger_result(ev["worker"], r["verdict"])
                    self._prepend_row(r)
                elif et == "done":
                    self.is_scanning = False
                    self.start_btn.configure(text="开始扫描", bg=PALETTE["text"], activebackground="#1F2937")
                    w = max(1, self.progress_bg.winfo_width())
                    self.progress_bg.coords(self.progress_rect, 0, 0, w, 4)
                    self.stage_lbl.configure(text=f"●  {ev['summary']}", fg=PALETTE["pass_dark"])
                    messagebox.showinfo("扫描完成", ev["detail"])
                elif et == "error":
                    self.is_scanning = False
                    self.start_btn.configure(text="开始扫描", bg=PALETTE["text"], activebackground="#1F2937")
                    self.stage_lbl.configure(text=f"●  {ev['text']}", fg=PALETTE["fail_dark"])
                    messagebox.showerror("扫描异常", ev["text"])
                elif et == "stopped":
                    self.is_scanning = False
                    self.start_btn.configure(text="开始扫描", bg=PALETTE["text"], activebackground="#1F2937")
                    self.stage_lbl.configure(text="●  已手动停止扫描", fg=PALETTE["secondary"])
        except queue.Empty:
            pass
        self.root.after(30, self._poll_events)

    def _open_schedule_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("Windows 定时自动更新")
        dlg.geometry("450x410")
        dlg.configure(bg=PALETTE["surface"])
        dlg.transient(self.root)
        dlg.grab_set()

        wrap = tk.Frame(dlg, bg=PALETTE["surface"], padx=20, pady=16)
        wrap.pack(fill="both", expand=True)

        tk.Label(wrap, text="定时自动扫描并原地更新已导入节点", bg=PALETTE["surface"], fg=PALETTE["text"], font=(FONT_FAMILY, 11, "bold")).pack(anchor="w", pady=(0, 8))

        status_text = tk.Text(wrap, height=5, bg=PALETTE["subtle"], fg=PALETTE["secondary"], bd=1, relief="solid", font=(FONT_FAMILY, 8), wrap="word")
        status_text.pack(fill="x", pady=(0, 12))

        def refresh_status():
            lines = []
            if os.name == "nt":
                res = subprocess.run(
                    ["schtasks", "/Query", "/TN", scanner.SCHEDULE_TASK_NAME, "/V", "/FO", "LIST"],
                    capture_output=True, text=True, errors="replace",
                )
                if res.returncode == 0:
                    for ln in res.stdout.splitlines():
                        if any(k in ln for k in ("TaskName", "Status", "Next Run Time", "Last Run Time", "Schedule Type", "Start Time", "任务名", "状态", "下次运行时间", "上次运行时间", "计划类型", "开始时间")):
                            lines.append(ln.strip())
                else:
                    lines.append("当前尚未设置 Windows 定时任务。")
            else:
                lines.append("定时任务快捷配置仅支持 Windows 系统。")

            hist_path = os.path.join(self.script_dir, "schedule_history.log")
            if os.path.isfile(hist_path):
                try:
                    with open(hist_path, "r", encoding="utf-8", errors="replace") as f:
                        recent = f.readlines()[-4:]
                    if recent:
                        lines.append("最近记录：" + " | ".join(r.strip() for r in recent))
                except Exception:
                    pass
            status_text.configure(state="normal")
            status_text.delete("1.0", "end")
            status_text.insert("1.0", "\n".join(lines))
            status_text.configure(state="disabled")

        refresh_status()

        freq_var = tk.StringVar(value="DAILY")
        time_var = tk.StringVar(value="04:00")
        interval_var = tk.IntVar(value=1)
        profile_var = tk.StringVar(value="")

        form = tk.Frame(wrap, bg=PALETTE["surface"])
        form.pack(fill="x")

        tk.Label(form, text="执行频率 (DAILY / HOURLY / WEEKLY)", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(form, textvariable=freq_var, values=("DAILY", "HOURLY", "WEEKLY"), state="readonly", width=18).grid(row=0, column=1, sticky="ew", padx=(10, 0), pady=4)

        tk.Label(form, text="起始时间 (24h HH:MM)", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).grid(row=1, column=0, sticky="w", pady=4)
        tk.Entry(form, textvariable=time_var, bd=1, relief="solid", font=(FONT_FAMILY, 9)).grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=4)

        tk.Label(form, text="间隔步长 (小时/天)", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).grid(row=2, column=0, sticky="w", pady=4)
        tk.Spinbox(form, from_=1, to=23, textvariable=interval_var, bd=1, relief="solid", font=(FONT_FAMILY, 9)).grid(row=2, column=1, sticky="ew", padx=(10, 0), pady=4)

        tk.Label(form, text="指定配置名 (留空自动识别)", bg=PALETTE["surface"], fg=PALETTE["secondary"], font=(FONT_FAMILY, 8)).grid(row=3, column=0, sticky="w", pady=4)
        tk.Entry(form, textvariable=profile_var, bd=1, relief="solid", font=(FONT_FAMILY, 9)).grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=4)
        form.columnconfigure(1, weight=1)

        btn_row = tk.Frame(wrap, bg=PALETTE["surface"])
        btn_row.pack(fill="x", pady=(16, 0))

        def save_sched():
            ok = scanner.install_windows_schedule(
                self.scanner_script,
                freq=freq_var.get(),
                start_time=time_var.get().strip() or "04:00",
                interval=max(1, int(interval_var.get() or 1)),
                mode=self.mode_var.get(),
                max_risk=float(self.risk_var.get() or 0.01),
                workers=max(1, min(int(self.workers_var.get() or 8), 12)),
                clash_dir=self.clash_dir,
                profile_name=profile_var.get().strip(),
            )
            refresh_status()
            if ok:
                messagebox.showinfo("成功", "Windows 定时任务已保存！", parent=dlg)
            else:
                messagebox.showerror("失败", "保存定时任务失败，请检查时间格式（HH:MM）。", parent=dlg)

        def remove_sched():
            ok = scanner.remove_windows_schedule()
            refresh_status()
            messagebox.showinfo("提示", "已取消定时任务。" if ok else "当前未找到已创建的定时任务。", parent=dlg)

        tk.Button(btn_row, text="取消定时", bg=PALETTE["surface"], fg=PALETTE["fail_dark"], bd=1, relief="solid", padx=10, pady=5, cursor="hand2", font=(FONT_FAMILY, 9), command=remove_sched).pack(side="left")
        tk.Button(btn_row, text="保存计划", bg=PALETTE["text"], fg="#FFFFFF", bd=0, padx=14, pady=5, cursor="hand2", font=(FONT_FAMILY, 9, "bold"), command=save_sched).pack(side="right")
        tk.Button(btn_row, text="关闭", bg=PALETTE["surface"], fg=PALETTE["text"], bd=1, relief="solid", padx=12, pady=5, cursor="hand2", font=(FONT_FAMILY, 9), command=dlg.destroy).pack(side="right", padx=(0, 8))

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    PureIPApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
