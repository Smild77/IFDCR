"""IFDCR desktop app (tkinter). Step-by-step field check:
Setup -> Front panel (IFD only) -> Network -> Device -> Summary."""
from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import traceback
from tkinter import ttk, messagebox, font as tkfont
from tkinter.scrolledtext import ScrolledText

from . import __version__, delta, diagnosis, excel, modbus, net, usb485
from .diagnosis import PASS, INFO, WARN, FAIL
from .i18n import t, has, set_language, get_language, LANGUAGES
from .paths import data_dir, logs_dir
from .session import Session, KIND_IFD, KIND_PLC_LAN, TAP_DIRECT, TAP_SWITCH

log = logging.getLogger("ifdcr.gui")

COLORS = {PASS: "#1a7f37", INFO: "#0969da", WARN: "#9a6700", FAIL: "#cf222e"}
ICONS = {PASS: "✔", INFO: "ℹ", WARN: "⚠", FAIL: "✖"}
ACCENT = "#1F4E78"
HEX_DIGITS = [""] + [f"{i:X}" for i in range(16)]
FONT_CANDIDATES = {
    "en": ["Segoe UI", "Noto Sans", "DejaVu Sans"],
    "th": ["Leelawadee UI", "Tahoma", "Noto Sans Thai", "Loma", "Garuda", "DejaVu Sans"],
    "zh": ["Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei",
           "DejaVu Sans"],
}


def parse_int(text: str) -> int | None:
    text = text.strip().lower()
    try:
        return int(text, 16) if text.startswith("0x") else int(text)
    except ValueError:
        return None


def finding_where(f) -> str:
    key = "f." + f.key + ".where"
    return t(key, **f.params) if has(key) else ""


def finding_fix(f) -> str:
    key = "f." + f.key + ".fix"
    return t(key, **f.params) if has(key) else ""


def _parse_float(text: str) -> float | None:
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        return None


