#!/usr/bin/env python3
"""
PG Restore - restore and back up PostgreSQL databases (local or cloud).

Restore from .sql / .sql.gz / .dump (custom, tar or directory); back up to .dump,
.sql, .sql.gz or a parallel folder dump. Light, dark and system themes.

Standalone: the PostgreSQL client tools (psql, pg_restore, pg_dump + DLLs) are expected in
a 'pgsql/bin' folder next to this script / the installed exe. Falls back to PATH.

The code is split in three files:
    pg_restore_gui.py   this file: the window
    engine.py           connection test, restore and backup workers
    pgcore.py           URL handling, hints, backup formats, tool lookup, settings
"""

import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog
from tkinter import font as tkfont
from urllib.parse import urlsplit

import customtkinter as ctk
from PIL import Image, ImageTk

from engine import Engine
from pgcore import (
    APP_AUTHOR,
    APP_NAME,
    APP_VERSION,
    BACKUP_CONTENT,
    BACKUP_FORMATS,
    FORMAT_LABELS,
    IS_WIN,
    URL_PLACEHOLDER,
    default_backup_dir,
    detect_format,
    human_size,
    is_remote,
    load_settings,
    locate_tool,
    mask,
    normalize_backup_name,
    path_size,
    provider_info,
    resource_path,
    reveal_in_folder,
    save_settings,
    settings_path,
    suggest_backup_name,
    tools_summary,
)

# ------------------------------------------------------------------ look
# Every colour is a (light, dark) pair: CustomTkinter picks the right one for the current theme.

BG = ("#f3f4f8", "#0c0e13")
CARD = ("#ffffff", "#151821")
CARD_BORDER = ("#e2e5ec", "#252a36")
FIELD = ("#f6f7fb", "#0e1117")
FIELD_BORDER = ("#d5d9e2", "#2c3342")
TEXT = ("#0f172a", "#e8ebf2")
MUTED = ("#64708a", "#8b95a8")
ACCENT = ("#2563eb", "#3b82f6")
ACCENT_HOVER = ("#1d4ed8", "#2f6fe3")
ACCENT_SOFT = ("#e4ebff", "#1a2747")
HOVER_SOFT = ("#eceff6", "#202534")
DISABLED_BG = ("#c5cad6", "#2a3040")
TRACK = ("#dfe3ec", "#252a36")
SEG_TEXT = ("#1e293b", "#cdd3df")
ON_ACCENT = ("#ffffff", "#ffffff")
LOG_BG = ("#f7f8fc", "#090b0f")
OK = ("#15803d", "#4ade80")
ERR = ("#dc2626", "#f87171")
WARN = ("#b45309", "#fbbf24")

# plain colours for the log's text tags (tk text tags can't take a pair)
TAG_COLORS = {
    "Light": {"err": "#dc2626", "ok": "#15803d", "info": "#2563eb", "warn": "#b45309", "dim": "#64708a"},
    "Dark": {"err": "#f87171", "ok": "#4ade80", "info": "#7db4ff", "warn": "#fbbf24", "dim": "#8b95a8"},
}

_FONT = {"ui": "Segoe UI", "mono": "Consolas"}


def pick_fonts():
    fams = set(tkfont.families())
    for f in ("Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue", "Noto Sans", "Arial"):
        if f in fams:
            _FONT["ui"] = f
            break
    else:
        _FONT["ui"] = "TkDefaultFont"
    for f in ("Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Courier New"):
        if f in fams:
            _FONT["mono"] = f
            break
    else:
        _FONT["mono"] = "TkFixedFont"


_font_cache = {}


def F(size=13, bold=False, mono=False):
    key = (size, bold, mono)
    if key not in _font_cache:
        _font_cache[key] = ctk.CTkFont(family=_FONT["mono" if mono else "ui"], size=size, weight="bold" if bold else "normal")
    return _font_cache[key]


def configure_theme():
    """Override CustomTkinter's default blue theme with our palette."""
    T = ctk.ThemeManager.theme
    T["CTk"]["fg_color"] = BG
    T["CTkToplevel"]["fg_color"] = BG
    T["CTkFrame"].update(corner_radius=14, border_width=0, fg_color=CARD, border_color=CARD_BORDER)
    T["CTkButton"].update(
        corner_radius=9, border_width=0, fg_color=ACCENT, hover_color=ACCENT_HOVER,
        border_color=FIELD_BORDER, text_color=("#ffffff", "#ffffff"), text_color_disabled=("#eef0f5", "#6b7385"),
    )
    T["CTkLabel"].update(text_color=TEXT)
    T["CTkEntry"].update(
        corner_radius=9, border_width=1, fg_color=FIELD, border_color=FIELD_BORDER,
        text_color=TEXT, placeholder_text_color=MUTED,
    )
    T["CTkCheckBox"].update(
        corner_radius=6, border_width=2, fg_color=ACCENT, hover_color=ACCENT_HOVER,
        border_color=("#94a0b8", "#4a5368"), checkmark_color=ON_ACCENT, text_color=TEXT, text_color_disabled=MUTED,
    )
    T["CTkProgressBar"].update(fg_color=TRACK, progress_color=ACCENT)
    T["CTkSegmentedButton"].update(
        corner_radius=10, border_width=3, fg_color=("#e3e6ee", "#1b1f2a"), selected_color=ACCENT,
        selected_hover_color=ACCENT_HOVER, unselected_color=("#e3e6ee", "#1b1f2a"),
        unselected_hover_color=("#d6dae5", "#252a38"), text_color=SEG_TEXT,
        text_color_disabled=MUTED,
    )
    # selected segment text is white on the accent colour: see seg_select
    T["CTkOptionMenu"].update(
        corner_radius=9, fg_color=FIELD, button_color=FIELD, button_hover_color=HOVER_SOFT,
        text_color=TEXT, text_color_disabled=MUTED,
    )
    T["DropdownMenu"].update(fg_color=CARD, hover_color=HOVER_SOFT, text_color=TEXT)
    T["CTkTextbox"].update(
        corner_radius=10, border_width=0, fg_color=LOG_BG, text_color=TEXT,
        scrollbar_button_color=("#c3c9d6", "#343b4c"), scrollbar_button_hover_color=("#a9b0c0", "#4a5368"),
    )
    T["CTkScrollbar"].update(button_color=("#c3c9d6", "#343b4c"), button_hover_color=("#a9b0c0", "#4a5368"))


