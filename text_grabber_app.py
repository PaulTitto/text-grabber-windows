"""Text Grabber — Minimalist, Powerful Local OCR & Optional AI Assistant for Windows."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

from PIL import Image, ImageGrab, ImageTk

from text_grabber_core import (
    AI_PROVIDER_PRESETS,
    DEFAULT_AI_SYSTEM_PROMPT,
    CleanupOptions,
    LocalStore,
    PdfDocument,
    apply_preset,
    ask_ai,
    clean_text,
    deduplicate_lines,
    detect_question,
    detect_smart_actions,
    enhance_image_for_ocr,
    extract_new_lines,
    fetch_ai_models,
    find_replace,
    get_resource_path,
    is_ai_configured,
    is_local_base_url,
    json_to_table,
    list_ocr_languages,
    ocr_to_table,
    parse_text_to_table,
    run_ocr,
    sort_lines,
    table_to_create_table_ddl,
    table_to_csv,
    table_to_json_records,
    table_to_markdown,
    table_to_pandas_code,
    table_to_polars_code,
    table_to_sql_cte,
    table_to_tsv,
    test_ai_connection,
    text_to_sql_in,
    transform_case,
)
from win_tray import WinTrayIcon

# Enable Per-Monitor DPI awareness on Windows so screen coordinates match pixels.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

ICON_PATH = get_resource_path("app_icon.ico")
INSTALL_PS1 = get_resource_path("Install_Shortcut.ps1")

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_G = 0x47
VK_F = 0x46
HOTKEY_GRAB_ID = 101
HOTKEY_FRAME_ID = 102
HOTKEY_GRAB_ALT_ID = 103
HOTKEY_FRAME_ALT_ID = 104

UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg_app": "#FAFAFA",
        "bg_surface": "#FFFFFF",
        "bg_subtle": "#F4F4F5",
        "bg_hover": "#E4E4E7",
        "bg_input": "#FFFFFF",
        "fg_primary": "#09090B",
        "fg_secondary": "#52525B",
        "fg_muted": "#71717A",
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "accent_soft": "#EFF6FF",
        "ai": "#4F46E5",
        "ai_hover": "#4338CA",
        "ai_soft": "#EEF2FF",
        "success": "#059669",
        "success_soft": "#ECFDF5",
        "danger": "#DC2626",
        "danger_soft": "#FEF2F2",
        "border": "#E4E4E7",
        "code_bg": "#F4F4F5",
    },
    "dark": {
        "bg_app": "#09090B",
        "bg_surface": "#111114",
        "bg_subtle": "#18181B",
        "bg_hover": "#27272A",
        "bg_input": "#18181B",
        "fg_primary": "#FAFAFA",
        "fg_secondary": "#A1A1AA",
        "fg_muted": "#71717A",
        "accent": "#3B82F6",
        "accent_hover": "#2563EB",
        "accent_soft": "#172554",
        "ai": "#818CF8",
        "ai_hover": "#6366F1",
        "ai_soft": "#1E1B4B",
        "success": "#34D399",
        "success_soft": "#064E3B",
        "danger": "#F87171",
        "danger_soft": "#450A0A",
        "border": "#27272A",
        "code_bg": "#18181B",
    },
}


def apply_windows_titlebar(window: tk.Wm, dark: bool = False) -> None:
    """Enable Windows 11 light/dark titlebar & rounded corners via DWM."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        use_dark = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(use_dark), ctypes.sizeof(use_dark))
        corner = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
    except Exception:
        pass


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the Windows virtual desktop."""
    user32 = ctypes.windll.user32
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def render_markdown_to_text(widget: tk.Text, content: str) -> None:
    """Render lightweight markdown (headings, bold, inline code, code blocks) into a tk.Text widget."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")

    lines = content.replace("\r\n", "\n").split("\n")
    in_code = False
    for idx, line in enumerate(lines):
        if idx > 0:
            widget.insert("end", "\n")

        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue

        if in_code:
            widget.insert("end", "  " + line, ("code_block",))
            continue

        if stripped.startswith("### "):
            widget.insert("end", stripped[4:], ("h2",))
            continue
        if stripped.startswith("## "):
            widget.insert("end", stripped[3:], ("h1",))
            continue
        if stripped.startswith("# "):
            widget.insert("end", stripped[2:], ("h1",))
            continue

        # Bullet normalization
        display_line = line
        if re.match(r"^\s*[-*]\s+", line):
            display_line = re.sub(r"^(\s*)[-*]\s+", r"\1• ", line)

        # Inline **bold** and `code`
        pos = 0
        for m in re.finditer(r"(\*\*[^*]+\*\*|`[^`]+`)", display_line):
            if m.start() > pos:
                widget.insert("end", display_line[pos : m.start()])
            token = m.group(0)
            if token.startswith("**") and token.endswith("**"):
                widget.insert("end", token[2:-2], ("bold",))
            elif token.startswith("`") and token.endswith("`"):
                widget.insert("end", token[1:-1], ("inline_code",))
            pos = m.end()
        if pos < len(display_line):
            widget.insert("end", display_line[pos:])

    widget.configure(state="disabled")


class RegionOverlay(tk.Toplevel):
    """Fullscreen dimmed overlay for dragging a screenshot capture rectangle."""

    def __init__(
        self,
        master: tk.Tk,
        screenshot: Image.Image,
        bounds: tuple[int, int, int, int],
        mode_label: str,
        on_capture: Any,
        on_cancel: Any,
        palette: dict[str, str] | None = None,
    ) -> None:
        super().__init__(master)
        self.screenshot = screenshot
        self.on_capture = on_capture
        self.on_cancel = on_cancel
        pal = palette or THEMES["light"]

        left, top, width, height = bounds
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{width}x{height}+{left}+{top}")
        self.configure(cursor="crosshair", bg="black")

        self.canvas = tk.Canvas(self, width=width, height=height, highlightthickness=0, bg="black")
        self.canvas.pack(fill="both", expand=True)

        dimmed = Image.blend(screenshot.convert("RGB"), Image.new("RGB", screenshot.size, (9, 9, 11)), alpha=0.45)
        self._bg_photo = ImageTk.PhotoImage(dimmed)
        self.canvas.create_image(0, 0, anchor="nw", image=self._bg_photo)

        self.canvas.create_rectangle(24, 24, 390, 58, fill=pal["bg_surface"], outline=pal["border"], width=1)
        self.canvas.create_text(
            40,
            41,
            anchor="w",
            text=f"Drag to grab ({mode_label})  •  ESC to cancel",
            fill=pal["fg_primary"],
            font=(UI_FONT, 9, "bold"),
        )

        self._accent = pal["accent"]
        self._start_x = 0
        self._start_y = 0
        self._rect_id: int | None = None
        self._label_id: int | None = None

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.focus_force()

    def _on_press(self, event: tk.Event) -> None:
        self._start_x, self._start_y = event.x, event.y
        if self._rect_id:
            self.canvas.delete(self._rect_id)
        if self._label_id:
            self.canvas.delete(self._label_id)
        self._rect_id = self.canvas.create_rectangle(
            self._start_x, self._start_y, event.x, event.y, outline=self._accent, width=2
        )

    def _on_drag(self, event: tk.Event) -> None:
        if self._rect_id is None:
            return
        x0, y0 = min(self._start_x, event.x), min(self._start_y, event.y)
        x1, y1 = max(self._start_x, event.x), max(self._start_y, event.y)
        self.canvas.coords(self._rect_id, x0, y0, x1, y1)
        if self._label_id:
            self.canvas.delete(self._label_id)
        self._label_id = self.canvas.create_text(
            x0 + 4,
            max(14, y0 - 12),
            anchor="w",
            text=f"{x1 - x0} × {y1 - y0}",
            fill="#FFFFFF",
            font=(UI_FONT, 8, "bold"),
        )

    def _on_release(self, event: tk.Event) -> None:
        x0, y0 = min(self._start_x, event.x), min(self._start_y, event.y)
        x1, y1 = max(self._start_x, event.x), max(self._start_y, event.y)
        self.destroy()
        if x1 - x0 < 5 or y1 - y0 < 5:
            self.on_cancel()
            return
        self.on_capture(self.screenshot.crop((x0, y0, x1, y1)))

    def _cancel(self) -> None:
        self.destroy()
        self.on_cancel()


class WordSelectOverlay(tk.Toplevel):
    """Interactive word-level selector over a captured image using OCR bounding boxes."""

    def __init__(
        self,
        master: tk.Tk,
        image: Image.Image,
        ocr_data: dict[str, Any],
        on_done: Any,
        palette: dict[str, str] | None = None,
        dark: bool = False,
    ) -> None:
        super().__init__(master)
        pal = palette or THEMES["light"]
        self._pal = pal
        self.title("Word Select — Click or Drag Words")
        self.image = image
        self.on_done = on_done
        self.configure(bg=pal["bg_app"])
        apply_windows_titlebar(self, dark=dark)

        sw = self.winfo_screenwidth() - 120
        sh = self.winfo_screenheight() - 160
        scale = min(sw / max(1, image.width), sh / max(1, image.height), 1.0)
        self.scale = scale
        dw, dh = max(320, int(image.width * scale)), max(200, int(image.height * scale))

        bar = tk.Frame(self, bg=pal["bg_surface"], padx=14, pady=9, highlightbackground=pal["border"], highlightthickness=1)
        bar.pack(fill="x")
        tk.Label(
            bar,
            text="Click or drag words  •  Double-click to copy immediately",
            bg=pal["bg_surface"],
            fg=pal["fg_secondary"],
            font=(UI_FONT, 9),
        ).pack(side="left")

        tk.Button(
            bar,
            text="Copy Selected",
            command=self._copy_selected,
            bg=pal["accent"],
            fg="#FFFFFF",
            relief="flat",
            bd=0,
            padx=12,
            pady=4,
            font=(UI_FONT, 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            bar,
            text="Select All",
            command=self._select_all,
            bg=pal["bg_subtle"],
            fg=pal["fg_primary"],
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            font=(UI_FONT, 9),
            cursor="hand2",
        ).pack(side="right", padx=8)

        self.canvas = tk.Canvas(self, width=dw, height=dh, bg=pal["bg_app"], highlightthickness=0, cursor="hand2")
        self.canvas.pack(padx=14, pady=14)

        resized = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(resized)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

        self.words: list[dict[str, Any]] = []
        self.selected: set[int] = set()
        self.rects: list[int] = []

        for line in ocr_data.get("lines", []):
            for w in line.get("words", []):
                if not w.get("text", "").strip():
                    continue
                x0 = w["x"] * scale
                y0 = w["y"] * scale
                x1 = (w["x"] + w["w"]) * scale
                y1 = (w["y"] + w["h"]) * scale
                rect = self.canvas.create_rectangle(x0, y0, x1, y1, outline=pal["accent"], width=1)
                self.words.append({"text": w["text"], "x0": x0, "y0": y0, "x1": x1, "y1": y1})
                self.rects.append(rect)

        self._drag_start: tuple[int, int] | None = None
        self._drag_box: int | None = None

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-1>", self._on_double_click)
        self.bind("<Return>", lambda _e: self._copy_selected())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.focus_force()

    def _hit_word(self, x: float, y: float) -> int | None:
        for i, w in enumerate(self.words):
            if w["x0"] <= x <= w["x1"] and w["y0"] <= y <= w["y1"]:
                return i
        return None

    def _refresh_boxes(self) -> None:
        pal = self._pal
        for i, rect in enumerate(self.rects):
            if i in self.selected:
                self.canvas.itemconfig(rect, outline=pal["accent_hover"], width=2, fill=pal["accent_soft"], stipple="gray25")
            else:
                self.canvas.itemconfig(rect, outline=pal["accent"], width=1, fill="")

    def _on_press(self, event: tk.Event) -> None:
        self._drag_start = (event.x, event.y)
        if self._drag_box:
            self.canvas.delete(self._drag_box)
        self._drag_box = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=self._pal["accent"], width=2
        )

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_start and self._drag_box:
            self.canvas.coords(self._drag_box, self._drag_start[0], self._drag_start[1], event.x, event.y)

    def _on_release(self, event: tk.Event) -> None:
        if self._drag_box:
            self.canvas.delete(self._drag_box)
            self._drag_box = None
        if not self._drag_start:
            return
        x0, y0 = min(self._drag_start[0], event.x), min(self._drag_start[1], event.y)
        x1, y1 = max(self._drag_start[0], event.x), max(self._drag_start[1], event.y)
        self._drag_start = None

        if x1 - x0 < 5 and y1 - y0 < 5:
            idx = self._hit_word(event.x, event.y)
            if idx is not None:
                if idx in self.selected:
                    self.selected.remove(idx)
                else:
                    self.selected.add(idx)
        else:
            for i, w in enumerate(self.words):
                if not (w["x1"] < x0 or w["x0"] > x1 or w["y1"] < y0 or w["y0"] > y1):
                    self.selected.add(i)
        self._refresh_boxes()

    def _on_double_click(self, event: tk.Event) -> None:
        idx = self._hit_word(event.x, event.y)
        if idx is not None:
            self.selected = {idx}
            self._copy_selected()

    def _select_all(self) -> None:
        self.selected = set(range(len(self.words)))
        self._refresh_boxes()

    def _copy_selected(self) -> None:
        if not self.selected:
            return
        text = " ".join(self.words[i]["text"] for i in sorted(self.selected))
        self.destroy()
        self.on_done(text)