def open_path(path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # noqa: S606 (opening our own results/log folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as e:
        messagebox.showerror("IFDCR", str(e))


class App(tk.Tk):
    STEPS = ["setup", "panel", "network", "device", "summary"]

    def __init__(self):
        super().__init__()
        self.session = Session()
        self.step = 0
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.saved = False
        self.suggestion: tuple[int, str] | None = None
        # Use the screen height a laptop actually has (taskbar + title bar ≈ 90 px).
        h = max(600, min(780, self.winfo_screenheight() - 90))
        w = max(940, min(1100, self.winfo_screenwidth() - 40))
        self.geometry(f"{w}x{h}+20+10")
        self.minsize(900, 580)
        try:
            ttk.Style(self).theme_use("vista" if sys.platform.startswith("win") else "clam")
        except tk.TclError:
            pass
        self._apply_fonts()
        self._build_chrome()
        self.show_step(0)
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if net.pending_restore():
            self.after(500, self._ask_restore_on_start)

    # ------------------------------------------------------------ fonts/i18n
    def _apply_fonts(self) -> None:
        families = set(tkfont.families(self))
        fam = next((f for f in FONT_CANDIDATES[get_language()] if f in families), None)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            try:
                f = tkfont.nametofont(name)
                if fam:
                    f.configure(family=fam)
                f.configure(size=10)
            except tk.TclError:
                pass
        self.family = fam or tkfont.nametofont("TkDefaultFont").actual("family")
        self.f_title = (self.family, 15, "bold")
        self.f_h2 = (self.family, 12, "bold")
        self.f_bold = (self.family, 10, "bold")
        self.f_small = (self.family, 9)
        self.f_mono = ("Consolas" if sys.platform.startswith("win") else "DejaVu Sans Mono", 9)

    def _change_language(self, _evt=None) -> None:
        code = {v: k for k, v in LANGUAGES.items()}.get(self.lang_var.get(), "en")
        self._commit_step()
        set_language(code)
        self._apply_fonts()
        for w in self.winfo_children():
            w.destroy()
        self._build_chrome()
        self.show_step(self.step)

    # ---------------------------------------------------------------- chrome
    def _build_chrome(self) -> None:
        self.title(f"IFDCR {__version__} — {t('app.subtitle')}")
        menubar = tk.Menu(self)
        tools = tk.Menu(menubar, tearoff=False)
        tools.add_command(label=t("menu.usb485"), command=self._open_usb485)
        tools.add_separator()
        tools.add_command(label=t("menu.restore_ip"), command=self._restore_ip)
        tools.add_separator()
        tools.add_command(label=t("menu.open_results"), command=lambda: open_path(data_dir()))
        tools.add_command(label=t("menu.open_logs"), command=lambda: open_path(logs_dir()))
        menubar.add_cascade(label=t("menu.tools"), menu=tools)
        helpm = tk.Menu(menubar, tearoff=False)
        helpm.add_command(label=t("menu.about"), command=self._about)
        menubar.add_cascade(label=t("menu.help"), menu=helpm)
        self.config(menu=menubar)

        header = tk.Frame(self, bg=ACCENT)
        header.pack(fill="x")
        tk.Label(header, text="IFDCR", bg=ACCENT, fg="white", font=self.f_title).pack(
            side="left", padx=(16, 8), pady=10)
        tk.Label(header, text=t("app.subtitle"), bg=ACCENT, fg="#cfe0f1",
                 font=self.f_small).pack(side="left", pady=10)
        self.lang_var = tk.StringVar(value=LANGUAGES[get_language()])
        cb = ttk.Combobox(header, textvariable=self.lang_var, values=list(LANGUAGES.values()),
                          state="readonly", width=9)
        cb.pack(side="right", padx=16)
        cb.bind("<<ComboboxSelected>>", self._change_language)
        tk.Label(header, text="🌐", bg=ACCENT, fg="white").pack(side="right")

        footer = ttk.Frame(self, padding=(12, 8))
        footer.pack(fill="x", side="bottom")
        ttk.Separator(self).pack(fill="x", side="bottom")
        self.btn_back = ttk.Button(footer, text="◀ " + t("btn.back"), command=self.back)
        self.btn_back.pack(side="left")
        self.btn_next = ttk.Button(footer, text=t("btn.next") + " ▶", command=self.next)
        self.btn_next.pack(side="right")
        self.status = ttk.Label(footer, text=t("footer.readonly"), foreground="#57606a",
                                font=self.f_small)
        self.status.pack(side="left", padx=16)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.nav = tk.Frame(body, width=190, bg="#f3f5f8")
        self.nav.pack(side="left", fill="y")
        self.nav.pack_propagate(False)
        self.content = ttk.Frame(body, padding=(18, 14))
        self.content.pack(side="left", fill="both", expand=True)


    def _visible_steps(self) -> list[str]:
        return [s for s in self.STEPS if not (s == "panel" and self.session.kind == KIND_PLC_LAN)]

    def _draw_nav(self) -> None:
        for w in self.nav.winfo_children():
            w.destroy()
        tk.Label(self.nav, text=t("nav.title"), bg="#f3f5f8", fg="#57606a",
                 font=self.f_small).pack(anchor="w", padx=14, pady=(16, 8))
        steps = self._visible_steps()
        cur = self.STEPS[self.step]
        cur_i = steps.index(cur) if cur in steps else 0
        for i, s in enumerate(steps):
            active = s == cur
            done = i < cur_i
            bg = ACCENT if active else "#f3f5f8"
            fg = "white" if active else ("#1a7f37" if done else "#24292f")
            mark = "✔" if done else str(i + 1)
            tk.Label(self.nav, text=f"  {mark}   {t('step.' + s)}", anchor="w", bg=bg, fg=fg,
                     font=self.f_bold if active else None, padx=6, pady=8).pack(fill="x", padx=6)

    # ---------------------------------------------------------------- steps
    def show_step(self, idx: int) -> None:
        self.step = idx
        for w in self.content.winfo_children():
            w.destroy()
        self._draw_nav()
        name = self.STEPS[idx]
        getattr(self, f"_step_{name}")()
        steps = self._visible_steps()
        self.btn_back.state(["!disabled"] if steps.index(name) > 0 else ["disabled"])
        if name == "summary":
            self.btn_next.state(["disabled"])
        else:
            self.btn_next.state(["!disabled"])

    def _go(self, delta_steps: int) -> None:
        steps = self._visible_steps()
        cur = self.STEPS[self.step]
        i = steps.index(cur) + delta_steps
        if 0 <= i < len(steps):
            self.show_step(self.STEPS.index(steps[i]))

    def next(self) -> None:
        if self.busy:
            return
        if not self._commit_step(validate=True):
            return
        self._go(1)

    def back(self) -> None:
        if self.busy:
            return
        self._commit_step()
        self._go(-1)

    def _commit_step(self, validate: bool = False) -> bool:
        fn = getattr(self, f"_commit_{self.STEPS[self.step]}", None)
        return fn(validate) if fn else True

    def _heading(self, key: str, sub_key: str | None = None) -> None:
        ttk.Label(self.content, text=t(key), font=self.f_h2).pack(anchor="w")
        if sub_key:
            ttk.Label(self.content, text=t(sub_key), foreground="#57606a",
                      wraplength=780, justify="left").pack(anchor="w", pady=(2, 10))

    # ---- 1. setup
    def _step_setup(self) -> None:
        s = self.session
        if s.previous:
            tk.Label(self.content, text="⇄  " + t("sum.compare_note", tap=t("tap." + s.previous["tap"]),
                                                   time=s.previous["time"]),
                     bg="#ddf4ff", fg=ACCENT, anchor="w", padx=10, pady=6).pack(fill="x", pady=(0, 8))
        self._heading("setup.title", "setup.sub")
        form = ttk.Frame(self.content)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        self.v_machine = tk.StringVar(value=s.machine)
        self.v_kind = tk.StringVar(value=s.kind)
        self.v_ip = tk.StringVar(value=s.expected_ip)
        self.v_plc = tk.StringVar(value=str(s.plc_unit))
        self.v_adapter = tk.StringVar(value=s.adapter)

        r = 0
        ttk.Label(form, text=t("setup.machine")).grid(row=r, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.v_machine, width=30).grid(row=r, column=1, sticky="w")
        r += 1
        choices = ttk.Frame(form)
        choices.grid(row=r, column=0, columnspan=2, sticky="we", pady=4)
        kf = ttk.LabelFrame(choices, text=t("setup.kind"), padding=(8, 4))
        kf.pack(side="left", fill="both", expand=True)
        ttk.Radiobutton(kf, text=t("kind.ifd_long"), value=KIND_IFD,
                        variable=self.v_kind).pack(anchor="w")
        ttk.Radiobutton(kf, text=t("kind.plc_lan_long"), value=KIND_PLC_LAN,
                        variable=self.v_kind).pack(anchor="w")
        ttk.Label(kf, text=t("setup.kind_hint"), foreground="#57606a", wraplength=360,
                  justify="left", font=self.f_small).pack(anchor="w")
        self.v_tap = tk.StringVar(value=s.tap)
        tf = ttk.LabelFrame(choices, text=t("setup.tap"), padding=(8, 4))
        tf.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Radiobutton(tf, text=t("tap.direct_long"), value=TAP_DIRECT,
                        variable=self.v_tap).pack(anchor="w")
        ttk.Radiobutton(tf, text=t("tap.switch_long"), value=TAP_SWITCH,
                        variable=self.v_tap).pack(anchor="w")
        ttk.Label(tf, text=t("setup.tap_hint"), foreground="#57606a", wraplength=360,
                  justify="left", font=self.f_small).pack(anchor="w")
        r += 1
        ttk.Label(form, text=t("setup.ip")).grid(row=r, column=0, sticky="w", pady=3)
        ipf = ttk.Frame(form)
        ipf.grid(row=r, column=1, sticky="w")
        ttk.Entry(ipf, textvariable=self.v_ip, width=18).pack(side="left")
        ttk.Label(ipf, text=t("setup.ip_hint", ip=net.FACTORY_IP), foreground="#57606a",
                  font=self.f_small).pack(side="left", padx=8)
        r += 1
        ttk.Label(form, text=t("setup.plc_id")).grid(row=r, column=0, sticky="w", pady=3)
        pf = ttk.Frame(form)
        pf.grid(row=r, column=1, sticky="w")
        ttk.Spinbox(pf, from_=0, to=247, textvariable=self.v_plc, width=6).pack(side="left")
        ttk.Label(pf, text=t("setup.plc_id_hint"), foreground="#57606a",
                  font=self.f_small).pack(side="left", padx=8)
        r += 1
        ttk.Label(form, text=t("setup.adapter")).grid(row=r, column=0, sticky="w", pady=3)
        af = ttk.Frame(form)
        af.grid(row=r, column=1, sticky="we")
        self.cb_adapter = ttk.Combobox(af, textvariable=self.v_adapter, state="readonly", width=44)
        self.cb_adapter.pack(side="left")
        ttk.Button(af, text=t("btn.refresh"), command=self._refresh_adapters).pack(side="left", padx=6)
        r += 1
        self.lbl_adapter = ttk.Label(form, text="", font=self.f_small)
        self.lbl_adapter.grid(row=r, column=1, sticky="w")
        self.cb_adapter.bind("<<ComboboxSelected>>", lambda e: self._show_adapter_state())
        self._refresh_adapters()

        if not hasattr(self, "adv_open"):
            self.adv_open = False
        defaults = Session()
        if (s.probe_address, s.probe_fc, s.modbus_port, s.sys_regs, s.sys_timeout) != (
                defaults.probe_address, defaults.probe_fc, defaults.modbus_port,
                defaults.sys_regs, defaults.sys_timeout):
            self.adv_open = True   # never hide values someone changed
        self.btn_adv = ttk.Button(self.content, command=self._toggle_advanced,
                                  text=("▾ " if self.adv_open else "▸ ") + t("setup.advanced"))
        self.btn_adv.pack(anchor="w", pady=(8, 0))
        adv = ttk.Frame(self.content, padding=(10, 6), relief="groove")
        self.adv_frame = adv
        if self.adv_open:
            adv.pack(fill="x", pady=(4, 0))
        self.v_addr = tk.StringVar(value=f"0x{s.probe_address:04X}")
        self.v_fc = tk.StringVar(value=str(s.probe_fc))
        self.v_port = tk.StringVar(value=str(s.modbus_port))
        ttk.Label(adv, text=t("setup.probe_addr")).grid(row=0, column=0, sticky="w")
        ttk.Entry(adv, textvariable=self.v_addr, width=10).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(adv, text=t("setup.probe_addr_hint"), foreground="#57606a", wraplength=470,
                  justify="left", font=self.f_small).grid(row=0, column=2, sticky="w")
        ttk.Label(adv, text=t("setup.fc")).grid(row=1, column=0, sticky="w", pady=4)
        fcf = ttk.Frame(adv)
        fcf.grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Radiobutton(fcf, text="03 Holding", value="3", variable=self.v_fc).pack(side="left")
        ttk.Radiobutton(fcf, text="04 Input", value="4", variable=self.v_fc).pack(side="left", padx=8)
        ttk.Label(adv, text=t("setup.port")).grid(row=2, column=0, sticky="w")
        ttk.Entry(adv, textvariable=self.v_port, width=10).grid(row=2, column=1, sticky="w", padx=6)
        self.v_sys_regs = tk.StringVar(value=str(s.sys_regs))
        self.v_sys_to = tk.StringVar(value=f"{s.sys_timeout:g}")
        ttk.Label(adv, text=t("setup.sys_regs")).grid(row=3, column=0, sticky="w", pady=(4, 0))
        sf = ttk.Frame(adv)
        sf.grid(row=3, column=1, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Entry(sf, textvariable=self.v_sys_regs, width=7).pack(side="left", padx=6)
        ttk.Label(sf, text=t("setup.sys_timeout")).pack(side="left", padx=(12, 4))
        ttk.Entry(sf, textvariable=self.v_sys_to, width=5).pack(side="left")
        ttk.Label(sf, text=t("setup.sys_hint"), foreground="#57606a", wraplength=330,
                  justify="left", font=self.f_small).pack(side="left", padx=8)

    def _toggle_advanced(self) -> None:
        self.adv_open = not self.adv_open
        if self.adv_open:
            self.adv_frame.pack(fill="x", pady=(4, 0))
        else:
            self.adv_frame.pack_forget()
        self.btn_adv.configure(text=("▾ " if self.adv_open else "▸ ") + t("setup.advanced"))

    def _refresh_adapters(self) -> None:
        try:
            self.adapters = net.list_adapters()
        except Exception as e:  # psutil failure should not kill the app
            log.exception("list adapters")
            self.adapters = []
            messagebox.showerror("IFDCR", str(e))
        names = [a.name for a in self.adapters]
        self.cb_adapter["values"] = names
        if self.v_adapter.get() not in names:
            wired_up = [a.name for a in self.adapters if a.looks_wired]
            self.v_adapter.set(wired_up[0] if wired_up else (names[0] if names else ""))
        self._show_adapter_state()

    def _show_adapter_state(self) -> None:
        a = next((a for a in getattr(self, "adapters", []) if a.name == self.v_adapter.get()), None)
        if not a:
            self.lbl_adapter.configure(text="", foreground="#57606a")
            return
        ips = ", ".join(f"{ip}/{m}" for ip, m in a.ipv4) or "-"
        if a.is_up:
            self.lbl_adapter.configure(text=t("setup.adapter_up", speed=a.speed_mbps, ips=ips),
                                       foreground=COLORS[PASS])
        else:
            self.lbl_adapter.configure(text=t("setup.adapter_down"), foreground=COLORS[FAIL])

    def _commit_setup(self, validate: bool = False) -> bool:
        s = self.session
        ip = self.v_ip.get().strip()
        plc = parse_int(self.v_plc.get())
        addr = parse_int(self.v_addr.get())
        port = parse_int(self.v_port.get())
        if validate:
            if ip and not net.valid_ip(ip):
                messagebox.showwarning("IFDCR", t("err.bad_ip"))
                return False
            if plc is None or not 0 <= plc <= 247:
                messagebox.showwarning("IFDCR", t("err.bad_plc_id"))
                return False
            if addr is None or not 0 <= addr <= 0xFFFF:
                messagebox.showwarning("IFDCR", t("err.bad_addr"))
                return False
            if port is None or not 1 <= port <= 65535:
                messagebox.showwarning("IFDCR", t("err.bad_port"))
                return False
            if not self.v_adapter.get():
                messagebox.showwarning("IFDCR", t("err.no_adapter"))
                return False
            if self.v_tap.get() == TAP_SWITCH and not ip:
                messagebox.showwarning("IFDCR", t("err.switch_needs_ip"))
                return False
            regs, to = parse_int(self.v_sys_regs.get()), _parse_float(self.v_sys_to.get())
            if regs is None or not 1 <= regs <= 10000 or to is None or not 0.1 <= to <= 60:
                messagebox.showwarning("IFDCR", t("err.bad_sys"))
                return False
        if (ip != s.expected_ip or self.v_kind.get() != s.kind
                or self.v_adapter.get() != s.adapter or self.v_tap.get() != s.tap):
            s.reset_results()
        s.tap = self.v_tap.get()
        regs, to = parse_int(self.v_sys_regs.get()), _parse_float(self.v_sys_to.get())
        if regs and 1 <= regs <= 10000:
            s.sys_regs = regs
        if to and 0.1 <= to <= 60:
            s.sys_timeout = to
        s.machine = self.v_machine.get().strip()
        s.kind = self.v_kind.get()
        s.expected_ip = ip
        s.adapter = self.v_adapter.get()
        if plc is not None:
            s.plc_unit = plc
        if addr is not None:
            s.probe_address = addr
        s.probe_fc = 4 if self.v_fc.get() == "4" else 3
        if port is not None:
            s.modbus_port = port
        return True

    # ---- 2. front panel
    def _step_panel(self) -> None:
        p = self.session.panel
        self._heading("panel.title", "panel.sub")
        cols = ttk.Frame(self.content)
        cols.pack(fill="both", expand=True)
        left = ttk.Frame(cols)
        left.pack(side="left", fill="y", anchor="n")
        right = ttk.LabelFrame(cols, text=t("panel.meaning"), padding=10)
        right.pack(side="left", fill="both", expand=True, padx=(18, 0))

        leds = ttk.LabelFrame(left, text=t("panel.leds"), padding=10)
        leds.pack(fill="x")
        self.v_power = tk.StringVar(value=p.power or "")
        self.v_rs485 = tk.StringVar(value=p.rs485 or "")
        self.v_link = tk.StringVar(value=p.link or "")
        rows = [("POWER", self.v_power, ["", "on", "off"]),
                ("RS485", self.v_rs485, ["", "blink", "on", "off"]),
                ("LINK/ACT", self.v_link, ["", "blink", "on", "off"])]
        for i, (name, var, states) in enumerate(rows):
            ttk.Label(leds, text=name, font=self.f_bold, width=9).grid(row=i, column=0, sticky="w", pady=3)
            for j, st in enumerate(states):
                ttk.Radiobutton(leds, text=t("led." + (st or "unknown")), value=st, variable=var,
                                command=self._panel_changed).grid(row=i, column=j + 1, sticky="w", padx=4)

        disp = ttk.LabelFrame(left, text=t("panel.display"), padding=10)
        disp.pack(fill="x", pady=10)
        self.v_display = tk.StringVar(value=p.display)
        e = ttk.Entry(disp, textvariable=self.v_display, width=5, font=self.f_h2)
        e.pack(side="left")
        ttk.Label(disp, text=t("panel.display_hint"), foreground="#57606a",
                  font=self.f_small).pack(side="left", padx=8)
        self.v_display.trace_add("write", lambda *a: self._panel_changed())

        kn = ttk.LabelFrame(left, text=t("panel.knobs"), padding=10)
        kn.pack(fill="x")
        self.v_ahi = tk.StringVar(value=p.addr_hi)
        self.v_alo = tk.StringVar(value=p.addr_lo)
        self.v_kfmt = tk.StringVar(value=p.fmt)
        self.v_kbaud = tk.StringVar(value=p.baud)
        self.knob_labels = {}
        knobs = [("SLAVE ADDRESS ×16¹", self.v_ahi, "addr"), ("SLAVE ADDRESS ×16⁰", self.v_alo, "addr"),
                 ("DATA FORMAT", self.v_kfmt, "fmt"), ("BAUDRATE", self.v_kbaud, "baud")]
        for i, (name, var, kind) in enumerate(knobs):
            ttk.Label(kn, text=name).grid(row=i, column=0, sticky="w", pady=3)
            cb = ttk.Combobox(kn, textvariable=var, values=HEX_DIGITS, width=4, state="readonly")
            cb.grid(row=i, column=1, padx=6)
            cb.bind("<<ComboboxSelected>>", lambda e: self._panel_changed())
            lbl = ttk.Label(kn, text="", foreground="#57606a", width=24)
            lbl.grid(row=i, column=2, sticky="w")
            self.knob_labels[(name, kind)] = lbl

        self.panel_text = self._findings_text(right, height=16)
        self._panel_changed()

    def _commit_panel(self, validate: bool = False) -> bool:
        p = self.session.panel
        p.power = self.v_power.get() or None
        p.rs485 = self.v_rs485.get() or None
        p.link = self.v_link.get() or None
        p.display = self.v_display.get().strip().upper()[:2]
        p.addr_hi, p.addr_lo = self.v_ahi.get(), self.v_alo.get()
        p.fmt, p.baud = self.v_kfmt.get(), self.v_kbaud.get()
        return True

    def _panel_changed(self) -> None:
        self._commit_panel()
        p = self.session.panel
        addr = delta.knob_address(p.addr_hi, p.addr_lo)
        for (name, kind), lbl in self.knob_labels.items():
            if kind == "addr":
                txt = (f"→ {t('panel.address')} {addr} (0x{addr:02X})" if addr is not None and "16⁰" in name
                       else "")
            elif kind == "fmt":
                txt = f"→ {delta.FORMAT_KNOB.get(p.fmt, t('panel.invalid'))}" if p.fmt else ""
            else:
                txt = (f"→ {delta.BAUD_KNOB[p.baud]} bps" if p.baud in delta.BAUD_KNOB
                       else f"→ {t('panel.not_in_manual')}" if p.baud == "0"
                       else (f"→ {t('panel.invalid')}" if p.baud else ""))
            lbl.configure(text=txt)
        tmp = Session(kind=KIND_IFD, panel=p)
        self._render_findings(self.panel_text, diagnosis.diagnose(tmp), empty_key="panel.empty")

    # ---- 3. network
    def _step_network(self) -> None:
        self._heading("net.title", "net.sub")
        bar = ttk.Frame(self.content)
        bar.pack(fill="x")
        self.btn_run_net = ttk.Button(bar, text="▶ " + t("net.run"), command=self._run_network)
        self.btn_run_net.pack(side="left")
        self.btn_sweep = ttk.Button(bar, text=t("net.sweep"), command=self._run_sweep)
        self.btn_sweep.pack(side="left", padx=6)
        self.btn_tempip = ttk.Button(bar, text=t("net.temp_ip"), command=self._add_temp_ip)
        self.btn_tempip.pack(side="left")
        self.btn_restore = ttk.Button(bar, text=t("menu.restore_ip"), command=self._restore_ip)
        self.btn_restore.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=140)
        self.progress.pack(side="right")
        if self.session.tap == TAP_SWITCH:
            ttk.Label(self.content, text="ⓘ " + t("net.switch_note"), foreground=ACCENT,
                      wraplength=780, justify="left").pack(anchor="w", pady=(8, 0))
        self._stage_view(("laptop", "network", "path"))
        self._update_net_buttons()

    def _stage_view(self, stages: tuple[str, ...]) -> None:
        pane = ttk.Panedwindow(self.content, orient="vertical")
        pane.pack(fill="both", expand=True, pady=(10, 0))
        f1 = ttk.LabelFrame(pane, text=t("common.results"), padding=6)
        f2 = ttk.LabelFrame(pane, text=t("common.log"), padding=6)
        pane.add(f1, weight=3)
        pane.add(f2, weight=1)
        self.result_text = self._findings_text(f1, height=12)
        self.log_text = ScrolledText(f2, height=5, font=(self.family, 9), state="disabled", wrap="word")
        self.log_text.pack(fill="both", expand=True)
        self.current_stages = stages
        self._refresh_results()

    def _refresh_results(self) -> None:
        fs = [f for f in diagnosis.diagnose(self.session) if f.stage in self.current_stages]
        self._render_findings(self.result_text, fs, empty_key="common.not_run")

    def _update_net_buttons(self) -> None:
        n = self.session.net
        win = sys.platform.startswith("win")
        direct = self.session.tap == TAP_DIRECT   # never touch the production network
        self.btn_tempip.state(["!disabled"] if direct and win and n.ran and n.laptop_in_subnet is False
                              else ["disabled"])
        self.btn_restore.state(["!disabled"] if net.pending_restore() else ["disabled"])
        self.btn_sweep.state(["!disabled"] if direct and n.ran and n.adapter_up and not n.used_ip
                             else ["disabled"])

    def _net_job(self, logf):
        s = self.session
        n = s.net
        n.ran = True
        n.adapter = s.adapter
        a = net.get_adapter(s.adapter)
        n.adapter_up = bool(a and a.is_up)
        n.adapter_speed = a.speed_mbps if a else 0
        logf(t("log.adapter", name=s.adapter,
               state=(f"UP {n.adapter_speed}Mbps" if n.adapter_up else "DOWN"),
               ips=", ".join(ip for ip, _ in (a.ipv4 if a else [])) or "-"))
        if not n.adapter_up:
            return
        target = s.expected_ip or net.FACTORY_IP
        n.ping_expected = n.ping_factory = None
        n.used_ip = ""
        own = {ip for ad in net.list_adapters() for ip, _ in ad.ipv4}
        n.target_is_self = target in own
        if n.target_is_self:
            logf(t("log.target_is_self", ip=target))
            return
        n.laptop_in_subnet = a.in_subnet_of(target)
        if s.expected_ip:
            n.ping_expected = net.ping(s.expected_ip) or net.ping(s.expected_ip)
            logf(t("log.ping", ip=s.expected_ip, ok=t("common.yes" if n.ping_expected else "common.no")))
            if n.ping_expected:
                n.used_ip = s.expected_ip
        if not n.used_ip and s.expected_ip != net.FACTORY_IP and s.tap == TAP_DIRECT:
            n.ping_factory = net.ping(net.FACTORY_IP)
            logf(t("log.ping", ip=net.FACTORY_IP, ok=t("common.yes" if n.ping_factory else "common.no")))
            if n.ping_factory:
                n.used_ip = net.FACTORY_IP
        if n.used_ip:
            n.port_open = net.port_open(n.used_ip, s.modbus_port)
            logf(t("log.port", ip=n.used_ip, port=s.modbus_port,
                   ok=t("common.yes" if n.port_open else "common.no")))
            n.mac = net.arp_table().get(n.used_ip, "")
            if n.mac:
                logf(f"MAC {n.mac}")

    def _run_network(self) -> None:
        self.session.reset_results()
        self._run_bg(self._net_job, self._after_net)

    def _after_net(self, _res=None) -> None:
        self._refresh_results()
        self._update_net_buttons()

    def _run_sweep(self) -> None:
        a = net.get_adapter(self.session.adapter)
        if not a or not a.ipv4:
            messagebox.showwarning("IFDCR", t("err.no_laptop_ip"))
            return
        own_ip, mask = a.ipv4[0]
        prefix = max(24, sum(bin(int(x)).count("1") for x in mask.split(".")))
        cidr = f"{own_ip}/{prefix}"

        def job(logf):
            logf(t("log.sweep", cidr=cidr))
            found = [ip for ip in net.sweep(cidr) if ip not in [x for x, _ in a.ipv4]]
            n = self.session.net
            n.sweep_found = found
            logf(t("log.sweep_done", n=len(found), ips=", ".join(found) or "-"))
            if found:
                n.used_ip = found[0]
                n.port_open = net.port_open(n.used_ip, self.session.modbus_port)
                n.mac = net.arp_table().get(n.used_ip, "")
                logf(t("log.port", ip=n.used_ip, port=self.session.modbus_port,
                       ok=t("common.yes" if n.port_open else "common.no")))
        self._run_bg(job, self._after_net)

    def _add_temp_ip(self) -> None:
        a = net.get_adapter(self.session.adapter)
        if not a:
            return
        target = self.session.expected_ip or net.FACTORY_IP
        ip = net.pick_temp_ip(target)
        if not messagebox.askyesno("IFDCR", t("net.temp_ip_confirm", ip=ip, adapter=a.name)):
            return

        def job(logf):
            ok, msg = net.add_temp_ip(a, ip)
            logf(("✔ " if ok else "✖ ") + msg)
            if ok:
                import time
                time.sleep(3)  # give Windows a moment to apply the address
                self._net_job(logf)
        self._run_bg(job, self._after_net)

    def _restore_ip(self) -> None:
        def job(logf):
            ok, msg = net.restore_ip()
            logf(("✔ " if ok else "✖ ") + msg)
            return ok
        self._run_bg(job, lambda ok: (messagebox.showinfo("IFDCR", t("net.restored"))
                                      if ok else None, self._safe_update_net_buttons()))

    def _safe_update_net_buttons(self) -> None:
        if hasattr(self, "btn_restore") and self.btn_restore.winfo_exists():
            self._update_net_buttons()

    def _ask_restore_on_start(self) -> None:
        if messagebox.askyesno("IFDCR", t("net.restore_on_start")):
            self._restore_ip()

    def _commit_network(self, validate: bool = False) -> bool:
        if validate and not self.session.net.used_ip:
            return messagebox.askyesno("IFDCR", t("net.continue_without_ip"))
        return True

    # ---- 4. device
    def _step_device(self) -> None:
        self._heading("dev.title", "dev.sub_ifd" if self.session.kind == KIND_IFD else "dev.sub_plc")
        bar = ttk.Frame(self.content)
        bar.pack(fill="x")
        self.btn_run_dev = ttk.Button(bar, text="▶ " + t("dev.run"), command=self._run_device)
        self.btn_run_dev.pack(side="left")
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=140)
        self.progress.pack(side="right")
        self.helper = ttk.LabelFrame(self.content, text=t("helper.title"), padding=10)
        self._stage_view(("ifd", "plc", "speed", "path"))
        self._update_helper()

    def _device_job(self, logf):
        pending = self.suggestion
        s = self.session
        ip = s.net.used_ip or s.expected_ip or net.FACTORY_IP
        s.ifd = None
        s.plc = None
        s.ifd_read_tried = True
        logf(t("log.connect", ip=ip, port=s.modbus_port))
        client = modbus.TcpClient(ip, s.modbus_port, timeout=3.0)
        try:
            client.connect()
        except OSError as e:
            logf(f"✖ {e}")
            s.plc = delta.PlcProbe(delta.TCP_FAIL, s.plc_unit, s.probe_address)
            s.ifd_read_tried = False
            return
        try:
            knob = delta.knob_address(s.panel.addr_hi, s.panel.addr_lo)
            units = [u for u in (knob, 255, 0, 1) if u is not None]
            if s.kind == KIND_PLC_LAN:
                units = [255, 0]
            info, trace = delta.read_ifd(client, units)
            for line in trace:
                logf(line)
            s.ifd = info
            if info:
                logf(t("log.ifd", **info.summary()))
                if s.kind == KIND_PLC_LAN:
                    logf(t("log.auto_ifd"))
                    s.kind = KIND_IFD
                probe = delta.probe_plc_via_ifd(client, info, s.plc_unit, s.probe_address, s.probe_fc)
            elif s.kind == KIND_PLC_LAN:
                s.ifd_read_tried = False
                units = list(dict.fromkeys([s.plc_unit, 1, 0, 255]))
                probe = delta.probe_plc_direct(client, units, s.probe_address, s.probe_fc)
            else:
                probe = delta.probe_plc_via_ifd(client, None, s.plc_unit, s.probe_address, s.probe_fc)
            for line in probe.trace:
                logf(line)
            s.plc = probe
            if info and info.rs485_baud and info.data_format:
                s.record_check(probe.kind == delta.PLC_OK, pending)
                if s.knob_mismatch:
                    logf("helper: box is on %s %s, suggested %s %s — switches not turned"
                         % (*s.knob_mismatch[0], *s.knob_mismatch[1]))
            s.speed, s.speed_tried = None, False
            if probe.kind == delta.PLC_OK:
                logf(t("log.speed", regs=s.sys_regs, timeout=s.sys_timeout))
                s.speed_tried = True
                trace = []
                s.speed = delta.speed_test(client, probe.unit, s.probe_address, s.probe_fc,
                                           s.sys_regs, s.sys_timeout, info, trace=trace)
                for line in trace:
                    logf(line)
        finally:
            client.close()

    def _run_device(self) -> None:
        self._run_bg(self._device_job, self._after_device)

    def _after_device(self, _res=None) -> None:
        self._refresh_results()
        self._update_helper()

    def _update_helper(self) -> None:
        for w in self.helper.winfo_children():
            w.destroy()
        s = self.session
        bad = (delta.PLC_CRC, delta.PLC_NO_ANSWER, delta.GATEWAY_SILENT)
        if not (s.ifd and s.plc and s.plc.kind in bad):
            self.helper.pack_forget()
            return
        self.helper.pack(fill="x", pady=(10, 0), before=self.content.winfo_children()[-1])
        ifd = s.ifd
        ttk.Label(self.helper, text=t("helper.now", baud=ifd.rs485_baud, fmt=ifd.data_format,
                                      mode=ifd.mode, station=f"{ifd.station:02X}", unit=s.plc_unit),
                  wraplength=760, justify="left").pack(anchor="w")
        bf = ttk.Frame(self.helper)
        if s.knob_mismatch:
            (nb, nf), (sb, sf) = s.knob_mismatch
            self.suggestion = (sb, sf)
            ttk.Label(self.helper, text=t("helper.not_turned", now_baud=nb, now_fmt=nf, baud=sb, fmt=sf,
                                          baud_knob=delta.BAUD_TO_KNOB[sb],
                                          fmt_knob=delta.FORMAT_TO_KNOB[sf]),
                      font=self.f_bold, foreground=COLORS[WARN], wraplength=760,
                      justify="left").pack(anchor="w", pady=6)
            bf.pack(anchor="w", pady=(6, 0))
            ttk.Button(bf, text="▶ " + t("helper.check_again"), command=self._run_device).pack(side="left")
            return
        stop_key = None
        if s.setting_worked_before():
            stop_key = "helper.worked_before"
        elif s.lan_search_over():
            stop_key = "helper.lan_over"
        elif s.guesses_exhausted():
            stop_key = "helper.guesses_done"
        if stop_key:
            # Stop guessing: the settings are not the problem (or not likely to be).
            self.suggestion = None
            ttk.Label(self.helper, text=t(stop_key, n=s.guesses_used()), font=self.f_bold,
                      foreground=COLORS[FAIL], wraplength=760, justify="left").pack(anchor="w", pady=(6, 2))
            if stop_key != "helper.lan_over":
                ttk.Label(self.helper, text=t("helper.wiring_list"), wraplength=760,
                          justify="left").pack(anchor="w")
            log.info("helper: stop guessing (%s), tried %d", stop_key, s.guesses_used())
            bf.pack(anchor="w", pady=(6, 0))
            ttk.Button(bf, text="▶ " + t("helper.check_again"), command=self._run_device).pack(side="left")
            if stop_key == "helper.guesses_done":
                ttk.Button(bf, text=t("helper.more_guesses"),
                           command=self._more_guesses).pack(side="left", padx=6)
            return
        sug = delta.next_suggestion(ifd.rs485_baud, ifd.data_format, ifd.mode, s.tried_settings)
        self.suggestion = sug
        if delta.ascii_8bit(ifd.mode, ifd.data_format):
            ttk.Label(self.helper, text=t("helper.ascii_8bit", fmt=ifd.data_format),
                      foreground=COLORS[WARN], font=self.f_bold, wraplength=760,
                      justify="left").pack(anchor="w", pady=(4, 0))
        if sug:
            baud, fmt = sug
            log.info("helper: suggest %d %s (guess %d of %d)", baud, fmt,
                     s.guesses_used() + 1, s.guess_limit)
            ttk.Label(self.helper, text=t("helper.try", baud=baud, fmt=fmt,
                                          baud_knob=delta.BAUD_TO_KNOB[baud],
                                          fmt_knob=delta.FORMAT_TO_KNOB[fmt]),
                      font=self.f_bold, foreground=ACCENT, wraplength=760,
                      justify="left").pack(anchor="w", pady=6)
        else:
            log.info("helper: no more suggestions")
            ttk.Label(self.helper, text=t("helper.exhausted"), foreground=COLORS[WARN],
                      wraplength=760, justify="left").pack(anchor="w", pady=6)
        ttk.Label(self.helper, text=t("helper.note", n=s.guesses_used(), limit=s.guess_limit),
                  foreground="#57606a", font=self.f_small, wraplength=760,
                  justify="left").pack(anchor="w")
        bf.pack(anchor="w", pady=(6, 0))
        ttk.Button(bf, text="▶ " + t("helper.check_again"), command=self._check_again).pack(side="left")
        if sug:
            ttk.Button(bf, text=t("helper.skip"), command=self._skip_suggestion).pack(side="left", padx=6)

    def _more_guesses(self) -> None:
        self.session.wiring_fixed()
        log.info("helper: wiring checked/fixed, tried list cleared, 3 more guesses")
        self._update_helper()

    def _check_again(self) -> None:
        # The user was told to turn the knobs to the suggestion: keep the panel record in step.
        if self.suggestion:
            baud, fmt = self.suggestion
            self.session.panel.baud = delta.BAUD_TO_KNOB[baud]
            self.session.panel.fmt = delta.FORMAT_TO_KNOB[fmt]
        self._run_device()

    def _skip_suggestion(self) -> None:
        if self.suggestion:
            self.session.tried_settings.add(self.suggestion)
        self._update_helper()

    # ---- 5. summary
    def _step_summary(self) -> None:
        s = self.session
        fs = diagnosis.diagnose(s)
        lvl = diagnosis.overall(fs)
        rc = diagnosis.root_cause(fs)
        log.info("summary: %s, root cause: %s", lvl, rc.key if rc else "-")
        self.saved = False
        if rc:
            title = t("sum.problem", title=t("f." + rc.key + ".title", **rc.params))
            parts = []
            if finding_where(rc):
                parts.append(t("sum.where", where=finding_where(rc)))
            if finding_fix(rc):
                parts.append(t("common.do", fix=finding_fix(rc)))
            sub = "\n".join(parts)
            color = COLORS[FAIL]
        elif not fs or (s.plc is None):
            title, sub, color = t("sum.incomplete"), t("sum.incomplete_sub"), COLORS[WARN]
        elif lvl == WARN:
            title, sub, color = t("sum.ok_warn"), t("sum.ok_warn_sub"), COLORS[WARN]
        else:
            title, sub, color = t("sum.ok"), t("sum.ok_sub"), COLORS[PASS]
        banner = tk.Frame(self.content, bg=color)
        banner.pack(fill="x")
        tk.Label(banner, text=title, bg=color, fg="white", font=self.f_h2, wraplength=800,
                 justify="left").pack(anchor="w", padx=14, pady=(10, 2))
        tk.Label(banner, text=sub, bg=color, fg="white", wraplength=800,
                 justify="left").pack(anchor="w", padx=14, pady=(0, 10))
        info = ttk.Frame(self.content)
        info.pack(fill="x", pady=8)
        ttk.Label(info, text=f"{t('setup.machine')} {s.machine or '-'}   •   "
                             f"{t('kind.' + s.kind)} ({t('tap.' + s.tap)})   •   IP {s.net.used_ip or '-'}   •   "
                             f"{s.started:%Y-%m-%d %H:%M}").pack(anchor="w")
        bf = ttk.Frame(self.content)
        bf.pack(fill="x", side="bottom", pady=(8, 0))
        nf = ttk.Frame(self.content)
        nf.pack(fill="x", side="bottom", pady=(8, 0))
        ttk.Label(nf, text=t("sum.note")).pack(side="left")
        self.v_note = tk.StringVar()
        ttk.Entry(nf, textvariable=self.v_note).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(bf, text="💾 " + t("sum.save"), command=self._save_excel).pack(side="left")
        ttk.Button(bf, text=t("sum.dont_save"), command=self._dont_save).pack(side="left", padx=6)
        ttk.Button(bf, text=t("sum.copy"), command=lambda: self._copy_summary(fs)).pack(side="left", padx=(0, 6))
        if s.plc is not None:
            key = "sum.compare_to_switch" if s.tap == TAP_DIRECT else "sum.compare_to_direct"
            ttk.Button(bf, text="⇄ " + t(key), command=self._compare_other_side).pack(side="left")
        ttk.Button(bf, text=t("sum.new"), command=self._new_check).pack(side="right")
        box = ttk.Frame(self.content)
        box.pack(fill="both", expand=True)
        txt = self._findings_text(box, height=6, show_stage=True)
        self._render_findings(txt, fs, empty_key="common.not_run", show_stage=True)
        self.summary_findings = fs

    def _save_excel(self) -> None:
        try:
            path = excel.save(self.session, self.summary_findings, self.v_note.get().strip())
        except PermissionError:
            messagebox.showerror("IFDCR", t("err.excel_locked"))
            return
        except Exception as e:
            log.exception("excel save")
            messagebox.showerror("IFDCR", str(e))
            return
        self.saved = True
        log.info("saved to %s", path)
        if messagebox.askyesno("IFDCR", t("sum.saved", path=path)):
            self._new_check()

    def _dont_save(self) -> None:
        if messagebox.askyesno("IFDCR", t("sum.dont_save_confirm")):
            self._new_check()

    def _new_check(self) -> None:
        self.suggestion = None
        old = self.session
        self.session = Session(adapter=old.adapter, kind=old.kind, plc_unit=old.plc_unit,
                               probe_address=old.probe_address, probe_fc=old.probe_fc,
                               modbus_port=old.modbus_port, sys_regs=old.sys_regs,
                               sys_timeout=old.sys_timeout)
        self.show_step(0)

    def _compare_other_side(self) -> None:
        """Same machine, laptop moved to the other side (box <-> switch); keep this result to compare."""
        self.suggestion = None
        old = self.session
        snap = old.snapshot()
        self.session = Session(machine=old.machine, kind=old.kind, expected_ip=old.expected_ip or old.net.used_ip,
                               plc_unit=old.plc_unit, probe_address=old.probe_address,
                               probe_fc=old.probe_fc, modbus_port=old.modbus_port,
                               tap=TAP_SWITCH if old.tap == TAP_DIRECT else TAP_DIRECT,
                               sys_regs=old.sys_regs, sys_timeout=old.sys_timeout,
                               adapter=old.adapter, panel=old.panel, previous=snap)
        self.show_step(0)

    def _copy_summary(self, fs) -> None:
        s = self.session
        lines = [f"IFDCR — {s.machine or '-'} — {s.started:%Y-%m-%d %H:%M}",
                 f"{t('kind.' + s.kind)} | IP {s.net.used_ip or '-'}"]
        if s.ifd:
            i = s.ifd
            lines.append(f"{i.model} {i.firmware} | station {i.station:02X} | "
                         f"{i.rs485_baud} {i.data_format} {i.mode}")
        for f in fs:
            lines.append(f"{ICONS[f.level]} [{t('stage.' + f.stage)}] "
                         f"{t('f.' + f.key + '.title', **f.params)}")
            if f.level in (FAIL, WARN):
                if finding_where(f):
                    lines.append("   " + t("common.where", where=finding_where(f)))
                if finding_fix(f):
                    lines.append("   " + t("common.do", fix=finding_fix(f)))
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.status.configure(text=t("sum.copied"))

    # ------------------------------------------------------ findings widget
    def _findings_text(self, parent, height=10, show_stage=False):
        txt = ScrolledText(parent, height=height, wrap="word", relief="flat",
                           background="#fbfcfd", padx=10, pady=8, font=(self.family, 10))
        txt.pack(fill="both", expand=True)
        for lvl, c in COLORS.items():
            txt.tag_configure(lvl, foreground=c, font=self.f_bold)
        txt.tag_configure("title", font=self.f_bold)
        txt.tag_configure("fix", lmargin1=26, lmargin2=26, foreground="#24292f")
        txt.tag_configure("where", lmargin1=26, lmargin2=26, foreground=ACCENT, font=self.f_bold)
        txt.tag_configure("muted", foreground="#57606a")
        txt.configure(state="disabled")
        return txt

    def _render_findings(self, txt, findings, empty_key="common.not_run", show_stage=False) -> None:
        if not txt.winfo_exists():
            return
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        if not findings:
            txt.insert("end", t(empty_key), "muted")
        for f in findings:
            stage = f"[{t('stage.' + f.stage)}] " if show_stage else ""
            txt.insert("end", f"{ICONS[f.level]}  ", f.level)
            txt.insert("end", stage + t("f." + f.key + ".title", **f.params) + "\n", "title")
            if f.level in (FAIL, WARN):
                where, fix = finding_where(f), finding_fix(f)
                if where:
                    txt.insert("end", t("common.where", where=where) + "\n", "where")
                if fix:
                    txt.insert("end", t("common.do", fix=fix) + "\n", "fix")
            elif f.level == INFO and finding_fix(f):
                txt.insert("end", "→ " + finding_fix(f) + "\n", "fix")
            txt.insert("end", "\n")
        txt.configure(state="disabled")

    # ------------------------------------------------------ background jobs
    def _run_bg(self, job, on_done) -> None:
        if self.busy:
            return
        self.busy = True
        self._set_busy(True)
        if hasattr(self, "log_text") and self.log_text.winfo_exists():
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

        def logf(msg):
            log.info(msg)
            self.session.trace.append(msg)
            self.q.put(("log", msg))

        def runner():
            try:
                res = job(logf)
                self.q.put(("done", on_done, res))
            except Exception as e:
                log.error("job failed\n%s", traceback.format_exc())
                self.q.put(("error", on_done, e))
        threading.Thread(target=runner, daemon=True).start()

    def _set_busy(self, on: bool) -> None:
        for name in ("progress",):
            w = getattr(self, name, None)
            if w is not None and w.winfo_exists():
                w.start(12) if on else w.stop()
        for name in ("btn_run_net", "btn_run_dev", "btn_sweep", "btn_tempip", "btn_restore"):
            w = getattr(self, name, None)
            if w is not None and w.winfo_exists() and on:
                w.state(["disabled"])
        for name in ("btn_run_net", "btn_run_dev"):
            w = getattr(self, name, None)
            if w is not None and w.winfo_exists() and not on:
                w.state(["!disabled"])
        self.status.configure(text=t("footer.working") if on else t("footer.readonly"))

    def _poll(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    if hasattr(self, "log_text") and self.log_text.winfo_exists():
                        self.log_text.configure(state="normal")
                        self.log_text.insert("end", item[1] + "\n")
                        self.log_text.see("end")
                        self.log_text.configure(state="disabled")
                elif item[0] in ("done", "error"):
                    self.busy = False
                    self._set_busy(False)
                    if item[0] == "error":
                        messagebox.showerror("IFDCR", t("err.unexpected", err=item[2]))
                        res = None
                    else:
                        res = item[2]
                    try:
                        item[1](res)
                    except tk.TclError:
                        pass  # the step was left while the job ran
                    self._safe_update_net_buttons()
        except queue.Empty:
            pass
        self.after(100, self._poll)

    # ----------------------------------------------------------- tools
    def _open_usb485(self) -> None:
        Usb485Window(self)

    def _about(self) -> None:
        messagebox.showinfo("IFDCR", t("about.text", version=__version__, data=data_dir()))

    def _on_close(self) -> None:
        if net.pending_restore() and messagebox.askyesno("IFDCR", t("net.restore_on_exit")):
            ok, msg = net.restore_ip()
            log.info("restore on exit: %s %s", ok, msg)
        self.destroy()


class Usb485Window(tk.Toplevel):
    """Optional: find a PLC's serial settings with a USB-RS485 adapter."""

    def __init__(self, app: App):
        super().__init__(app)
        self.app = app
        self.title(t("usb.title"))
        self.geometry("700x460")
        self.stop_evt = threading.Event()
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=t("usb.sub"), wraplength=600, justify="left",
                  foreground="#57606a").pack(anchor="w", pady=(0, 10))
        g = ttk.Frame(f)
        g.pack(fill="x")
        ttk.Label(g, text=t("usb.port")).grid(row=0, column=0, sticky="w")
        self.v_port = tk.StringVar()
        self.cb = ttk.Combobox(g, textvariable=self.v_port, width=34, state="readonly")
        self.cb.grid(row=0, column=1, sticky="w", padx=6)
        ttk.Button(g, text=t("btn.refresh"), command=self._refresh).grid(row=0, column=2)
        ttk.Label(g, text=t("usb.ids")).grid(row=1, column=0, sticky="w", pady=6)
        self.v_ids = tk.StringVar(value=str(app.session.plc_unit or 1))
        ttk.Entry(g, textvariable=self.v_ids, width=12).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(g, text=t("setup.probe_addr")).grid(row=2, column=0, sticky="w")
        self.v_addr = tk.StringVar(value=f"0x{app.session.probe_address:04X}")
        ttk.Entry(g, textvariable=self.v_addr, width=12).grid(row=2, column=1, sticky="w", padx=6)
        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=10)
        self.btn_start = ttk.Button(bf, text="▶ " + t("usb.start"), command=self._start)
        self.btn_start.pack(side="left")
        ttk.Button(bf, text="■ " + t("usb.stop"), command=self.stop_evt.set).pack(side="left", padx=6)
        self.pb = ttk.Progressbar(f, mode="determinate")
        self.pb.pack(fill="x")
        self.lbl = ttk.Label(f, text="", font=app.f_small)
        self.lbl.pack(anchor="w", pady=4)
        self.result = ttk.Label(f, text="", font=app.f_bold, wraplength=600, justify="left")
        self.result.pack(anchor="w", pady=8)
        self._refresh()

    def _refresh(self) -> None:
        try:
            ports = usb485.list_ports()
        except Exception as e:
            ports = []
            log.error("list ports: %s", e)
        self.ports = ports
        self.cb["values"] = [f"{d} — {desc}" for d, desc in ports]
        if ports:
            self.cb.current(0)

    def _parse_ids(self) -> list[int]:
        out = []
        for part in self.v_ids.get().replace(" ", "").split(","):
            if "-" in part:
                a, b = part.split("-", 1)
                out += list(range(int(a), int(b) + 1))
            elif part:
                out.append(int(part))
        return [u for u in out if 1 <= u <= 247][:32]

    def _start(self) -> None:
        if not self.ports or self.cb.current() < 0:
            messagebox.showwarning("IFDCR", t("usb.no_port"), parent=self)
            return
        try:
            ids = self._parse_ids()
            addr = parse_int(self.v_addr.get())
            assert ids and addr is not None
        except (ValueError, AssertionError):
            messagebox.showwarning("IFDCR", t("usb.bad_ids"), parent=self)
            return
        port = self.ports[self.cb.current()][0]
        self.stop_evt.clear()
        self.btn_start.state(["disabled"])
        self.result.configure(text="")
        q: queue.Queue = queue.Queue()

        def progress(n, total, baud, fmt, mode, unit):
            q.put(("p", n, total, f"{baud} {fmt} {mode} ID {unit}"))

        def runner():
            try:
                hit, noisy = usb485.scan(port, ids, addr, progress=progress, stop=self.stop_evt)
                q.put(("done", hit, noisy))
            except Exception as e:
                q.put(("err", e))

        threading.Thread(target=runner, daemon=True).start()

        def poll():
            try:
                while True:
                    m = q.get_nowait()
                    if m[0] == "p":
                        self.pb.configure(maximum=m[2], value=m[1])
                        self.lbl.configure(text=t("usb.trying", what=m[3]))
                    elif m[0] == "err":
                        self.btn_start.state(["!disabled"])
                        messagebox.showerror("IFDCR", str(m[1]), parent=self)
                        return
                    else:
                        self.btn_start.state(["!disabled"])
                        self._show(m[1], m[2])
                        return
            except queue.Empty:
                pass
            if self.winfo_exists():
                self.after(80, poll)
        poll()

    def _show(self, hit, noisy) -> None:
        if hit:
            self.app.session.usb485_hit = hit
            self.result.configure(foreground=COLORS[PASS], text=t(
                "usb.found", baud=hit.baud, fmt=hit.fmt, mode=hit.mode, unit=hit.unit,
                baud_knob=delta.BAUD_TO_KNOB.get(hit.baud, "?"),
                fmt_knob=delta.FORMAT_TO_KNOB.get(hit.fmt, "?")))
            log.info("usb485 found %s %s %s id=%s", hit.baud, hit.fmt, hit.mode, hit.unit)
        elif self.stop_evt.is_set():
            self.result.configure(foreground=COLORS[WARN], text=t("usb.stopped"))
        else:
            hint = t("usb.noisy") if noisy else ""
            self.result.configure(foreground=COLORS[FAIL], text=t("usb.not_found") + " " + hint)


def main() -> None:
    from .logsetup import setup_logging
    setup_logging()
    log.info("IFDCR %s starting (python %s, %s)", __version__, sys.version.split()[0], sys.platform)
    app = App()
    app.mainloop()