# --------------------------------------------------------------- widgets


def primary_button(master, text, command, width=0, **kw):
    return ctk.CTkButton(master, text=text, command=command, height=40, width=width, font=F(13, True), **kw)


def ghost_button(master, text, command, width=0, height=36, **kw):
    return ctk.CTkButton(
        master, text=text, command=command, width=width, height=height, font=F(13),
        fg_color="transparent", hover_color=HOVER_SOFT, border_width=1, border_color=FIELD_BORDER,
        text_color=TEXT, text_color_disabled=MUTED, **kw,
    )


def text_label(master, text="", size=13, bold=False, color=TEXT, **kw):
    return ctk.CTkLabel(master, text=text, font=F(size, bold), text_color=color, anchor="w", justify="left", **kw)


def autowrap(label, container, pad=0):
    """Keep a label's wrap width in step with the width of its container."""
    def _resize(event):
        label.configure(wraplength=max(120, int(event.width / max(label._get_widget_scaling(), 0.1)) - pad))
    container.bind("<Configure>", _resize, add="+")


def seg_select(seg, value):
    """Select a segment and keep its label readable (CustomTkinter has one text colour for all segments)."""
    seg.set(value)
    for name, button in seg._buttons_dict.items():
        button.configure(text_color=ON_ACCENT if name == value else SEG_TEXT)


def divider(master):
    return ctk.CTkFrame(master, height=1, fg_color=CARD_BORDER, corner_radius=0)


class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, fg_color=CARD, border_color=CARD_BORDER, border_width=1, corner_radius=14, **kw)


def apply_icons(win, ui_dark: bool):
    """Window / taskbar icon: a dark tile with a white elephant while the UI is light,
    a white tile with a dark elephant while the UI is dark (so it always stands out)."""
    try:
        if IS_WIN and not getattr(win, "_ico_set", False):
            win.iconbitmap(resource_path("assets", "app.ico"))  # also stops CustomTkinter swapping in its own icon
            win._ico_set = True
        src = Image.open(resource_path("assets", "icon_light.png" if ui_dark else "icon_dark.png")).convert("RGBA")
        win._icon_imgs = [ImageTk.PhotoImage(src.resize((s, s), Image.LANCZOS)) for s in (256, 64, 32, 16)]
        win.iconphoto(True, *win._icon_imgs)
    except Exception:  # noqa: BLE001  - the icon is cosmetic; never block the window
        pass


def _colorref(hexstr: str) -> int:
    """'#rrggbb' -> Windows COLORREF (0x00BBGGRR)."""
    h = hexstr.lstrip("#")
    return int(h[0:2], 16) | (int(h[2:4], 16) << 8) | (int(h[4:6], 16) << 16)


def style_titlebar(win, dark: bool):
    """Make the Windows title bar (and its minimise / maximise / close buttons) follow the theme.

    Windows 11 lets us set the exact caption, text and border colours, so the bar blends into the window.
    Windows 10 only supports its built-in dark or light bar, and ignores the colour calls."""
    if not IS_WIN:
        return
    try:
        import ctypes

        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        dwm = ctypes.windll.dwmapi

        def put(attr, value):
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        i = 1 if dark else 0
        if put(20, i) != 0:  # DWMWA_USE_IMMERSIVE_DARK_MODE (dark / light buttons)
            put(19, i)
        put(35, _colorref(BG[i]))  # DWMWA_CAPTION_COLOR  (Windows 11)
        put(36, _colorref(TEXT[i]))  # DWMWA_TEXT_COLOR
        put(34, _colorref(CARD_BORDER[i]))  # DWMWA_BORDER_COLOR
    except Exception:  # noqa: BLE001  - purely cosmetic
        pass


KIND_STYLE = {  # glyph, colour, soft background
    "success": ("✓", OK, ("#dcfce7", "#12301f")),
    "error": ("✕", ERR, ("#fee2e2", "#3a1618")),
    "warning": ("!", WARN, ("#fef3c7", "#38280a")),
    "question": ("?", ACCENT, ACCENT_SOFT),
    "info": ("i", ACCENT, ACCENT_SOFT),
}