class GrabFrameWindow(tk.Toplevel):
    """Floating always-on-top frame with manual Grab and Live Auto-Watch mode."""

    def __init__(
        self,
        master: tk.Tk,
        on_grab_rect: Any,
        on_watch_rect: Any,
        palette: dict[str, str] | None = None,
        dark: bool = False,
    ) -> None:
        super().__init__(master)
        pal = palette or THEMES["light"]
        self._pal = pal
        self.on_grab_rect = on_grab_rect
        self.on_watch_rect = on_watch_rect
        self.watching = False
        self._watch_job: str | None = None

        self.title("Grab Frame")
        self.geometry("540x230+220+220")
        self.attributes("-topmost", True)
        self.configure(bg="#ff00ff")
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(ICON_PATH)
            except tk.TclError:
                pass
        apply_windows_titlebar(self, dark=dark)

        try:
            self.attributes("-transparentcolor", "#ff00ff")
        except tk.TclError:
            self.attributes("-alpha", 0.35)

        toolbar = tk.Frame(self, bg=pal["bg_surface"], pady=7, padx=12, highlightbackground=pal["border"], highlightthickness=1)
        toolbar.pack(fill="x", side="top")

        tk.Label(
            toolbar,
            text="Position over any text or video",
            bg=pal["bg_surface"],
            fg=pal["fg_secondary"],
            font=(UI_FONT, 8),
        ).pack(side="left")

        tk.Button(
            toolbar,
            text="⌖  Grab",
            command=self._grab,
            bg=pal["accent"],
            fg="#FFFFFF",
            activebackground=pal["accent_hover"],
            activeforeground="#FFFFFF",
            font=(UI_FONT, 8, "bold"),
            relief="flat",
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

        self.watch_btn = tk.Button(
            toolbar,
            text="○  Watch (1.5s)",
            command=self._toggle_watch,
            bg=pal["bg_subtle"],
            fg=pal["fg_primary"],
            font=(UI_FONT, 8),
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.watch_btn.pack(side="right", padx=(0, 8))

        self.hole = tk.Frame(self, bg="#ff00ff", highlightbackground=pal["accent"], highlightthickness=2)
        self.hole.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _frame_bbox(self) -> tuple[int, int, int, int] | None:
        self.update_idletasks()
        x = self.hole.winfo_rootx()
        y = self.hole.winfo_rooty()
        w = self.hole.winfo_width()
        h = self.hole.winfo_height()
        if w < 10 or h < 10:
            return None
        return (x, y, x + w, y + h)

    def _grab(self) -> None:
        bbox = self._frame_bbox()
        if not bbox:
            return
        self.withdraw()
        self.after(90, lambda: self._capture_and_restore(bbox))

    def _capture_and_restore(self, bbox: tuple[int, int, int, int]) -> None:
        try:
            img = ImageGrab.grab(bbox=bbox, all_screens=True)
        finally:
            if self.winfo_exists():
                self.deiconify()
        self.on_grab_rect(img, "Grab Frame")

    def _toggle_watch(self) -> None:
        self.watching = not self.watching
        if self.watching:
            self.watch_btn.config(text="●  Watching", bg=self._pal["success_soft"], fg=self._pal["success"])
            self._schedule_watch()
        else:
            self.watch_btn.config(text="○  Watch (1.5s)", bg=self._pal["bg_subtle"], fg=self._pal["fg_primary"])
            if self._watch_job:
                self.after_cancel(self._watch_job)
                self._watch_job = None

    def _schedule_watch(self) -> None:
        if not self.watching or not self.winfo_exists():
            return
        bbox = self._frame_bbox()
        if bbox:
            img = ImageGrab.grab(bbox=bbox, all_screens=True)
            self.on_watch_rect(img)
        self._watch_job = self.after(1500, self._schedule_watch)

    def _close(self) -> None:
        self.watching = False
        if self._watch_job:
            self.after_cancel(self._watch_job)
        self.destroy()


class SettingsDialog(tk.Toplevel):
    """Minimalist Settings modal for AI Base API, API Key, Model, OCR, and Theme."""

    def __init__(
        self,
        master: TextGrabberApp,
        initial_tab: str = "ai",
    ) -> None:
        super().__init__(master)
        self.app = master
        self.pal = master.pal
        self.dark = master.is_dark

        self.title("Settings — Text Grabber")
        self.geometry("600x610")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.configure(bg=self.pal["bg_app"])
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(ICON_PATH)
            except tk.TclError:
                pass
        apply_windows_titlebar(self, dark=self.dark)

        s = self.app.store.settings
        self.var_ai_enabled = tk.BooleanVar(value=bool(s.get("ai_enabled", False)))
        self.var_provider = tk.StringVar(value=self._detect_provider_name(str(s.get("ai_base_url", ""))))
        self.var_base_url = tk.StringVar(value=str(s.get("ai_base_url", "")))
        self.var_api_key = tk.StringVar(value=str(s.get("ai_api_key", "")))
        self.var_model = tk.StringVar(value=str(s.get("ai_model", "")))
        self.var_auto_answer = tk.BooleanVar(value=bool(s.get("ai_auto_answer", True)))
        self.var_copy_answer = tk.BooleanVar(value=bool(s.get("ai_copy_answer", False)))
        self.var_temperature = tk.StringVar(value=str(s.get("ai_temperature", 0.2)))
        self.var_theme = tk.StringVar(value=str(s.get("theme", "light")))
        self.var_auto_copy = tk.BooleanVar(value=bool(s.get("auto_copy", True)))
        lang_values = [l["tag"] for l in self.app.languages] or ["en-US"]
        saved_lang = str(s.get("ocr_language") or "")
        self.var_ocr_lang = tk.StringVar(value=saved_lang if saved_lang in lang_values else lang_values[0])
        self._lang_values = lang_values
        self._show_key = False
        self._tab_buttons: dict[str, tk.Button] = {}
        self._tabs: dict[str, tk.Frame] = {}

        self._build()
        self._switch_tab(initial_tab)
        self.bind("<Escape>", lambda _e: self.destroy())
        self._center_over_master()

    def _center_over_master(self) -> None:
        self.update_idletasks()
        mx = self.app.winfo_rootx() + (self.app.winfo_width() - self.winfo_width()) // 2
        my = self.app.winfo_rooty() + (self.app.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(20, mx)}+{max(20, my)}")

    @staticmethod
    def _detect_provider_name(base_url: str) -> str:
        clean = base_url.strip().rstrip("/").lower()
        for p in AI_PROVIDER_PRESETS:
            if p["base_url"] and p["base_url"].rstrip("/").lower() == clean:
                return p["name"]
        return "Custom"

    def _build(self) -> None:
        pal = self.pal

        # Top tab bar
        hdr = tk.Frame(self, bg=pal["bg_surface"], padx=20, pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Settings", bg=pal["bg_surface"], fg=pal["fg_primary"], font=(UI_FONT, 12, "bold")).pack(side="left")

        tab_wrap = tk.Frame(hdr, bg=pal["bg_subtle"], padx=3, pady=3)
        tab_wrap.pack(side="right")
        for key, label in [("ai", "✦ AI API"), ("general", "⚙ General & OCR")]:
            b = tk.Button(
                tab_wrap,
                text=label,
                command=lambda k=key: self._switch_tab(k),
                relief="flat",
                bd=0,
                padx=12,
                pady=4,
                font=(UI_FONT, 8, "bold"),
                cursor="hand2",
            )
            b.pack(side="left")
            self._tab_buttons[key] = b

        tk.Frame(self, height=1, bg=pal["border"]).pack(fill="x")

        body = tk.Frame(self, bg=pal["bg_app"], padx=20, pady=16)
        body.pack(fill="both", expand=True)

        self._build_ai_tab(body)
        self._build_general_tab(body)

        tk.Frame(self, height=1, bg=pal["border"]).pack(fill="x")
        footer = tk.Frame(self, bg=pal["bg_surface"], padx=20, pady=12)
        footer.pack(fill="x", side="bottom")

        self.test_status = tk.Label(footer, text="", bg=pal["bg_surface"], fg=pal["fg_muted"], font=(UI_FONT, 8), anchor="w")
        self.test_status.pack(side="left", fill="x", expand=True)

        self.app._btn(footer, "Save Settings", self._save, accent=True, small=True).pack(side="right")
        self.app._btn(footer, "Cancel", self.destroy, ghost=True, small=True).pack(side="right", padx=(0, 8))

    def _entry(self, parent: tk.Widget, textvariable: tk.StringVar, show: str = "") -> tk.Entry:
        pal = self.pal
        return tk.Entry(
            parent,
            textvariable=textvariable,
            show=show,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            font=(UI_FONT, 9),
            highlightbackground=pal["border"],
            highlightcolor=pal["accent"],
            highlightthickness=1,
        )

    def _checkbox(self, parent: tk.Widget, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        pal = self.pal
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            bg=parent.cget("bg"),
            fg=pal["fg_primary"],
            selectcolor=pal["bg_input"],
            activebackground=parent.cget("bg"),
            activeforeground=pal["fg_primary"],
            font=(UI_FONT, 9),
            cursor="hand2",
        )

    def _build_ai_tab(self, parent: tk.Frame) -> None:
        pal = self.pal
        tab = tk.Frame(parent, bg=pal["bg_app"])
        self._tabs["ai"] = tab

        # Master enable + provider row
        top_row = tk.Frame(tab, bg=pal["bg_app"])
        top_row.pack(fill="x", pady=(0, 12))
        self._checkbox(top_row, "Enable AI Assistant (Answer questions & explain grabs)", self.var_ai_enabled).pack(side="left")

        card = tk.Frame(tab, bg=pal["bg_surface"], padx=16, pady=14, highlightbackground=pal["border"], highlightthickness=1)
        card.pack(fill="x", pady=(0, 12))

        # Provider Preset
        r0 = tk.Frame(card, bg=pal["bg_surface"])
        r0.pack(fill="x", pady=(0, 10))
        tk.Label(r0, text="Provider Preset", width=15, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        preset_names = [p["name"] for p in AI_PROVIDER_PRESETS]
        prov_cb = ttk.Combobox(r0, textvariable=self.var_provider, values=preset_names, state="readonly")
        prov_cb.pack(side="left", fill="x", expand=True)
        prov_cb.bind("<<ComboboxSelected>>", self._on_provider_select)

        # Base API URL
        r1 = tk.Frame(card, bg=pal["bg_surface"])
        r1.pack(fill="x", pady=(0, 10))
        tk.Label(r1, text="Base API URL", width=15, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self.base_url_entry = self._entry(r1, self.var_base_url)
        self.base_url_entry.pack(side="left", fill="x", expand=True, ipady=4)

        # API Key
        r2 = tk.Frame(card, bg=pal["bg_surface"])
        r2.pack(fill="x", pady=(0, 10))
        tk.Label(r2, text="API Key", width=15, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self.key_entry = self._entry(r2, self.var_api_key, show="•")
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        self.key_entry.bind("<KeyRelease>", self._on_key_typed)
        self.toggle_key_btn = self.app._btn(r2, "Show", self._toggle_key_visibility, outline=True, small=True)
        self.toggle_key_btn.pack(side="right")

        # Model + Fetch
        r3 = tk.Frame(card, bg=pal["bg_surface"])
        r3.pack(fill="x", pady=(0, 10))
        tk.Label(r3, text="Model", width=15, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self.model_combo = ttk.Combobox(r3, textvariable=self.var_model, values=[self.var_model.get()] if self.var_model.get() else [])
        self.model_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.fetch_btn = self.app._btn(r3, "↻ Fetch", self._fetch_models_async, outline=True, small=True)
        self.fetch_btn.pack(side="right")

        # Temperature + Test Connection
        r4 = tk.Frame(card, bg=pal["bg_surface"])
        r4.pack(fill="x")
        tk.Label(r4, text="Temperature", width=15, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        temp_entry = self._entry(r4, self.var_temperature)
        temp_entry.configure(width=8)
        temp_entry.pack(side="left", ipady=3)
        tk.Label(r4, text=" (0.0 = exact, 0.7 = creative)", bg=pal["bg_surface"], fg=pal["fg_muted"], font=(UI_FONT, 8)).pack(side="left")
        self.test_btn = self.app._btn(r4, "⚡ Test Connection", self._test_connection_async, outline=True, small=True)
        self.test_btn.pack(side="right")

        # Behavior Card
        beh = tk.Frame(tab, bg=pal["bg_surface"], padx=16, pady=12, highlightbackground=pal["border"], highlightthickness=1)
        beh.pack(fill="x", pady=(0, 12))
        self._checkbox(beh, "Auto-answer with AI when grabbed text is a question", self.var_auto_answer).pack(anchor="w")
        self._checkbox(beh, "Auto-copy AI answer to clipboard", self.var_copy_answer).pack(anchor="w", pady=(4, 0))

        # System Prompt
        sp_hdr = tk.Frame(tab, bg=pal["bg_app"])
        sp_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(sp_hdr, text="System Prompt", bg=pal["bg_app"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self.app._btn(sp_hdr, "Reset Default", self._reset_system_prompt, ghost=True, small=True).pack(side="right")

        self.sys_prompt_text = tk.Text(
            tab,
            height=4,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            font=(UI_FONT, 9),
            wrap="word",
            padx=10,
            pady=8,
            highlightbackground=pal["border"],
            highlightthickness=1,
        )
        self.sys_prompt_text.pack(fill="both", expand=True)
        self.sys_prompt_text.insert("1.0", str(self.app.store.settings.get("ai_system_prompt") or DEFAULT_AI_SYSTEM_PROMPT))

        tk.Label(
            tab,
            text="API key is stored locally in data/store.json only (excluded from git). Supports any OpenAI-compatible API.",
            bg=pal["bg_app"],
            fg=pal["fg_muted"],
            font=(UI_FONT, 8),
        ).pack(anchor="w", pady=(6, 0))

    def _build_general_tab(self, parent: tk.Frame) -> None:
        pal = self.pal
        tab = tk.Frame(parent, bg=pal["bg_app"])
        self._tabs["general"] = tab

        card = tk.Frame(tab, bg=pal["bg_surface"], padx=16, pady=16, highlightbackground=pal["border"], highlightthickness=1)
        card.pack(fill="x", pady=(0, 14))

        r1 = tk.Frame(card, bg=pal["bg_surface"])
        r1.pack(fill="x", pady=(0, 12))
        tk.Label(r1, text="OCR Language", width=16, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        ttk.Combobox(r1, textvariable=self.var_ocr_lang, values=self._lang_values, state="readonly", width=18).pack(side="left")

        r2 = tk.Frame(card, bg=pal["bg_surface"])
        r2.pack(fill="x", pady=(0, 12))
        tk.Label(r2, text="Appearance", width=16, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        for val, lbl in [("light", "☀ Light"), ("dark", "☾ Dark")]:
            tk.Radiobutton(
                r2,
                text=lbl,
                variable=self.var_theme,
                value=val,
                bg=pal["bg_surface"],
                fg=pal["fg_primary"],
                selectcolor=pal["bg_subtle"],
                activebackground=pal["bg_surface"],
                font=(UI_FONT, 9),
                cursor="hand2",
            ).pack(side="left", padx=(0, 14))

        self._checkbox(card, "Auto-copy grabbed text to clipboard after OCR", self.var_auto_copy).pack(anchor="w")

        # Shortcuts card
        sc = tk.Frame(tab, bg=pal["bg_surface"], padx=16, pady=14, highlightbackground=pal["border"], highlightthickness=1)
        sc.pack(fill="x")
        hdr = tk.Frame(sc, bg=pal["bg_surface"])
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(hdr, text="Keyboard Shortcuts", bg=pal["bg_surface"], fg=pal["fg_primary"], font=(UI_FONT, 10, "bold")).pack(side="left")
        self.app._btn(hdr, "⌘ Install Windows Shortcut", self.app.install_windows_shortcut, outline=True, small=True).pack(side="right")

        shortcuts = [
            ("Ctrl + Alt + G", "Global Grab Screen (works from any app / tray)"),
            ("Ctrl + Alt + F", "Global Grab Frame (floating Live Watch frame)"),
            ("Ctrl + N / Ctrl + G", "Grab Screen when app is focused"),
            ("Ctrl + Shift + A", "Ask AI to answer / explain current text"),
            ("Ctrl + P", "Toggle Source Image Preview pane"),
            ("Ctrl + V", "Paste image from clipboard & run OCR"),
            ("Ctrl + ,", "Open Settings"),
        ]
        for keys, desc in shortcuts:
            row = tk.Frame(sc, bg=pal["bg_surface"])
            row.pack(fill="x", pady=2)
            tk.Label(row, text=keys, width=20, anchor="w", bg=pal["bg_subtle"], fg=pal["fg_primary"], font=(MONO_FONT, 8, "bold"), padx=6, pady=2).pack(side="left")
            tk.Label(row, text=desc, anchor="w", bg=pal["bg_surface"], fg=pal["fg_secondary"], font=(UI_FONT, 8), padx=10).pack(side="left")

    def _switch_tab(self, key: str) -> None:
        pal = self.pal
        for k, frame in self._tabs.items():
            if k == key:
                frame.pack(fill="both", expand=True)
                self._tab_buttons[k].config(bg=pal["bg_surface"], fg=pal["accent"])
            else:
                frame.pack_forget()
                self._tab_buttons[k].config(bg=pal["bg_subtle"], fg=pal["fg_secondary"])

    def _on_provider_select(self, _e: Any = None) -> None:
        name = self.var_provider.get()
        preset = next((p for p in AI_PROVIDER_PRESETS if p["name"] == name), None)
        if not preset or name == "Custom":
            return
        self.var_base_url.set(preset["base_url"])
        self.var_model.set(preset["default_model"])
        if not preset["requires_key"]:
            self.var_ai_enabled.set(True)

    def _on_key_typed(self, _e: Any = None) -> None:
        if self.var_api_key.get().strip() and not self.var_ai_enabled.get():
            self.var_ai_enabled.set(True)

    def _toggle_key_visibility(self) -> None:
        self._show_key = not self._show_key
        self.key_entry.config(show="" if self._show_key else "•")
        self.toggle_key_btn.config(text="Hide" if self._show_key else "Show")

    def _reset_system_prompt(self) -> None:
        self.sys_prompt_text.delete("1.0", "end")
        self.sys_prompt_text.insert("1.0", DEFAULT_AI_SYSTEM_PROMPT)

    def _collect_draft_settings(self) -> dict[str, Any]:
        try:
            temp = max(0.0, min(2.0, float(self.var_temperature.get().strip())))
        except ValueError:
            temp = 0.2
        return {
            "theme": self.var_theme.get(),
            "auto_copy": self.var_auto_copy.get(),
            "ocr_language": self.var_ocr_lang.get(),
            "ai_enabled": self.var_ai_enabled.get(),
            "ai_base_url": self.var_base_url.get().strip(),
            "ai_api_key": self.var_api_key.get().strip(),
            "ai_model": self.var_model.get().strip(),
            "ai_auto_answer": self.var_auto_answer.get(),
            "ai_copy_answer": self.var_copy_answer.get(),
            "ai_temperature": temp,
            "ai_system_prompt": self.sys_prompt_text.get("1.0", "end-1c").strip() or DEFAULT_AI_SYSTEM_PROMPT,
        }

    def _test_connection_async(self) -> None:
        draft = self._collect_draft_settings()
        self.test_status.config(text="Testing connection...", fg=self.pal["fg_muted"])
        self.test_btn.config(state="disabled")

        def worker() -> None:
            ok, msg = test_ai_connection(draft)
            self.app.after(0, lambda: self._on_test_done(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, ok: bool, msg: str) -> None:
        if not self.winfo_exists():
            return
        self.test_btn.config(state="normal")
        if ok:
            self.test_status.config(text=f"✓ {msg}", fg=self.pal["success"])
            if not self.var_ai_enabled.get():
                self.var_ai_enabled.set(True)
        else:
            self.test_status.config(text=f"✕ {msg[:80]}", fg=self.pal["danger"])

    def _fetch_models_async(self) -> None:
        base_url = self.var_base_url.get().strip()
        api_key = self.var_api_key.get().strip()
        if not base_url:
            self.test_status.config(text="Enter Base API URL first.", fg=self.pal["danger"])
            return
        self.test_status.config(text="Fetching models...", fg=self.pal["fg_muted"])
        self.fetch_btn.config(state="disabled")

        def worker() -> None:
            try:
                models = fetch_ai_models(base_url, api_key)
                self.app.after(0, lambda: self._on_models_fetched(models, None))
            except Exception as exc:
                self.app.after(0, lambda err=str(exc): self._on_models_fetched([], err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_models_fetched(self, models: list[str], error: str | None) -> None:
        if not self.winfo_exists():
            return
        self.fetch_btn.config(state="normal")
        if error:
            self.test_status.config(text=f"✕ {error[:80]}", fg=self.pal["danger"])
            return
        if not models:
            self.test_status.config(text="No models returned by endpoint.", fg=self.pal["fg_muted"])
            return
        self.model_combo["values"] = models
        if not self.var_model.get().strip():
            self.var_model.set(models[0])
        self.test_status.config(text=f"✓ Loaded {len(models)} models.", fg=self.pal["success"])

    def _save(self) -> None:
        draft = self._collect_draft_settings()
        # Automatically enable AI if user provided a key or local URL with model and left enabled off? No—respect checkbox,
        # except validate if enabled without key on remote URL.
        if draft["ai_enabled"]:
            if not draft["ai_base_url"] or not draft["ai_model"]:
                messagebox.showwarning("AI Settings", "Please enter both Base API URL and Model.", parent=self)
                return
            if not draft["ai_api_key"] and not is_local_base_url(draft["ai_base_url"]):
                messagebox.showwarning("AI Settings", "Please enter your API Key (or use a local Base API URL like Ollama).", parent=self)
                return

        self.app.apply_settings(draft)
        self.destroy()


class TextGrabberApp(tk.Tk):
    """Minimalist, powerful local Windows OCR & optional AI assistant desktop app."""

    def __init__(self) -> None:
        super().__init__()
        self.store = LocalStore()
        self.languages = list_ocr_languages()

        self.title("Text Grabber")
        self.geometry("1120x690")
        self.minsize(820, 520)
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(ICON_PATH)
            except tk.TclError:
                pass

        # Runtime state (persists cleanly across theme switches)
        self.current_image: Image.Image | None = None
        self.current_source_name: str = ""
        self.current_ocr_data: dict[str, Any] | None = None
        self.pdf_doc: PdfDocument | None = None
        self.pdf_page_index: int = 0
        self.table_data: list[list[str]] = []
        self._last_ai_answer: str = ""
        self._last_ai_model: str = ""
        self._ai_busy: bool = False
        self._ai_request_seq: int = 0

        self._preview_visible = False
        self._ai_panel_visible = False
        self._tools_visible = False
        self._silent_mode = False
        self._active_view = "editor"
        self._was_visible_before_grab = True
        self._watch_seen_lines: set[str] = set()
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._preview_scale: float = 1.0
        self._preview_offset: tuple[int, int] = (0, 0)
        self._drag_start: tuple[int, int] | None = None
        self._drag_rect: int | None = None
        self._grab_frame: GrabFrameWindow | None = None
        self._hotkey_stop = threading.Event()
        self._hotkey_summary = "Ctrl+Alt+G Grab  •  Ctrl+Alt+F Frame"

        # Persistent Tkinter variables
        lang_values = [l["tag"] for l in self.languages] or ["en-US"]
        saved_lang = str(self.store.settings.get("ocr_language") or "")
        self.lang_var = tk.StringVar(value=saved_lang if saved_lang in lang_values else lang_values[0])
        self.mode_var = tk.StringVar(value="Standard")
        self.auto_copy_var = tk.BooleanVar(value=bool(self.store.settings.get("auto_copy", True)))
        self.opt_invert = tk.BooleanVar(value=False)
        self.opt_contrast = tk.BooleanVar(value=False)
        self.opt_trim = tk.BooleanVar(value=True)
        self.opt_no_blank = tk.BooleanVar(value=False)
        self.opt_unwrap = tk.BooleanVar(value=False)
        self.opt_ascii = tk.BooleanVar(value=False)
        self.regex_var = tk.BooleanVar(value=False)
        self.preset_var = tk.StringVar()
        self.history_filter_var = tk.StringVar()
        self.status_var = tk.StringVar(value=f"Ready  •  {self._hotkey_summary}")

        self._root_container: tk.Frame | None = None
        self._mode_buttons: dict[str, tk.Button] = {}
        self._nav_buttons: dict[str, tk.Button] = {}
        self.views: dict[str, tk.Frame] = {}

        self._build_ui()
        self._refresh_history_and_snippets()
        self._refresh_presets_combo()
        self._start_global_hotkey_listener()

        self.bind("<Control-v>", lambda _e: self._on_ctrl_v())
        self.bind("<Control-n>", lambda _e: self.start_fullscreen_grab())
        self.bind("<Control-g>", lambda _e: self.start_fullscreen_grab())
        self.bind("<Control-p>", lambda _e: self._toggle_preview())
        self.bind("<Control-Shift-A>", lambda _e: self.ask_ai_for_editor())
        self.bind("<Control-Shift-a>", lambda _e: self.ask_ai_for_editor())
        self.bind("<Control-comma>", lambda _e: self.open_settings())

        self.tray = WinTrayIcon(
            icon_path=ICON_PATH,
            tooltip="Text Grabber — Local OCR & AI",
            on_open=lambda: self.after(0, self._restore_from_tray),
            on_grab=lambda: self.after(0, self.start_fullscreen_grab),
            on_frame=lambda: self.after(0, self.open_grab_frame),
            on_toggle_silent=lambda: self.after(0, self._toggle_silent_mode),
            is_silent=lambda: self._silent_mode,
            on_exit=lambda: self.after(0, self._quit_app),
        )
        self.tray.start()
        self.protocol("WM_DELETE_WINDOW", self._minimize_to_tray)

    @property
    def theme_name(self) -> str:
        t = str(self.store.settings.get("theme", "light"))
        return t if t in THEMES else "light"

    @property
    def is_dark(self) -> bool:
        return self.theme_name == "dark"

    @property
    def pal(self) -> dict[str, str]:
        return THEMES[self.theme_name]

    def _configure_styles(self) -> None:
        pal = self.pal
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            fieldbackground=pal["bg_input"],
            background=pal["bg_subtle"],
            foreground=pal["fg_primary"],
            bordercolor=pal["border"],
            lightcolor=pal["border"],
            darkcolor=pal["border"],
            arrowcolor=pal["fg_secondary"],
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", pal["bg_input"])],
            foreground=[("readonly", pal["fg_primary"])],
        )
        style.configure(
            "Treeview",
            background=pal["bg_surface"],
            foreground=pal["fg_primary"],
            fieldbackground=pal["bg_surface"],
            rowheight=28,
            borderwidth=0,
            font=(UI_FONT, 9),
        )
        style.configure(
            "Treeview.Heading",
            background=pal["bg_subtle"],
            foreground=pal["fg_secondary"],
            borderwidth=0,
            font=(UI_FONT, 8, "bold"),
        )
        style.map("Treeview", background=[("selected", pal["accent_soft"])], foreground=[("selected", pal["accent"])])

    def _build_ui(self) -> None:
        # Preserve live text when rebuilding UI for theme changes
        saved_editor = self.get_editor_text() if hasattr(self, "editor") and self.editor.winfo_exists() else ""
        saved_find = self.find_entry.get() if hasattr(self, "find_entry") and self.find_entry.winfo_exists() else ""
        saved_rep = self.replace_entry.get() if hasattr(self, "replace_entry") and self.replace_entry.winfo_exists() else ""

        if self._root_container is not None:
            self._root_container.destroy()

        pal = self.pal
        self.configure(bg=pal["bg_app"])
        apply_windows_titlebar(self, dark=self.is_dark)
        self._configure_styles()

        self._mode_buttons = {}
        self._nav_buttons = {}
        self.views = {}

        root = tk.Frame(self, bg=pal["bg_app"])
        root.pack(fill="both", expand=True)
        self._root_container = root

        # 1. Slim Single-Row Command Bar
        topbar = tk.Frame(root, bg=pal["bg_surface"], padx=14, pady=9)
        topbar.pack(fill="x")

        # Left: Primary capture controls
        self._btn(topbar, "⌖  Grab", self.start_fullscreen_grab, accent=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(topbar, "⛶ Frame", self.open_grab_frame, outline=True, small=True).pack(side="left", padx=(0, 5))
        self._btn(topbar, "◫ Open", self.open_file_dialog, outline=True, small=True).pack(side="left", padx=(0, 5))
        self._btn(topbar, "⎘ Paste", self.paste_clipboard_image, outline=True, small=True).pack(side="left")

        tk.Frame(topbar, width=1, bg=pal["border"]).pack(side="left", fill="y", padx=12, pady=2)

        # Center: Compact Capture Mode Pill
        seg = tk.Frame(topbar, bg=pal["bg_subtle"], padx=3, pady=3)
        seg.pack(side="left")
        for label, val in [("Text", "Standard"), ("1-Line", "Single Line"), ("Table", "Table"), ("Words", "Words")]:
            b = tk.Button(
                seg,
                text=label,
                command=lambda v=val: self._set_mode(v),
                relief="flat",
                bd=0,
                padx=9,
                pady=3,
                font=(UI_FONT, 8, "bold"),
                cursor="hand2",
            )
            b.pack(side="left")
            self._mode_buttons[val] = b
        self._set_mode(self.mode_var.get())

        # Right: Utility & AI icons
        self._btn(topbar, "⚙", self.open_settings, ghost=True, small=True).pack(side="right")
        theme_icon = "☀" if self.is_dark else "☾"
        self._btn(topbar, theme_icon, self._toggle_theme, ghost=True, small=True).pack(side="right", padx=(0, 2))
        self.silent_btn = self._btn(
            topbar,
            "● Silent" if self._silent_mode else "◔ Silent",
            self._toggle_silent_mode,
            ghost=True,
            small=True,
        )
        self.silent_btn.pack(side="right", padx=(0, 2))
        self.toggle_preview_btn = self._btn(topbar, "◧ Preview", self._toggle_preview, ghost=True, small=True)
        self.toggle_preview_btn.pack(side="right", padx=(0, 4))
        self.ai_toggle_btn = self._btn(topbar, "✦ AI", self._toggle_ai_panel, ai=True, small=True)
        self.ai_toggle_btn.pack(side="right", padx=(0, 6))

        tk.Frame(root, height=1, bg=pal["border"]).pack(fill="x")

        # 2. Main Flexible Paned Workspace
        self.paned = tk.PanedWindow(
            root,
            orient="horizontal",
            bg=pal["bg_app"],
            sashwidth=6,
            sashrelief="flat",
            bd=0,
        )
        self.paned.pack(fill="both", expand=True)

        # Pane A: Collapsible Source Preview
        self.left_frame = tk.Frame(self.paned, bg=pal["bg_surface"])
        self._build_preview_pane()

        # Pane B: Core Workspace (Editor / Table / History)
        self.center_frame = tk.Frame(self.paned, bg=pal["bg_surface"])
        self._build_center_pane()
        self.paned.add(self.center_frame, minsize=460)

        # Pane C: Collapsible AI Assistant Panel
        self.ai_frame = tk.Frame(self.paned, bg=pal["bg_surface"])
        self._build_ai_pane()

        if self._preview_visible:
            self.paned.add(self.left_frame, before=self.center_frame, width=340, minsize=240)
        if self._ai_panel_visible:
            self.paned.add(self.ai_frame, after=self.center_frame, width=370, minsize=280)

        # 3. Ultra-Thin Footer Status Bar
        tk.Frame(root, height=1, bg=pal["border"]).pack(fill="x")
        footer = tk.Frame(root, bg=pal["bg_app"], padx=14, pady=5)
        footer.pack(fill="x", side="bottom")
        tk.Label(footer, textvariable=self.status_var, bg=pal["bg_app"], fg=pal["fg_muted"], anchor="w", font=(UI_FONT, 8)).pack(side="left")

        self.ai_badge_label = tk.Label(footer, text="", bg=pal["bg_app"], fg=pal["fg_muted"], font=(UI_FONT, 8), cursor="hand2")
        self.ai_badge_label.pack(side="right")
        self.ai_badge_label.bind("<Button-1>", lambda _e: self.open_settings("ai"))

        self.lang_badge_label = tk.Label(footer, text="", bg=pal["bg_app"], fg=pal["fg_muted"], font=(UI_FONT, 8), cursor="hand2")
        self.lang_badge_label.pack(side="right", padx=(0, 12))
        self.lang_badge_label.bind("<Button-1>", lambda _e: self.open_settings("general"))

        # Restore live state
        if self._tools_visible:
            self.tools_drawer.pack(fill="x", before=self.editor_wrap, padx=14, pady=(0, 8))
        if saved_editor:
            self._set_editor_text(saved_editor)
        if saved_find:
            self.find_entry.insert(0, saved_find)
        if saved_rep:
            self.replace_entry.insert(0, saved_rep)
        if self.table_data:
            self._load_table(self.table_data)
        if self.current_image is not None:
            self.source_label.config(text=f"{self.current_source_name} · {self.current_image.width}×{self.current_image.height}")
            self.after(30, self._render_preview)
        if self.pdf_doc is not None:
            self.pdf_page_label.config(text=f"{self.pdf_page_index + 1} / {self.pdf_doc.page_count}")
            self.pdf_bar.pack(fill="x", side="bottom")

        self._switch_view(self._active_view)
        self._refresh_ai_indicators()
        self._refresh_ai_view()
        self._refresh_history_and_snippets()
        self._refresh_presets_combo()

    def _build_preview_pane(self) -> None:
        pal = self.pal
        hdr = tk.Frame(self.left_frame, bg=pal["bg_surface"], padx=12, pady=8)
        hdr.pack(fill="x")
        self.source_label = tk.Label(hdr, text="Source Preview", bg=pal["bg_surface"], fg=pal["fg_primary"], font=(UI_FONT, 9, "bold"))
        self.source_label.pack(side="left")
        self._btn(hdr, "✕", self._toggle_preview, ghost=True, small=True).pack(side="right")
        self._btn(hdr, "↻ Re-OCR", self.re_ocr_current, outline=True, small=True).pack(side="right", padx=(0, 4))

        enh = tk.Frame(self.left_frame, bg=pal["bg_subtle"], padx=12, pady=5)
        enh.pack(fill="x")
        for text, var in [("Invert", self.opt_invert), ("High Contrast", self.opt_contrast)]:
            tk.Checkbutton(
                enh,
                text=text,
                variable=var,
                command=self._render_preview,
                bg=pal["bg_subtle"],
                fg=pal["fg_secondary"],
                selectcolor=pal["bg_input"],
                activebackground=pal["bg_subtle"],
                font=(UI_FONT, 8),
                cursor="hand2",
            ).pack(side="left", padx=(0, 10))

        tk.Frame(self.left_frame, height=1, bg=pal["border"]).pack(fill="x")

        self.preview_canvas = tk.Canvas(self.left_frame, bg=pal["bg_app"], highlightthickness=0, cursor="crosshair")
        self.preview_canvas.pack(fill="both", expand=True, padx=10, pady=10)
        self.preview_canvas.bind("<Configure>", lambda _e: self._render_preview())
        self.preview_canvas.bind("<ButtonPress-1>", self._preview_press)
        self.preview_canvas.bind("<B1-Motion>", self._preview_drag)
        self.preview_canvas.bind("<ButtonRelease-1>", self._preview_release)

        self.pdf_bar = tk.Frame(self.left_frame, bg=pal["bg_subtle"], padx=12, pady=8)
        self._btn(self.pdf_bar, "◀", lambda: self._pdf_step(-1), outline=True, small=True).pack(side="left")
        self.pdf_page_label = tk.Label(self.pdf_bar, text="1 / 1", bg=pal["bg_subtle"], fg=pal["fg_primary"], font=(UI_FONT, 8, "bold"))
        self.pdf_page_label.pack(side="left", padx=10)
        self._btn(self.pdf_bar, "▶", lambda: self._pdf_step(1), outline=True, small=True).pack(side="left")
        self._btn(self.pdf_bar, "OCR All", self.ocr_all_pdf_pages, accent=True, small=True).pack(side="right")

    def _build_center_pane(self) -> None:
        pal = self.pal
        nav_bar = tk.Frame(self.center_frame, bg=pal["bg_surface"], padx=14, pady=7)
        nav_bar.pack(fill="x")

        for key, label in [("editor", "Editor"), ("table", "Table"), ("history", "History")]:
            btn = tk.Button(
                nav_bar,
                text=label,
                command=lambda k=key: self._switch_view(k),
                relief="flat",
                bd=0,
                padx=11,
                pady=4,
                font=(UI_FONT, 9, "bold"),
                cursor="hand2",
            )
            btn.pack(side="left", padx=(0, 4))
            self._nav_buttons[key] = btn

        self.counts_label = tk.Label(nav_bar, text="0 words · 0 chars", bg=pal["bg_surface"], fg=pal["fg_muted"], font=(UI_FONT, 8))
        self.counts_label.pack(side="right")

        tk.Frame(self.center_frame, height=1, bg=pal["border"]).pack(fill="x")

        self.view_container = tk.Frame(self.center_frame, bg=pal["bg_surface"])
        self.view_container.pack(fill="both", expand=True)

        self._build_editor_tab()
        self._build_table_tab()
        self._build_history_tab()

    def _build_editor_tab(self) -> None:
        pal = self.pal
        tab = tk.Frame(self.view_container, bg=pal["bg_surface"])
        self.views["editor"] = tab

        bar = tk.Frame(tab, bg=pal["bg_surface"], padx=14, pady=8)
        bar.pack(fill="x")

        self._btn(bar, "⎘ Copy", self.copy_editor_to_clipboard, accent=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "✦ Ask AI", self.ask_ai_for_editor, ai=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "Tools ▾", self._toggle_tools_drawer, outline=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "SQL IN", self.format_editor_sql_in, ghost=True, small=True).pack(side="left", padx=(0, 2))
        self._btn(bar, "→ Table", self.parse_editor_to_table, ghost=True, small=True).pack(side="left")

        self._btn(bar, "Clear", lambda: self._set_editor_text(""), ghost=True, small=True).pack(side="right")
        self._btn(bar, "Save", self.save_editor_txt, ghost=True, small=True).pack(side="right", padx=(0, 2))
        self._btn(bar, "+ Snippet", self.save_editor_as_snippet, ghost=True, small=True).pack(side="right", padx=(0, 2))

        # Contextual Smart Strip (Question, URL, Email, Phone, JSON)
        self.smart_bar = tk.Frame(tab, bg=pal["ai_soft"], padx=14, pady=6)

        # Collapsible Cleanup & Transform Drawer
        self.tools_drawer = tk.Frame(tab, bg=pal["bg_subtle"], padx=12, pady=10, highlightbackground=pal["border"], highlightthickness=1)

        r_pre = tk.Frame(self.tools_drawer, bg=pal["bg_subtle"])
        r_pre.pack(fill="x", pady=(0, 7))
        tk.Label(r_pre, text="Preset", bg=pal["bg_subtle"], fg=pal["fg_secondary"], font=(UI_FONT, 8, "bold")).pack(side="left")
        self.preset_combo = ttk.Combobox(r_pre, textvariable=self.preset_var, state="readonly", width=20)
        self.preset_combo.pack(side="left", padx=8)
        self._btn(r_pre, "Apply", self._apply_selected_preset, accent=True, small=True).pack(side="left", padx=(0, 4))
        self._btn(r_pre, "+ Save", self._save_current_preset, outline=True, small=True).pack(side="left", padx=(0, 10))
        for lbl, fn in [
            ("1-Line", lambda: self._set_editor_text(clean_text(self.get_editor_text(), CleanupOptions(single_line=True)))),
            ("Unwrap", lambda: self._set_editor_text(clean_text(self.get_editor_text(), CleanupOptions(unwrap_paragraphs=True)))),
            ("Dedup", lambda: self._set_editor_text(deduplicate_lines(self.get_editor_text()))),
            ("Sort", lambda: self._set_editor_text(sort_lines(self.get_editor_text()))),
            ("UPPER", lambda: self._set_editor_text(transform_case(self.get_editor_text(), "upper"))),
            ("lower", lambda: self._set_editor_text(transform_case(self.get_editor_text(), "lower"))),
        ]:
            self._btn(r_pre, lbl, fn, outline=True, small=True).pack(side="left", padx=(0, 4))

        r_opt = tk.Frame(self.tools_drawer, bg=pal["bg_subtle"])
        r_opt.pack(fill="x", pady=(0, 7))
        for label, var in [
            ("Trim", self.opt_trim),
            ("No Blank", self.opt_no_blank),
            ("Unwrap", self.opt_unwrap),
            ("ASCII Only", self.opt_ascii),
        ]:
            tk.Checkbutton(
                r_opt,
                text=label,
                variable=var,
                bg=pal["bg_subtle"],
                fg=pal["fg_primary"],
                selectcolor=pal["bg_input"],
                activebackground=pal["bg_subtle"],
                font=(UI_FONT, 8),
            ).pack(side="left", padx=(0, 8))
        self._btn(r_opt, "Apply Cleanup", self.apply_cleanup_now, outline=True, small=True).pack(side="right")

        r_find = tk.Frame(self.tools_drawer, bg=pal["bg_subtle"])
        r_find.pack(fill="x")
        tk.Label(r_find, text="Find", bg=pal["bg_subtle"], fg=pal["fg_secondary"], font=(UI_FONT, 8, "bold")).pack(side="left")
        self.find_entry = tk.Entry(
            r_find,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            width=18,
            highlightbackground=pal["border"],
            highlightthickness=1,
            font=(UI_FONT, 8),
        )
        self.find_entry.pack(side="left", padx=6, ipady=3)
        tk.Label(r_find, text="Replace", bg=pal["bg_subtle"], fg=pal["fg_secondary"], font=(UI_FONT, 8, "bold")).pack(side="left")
        self.replace_entry = tk.Entry(
            r_find,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            width=18,
            highlightbackground=pal["border"],
            highlightthickness=1,
            font=(UI_FONT, 8),
        )
        self.replace_entry.pack(side="left", padx=6, ipady=3)
        tk.Checkbutton(
            r_find,
            text="Regex",
            variable=self.regex_var,
            bg=pal["bg_subtle"],
            fg=pal["fg_secondary"],
            selectcolor=pal["bg_input"],
            activebackground=pal["bg_subtle"],
            font=(UI_FONT, 8),
        ).pack(side="left", padx=4)
        self._btn(r_find, "Replace All", self._run_find_replace, outline=True, small=True).pack(side="left", padx=4)

        self.editor_wrap = tk.Frame(tab, bg=pal["bg_surface"])
        self.editor_wrap.pack(fill="both", expand=True)

        tk.Frame(self.editor_wrap, height=1, bg=pal["border"]).pack(fill="x")

        self.editor = tk.Text(
            self.editor_wrap,
            bg=pal["bg_surface"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            selectbackground=pal["accent_soft"],
            selectforeground=pal["fg_primary"],
            font=(MONO_FONT, 11),
            wrap="word",
            relief="flat",
            padx=20,
            pady=16,
            undo=True,
            spacing1=2,
            spacing3=2,
        )
        scroll = tk.Scrollbar(self.editor_wrap, command=self.editor.yview, bg=pal["bg_surface"], troughcolor=pal["bg_app"], relief="flat")
        self.editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.editor.pack(fill="both", expand=True)
        self.editor.bind("<KeyRelease>", lambda _e: self._on_editor_change())

    def _build_table_tab(self) -> None:
        pal = self.pal
        tab = tk.Frame(self.view_container, bg=pal["bg_surface"])
        self.views["table"] = tab

        bar = tk.Frame(tab, bg=pal["bg_surface"], padx=14, pady=8)
        bar.pack(fill="x")
        self._btn(bar, "⎘ Copy TSV", self.copy_table_tsv, accent=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "Parse OCR", self.parse_last_ocr_as_table, outline=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "+ Row", self._table_add_row, ghost=True, small=True).pack(side="left", padx=(0, 2))
        self._btn(bar, "+ Col", self._table_add_col, ghost=True, small=True).pack(side="left", padx=(0, 2))
        self._btn(bar, "Del Row", self._table_del_row, ghost=True, small=True).pack(side="left")
        self._btn(bar, "Export CSV", self.export_table_csv, outline=True, small=True).pack(side="right")

        export_bar = tk.Frame(tab, bg=pal["bg_subtle"], padx=14, pady=6)
        export_bar.pack(fill="x")
        tk.Label(export_bar, text="Export:", bg=pal["bg_subtle"], fg=pal["fg_muted"], font=(UI_FONT, 8, "bold")).pack(side="left", padx=(0, 6))
        for lbl, fn in [
            ("SQL CTE", self.copy_table_sql),
            ("DDL", self.copy_table_ddl),
            ("Pandas", self.copy_table_pandas),
            ("Polars", self.copy_table_polars),
            ("JSON", self.copy_table_json),
            ("Markdown", self.copy_table_markdown),
        ]:
            self._btn(export_bar, lbl, fn, outline=True, small=True).pack(side="left", padx=(0, 5))

        tk.Frame(tab, height=1, bg=pal["border"]).pack(fill="x")

        tree_wrap = tk.Frame(tab, bg=pal["bg_surface"], padx=12, pady=12)
        tree_wrap.pack(fill="both", expand=True)
        self.table_tree = ttk.Treeview(tree_wrap, show="headings")
        yscroll = tk.Scrollbar(tree_wrap, orient="vertical", command=self.table_tree.yview)
        xscroll = tk.Scrollbar(tree_wrap, orient="horizontal", command=self.table_tree.xview)
        self.table_tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        yscroll.pack(side="right", fill="y")
        xscroll.pack(side="bottom", fill="x")
        self.table_tree.pack(fill="both", expand=True)
        self.table_tree.bind("<Double-1>", self._on_table_double_click)

    def _build_history_tab(self) -> None:
        pal = self.pal
        tab = tk.Frame(self.view_container, bg=pal["bg_surface"])
        self.views["history"] = tab

        search_bar = tk.Frame(tab, bg=pal["bg_surface"], padx=14, pady=8)
        search_bar.pack(fill="x")
        tk.Label(search_bar, text="Filter:", bg=pal["bg_surface"], fg=pal["fg_muted"], font=(UI_FONT, 8, "bold")).pack(side="left", padx=(0, 6))
        filter_entry = tk.Entry(
            search_bar,
            textvariable=self.history_filter_var,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            font=(UI_FONT, 9),
            highlightbackground=pal["border"],
            highlightthickness=1,
        )
        filter_entry.pack(side="left", fill="x", expand=True, ipady=3)
        filter_entry.bind("<KeyRelease>", lambda _e: self._refresh_history_and_snippets())

        h_hdr = tk.Frame(tab, bg=pal["bg_surface"], padx=14, pady=4)
        h_hdr.pack(fill="x")
        tk.Label(h_hdr, text="Recent Grabs", bg=pal["bg_surface"], fg=pal["fg_primary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self._btn(h_hdr, "Clear", self._clear_history, ghost=True, small=True).pack(side="right")

        self.history_list = tk.Listbox(
            tab,
            bg=pal["bg_app"],
            fg=pal["fg_primary"],
            selectbackground=pal["accent_soft"],
            selectforeground=pal["accent"],
            relief="flat",
            height=9,
            font=(UI_FONT, 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=pal["border"],
        )
        self.history_list.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.history_list.bind("<<ListboxSelect>>", self._on_history_select)
        self.history_list.bind("<Double-1>", self._on_history_double_click)

        s_hdr = tk.Frame(tab, bg=pal["bg_surface"], padx=14, pady=4)
        s_hdr.pack(fill="x")
        tk.Label(s_hdr, text="Snippets", bg=pal["bg_surface"], fg=pal["fg_primary"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self._btn(s_hdr, "Delete", self._delete_snippet, ghost=True, small=True).pack(side="right")
        self._btn(s_hdr, "+ New", self.save_editor_as_snippet, outline=True, small=True).pack(side="right", padx=(0, 6))

        self.snippet_list = tk.Listbox(
            tab,
            bg=pal["bg_app"],
            fg=pal["fg_primary"],
            selectbackground=pal["accent_soft"],
            selectforeground=pal["accent"],
            relief="flat",
            height=7,
            font=(UI_FONT, 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=pal["border"],
        )
        self.snippet_list.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.snippet_list.bind("<<ListboxSelect>>", self._on_snippet_select)
        self.snippet_list.bind("<Double-1>", self._on_snippet_double_click)

    def _build_ai_pane(self) -> None:
        pal = self.pal

        hdr = tk.Frame(self.ai_frame, bg=pal["bg_surface"], padx=12, pady=8)
        hdr.pack(fill="x")
        tk.Label(hdr, text="✦ AI Assistant", bg=pal["bg_surface"], fg=pal["ai"], font=(UI_FONT, 9, "bold")).pack(side="left")
        self.ai_model_chip = tk.Label(hdr, text="", bg=pal["ai_soft"], fg=pal["ai"], font=(UI_FONT, 7, "bold"), padx=6, pady=2)
        self.ai_model_chip.pack(side="left", padx=8)
        self._btn(hdr, "✕", self._toggle_ai_panel, ghost=True, small=True).pack(side="right")
        self._btn(hdr, "⚙", lambda: self.open_settings("ai"), ghost=True, small=True).pack(side="right", padx=(0, 2))

        tk.Frame(self.ai_frame, height=1, bg=pal["border"]).pack(fill="x")

        # Quick action chips
        quick = tk.Frame(self.ai_frame, bg=pal["bg_subtle"], padx=10, pady=6)
        quick.pack(fill="x")
        for lbl, instr in [
            ("Answer", ""),
            ("Explain", "Explain this clearly and concisely."),
            ("Summarize", "Summarize the key points concisely."),
            ("Translate", "Translate naturally between Indonesian and English."),
        ]:
            self._btn(quick, lbl, lambda ins=instr: self.ask_ai_for_editor(ins), outline=True, small=True).pack(side="left", padx=(0, 4))

        # Unconfigured prompt banner (shown when API not configured)
        self.ai_setup_banner = tk.Frame(self.ai_frame, bg=pal["ai_soft"], padx=14, pady=12)
        tk.Label(
            self.ai_setup_banner,
            text="Configure your AI Base API URL & API Key to automatically answer grabbed questions.",
            bg=pal["ai_soft"],
            fg=pal["fg_primary"],
            font=(UI_FONT, 8),
            wraplength=310,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        self._btn(self.ai_setup_banner, "⚙ Configure AI API", lambda: self.open_settings("ai"), ai=True, small=True).pack(anchor="w")

        # AI Response area
        resp_wrap = tk.Frame(self.ai_frame, bg=pal["bg_surface"])
        resp_wrap.pack(fill="both", expand=True)

        self.ai_output = tk.Text(
            resp_wrap,
            bg=pal["bg_surface"],
            fg=pal["fg_primary"],
            font=(UI_FONT, 10),
            wrap="word",
            relief="flat",
            padx=14,
            pady=12,
            spacing1=2,
            spacing3=3,
            state="disabled",
        )
        self.ai_output.tag_configure("h1", font=(UI_FONT, 11, "bold"), foreground=pal["fg_primary"], spacing1=6, spacing3=4)
        self.ai_output.tag_configure("h2", font=(UI_FONT, 10, "bold"), foreground=pal["ai"], spacing1=4, spacing3=2)
        self.ai_output.tag_configure("bold", font=(UI_FONT, 10, "bold"), foreground=pal["fg_primary"])
        self.ai_output.tag_configure("inline_code", font=(MONO_FONT, 9), background=pal["code_bg"], foreground=pal["ai"])
        self.ai_output.tag_configure("code_block", font=(MONO_FONT, 9), background=pal["code_bg"], foreground=pal["fg_primary"], lmargin1=8, lmargin2=8)
        self.ai_output.tag_configure("muted", foreground=pal["fg_muted"], font=(UI_FONT, 9))
        self.ai_output.tag_configure("error", foreground=pal["danger"], font=(UI_FONT, 9))

        ai_scroll = tk.Scrollbar(resp_wrap, command=self.ai_output.yview, bg=pal["bg_surface"], troughcolor=pal["bg_app"], relief="flat")
        self.ai_output.configure(yscrollcommand=ai_scroll.set)
        ai_scroll.pack(side="right", fill="y")
        self.ai_output.pack(fill="both", expand=True)

        # Response Actions Bar
        tk.Frame(self.ai_frame, height=1, bg=pal["border"]).pack(fill="x")
        act = tk.Frame(self.ai_frame, bg=pal["bg_surface"], padx=10, pady=6)
        act.pack(fill="x")
        self._btn(act, "⎘ Copy Answer", self._copy_ai_answer, outline=True, small=True).pack(side="left", padx=(0, 4))
        self._btn(act, "← Editor", self._replace_editor_with_ai, ghost=True, small=True).pack(side="left", padx=(0, 4))
        self._btn(act, "+ Append", self._append_ai_to_editor, ghost=True, small=True).pack(side="left")

        # Follow-up Prompt Input
        prompt_bar = tk.Frame(self.ai_frame, bg=pal["bg_subtle"], padx=10, pady=8)
        prompt_bar.pack(fill="x", side="bottom")
        tk.Label(prompt_bar, text="Follow-up:", bg=pal["bg_subtle"], fg=pal["fg_muted"], font=(UI_FONT, 8)).pack(side="left", padx=(0, 6))
        self.ai_prompt_entry = tk.Entry(
            prompt_bar,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["ai"],
            relief="flat",
            font=(UI_FONT, 9),
            highlightbackground=pal["border"],
            highlightcolor=pal["ai"],
            highlightthickness=1,
        )
        self.ai_prompt_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
        self.ai_prompt_entry.bind("<Return>", lambda _e: self._send_custom_ai_prompt())
        self._btn(prompt_bar, "Ask ↵", self._send_custom_ai_prompt, ai=True, small=True).pack(side="right")

    def _btn(
        self,
        parent: tk.Widget,
        text: str,
        command: Any,
        accent: bool = False,
        ai: bool = False,
        small: bool = False,
        ghost: bool = False,
        outline: bool = False,
    ) -> tk.Button:
        pal = self.pal
        if accent:
            bg, fg, hover_bg = pal["accent"], "#FFFFFF", pal["accent_hover"]
            border_color, border_w = pal["accent"], 0
        elif ai:
            bg, fg, hover_bg = pal["ai_soft"], pal["ai"], pal["bg_hover"]
            border_color, border_w = pal["border"], 1
        elif ghost:
            bg, fg, hover_bg = parent.cget("bg"), pal["fg_secondary"], pal["bg_subtle"]
            border_color, border_w = bg, 0
        elif outline:
            bg, fg, hover_bg = pal["bg_surface"], pal["fg_primary"], pal["bg_subtle"]
            border_color, border_w = pal["border"], 1
        else:
            bg, fg, hover_bg = pal["bg_subtle"], pal["fg_primary"], pal["bg_hover"]
            border_color, border_w = pal["border"], 0

        font = (UI_FONT, 8 if small else 9, "bold" if (accent or ai) else "normal")
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground="#FFFFFF" if accent else pal["fg_primary"],
            relief="flat",
            bd=0,
            highlightbackground=border_color,
            highlightthickness=border_w,
            padx=9 if small else 12,
            pady=4 if small else 6,
            font=font,
            cursor="hand2",
        )
        btn._base_bg = bg  # type: ignore[attr-defined]
        btn._hover_bg = hover_bg  # type: ignore[attr-defined]
        btn.bind("<Enter>", lambda _e, b=btn: b.config(bg=b._hover_bg))
        btn.bind("<Leave>", lambda _e, b=btn: b.config(bg=b._base_bg))
        return btn

    # --- Settings, Theme & Layout Toggles ---
    def open_settings(self, initial_tab: str = "ai") -> None:
        SettingsDialog(self, initial_tab=initial_tab)

    def apply_settings(self, updates: dict[str, Any]) -> None:
        prev_theme = self.theme_name
        self.store.update_settings(updates)
        self.auto_copy_var.set(bool(self.store.settings.get("auto_copy", True)))
        if updates.get("ocr_language"):
            self.lang_var.set(str(updates["ocr_language"]))

        if self.theme_name != prev_theme:
            self._build_ui()
        else:
            self._refresh_ai_indicators()
            self._refresh_ai_view()
            self._update_smart_actions()
        self.status_var.set("Settings saved.")

    def _toggle_theme(self) -> None:
        new_theme = "light" if self.is_dark else "dark"
        self.store.update_settings({"theme": new_theme})
        self._build_ui()
        self.status_var.set(f"Theme: {new_theme.title()}")

    def _refresh_ai_indicators(self) -> None:
        pal = self.pal
        configured = is_ai_configured(self.store.settings)
        model = str(self.store.settings.get("ai_model") or "").strip()
        if configured:
            self.ai_toggle_btn.config(text="● AI", fg=pal["ai"])
            self.ai_model_chip.config(text=model or "Ready", bg=pal["ai_soft"], fg=pal["ai"])
            auto_txt = "Auto-Q" if self.store.settings.get("ai_auto_answer", True) else "Manual"
            self.ai_badge_label.config(text=f"✦ AI: {model} ({auto_txt})", fg=pal["ai"])
        else:
            self.ai_toggle_btn.config(text="✦ AI", fg=pal["fg_secondary"])
            self.ai_model_chip.config(text="Not set", bg=pal["bg_subtle"], fg=pal["fg_muted"])
            self.ai_badge_label.config(text="✦ AI: Off (Setup)", fg=pal["fg_muted"])

        self.lang_badge_label.config(
            text=f"OCR: {self.lang_var.get()}  •  Auto-Copy: {'On' if self.auto_copy_var.get() else 'Off'}"
        )

    def _refresh_ai_view(self) -> None:
        configured = is_ai_configured(self.store.settings)
        if not configured:
            if not self.ai_setup_banner.winfo_ismapped():
                self.ai_setup_banner.pack(fill="x", before=self.ai_output.master)
        else:
            self.ai_setup_banner.pack_forget()

        if self._last_ai_answer:
            render_markdown_to_text(self.ai_output, self._last_ai_answer)
        elif not self._ai_busy:
            self.ai_output.configure(state="normal")
            self.ai_output.delete("1.0", "end")
            msg = (
                "Grab a question from your screen or click Ask AI.\n\n"
                "When auto-answer is enabled, questions & multiple-choice options are answered automatically."
                if configured
                else "Set your Base API URL, API Key, and Model in Settings (⚙) to enable AI answers."
            )
            self.ai_output.insert("1.0", msg, ("muted",))
            self.ai_output.configure(state="disabled")

    def _switch_view(self, key: str) -> None:
        self._active_view = key
        pal = self.pal
        for k, frame in self.views.items():
            if k == key:
                frame.pack(fill="both", expand=True)
                self._nav_buttons[k].config(bg=pal["accent_soft"], fg=pal["accent"])
            else:
                frame.pack_forget()
                self._nav_buttons[k].config(bg=pal["bg_surface"], fg=pal["fg_secondary"])

    def _set_mode(self, mode: str) -> None:
        self.mode_var.set(mode)
        pal = self.pal
        for val, btn in self._mode_buttons.items():
            if val == mode:
                btn.config(bg=pal["bg_surface"], fg=pal["accent"])
            else:
                btn.config(bg=pal["bg_subtle"], fg=pal["fg_secondary"])

    def _toggle_preview(self) -> None:
        if self._preview_visible:
            self.paned.forget(self.left_frame)
            self._preview_visible = False
        else:
            self.paned.add(self.left_frame, before=self.center_frame, width=340, minsize=240)
            self._preview_visible = True
            self.after(20, self._render_preview)

    def _show_ai_panel(self) -> None:
        if not self._ai_panel_visible:
            self.paned.add(self.ai_frame, after=self.center_frame, width=370, minsize=280)
            self._ai_panel_visible = True
            self._refresh_ai_view()

    def _toggle_ai_panel(self) -> None:
        if self._ai_panel_visible:
            self.paned.forget(self.ai_frame)
            self._ai_panel_visible = False
        else:
            self._show_ai_panel()

    def _toggle_tools_drawer(self) -> None:
        if self._tools_visible:
            self.tools_drawer.pack_forget()
            self._tools_visible = False
        else:
            self.tools_drawer.pack(fill="x", before=self.editor_wrap, padx=14, pady=(0, 8))
            self._tools_visible = True

    # --- AI Execution ---
    def ask_ai_for_editor(self, instruction: str = "") -> None:
        text = self.get_editor_text().strip()
        if not is_ai_configured(self.store.settings):
            self._show_ai_panel()
            self.open_settings("ai")
            return
        if not text:
            self._show_ai_panel()
            self.status_var.set("Grab or enter some text first before asking AI.")
            return
        self._show_ai_panel()
        self._run_ai_async(text, instruction=instruction, is_auto=False)

    def _send_custom_ai_prompt(self) -> None:
        prompt = self.ai_prompt_entry.get().strip()
        if not prompt:
            self.ask_ai_for_editor()
            return
        self.ai_prompt_entry.delete(0, "end")
        text = self.get_editor_text().strip()
        if not is_ai_configured(self.store.settings):
            self.open_settings("ai")
            return
        self._show_ai_panel()
        if text:
            self._run_ai_async(text, instruction=prompt, is_auto=False)
        else:
            self._run_ai_async(prompt, instruction="", is_auto=False)

    def _run_ai_async(self, text: str, instruction: str = "", is_auto: bool = False) -> None:
        settings_copy = dict(self.store.settings)
        self._ai_busy = True
        self._ai_request_seq += 1
        req_id = self._ai_request_seq
        model = str(settings_copy.get("ai_model") or "")

        self.status_var.set(f"✦ Asking AI ({model})...")
        self.ai_output.configure(state="normal")
        self.ai_output.delete("1.0", "end")
        self.ai_output.insert("1.0", f"Thinking with {model}...", ("muted",))
        self.ai_output.configure(state="disabled")

        def worker() -> None:
            try:
                res = ask_ai(text, settings_copy, user_instruction=instruction)
                self.after(0, lambda: self._on_ai_complete(req_id, res, None, is_auto))
            except Exception as exc:
                self.after(0, lambda err=str(exc): self._on_ai_complete(req_id, None, err, is_auto))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ai_complete(
        self,
        req_id: int,
        result: dict[str, Any] | None,
        error: str | None,
        is_auto: bool,
    ) -> None:
        if req_id != self._ai_request_seq:
            return
        self._ai_busy = False
        if error or result is None:
            self.ai_output.configure(state="normal")
            self.ai_output.delete("1.0", "end")
            self.ai_output.insert("1.0", f"AI Error:\n{error or 'Unknown error'}", ("error",))
            self.ai_output.configure(state="disabled")
            self.status_var.set(f"AI error: {error}")
            return

        answer = result["answer"]
        model = result.get("model") or str(self.store.settings.get("ai_model") or "")
        self._last_ai_answer = answer
        self._last_ai_model = model
        render_markdown_to_text(self.ai_output, answer)
        self.ai_model_chip.config(text=model)

        copied_note = ""
        if self.store.settings.get("ai_copy_answer", False):
            self._copy_text(answer)
            copied_note = " & copied"

        self.status_var.set(f"✦ AI answered ({model}){copied_note}.")

        # If window stayed hidden (hotkey grab / silent mode), show a compact toast with the answer preview
        window_hidden = self.state() == "withdrawn" or self._silent_mode
        if is_auto and window_hidden:
            compact = " ".join(answer.replace("**", "").split())[:220]
            self.tray.show_toast("Text Grabber • AI Answer", compact)

    def _copy_ai_answer(self) -> None:
        if self._last_ai_answer:
            self._copy_text(self._last_ai_answer)
            self.status_var.set("AI answer copied to clipboard.")

    def _replace_editor_with_ai(self) -> None:
        if self._last_ai_answer:
            self._set_editor_text(self._last_ai_answer)
            self.status_var.set("Replaced editor with AI answer.")

    def _append_ai_to_editor(self) -> None:
        if self._last_ai_answer:
            cur = self.get_editor_text().rstrip()
            combined = f"{cur}\n\n--- AI Answer ---\n{self._last_ai_answer}" if cur else self._last_ai_answer
            self._set_editor_text(combined)
            self.status_var.set("Appended AI answer to editor.")

    # --- Tray & Silent Mode ---
    def _toggle_silent_mode(self) -> None:
        self._silent_mode = not self._silent_mode
        pal = self.pal
        if self._silent_mode:
            self.silent_btn.config(text="● Silent", fg=pal["accent"])
            self.status_var.set("Silent Mode active — grabs go directly to clipboard & toast.")
        else:
            self.silent_btn.config(text="◔ Silent", fg=pal["fg_secondary"])
            self.status_var.set("Silent Mode disabled.")

    def _minimize_to_tray(self) -> None:
        self.withdraw()
        self.tray.show_toast("Text Grabber", f"Running in System Tray. Press {self._hotkey_summary}")

    def _restore_from_tray(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _quit_app(self) -> None:
        self._hotkey_stop.set()
        self._close_pdf()
        self.tray.stop()
        self.destroy()

    def install_windows_shortcut(self) -> None:
        if not os.path.exists(INSTALL_PS1):
            messagebox.showerror("Installer", f"Missing {INSTALL_PS1}")
            return
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", INSTALL_PS1],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            self.status_var.set("Desktop & Start Menu shortcuts installed (Ctrl+Alt+T).")
            messagebox.showinfo(
                "Shortcut Installed",
                "Text Grabber shortcut installed on Desktop & Start Menu!\n\nPress Ctrl+Alt+T anytime in Windows to open.",
            )
        else:
            messagebox.showerror("Install Error", proc.stderr or "Failed to create shortcut.")

    # --- Global Hotkeys ---
    def _start_global_hotkey_listener(self) -> None:
        def worker() -> None:
            user32 = ctypes.windll.user32
            registered: list[int] = []
            grab_labels: list[str] = []
            frame_labels: list[str] = []

            if user32.RegisterHotKey(None, HOTKEY_GRAB_ALT_ID, MOD_CONTROL | MOD_ALT, VK_G):
                registered.append(HOTKEY_GRAB_ALT_ID)
                grab_labels.append("Ctrl+Alt+G")
            if user32.RegisterHotKey(None, HOTKEY_GRAB_ID, MOD_CONTROL | MOD_SHIFT, VK_G):
                registered.append(HOTKEY_GRAB_ID)
                grab_labels.append("Ctrl+Shift+G")

            if user32.RegisterHotKey(None, HOTKEY_FRAME_ALT_ID, MOD_CONTROL | MOD_ALT, VK_F):
                registered.append(HOTKEY_FRAME_ALT_ID)
                frame_labels.append("Ctrl+Alt+F")
            if user32.RegisterHotKey(None, HOTKEY_FRAME_ID, MOD_CONTROL | MOD_SHIFT, VK_F):
                registered.append(HOTKEY_FRAME_ID)
                frame_labels.append("Ctrl+Shift+F")

            grab_str = " / ".join(grab_labels) or "unavailable"
            frame_str = " / ".join(frame_labels) or "unavailable"
            self._hotkey_summary = f"{grab_str} Grab  •  {frame_str} Frame"
            self.after(0, lambda: self.status_var.set(f"Ready  •  {self._hotkey_summary}"))

            msg = wintypes.MSG()
            try:
                while not self._hotkey_stop.is_set():
                    if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                        if msg.message == 0x0312:
                            if msg.wParam in (HOTKEY_GRAB_ID, HOTKEY_GRAB_ALT_ID):
                                self.after(0, self.start_fullscreen_grab)
                            elif msg.wParam in (HOTKEY_FRAME_ID, HOTKEY_FRAME_ALT_ID):
                                self.after(0, self.open_grab_frame)
                    else:
                        self._hotkey_stop.wait(0.08)
            finally:
                for hk_id in registered:
                    user32.UnregisterHotKey(None, hk_id)

        threading.Thread(target=worker, daemon=True).start()

    # --- Capture Modes ---
    def start_fullscreen_grab(self) -> None:
        self._was_visible_before_grab = self.state() != "withdrawn"
        self.withdraw()
        self.after(150, self._launch_overlay)

    def _launch_overlay(self) -> None:
        bounds = get_virtual_screen_bounds()
        screenshot = ImageGrab.grab(all_screens=True)

        def on_capture(cropped: Image.Image) -> None:
            # Stay hidden if grabbed via hotkey while minimized/tray or in Silent Mode.
            if getattr(self, "_was_visible_before_grab", False) and not self._silent_mode:
                self.deiconify()
                self.lift()
            self._close_pdf()
            self._set_preview_image(cropped, "Screen Grab")
            self._run_ocr_async(cropped, "Screen Grab")

        def on_cancel() -> None:
            if getattr(self, "_was_visible_before_grab", False) and not self._silent_mode:
                self.deiconify()
                self.lift()
            self.status_var.set("Grab cancelled.")

        RegionOverlay(self, screenshot, bounds, self.mode_var.get(), on_capture, on_cancel, palette=self.pal)

    def open_grab_frame(self) -> None:
        if self._grab_frame and self._grab_frame.winfo_exists():
            self._grab_frame.lift()
            return
        self._watch_seen_lines.clear()

        def on_grab(img: Image.Image, source: str) -> None:
            self._close_pdf()
            self._set_preview_image(img, source)
            self._run_ocr_async(img, source)

        def on_watch(img: Image.Image) -> None:
            lang_tag = self.lang_var.get() or None

            def worker() -> None:
                try:
                    data = run_ocr(img, lang_tag)
                    added, updated = extract_new_lines(self._watch_seen_lines, data.get("text", ""))
                    if added:
                        self._watch_seen_lines = updated
                        self.after(0, lambda lines=added: self._append_watch_lines(lines))
                except Exception:
                    pass

            threading.Thread(target=worker, daemon=True).start()

        self._grab_frame = GrabFrameWindow(self, on_grab, on_watch, palette=self.pal, dark=self.is_dark)

    def _append_watch_lines(self, lines: list[str]) -> None:
        current = self.get_editor_text()
        addition = "\n".join(lines)
        new_text = f"{current}\n{addition}".strip() if current.strip() else addition
        self._set_editor_text(new_text)
        if self.auto_copy_var.get():
            self._copy_text(new_text)
        self.status_var.set(f"Live Watch: +{len(lines)} new lines.")

    def open_file_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Open Image or PDF",
            filetypes=[
                ("Supported Files", "*.png *.jpg *.jpeg *.bmp *.webp *.tiff *.tif *.gif *.pdf"),
                ("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.tiff *.tif *.gif"),
                ("PDF Documents", "*.pdf"),
            ],
        )
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        name = os.path.basename(path)
        if ext == ".pdf":
            self._close_pdf()
            try:
                self.pdf_doc = PdfDocument(path)
                self.pdf_page_index = 0
                if not self._preview_visible:
                    self._toggle_preview()
                self._load_pdf_page()
            except Exception as exc:
                messagebox.showerror("PDF Error", f"Failed to open PDF:\n{exc}")
        else:
            self._close_pdf()
            try:
                img = Image.open(path)
                img.load()
                self._set_preview_image(img, name)
                self._run_ocr_async(img, name)
            except Exception as exc:
                messagebox.showerror("Image Error", f"Failed to open image:\n{exc}")

    def paste_clipboard_image(self) -> None:
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            self._close_pdf()
            self._set_preview_image(clip, "Clipboard")
            self._run_ocr_async(clip, "Clipboard")
        elif isinstance(clip, list) and clip and os.path.isfile(clip[0]):
            self._close_pdf()
            img = Image.open(clip[0])
            img.load()
            name = os.path.basename(clip[0])
            self._set_preview_image(img, name)
            self._run_ocr_async(img, name)
        else:
            self.status_var.set("No image found in clipboard.")

    def _on_ctrl_v(self) -> None:
        focused = self.focus_get()
        if focused not in (self.editor, self.find_entry, self.replace_entry, self.ai_prompt_entry):
            self.paste_clipboard_image()

    # --- PDF Handling ---
    def _close_pdf(self) -> None:
        if self.pdf_doc is not None:
            self.pdf_doc.close()
            self.pdf_doc = None
        if hasattr(self, "pdf_bar") and self.pdf_bar.winfo_exists():
            self.pdf_bar.pack_forget()

    def _load_pdf_page(self) -> None:
        if self.pdf_doc is None:
            return
        img = self.pdf_doc.render_page(self.pdf_page_index, dpi=200)
        name = f"{os.path.basename(self.pdf_doc.path)} (p.{self.pdf_page_index + 1})"
        self.pdf_page_label.config(text=f"{self.pdf_page_index + 1} / {self.pdf_doc.page_count}")
        self.pdf_bar.pack(fill="x", side="bottom")
        self._set_preview_image(img, name)
        self._run_ocr_async(img, name)

    def _pdf_step(self, delta: int) -> None:
        if self.pdf_doc is None:
            return
        nxt = self.pdf_page_index + delta
        if 0 <= nxt < self.pdf_doc.page_count:
            self.pdf_page_index = nxt
            self._load_pdf_page()

    def ocr_all_pdf_pages(self) -> None:
        if self.pdf_doc is None:
            return
        doc = self.pdf_doc
        lang_tag = self.lang_var.get() or None
        self.status_var.set(f"Running local OCR on {doc.page_count} PDF pages...")

        def worker() -> None:
            chunks: list[str] = []
            try:
                for i in range(doc.page_count):
                    self.after(0, lambda idx=i: self.status_var.set(f"OCR page {idx + 1} / {doc.page_count}..."))
                    page_img = doc.render_page(i, dpi=200)
                    res = run_ocr(page_img, lang_tag)
                    cleaned = clean_text(res.get("text", ""), self._current_cleanup_options())
                    chunks.append(f"--- Page {i + 1} ---\n{cleaned}")
                combined = "\n\n".join(chunks)
                self.after(0, lambda: self._apply_text_result(combined, os.path.basename(doc.path), "PDF All"))
            except Exception as exc:
                self.after(0, lambda: self.status_var.set(f"PDF OCR failed: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    # --- Preview & Sub-region Selection ---
    def _set_preview_image(self, img: Image.Image, source_name: str) -> None:
        self.current_image = img
        self.current_source_name = source_name
        self.source_label.config(text=f"{source_name} · {img.width}×{img.height}")
        if self._preview_visible:
            self._render_preview()

    def _render_preview(self) -> None:
        if not self._preview_visible:
            return
        self.preview_canvas.delete("all")
        if self.current_image is None:
            self.preview_canvas.create_text(
                max(80, self.preview_canvas.winfo_width() // 2),
                max(80, self.preview_canvas.winfo_height() // 2),
                text="Grab Screen, Open File,\nor Paste an image",
                fill=self.pal["fg_muted"],
                font=(UI_FONT, 9),
                justify="center",
            )
            return

        display_img = enhance_image_for_ocr(
            self.current_image,
            invert=self.opt_invert.get(),
            high_contrast=self.opt_contrast.get(),
        )
        cw = max(1, self.preview_canvas.winfo_width())
        ch = max(1, self.preview_canvas.winfo_height())
        iw, ih = display_img.size
        scale = min((cw - 12) / iw, (ch - 12) / ih, 1.0)
        nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
        ox, oy = (cw - nw) // 2, (ch - nh) // 2

        self._preview_scale = scale
        self._preview_offset = (ox, oy)
        resized = display_img.resize((nw, nh), Image.Resampling.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(resized)
        self.preview_canvas.create_image(ox, oy, anchor="nw", image=self._preview_photo)

    def _preview_press(self, event: tk.Event) -> None:
        if self.current_image is None:
            return
        self._drag_start = (event.x, event.y)
        if self._drag_rect:
            self.preview_canvas.delete(self._drag_rect)
        self._drag_rect = self.preview_canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=self.pal["accent"], width=2
        )

    def _preview_drag(self, event: tk.Event) -> None:
        if self._drag_start and self._drag_rect:
            self.preview_canvas.coords(self._drag_rect, self._drag_start[0], self._drag_start[1], event.x, event.y)

    def _preview_release(self, event: tk.Event) -> None:
        if self.current_image is None or not self._drag_start:
            return
        x0, y0 = min(self._drag_start[0], event.x), min(self._drag_start[1], event.y)
        x1, y1 = max(self._drag_start[0], event.x), max(self._drag_start[1], event.y)
        self._drag_start = None
        if x1 - x0 < 8 or y1 - y0 < 8:
            return
        ox, oy = self._preview_offset
        scale = self._preview_scale
        ix0 = max(0, int((x0 - ox) / scale))
        iy0 = max(0, int((y0 - oy) / scale))
        ix1 = min(self.current_image.width, int((x1 - ox) / scale))
        iy1 = min(self.current_image.height, int((y1 - oy) / scale))
        if ix1 - ix0 > 5 and iy1 - iy0 > 5:
            self._run_ocr_async(self.current_image.crop((ix0, iy0, ix1, iy1)), f"{self.current_source_name} [Region]")

    # --- OCR Execution ---
    def _current_cleanup_options(self) -> CleanupOptions:
        return CleanupOptions(
            trim_lines=self.opt_trim.get(),
            remove_blank_lines=self.opt_no_blank.get(),
            unwrap_paragraphs=self.opt_unwrap.get(),
            single_line=(self.mode_var.get() == "Single Line"),
            remove_non_ascii=self.opt_ascii.get(),
        )

    def re_ocr_current(self) -> None:
        if self.current_image is not None:
            self._run_ocr_async(self.current_image, self.current_source_name)

    def _run_ocr_async(self, img: Image.Image, source: str) -> None:
        mode = self.mode_var.get()
        lang_tag = self.lang_var.get() or None
        ocr_img = enhance_image_for_ocr(
            img,
            invert=self.opt_invert.get(),
            high_contrast=self.opt_contrast.get(),
        )
        self.status_var.set(f"Running local OCR ({mode})...")

        def worker() -> None:
            try:
                data = run_ocr(ocr_img, lang_tag)
                self.after(0, lambda: self._on_ocr_complete(ocr_img, data, source, mode))
            except Exception as exc:
                self.after(0, lambda: self.status_var.set(f"OCR error: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ocr_complete(self, img: Image.Image, data: dict[str, Any], source: str, mode: str) -> None:
        self.current_ocr_data = data
        if mode == "Words":
            WordSelectOverlay(
                self,
                img,
                data,
                lambda selected_text: self._apply_text_result(selected_text, source, "Words"),
                palette=self.pal,
                dark=self.is_dark,
            )
            return
        if mode == "Table":
            table = ocr_to_table(data)
            self._load_table(table)
            self._apply_text_result(table_to_tsv(table), source, mode, switch_to_table=True)
        else:
            cleaned = clean_text(data.get("text", ""), self._current_cleanup_options())
            self._apply_text_result(cleaned, source, mode, switch_to_table=False)

    def _apply_text_result(self, text: str, source: str, mode: str, switch_to_table: bool = False) -> None:
        self._set_editor_text(text)
        self.store.add_history(text, source, mode)
        self._refresh_history_and_snippets()

        grabbed_while_hidden = not getattr(self, "_was_visible_before_grab", True)
        if (self.auto_copy_var.get() or self._silent_mode or grabbed_while_hidden) and text.strip():
            self._copy_text(text)
            words = len(text.split())
            self.status_var.set(f"Grabbed ({source}) & copied to clipboard.")
            if self._silent_mode or grabbed_while_hidden:
                self.tray.show_toast("Text Grabber", f"Copied to clipboard ({words} words)")
        else:
            self.status_var.set(f"Grabbed ({source}).")

        self._switch_view("table" if switch_to_table else "editor")

        # Auto-answer detected questions with AI if enabled & configured
        if (
            not switch_to_table
            and text.strip()
            and is_ai_configured(self.store.settings)
            and self.store.settings.get("ai_auto_answer", True)
        ):
            q_info = detect_question(text)
            if q_info["is_question"]:
                if not grabbed_while_hidden and not self._silent_mode:
                    self._show_ai_panel()
                self._run_ai_async(text, instruction="", is_auto=True)

    # --- Editor, Smart Quick-Actions & Presets ---
    def get_editor_text(self) -> str:
        return self.editor.get("1.0", "end-1c")

    def _set_editor_text(self, text: str) -> None:
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self._on_editor_change()

    def _on_editor_change(self) -> None:
        self._update_counts()
        self._update_smart_actions()

    def _update_counts(self) -> None:
        txt = self.get_editor_text()
        chars = len(txt)
        words = len(txt.split()) if txt.strip() else 0
        self.counts_label.config(text=f"{words} words · {chars} chars")

    def _update_smart_actions(self) -> None:
        pal = self.pal
        for child in self.smart_bar.winfo_children():
            child.destroy()

        info = detect_smart_actions(self.get_editor_text())
        q_info = info.get("question", {})
        actions: list[tuple[str, Any, bool]] = []

        if q_info.get("is_question"):
            if is_ai_configured(self.store.settings):
                lbl = "✦ Answer Question" if not q_info.get("has_choices") else f"✦ Answer ({len(q_info.get('choices', [])) or 'MC'} choices)"
                actions.append((lbl, lambda: self.ask_ai_for_editor(""), True))
            else:
                actions.append(("✦ Question detected — Setup AI", lambda: self.open_settings("ai"), True))

        if info["urls"]:
            url = info["urls"][0]
            actions.append((f"↗ Open URL ({len(info['urls'])})", lambda u=url: webbrowser.open(u), False))
        if info["emails"]:
            emails_txt = "\n".join(info["emails"])
            actions.append((f"✉ Copy Email ({len(info['emails'])})", lambda t=emails_txt: self._copy_and_notify(t, "Email copied."), False))
        if info["phones"]:
            phones_txt = "\n".join(info["phones"])
            actions.append((f"☎ Copy Phone ({len(info['phones'])})", lambda t=phones_txt: self._copy_and_notify(t, "Phone copied."), False))
        if info["formatted_json"]:
            pretty = info["formatted_json"]
            actions.append(("{ } Format JSON", lambda p=pretty: self._set_editor_text(p), False))

        if not actions:
            self.smart_bar.pack_forget()
            return

        for label, cmd, is_ai_cta in actions:
            bg = pal["ai"] if is_ai_cta else pal["bg_surface"]
            fg = "#FFFFFF" if is_ai_cta else pal["accent"]
            b = tk.Button(
                self.smart_bar,
                text=label,
                command=cmd,
                bg=bg,
                fg=fg,
                activebackground=pal["ai_hover"] if is_ai_cta else pal["bg_subtle"],
                activeforeground="#FFFFFF" if is_ai_cta else pal["accent"],
                relief="flat",
                bd=0,
                highlightbackground=pal["border"],
                highlightthickness=0 if is_ai_cta else 1,
                padx=10,
                pady=3,
                font=(UI_FONT, 8, "bold"),
                cursor="hand2",
            )
            b.pack(side="left", padx=(0, 6))

        target = self.tools_drawer if self.tools_drawer.winfo_manager() == "pack" else self.editor_wrap
        self.smart_bar.pack(fill="x", before=target)

    def _copy_and_notify(self, text: str, msg: str) -> None:
        self._copy_text(text)
        self.status_var.set(msg)

    def _refresh_presets_combo(self) -> None:
        names = [p["name"] for p in self.store.presets]
        self.preset_combo["values"] = names
        if names and self.preset_var.get() not in names:
            self.preset_var.set(names[0])

    def _apply_selected_preset(self) -> None:
        name = self.preset_var.get()
        preset = next((p for p in self.store.presets if p["name"] == name), None)
        if preset:
            self._set_editor_text(apply_preset(self.get_editor_text(), preset))
            self.status_var.set(f"Applied preset '{name}'.")

    def _save_current_preset(self) -> None:
        name = simpledialog.askstring("Save Preset", "Preset name:", parent=self)
        if not name:
            return
        preset = {
            "name": name.strip(),
            "trim_lines": self.opt_trim.get(),
            "remove_blank_lines": self.opt_no_blank.get(),
            "unwrap_paragraphs": self.opt_unwrap.get(),
            "single_line": False,
            "remove_non_ascii": self.opt_ascii.get(),
            "extract_pattern": "",
        }
        self.store.add_preset(preset)
        self._refresh_presets_combo()
        self.preset_var.set(preset["name"])
        self.status_var.set(f"Saved preset '{preset['name']}'.")

    def apply_cleanup_now(self) -> None:
        self._set_editor_text(clean_text(self.get_editor_text(), self._current_cleanup_options()))
        self.status_var.set("Cleanup applied.")

    def _run_find_replace(self) -> None:
        try:
            new_text, count = find_replace(
                self.get_editor_text(),
                self.find_entry.get(),
                self.replace_entry.get(),
                use_regex=self.regex_var.get(),
            )
            self._set_editor_text(new_text)
            self.status_var.set(f"Replaced {count} matches.")
        except Exception as exc:
            messagebox.showerror("Find & Replace", str(exc))

    def _copy_text(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()

    def copy_editor_to_clipboard(self) -> None:
        txt = self.get_editor_text()
        if txt:
            self._copy_text(txt)
            self.status_var.set("Copied to clipboard.")

    def save_editor_txt(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text Files", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.get_editor_text())
        self.status_var.set(f"Saved: {os.path.basename(path)}.")

    def save_editor_as_snippet(self) -> None:
        txt = self.get_editor_text().strip()
        if not txt:
            messagebox.showinfo("Save Snippet", "Editor is empty.")
            return
        title = simpledialog.askstring("Save Snippet", "Snippet title:", parent=self)
        if title is not None:
            self.store.add_snippet(title, txt)
            self._refresh_history_and_snippets()
            self.status_var.set("Snippet saved.")

    # --- Data Engineer Tools ---
    def format_editor_sql_in(self) -> None:
        txt = self.get_editor_text().strip()
        if not txt:
            return
        sql_in = text_to_sql_in(txt)
        self._set_editor_text(sql_in)
        self._copy_text(sql_in)
        self.status_var.set("Formatted as SQL IN (...) and copied.")

    def parse_editor_to_table(self) -> None:
        txt = self.get_editor_text()
        rows: list[list[str]] = []
        if txt.lstrip().startswith(("{", "[")):
            try:
                rows = json_to_table(txt)
            except Exception:
                rows = []
        if not rows:
            rows = parse_text_to_table(txt)
        if not rows:
            self.status_var.set("No tabular data detected.")
            return
        self._load_table(rows)
        self._switch_view("table")
        self.status_var.set(f"Parsed {len(rows)} rows into Table.")

    def copy_table_sql(self) -> None:
        if self.table_data:
            self._copy_text(table_to_sql_cte(self.table_data))
            self.status_var.set("Copied table as SQL CTE.")

    def copy_table_ddl(self) -> None:
        if self.table_data:
            self._copy_text(table_to_create_table_ddl(self.table_data))
            self.status_var.set("Copied table as CREATE TABLE DDL.")

    def copy_table_pandas(self) -> None:
        if self.table_data:
            self._copy_text(table_to_pandas_code(self.table_data))
            self.status_var.set("Copied table as Pandas DataFrame.")

    def copy_table_polars(self) -> None:
        if self.table_data:
            self._copy_text(table_to_polars_code(self.table_data))
            self.status_var.set("Copied table as Polars DataFrame.")

    def copy_table_json(self) -> None:
        if self.table_data:
            self._copy_text(table_to_json_records(self.table_data))
            self.status_var.set("Copied table as JSON Records.")

    def copy_table_markdown(self) -> None:
        if self.table_data:
            self._copy_text(table_to_markdown(self.table_data))
            self.status_var.set("Copied table as Markdown Table.")

    # --- Spreadsheet / Table Editor ---
    def parse_last_ocr_as_table(self) -> None:
        if not self.current_ocr_data:
            self.status_var.set("Grab or open an image/PDF first.")
            return
        self._load_table(ocr_to_table(self.current_ocr_data))
        self._switch_view("table")
        self.status_var.set("Converted OCR output into table.")

    def _load_table(self, rows: list[list[str]]) -> None:
        self.table_data = [list(r) for r in rows] if rows else [[""]]
        num_cols = max((len(r) for r in self.table_data), default=1)
        for r in self.table_data:
            while len(r) < num_cols:
                r.append("")

        cols = [f"C{i + 1}" for i in range(num_cols)]
        self.table_tree.delete(*self.table_tree.get_children())
        self.table_tree["columns"] = cols
        for idx, c in enumerate(cols):
            self.table_tree.heading(c, text=f"Col {idx + 1}")
            self.table_tree.column(c, width=130, anchor="w")
        for r in self.table_data:
            self.table_tree.insert("", "end", values=r)

    def _on_table_double_click(self, event: tk.Event) -> None:
        row_id = self.table_tree.identify_row(event.y)
        col_id = self.table_tree.identify_column(event.x)
        if not row_id or not col_id:
            return
        col_idx = int(col_id.replace("#", "")) - 1
        row_idx = self.table_tree.index(row_id)
        bbox = self.table_tree.bbox(row_id, col_id)
        if not bbox:
            return
        x, y, w, h = bbox
        pal = self.pal
        entry = tk.Entry(
            self.table_tree,
            bg=pal["bg_input"],
            fg=pal["fg_primary"],
            insertbackground=pal["accent"],
            relief="flat",
            highlightbackground=pal["accent"],
            highlightthickness=1,
        )
        entry.place(x=x, y=y, width=w, height=h)
        entry.insert(0, self.table_data[row_idx][col_idx])
        entry.select_range(0, "end")
        entry.focus_set()

        def commit(_e: Any = None) -> None:
            self.table_data[row_idx][col_idx] = entry.get()
            self.table_tree.item(row_id, values=self.table_data[row_idx])
            entry.destroy()

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Escape>", lambda _e: entry.destroy())

    def _table_add_row(self) -> None:
        cols = max(1, len(self.table_tree["columns"]))
        if not self.table_data:
            self._load_table([[""] * cols])
            return
        new_row = [""] * cols
        self.table_data.append(new_row)
        self.table_tree.insert("", "end", values=new_row)

    def _table_add_col(self) -> None:
        for r in self.table_data:
            r.append("")
        self._load_table(self.table_data)

    def _table_del_row(self) -> None:
        sel = self.table_tree.selection()
        if not sel:
            return
        idx = self.table_tree.index(sel[0])
        self.table_tree.delete(sel[0])
        if 0 <= idx < len(self.table_data):
            self.table_data.pop(idx)

    def copy_table_tsv(self) -> None:
        if self.table_data:
            self._copy_text(table_to_tsv(self.table_data))
            self.status_var.set("Copied table as TSV.")

    def export_table_csv(self) -> None:
        if not self.table_data:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV Files", "*.csv")])
        if not path:
            return
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(table_to_csv(self.table_data))
        self.status_var.set(f"Exported to {os.path.basename(path)}.")

    # --- History & Snippets ---
    def _refresh_history_and_snippets(self) -> None:
        query = self.history_filter_var.get().strip().lower()
        self._nav_buttons["history"].config(text=f"History · {len(self.store.history)}")

        self._filtered_history: list[dict[str, str]] = [
            item for item in self.store.history if not query or query in item["text"].lower() or query in item["source"].lower()
        ]
        self.history_list.delete(0, "end")
        for item in self._filtered_history:
            preview = item["text"].replace("\n", " ")[:78]
            self.history_list.insert("end", f"[{item['timestamp']}] {preview}")

        self._filtered_snippets: list[tuple[int, dict[str, str]]] = [
            (idx, snip)
            for idx, snip in enumerate(self.store.snippets)
            if not query or query in snip["title"].lower() or query in snip["text"].lower()
        ]
        self.snippet_list.delete(0, "end")
        for _idx, snip in self._filtered_snippets:
            preview = snip["text"].replace("\n", " ")[:78]
            self.snippet_list.insert("end", f"{snip['title']} — {preview}")

    def _on_history_select(self, _e: Any) -> None:
        sel = self.history_list.curselection()
        if sel and sel[0] < len(self._filtered_history):
            self._set_editor_text(self._filtered_history[sel[0]]["text"])

    def _on_history_double_click(self, _e: Any) -> None:
        sel = self.history_list.curselection()
        if sel and sel[0] < len(self._filtered_history):
            self._copy_text(self._filtered_history[sel[0]]["text"])
            self.status_var.set("History item copied.")

    def _clear_history(self) -> None:
        self.store.clear_history()
        self._refresh_history_and_snippets()

    def _on_snippet_select(self, _e: Any) -> None:
        sel = self.snippet_list.curselection()
        if sel and sel[0] < len(self._filtered_snippets):
            self._set_editor_text(self._filtered_snippets[sel[0]][1]["text"])

    def _on_snippet_double_click(self, _e: Any) -> None:
        sel = self.snippet_list.curselection()
        if sel and sel[0] < len(self._filtered_snippets):
            self._copy_text(self._filtered_snippets[sel[0]][1]["text"])
            self.status_var.set("Snippet copied.")

    def _delete_snippet(self) -> None:
        sel = self.snippet_list.curselection()
        if sel and sel[0] < len(self._filtered_snippets):
            orig_idx = self._filtered_snippets[sel[0]][0]
            self.store.delete_snippet(orig_idx)
            self._refresh_history_and_snippets()


def main() -> None:
    app = TextGrabberApp()
    if "--grab" in sys.argv[1:]:
        app.after(200, app.start_fullscreen_grab)
    app.mainloop()


if __name__ == "__main__":
    main()