class Dialog(ctk.CTkToplevel):
    """A themed message box. `buttons` is a list of (label, value, style) with style
    'primary', 'danger' or 'secondary'. The value of the clicked button is stored in .result."""

    def __init__(self, parent, kind, heading, body="", buttons=(("OK", True, "primary"),)):
        super().__init__(parent)
        self.result = None
        self.title(APP_NAME)
        self.resizable(False, False)
        self.configure(fg_color=BG)
        glyph, color, soft = KIND_STYLE.get(kind, KIND_STYLE["info"])

        wrap = ctk.CTkFrame(self, fg_color=CARD, corner_radius=0)
        wrap.pack(fill="both", expand=True)
        top = ctk.CTkFrame(wrap, fg_color="transparent")
        top.pack(fill="both", expand=True, padx=24, pady=(22, 10))
        badge = ctk.CTkFrame(top, width=44, height=44, corner_radius=22, fg_color=soft)
        badge.pack(side="left", anchor="n", padx=(0, 16))
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text=glyph, font=F(20, True), text_color=color).place(relx=0.5, rely=0.5, anchor="center")
        col = ctk.CTkFrame(top, fg_color="transparent")
        col.pack(side="left", fill="both", expand=True)
        text_label(col, heading, 16, True, wraplength=360).pack(anchor="w", pady=(2, 4))
        if body:
            text_label(col, body, 13, color=MUTED, wraplength=360).pack(anchor="w")

        bar = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        bar.pack(fill="x")
        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=14)
        default = None
        for label, value, style in reversed(buttons):
            cmd = lambda v=value: self._close(v)  # noqa: E731
            if style == "secondary":
                b = ghost_button(inner, label, cmd, width=100, height=38)
            else:
                b = primary_button(inner, label, cmd, width=110, **({"fg_color": ERR, "hover_color": ("#b91c1c", "#dc2626")} if style == "danger" else {}))
                default = default or b
            b.pack(side="right", padx=(8, 0))
        self.bind("<Escape>", lambda _e: self._close(None))
        self.bind("<Return>", lambda _e: default.invoke() if default else None)
        self.protocol("WM_DELETE_WINDOW", lambda: self._close(None))

        self.update_idletasks()
        sc = self._get_window_scaling()
        w, h = 480, int(self.winfo_reqheight() / sc) + 2
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = int(px + (pw - w * sc) / 2)
        y = int(py + (ph - h * sc) / 3)
        self.geometry(f"{w}x{h}")
        self.wm_geometry(f"+{max(0, x)}+{max(0, y)}")
        self.transient(parent)
        self.after(60, self._take_focus)
        self.after(250, lambda: apply_icons(self, ctk.get_appearance_mode() == "Dark"))
        self.after(120, lambda: style_titlebar(self, ctk.get_appearance_mode() == "Dark"))

    def _take_focus(self):
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except tk.TclError:
            pass

    def _close(self, value):
        self.result = value
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    @classmethod
    def ask(cls, parent, kind, heading, body="", buttons=(("OK", True, "primary"),)):
        dlg = cls(parent, kind, heading, body, buttons)
        parent.wait_window(dlg)
        return dlg.result


# ------------------------------------------------------------------- app


class App(ctk.CTk):
    def __init__(self):
        self.settings = load_settings()
        mode = self.settings.get("appearance", "System")
        if mode not in ("System", "Light", "Dark"):
            mode = "System"
        ctk.set_appearance_mode(mode)
        configure_theme()
        super().__init__(fg_color=BG)
        pick_fonts()
        self.title(f"{APP_NAME} — by {APP_AUTHOR}")

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.engine = Engine(self.q.put)
        self.busy = False
        self._cloud_touched = False
        self._out_touched = False
        self._shown_mode = None

        s = self.settings
        self.url_var = tk.StringVar()
        self.show_var = tk.BooleanVar(value=False)
        self.path_var = tk.StringVar()
        self.clean_var = tk.BooleanVar(value=False)
        self.keep_var = tk.BooleanVar(value=False)
        self.cloud_var = tk.BooleanVar(value=False)
        self.fmt_var = tk.StringVar()
        self.content_var = tk.StringVar()
        self.portable_var = tk.BooleanVar(value=bool(s.get("portable", True)))
        self.out_var = tk.StringVar()
        self._backup_dir = s.get("backup_dir") if os.path.isdir(s.get("backup_dir", "")) else default_backup_dir()

        self._build()
        self._place_window()
        self._on_mode(s.get("mode", "Restore") if s.get("mode") in ("Restore", "Backup") else "Restore")
        self._on_appearance()
        self.after(300, lambda: apply_icons(self, ctk.get_appearance_mode() == "Dark"))
        self.after(350, lambda: style_titlebar(self, ctk.get_appearance_mode() == "Dark"))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, self._poll)
        threading.Thread(target=lambda: self.q.put(("tools",) + tools_summary()), daemon=True).start()

    def report_callback_exception(self, exc, val, tb):
        text = log_crash(exc, val, tb)
        try:
            self._append_log([("Unexpected error (saved to crash.log):\n" + text.strip().splitlines()[-1], "err")])
        except Exception:  # noqa: BLE001
            pass

    # ----------------------------------------------------------- window
    def _place_window(self):
        self.update_idletasks()
        sc = self._get_window_scaling()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # tall enough to show the whole left column, if the screen allows it
        need = (self._head.winfo_reqheight() + self._foot.winfo_reqheight() + self.left.winfo_reqheight() + 56) / sc + 46
        w = min(1120, int(sw / sc) - 60)
        h = int(min(max(need, 640), 800, int(sh / sc) - 110))
        self.geometry(f"{w}x{h}")
        self.minsize(min(940, w), min(600, h))
        x = int((sw - w * sc) / 2)
        y = max(8, int((sh - h * sc) / 3))
        self.wm_geometry(f"+{x}+{y}")

    def _sync_scrollbar(self, _event=None):
        """Show the left column's scrollbar only when its content doesn't fit."""
        try:
            need = self.left.winfo_reqheight()
            have = self.left._parent_canvas.winfo_height()
            if need > have + 2:
                self.left._scrollbar.grid()
            else:
                self.left._scrollbar.grid_remove()
        except (tk.TclError, AttributeError):
            pass

    # ----------------------------------------------------------- layout
    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # header ---------------------------------------------------------
        head = self._head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=26, pady=(14, 12))
        head.columnconfigure(1, weight=1)
        try:
            logo = ctk.CTkImage(
                light_image=Image.open(resource_path("assets", "logo_dark.png")),
                dark_image=Image.open(resource_path("assets", "logo_light.png")),
                size=(45, 36),
            )
            ctk.CTkLabel(head, image=logo, text="").grid(row=0, column=0, rowspan=2, padx=(0, 14))
        except OSError:
            pass
        trow = ctk.CTkFrame(head, fg_color="transparent")
        trow.grid(row=0, column=1, sticky="sw")
        text_label(trow, APP_NAME, 20, True).pack(side="left")
        text_label(trow, f"by {APP_AUTHOR}", 12, color=MUTED).pack(side="left", padx=(10, 0), pady=(5, 0))
        text_label(head, "Restore and back up PostgreSQL databases, local or in the cloud.", 13, color=MUTED).grid(
            row=1, column=1, sticky="nw"
        )
        theme_box = ctk.CTkFrame(head, fg_color="transparent")
        theme_box.grid(row=0, column=2, rowspan=2, sticky="e")
        self.theme_seg = ctk.CTkSegmentedButton(
            theme_box, values=["Light", "Dark", "System"], command=self._on_theme, height=32, font=F(12),
            selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
        )
        seg_select(self.theme_seg, self.settings.get("appearance") if self.settings.get("appearance") in ("Light", "Dark") else "System")
        self.theme_seg.pack(anchor="e")

        # two columns: controls on the left, activity on the right ---------
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=1, column=0, sticky="nsew", padx=26)
        main.columnconfigure(0, weight=3, minsize=500)
        main.columnconfigure(1, weight=2, minsize=340)
        main.rowconfigure(0, weight=1)
        # scrollable, so nothing is ever cut off on a short screen (the scrollbar hides itself when not needed)
        leftcol = ctk.CTkFrame(main, fg_color="transparent")
        leftcol.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        leftcol.columnconfigure(0, weight=1)
        leftcol.rowconfigure(0, weight=1)
        left = self.left = ctk.CTkScrollableFrame(leftcol, fg_color="transparent", corner_radius=0, border_width=0)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        self.action_bar = ctk.CTkFrame(leftcol, fg_color="transparent")  # always visible, even when the form scrolls
        self.action_bar.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.restore_btn = primary_button(self.action_bar, "Restore database", self._on_restore)
        self.backup_btn = primary_button(self.action_bar, "Back up database", self._on_backup)
        left._parent_canvas.bind("<Configure>", self._sync_scrollbar, add="+")
        left.bind("<Configure>", self._sync_scrollbar, add="+")
        right = Card(main)
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)

        # database connection ------------------------------------------------
        conn = Card(left)
        conn.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        conn.columnconfigure(0, weight=1)
        top = ctk.CTkFrame(conn, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(14, 8))
        top.columnconfigure(0, weight=1)
        self.db_title = text_label(top, "Target database", 14, True)
        self.db_title.grid(row=0, column=0, sticky="w")
        self.chip = ctk.CTkLabel(top, text="", font=F(11, True), text_color=ACCENT, fg_color=ACCENT_SOFT, corner_radius=7, height=22)
        self.chip.grid(row=0, column=1, sticky="e")
        self.chip.grid_remove()
        self.url_entry = ctk.CTkEntry(conn, textvariable=self.url_var, show="•", height=40, font=F(13))
        self.url_entry.grid(row=1, column=0, sticky="ew", padx=(18, 8))
        self.show_btn = ghost_button(conn, "Show", self._toggle_show, width=60, height=40)
        self.show_btn.grid(row=1, column=1, padx=(0, 8))
        self.test_btn = ghost_button(conn, "Test", self._on_test, width=64, height=40)
        self.test_btn.grid(row=1, column=2, padx=(0, 18))
        self.url_hint = text_label(conn, URL_PLACEHOLDER, 12, color=MUTED)
        self.url_hint.grid(row=2, column=0, columnspan=3, sticky="ew", padx=18, pady=(8, 14))
        autowrap(self.url_hint, conn, 36)
        self.url_var.trace_add("write", lambda *_: self._on_url_change())

        # mode switch ------------------------------------------------------------
        self.mode_seg = ctk.CTkSegmentedButton(
            left, values=["Restore", "Backup"], command=self._on_mode, height=40, font=F(14, True),
            selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
        )
        self.mode_seg.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        # restore / backup panels (same cell, one visible at a time) -----------
        panel = ctk.CTkFrame(left, fg_color="transparent")
        panel.grid(row=2, column=0, sticky="new")
        panel.columnconfigure(0, weight=1)
        self._build_restore(panel)
        self._build_backup(panel)

        # activity: status, progress, log -------------------------------------
        hdr = ctk.CTkFrame(right, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 8))
        hdr.columnconfigure(0, weight=1)
        text_label(hdr, "Activity", 14, True).grid(row=0, column=0, sticky="w")
        ghost_button(hdr, "Clear", self._clear_log, width=60, height=28).grid(row=0, column=1, padx=(0, 6))
        ghost_button(hdr, "Copy log", self._copy_log, width=80, height=28).grid(row=0, column=2)
        stat = ctk.CTkFrame(right, fg_color="transparent")
        stat.grid(row=1, column=0, sticky="ew", padx=18)
        stat.columnconfigure(0, weight=1)
        self.status = text_label(stat, "Ready.", 13, color=MUTED)
        self.status.grid(row=0, column=0, sticky="ew")
        autowrap(self.status, stat, 100)
        self.cancel_btn = ghost_button(stat, "Cancel", self._on_cancel, width=84, height=30)
        self.cancel_btn.grid(row=0, column=1, padx=(10, 0))
        self.cancel_btn.grid_remove()
        self.progress = ctk.CTkProgressBar(right, height=6, mode="determinate")
        self.progress.configure(progress_color=TRACK)
        self.progress.set(0)
        self.progress.grid(row=2, column=0, sticky="ew", padx=18, pady=(8, 10))
        self.log = ctk.CTkTextbox(right, wrap="none", font=F(12, mono=True), activate_scrollbars=True)
        self.log.grid(row=3, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.log.configure(state="disabled")
        self.empty_log = ctk.CTkLabel(
            right, text="No activity yet\nOutput from tests, restores and backups appears here.",
            font=F(12), text_color=MUTED, fg_color=LOG_BG, wraplength=260,
        )
        self._show_empty_log()

        # footer -----------------------------------------------------------------
        foot = self._foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=30, pady=(10, 12))
        self.tools_label = text_label(foot, "Checking PostgreSQL tools…", 12, color=MUTED)
        self.tools_label.pack(side="left")
        text_label(foot, f"v{APP_VERSION}", 12, color=MUTED).pack(side="right")

    def _option(self, parent, row, title, desc, variable, command=None):
        sw = ctk.CTkCheckBox(
            parent, text=title, variable=variable, command=command, font=F(13, True),
            checkbox_width=20, checkbox_height=20,
        )
        sw.grid(row=row, column=0, columnspan=3, sticky="w", padx=18, pady=(10, 0))
        d = text_label(parent, desc, 12, color=MUTED)
        d.grid(row=row + 1, column=0, columnspan=3, sticky="ew", padx=(46, 18), pady=(1, 0))
        autowrap(d, parent, 66)
        return sw

    def _build_restore(self, parent):
        c = self.restore_card = Card(parent)
        c.grid(row=0, column=0, sticky="ew")
        c.columnconfigure(0, weight=1)
        text_label(c, "Backup file", 14, True).grid(row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 8))
        ctk.CTkEntry(c, textvariable=self.path_var, height=40, font=F(13)).grid(row=1, column=0, sticky="ew", padx=(18, 8))
        ghost_button(c, "Browse…", self._browse_file, width=88, height=40).grid(row=1, column=1, padx=(0, 8))
        ghost_button(c, "Folder…", self._browse_dir, width=80, height=40).grid(row=1, column=2, padx=(0, 18))
        self.fmt_label = text_label(c, "Supported: .sql, .sql.gz, .dump / .backup (custom, tar, directory)", 12, color=MUTED)
        self.fmt_label.grid(row=2, column=0, columnspan=3, sticky="ew", padx=18, pady=(8, 0))
        autowrap(self.fmt_label, c, 36)
        self.path_var.trace_add("write", lambda *_: self._update_format())

        self._option(c, 3, "Drop existing objects first", "Cleans the target before restoring. Dump files only.", self.clean_var)
        self._option(
            c, 5, "Cloud-friendly restore",
            "Skips owners and permissions that managed databases refuse. Automatic for remote hosts.",
            self.cloud_var, lambda: setattr(self, "_cloud_touched", True),
        )
        self._option(
            c, 7, "Ignore errors and continue",
            "Keeps going when a statement fails. Nothing is rolled back.",
            self.keep_var,
        )
        c.grid_rowconfigure(9, minsize=14)

    def _build_backup(self, parent):
        c = self.backup_card = Card(parent)
        c.grid(row=0, column=0, sticky="ew")
        c.columnconfigure(0, weight=1)
        c.columnconfigure(1, weight=1)

        self._fmt_by_label = {v[0]: k for k, v in BACKUP_FORMATS.items()}
        self._content_by_label = {v[0]: k for k, v in BACKUP_CONTENT.items()}
        saved_fmt = self.settings.get("backup_format", "custom")
        if saved_fmt not in BACKUP_FORMATS:
            saved_fmt = "custom"
        self.fmt_var.set(BACKUP_FORMATS[saved_fmt][0])
        self.content_var.set(BACKUP_CONTENT["all"][0])

        text_label(c, "Format", 12, True, MUTED).grid(row=0, column=0, sticky="w", padx=(18, 8), pady=(14, 4))
        text_label(c, "Include", 12, True, MUTED).grid(row=0, column=1, sticky="w", padx=(8, 18), pady=(14, 4))
        self.fmt_menu = ctk.CTkOptionMenu(
            c, values=[v[0] for v in BACKUP_FORMATS.values()], variable=self.fmt_var, command=self._on_fmt_change,
            height=40, font=F(13), dropdown_font=F(13), anchor="w",
        )
        self.fmt_menu.grid(row=1, column=0, sticky="ew", padx=(18, 8))
        self.content_menu = ctk.CTkOptionMenu(
            c, values=[v[0] for v in BACKUP_CONTENT.values()], variable=self.content_var,
            height=40, font=F(13), dropdown_font=F(13), anchor="w",
        )
        self.content_menu.grid(row=1, column=1, sticky="ew", padx=(8, 18))
        self.fmt_desc = text_label(c, "", 12, color=MUTED)
        self.fmt_desc.grid(row=2, column=0, columnspan=2, sticky="ew", padx=18, pady=(8, 0))
        autowrap(self.fmt_desc, c, 36)

        text_label(c, "Save as", 12, True, MUTED).grid(row=3, column=0, columnspan=2, sticky="w", padx=18, pady=(12, 4))
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.grid(row=4, column=0, columnspan=2, sticky="ew", padx=18)
        row.columnconfigure(0, weight=1)
        self.out_entry = ctk.CTkEntry(row, textvariable=self.out_var, height=40, font=F(13))
        self.out_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.out_var.trace_add("write", lambda *_: self.after_idle(self._show_out_tail))
        self.out_entry.bind("<Configure>", lambda _e: self._show_out_tail(), add="+")
        self.out_entry.bind("<KeyRelease>", lambda _e: setattr(self, "_out_touched", True))
        ghost_button(row, "Browse…", self._browse_save, width=88, height=40).grid(row=0, column=1)

        divider(c).grid(row=5, column=0, columnspan=2, sticky="ew", padx=18, pady=(12, 0))
        self.portable_sw = ctk.CTkCheckBox(
            c, text="Portable backup", variable=self.portable_var, font=F(13, True), checkbox_width=20, checkbox_height=20
        )
        self.portable_sw.grid(row=6, column=0, columnspan=2, sticky="w", padx=18, pady=(10, 0))
        d = text_label(c, "Skips owners and permissions, so it restores cleanly on any server.", 12, color=MUTED)
        d.grid(row=7, column=0, columnspan=2, sticky="ew", padx=(46, 18), pady=(1, 0))
        autowrap(d, c, 66)

        c.grid_rowconfigure(8, minsize=14)
        self._on_fmt_change(self.fmt_var.get(), save=False)

    # --------------------------------------------------------- appearance
    def _on_theme(self, value):
        seg_select(self.theme_seg, value)
        ctk.set_appearance_mode(value)
        self.settings["appearance"] = value
        save_settings(self.settings)
        self._on_appearance()

    def _on_appearance(self):
        """Things CustomTkinter can't recolour by itself: log text tags and the window icon."""
        mode = ctk.get_appearance_mode()
        self._shown_mode = mode
        for tag, col in TAG_COLORS[mode].items():
            self.log.tag_config(tag, foreground=col)
        apply_icons(self, mode == "Dark")
        style_titlebar(self, mode == "Dark")
        self.after(150, lambda: style_titlebar(self, ctk.get_appearance_mode() == "Dark"))

    # ------------------------------------------------------------ UI utils
    def _on_mode(self, value):
        seg_select(self.mode_seg, value)
        self.restore_btn.pack_forget()
        self.backup_btn.pack_forget()
        (self.restore_btn if value == "Restore" else self.backup_btn).pack(fill="x")
        if value == "Restore":
            self.backup_card.grid_remove()
            self.restore_card.grid()
            self.db_title.configure(text="Target database")
        else:
            self.restore_card.grid_remove()
            self.backup_card.grid()
            self.db_title.configure(text="Source database")
            self._refresh_backup_name()
        self.settings["mode"] = value
        save_settings(self.settings)

    def _toggle_show(self):
        show = not self.show_var.get()
        self.show_var.set(show)
        self.url_entry.configure(show="" if show else "•")
        self.show_btn.configure(text="Hide" if show else "Show")

    def _on_url_change(self):
        self._update_url_hint()
        self._refresh_backup_name()

    def _update_url_hint(self):
        url = self.url_var.get().strip()
        host = ""
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            pass
        remote = bool(url) and is_remote(host)
        name, notes = provider_info(url) if url else (None, [])
        chip = " · ".join(p for p in ((name or ""), "SSL" if remote else "") if p)
        if chip:
            self.chip.configure(text=f"  {chip}  ")
            self.chip.grid()
        else:
            self.chip.grid_remove()
        text = "\n".join(notes) if notes else URL_PLACEHOLDER
        self.url_hint.configure(text=text, text_color=WARN if notes else MUTED)
        if not self._cloud_touched:  # pre-tick cloud mode for remote hosts until the user decides
            self.cloud_var.set(remote)

    def _copy_log(self):
        text = self.log.get("1.0", "end").strip()
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_status("Log copied to the clipboard.")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._show_empty_log()

    def _show_empty_log(self):
        self.empty_log.place(in_=self.log, relx=0.5, rely=0.45, anchor="center")
        self.empty_log.lift()

    def _browse_file(self):
        p = filedialog.askopenfilename(
            title="Select backup file",
            filetypes=[("Backups", "*.sql *.gz *.dump *.backup *.tar *.bak"), ("All files", "*.*")],
        )
        if p:
            self.path_var.set(os.path.normpath(p))

    def _browse_dir(self):
        p = filedialog.askdirectory(title="Select directory-format dump folder")
        if p:
            self.path_var.set(os.path.normpath(p))

    def _browse_save(self):
        key = self._fmt_key()
        cur = self.out_var.get().strip()
        folder, name = os.path.split(os.path.expanduser(cur))
        folder = folder if os.path.isdir(folder) else self._backup_dir
        if key == "directory":
            p = filedialog.askdirectory(title="Save the backup folder in…", initialdir=folder)
            if p:
                self.out_var.set(os.path.join(os.path.normpath(p), name or suggest_backup_name(self.url_var.get().strip(), key)))
        else:
            ext = BACKUP_FORMATS[key][1]
            p = filedialog.asksaveasfilename(
                title="Save the backup as…", initialdir=folder, initialfile=name or suggest_backup_name(self.url_var.get().strip(), key),
                defaultextension=ext, filetypes=[(BACKUP_FORMATS[key][3], "*" + ext), ("All files", "*.*")],
            )
            if p:
                self.out_var.set(os.path.normpath(p))
        self._out_touched = True

    def _update_format(self):
        p = self.path_var.get().strip().strip('"')
        if p and os.path.exists(p):
            try:
                fmt = detect_format(p)
                self.fmt_label.configure(text=f"Detected: {FORMAT_LABELS.get(fmt, fmt)} · {human_size(path_size(p))}", text_color=OK)
                return
            except OSError:
                pass
        self.fmt_label.configure(text="Supported: .sql, .sql.gz, .dump / .backup (custom, tar, directory)", text_color=MUTED)

    def _fmt_key(self) -> str:
        return self._fmt_by_label.get(self.fmt_var.get(), "custom")

    def _show_out_tail(self):
        if self.focus_get() is not self.out_entry._entry:  # don't move the view while the user types
            self.out_entry._entry.xview_moveto(1.0)

    def _on_fmt_change(self, _value=None, save=True):
        key = self._fmt_key()
        self.fmt_desc.configure(text=BACKUP_FORMATS[key][2])
        self._refresh_backup_name(force=True)
        if save:
            self.settings["backup_format"] = key
            save_settings(self.settings)

    def _refresh_backup_name(self, force=False):
        """Suggest '<folder>/dbname_2026-12-02_0350.dump' until the user types their own path."""
        if self._out_touched and not force:
            return
        key = self._fmt_key()
        if self._out_touched:  # keep their path, just fix the extension for the new format
            folder, name = os.path.split(self.out_var.get().strip())
            self.out_var.set(os.path.join(folder, normalize_backup_name(name or "backup", key)))
        else:
            self.out_var.set(os.path.join(self._backup_dir, suggest_backup_name(self.url_var.get().strip(), key)))

    def _set_status(self, text, color=None):
        self.status.configure(text=text, text_color=color or MUTED)

    def _append_log(self, items):
        """items: list of (text, tag). One state toggle for the whole batch."""
        try:
            follow = self.log.yview()[1] >= 0.99  # only follow new output if the user hasn't scrolled up
        except (tk.TclError, IndexError):
            follow = True
        self.empty_log.place_forget()
        self.log.configure(state="normal")
        for text, tag in items:
            self.log.insert("end", text.rstrip("\n") + "\n", tag or ())
        try:
            if int(self.log.index("end-1c").split(".")[0]) > 6000:
                self.log.delete("1.0", "1500.0")
        except (tk.TclError, ValueError):
            pass
        if follow:
            self.log.yview_moveto(1.0)  # scroll down only; keeps any sideways scroll position
        self.log.configure(state="disabled")

    def _set_busy(self, busy: bool, status: str = None):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.test_btn, self.restore_btn, self.backup_btn):
            b.configure(state=state)
        for b in (self.restore_btn, self.backup_btn):
            b.configure(fg_color=DISABLED_BG if busy else ACCENT)
        if busy:
            self.cancel_btn.configure(state="normal", text="Cancel")
            self.cancel_btn.grid()
            self.progress.configure(mode="indeterminate", progress_color=ACCENT)
            self.progress.start()
        else:
            self.cancel_btn.grid_remove()
            self.progress.stop()
            self.progress.configure(mode="determinate")
            self.progress.configure(progress_color=TRACK)
            self.progress.set(0)
        if status is not None:
            self._set_status(status)

    def _finish_progress(self, ok: bool):
        self.progress.configure(progress_color=OK if ok else ERR)
        self.progress.set(1)

    # ------------------------------------------------------- queue polling
    def _poll(self):
        self.after(60, self._poll)
        mode = ctk.get_appearance_mode()
        if mode != self._shown_mode:  # the system theme changed
            self._on_appearance()
        logs, done, n = [], None, 0
        try:
            while n < 500:
                item = self.q.get_nowait()
                n += 1
                kind = item[0]
                if kind == "log":
                    logs.append((mask(item[1]), item[2]))
                elif kind == "info":
                    logs.append((item[1], "info"))
                elif kind == "status":
                    if self.busy:
                        self._set_status(item[1])
                elif kind == "tools":
                    level, text = item[1], item[2]
                    self.tools_label.configure(
                        text=("✔ " if level == "ok" else "⚠ ") + text, text_color=MUTED if level == "ok" else WARN
                    )
                elif kind == "done":
                    done = item
        except queue.Empty:
            pass
        if logs:
            self._append_log(logs)
        if done:
            _, ok, title, msg, extra = done
            head, _, body = msg.partition("\n")
            self._set_busy(False)
            self._finish_progress(ok)
            self._set_status(head, OK if ok else ERR)
            self._append_log([(msg, "ok" if ok else "err")])
            self.after(30, lambda: self._notify(ok, title, head, body, extra))

    def _notify(self, ok, title, head, body, extra):
        if ok:
            kind = "success"
        elif title == "Cancelled":
            kind = "warning"
        else:
            kind = "error"
        buttons = [("Close", None, "primary")]
        if extra and extra.get("reveal"):
            buttons.insert(0, ("Show in folder", "reveal", "secondary"))
        res = Dialog.ask(self, kind, head, body, buttons)
        if res == "reveal":
            reveal_in_folder(extra["reveal"])

    # ------------------------------------------------------------- actions
    def _warn(self, heading, body=""):
        Dialog.ask(self, "warning", heading, body)

    def _validate_url(self):
        url = self.url_var.get().strip()
        if not url.startswith(("postgresql://", "postgres://")):
            self._warn("Database URL", "The URL must start with postgresql:// or postgres://")
            return None
        return url

    def _on_test(self):
        url = self._validate_url()
        if not url:
            return
        self.engine.reset()
        self._set_busy(True, "Testing connection…")
        threading.Thread(target=self.engine.test, args=(url,), daemon=True).start()

    def _on_restore(self):
        url = self._validate_url()
        if not url:
            return
        path = os.path.expanduser(self.path_var.get().strip().strip('"').strip("'"))
        if not path or not os.path.exists(path):
            self._warn("Backup file", "Please choose an existing backup file or folder.")
            return
        clean, keep_going, cloud = self.clean_var.get(), self.keep_var.get(), self.cloud_var.get()
        body = f"{path}\n\ninto\n\n{mask(url)}"
        if clean:
            body += "\n\nExisting objects will be DROPPED first."
        if keep_going:
            body += "\n\nErrors will be ignored and the restore will continue (changes are NOT rolled back)."
        ans = Dialog.ask(self, "warning", "Restore this backup?", body, [("Cancel", False, "secondary"), ("Restore", True, "primary")])
        if not ans:
            return
        self.engine.reset()
        self._set_busy(True, "Starting…")
        threading.Thread(target=self.engine.restore, args=(path, url, clean, keep_going, cloud), daemon=True).start()

    def _on_backup(self):
        url = self._validate_url()
        if not url:
            return
        if not locate_tool("pg_dump")[0]:
            self._warn(
                "pg_dump is missing",
                "Backups need pg_dump.exe. Copy it into the 'pgsql\\bin' folder next to this app (it sits "
                "next to psql.exe in the PostgreSQL bin folder), then restart the app.",
            )
            return
        fmt = self._fmt_key()
        folder, name = os.path.split(os.path.expanduser(self.out_var.get().strip().strip('"')))
        if not folder:
            self._warn("Save as", "Please choose where to save the backup (use Browse…).")
            return
        name = normalize_backup_name(name or suggest_backup_name(url, fmt), fmt)
        out = os.path.join(folder, name)
        if os.path.exists(out):
            ans = Dialog.ask(self, "warning", "Replace the existing file?", out, [("Cancel", False, "secondary"), ("Replace", True, "danger")])
            if not ans:
                return
        self._backup_dir = folder
        self.settings.update(backup_dir=folder, backup_format=fmt, portable=bool(self.portable_var.get()))
        save_settings(self.settings)
        content = self._content_by_label.get(self.content_var.get(), "all")
        self.engine.reset()
        self._set_busy(True, "Starting…")
        threading.Thread(
            target=self.engine.backup, args=(url, fmt, out, content, bool(self.portable_var.get())), daemon=True
        ).start()

    def _on_cancel(self):
        self.engine.cancel()
        self.cancel_btn.configure(state="disabled", text="Cancelling…")
        self._set_status("Cancelling…")

    def _on_close(self):
        if self.busy:
            ans = Dialog.ask(
                self, "warning", "An operation is still running",
                "Quit anyway? A restore in single-transaction mode is rolled back; a backup in progress is discarded.",
                [("Keep running", False, "secondary"), ("Quit", True, "danger")],
            )
            if not ans:
                return
            self.engine.cancel()
            time.sleep(0.3)
        self.destroy()


def log_crash(exc, val, tb) -> str:
    """Append a traceback to %APPDATA%\\PG Restore\\crash.log. Returns the traceback text."""
    import traceback

    text = "".join(traceback.format_exception(exc, val, tb))
    try:
        path = os.path.join(os.path.dirname(settings_path()), "crash.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')}  v{APP_VERSION} ---\n{text}")
    except OSError:
        pass
    return text


def main():
    try:
        App().mainloop()
    except Exception:  # noqa: BLE001  - a windowed exe has no console, so show the problem instead of vanishing
        text = log_crash(*sys.exc_info())
        msg = f"{APP_NAME} could not start.\n\n{text.strip().splitlines()[-1]}\n\nDetails were saved to:\n{os.path.join(os.path.dirname(settings_path()), 'crash.log')}"
        if IS_WIN:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, msg, APP_NAME, 0x10)
        else:
            print(msg, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
