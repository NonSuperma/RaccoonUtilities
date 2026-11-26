import os
import sys
import ctypes
import re
import threading
import signal
import traceback
import queue
import subprocess
import configparser
import json
import webbrowser
import time
import atexit
from ctypes import wintypes
from pathlib import Path
from datetime import datetime
import tkinter as tk

if os.name == 'nt':
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

if getattr(sys, 'frozen', False):
    RUNTIME_DIR = Path(sys._MEIPASS)
    APP_DIR = Path(sys.executable).parent
else:
    RUNTIME_DIR = Path(os.path.dirname(os.path.abspath(__file__)))
    APP_DIR = RUNTIME_DIR

if os.name == 'nt':
    os.add_dll_directory(str(RUNTIME_DIR))
    os.environ["PATH"] = str(RUNTIME_DIR) + os.pathsep + os.environ.get("PATH", "")

import mpv
import pyperclip
import validators
import keyboard

CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
STALL_TIMEOUT_SEC = 60.0
RESUME_CHECK_INTERVAL_SEC = 60.0
INTERMISSION_FILENAME = 'technical-break.mp4'

_RGN_CLOAKED_HWNDS = set()


def find_ffmpeg_path() -> str:
    for candidate_dir in (APP_DIR, RUNTIME_DIR):
        candidate = candidate_dir / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        if candidate.exists():
            return str(candidate)
    return 'ffmpeg'


def find_intermission_video_path() -> Path | None:
    for candidate_dir in (APP_DIR, RUNTIME_DIR):
        candidate = candidate_dir / INTERMISSION_FILENAME
        if candidate.exists():
            return candidate
    return None


FFMPEG_PATH = find_ffmpeg_path()


def seconds_to_hhmmss(seconds: float | None) -> str:
    if seconds is None:
        return "00:00:00"
    m, s = divmod(max(0, int(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def get_unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while (candidate := parent / f"{stem} ({counter}){suffix}").exists():
        counter += 1
    return candidate


def log(message):
    timestamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {message}")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', '', name).strip()
    return cleaned.replace(' ', '_') or "stream"


def escape_ass_text(text: str) -> str:
    return text.replace('\\', '\\\\').replace('{', r'\{').replace('}', r'\}')


def get_secondary_monitor_pos():
    if os.name != 'nt':
        return 0, 0
    monitors = []
    try:
        user32 = ctypes.windll.user32
        MonitorEnumProc = ctypes.WINFUNCTYPE(
            ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def callback(hMonitor, hdcMonitor, lprcMonitor, dwData):
            r = lprcMonitor.contents
            monitors.append((r.left, r.top))
            return 1

        user32.EnumDisplayMonitors(0, 0, MonitorEnumProc(callback), 0)

        for x, y in monitors:
            if x != 0 or y != 0:
                return x, y
    except Exception:
        pass
    return 0, 0


def get_all_mpv_hwnds():
    if os.name != 'nt':
        return []
    user32 = ctypes.windll.user32
    target_pid = os.getpid()
    hwnds = []

    def enum_proc(hwnd, lParam):
        if user32.IsWindow(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == target_pid:
                cls_buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls_buf, 256)
                if cls_buf.value == "mpv":
                    hwnds.append(hwnd)
        return True

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(enum_proc_type(enum_proc), 0)
    return hwnds


def find_mpv_hwnd(title_substring=None):
    if os.name != 'nt':
        return 0
    user32 = ctypes.windll.user32
    target_pid = os.getpid()
    found_hwnd = 0

    def enum_proc(hwnd, lParam):
        nonlocal found_hwnd
        if user32.IsWindow(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == target_pid:
                cls_buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls_buf, 256)
                if cls_buf.value == "mpv":
                    if title_substring:
                        txt_buf = ctypes.create_unicode_buffer(512)
                        user32.GetWindowTextW(hwnd, txt_buf, 512)
                        if title_substring in txt_buf.value:
                            found_hwnd = hwnd
                            return False
                    else:
                        found_hwnd = hwnd
                        return False
        return True

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(enum_proc_type(enum_proc), 0)
    return found_hwnd


def get_window_rect(hwnd):
    if os.name != 'nt' or not hwnd:
        return None
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return None
    rect = wintypes.RECT()
    if user32.GetWindowRect(h, ctypes.byref(rect)):
        w = rect.right - rect.left
        h_px = rect.bottom - rect.top
        if w > 0 and h_px > 0:
            return (rect.left, rect.top, w, h_px)
    return None


def _get_window_long_funcs():
    user32 = ctypes.windll.user32
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        get_fn = user32.GetWindowLongPtrW
        get_fn.restype = ctypes.c_longlong
        get_fn.argtypes = [wintypes.HWND, ctypes.c_int]

        set_fn = user32.SetWindowLongPtrW
        set_fn.restype = ctypes.c_longlong
        set_fn.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
    else:
        get_fn = user32.GetWindowLongW
        get_fn.restype = ctypes.c_long
        get_fn.argtypes = [wintypes.HWND, ctypes.c_int]

        set_fn = user32.SetWindowLongW
        set_fn.restype = ctypes.c_long
        set_fn.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    return get_fn, set_fn


def is_mpv_hwnd(hwnd) -> bool:
    if os.name != 'nt' or not hwnd:
        return False
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    if pid.value != os.getpid():
        return False
    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, cls_buf, 256)
    return cls_buf.value == "mpv"


def set_window_cloak(hwnd, cloak: bool) -> bool:
    if os.name != 'nt' or not hwnd:
        return False
    h = wintypes.HWND(hwnd)
    DWMWA_CLOAK = 13
    try:
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        val = ctypes.c_int(1 if cloak else 0)
        hr = dwmapi.DwmSetWindowAttribute(h, DWMWA_CLOAK, ctypes.byref(val), ctypes.sizeof(val))
        if hr == 0:
            if not cloak and hwnd in _RGN_CLOAKED_HWNDS:
                ctypes.windll.user32.SetWindowRgn(h, None, True)
                _RGN_CLOAKED_HWNDS.discard(hwnd)
            return True
    except Exception:
        pass

    # Fallback if DWMWA_CLOAK is rejected on a specific Win10 build
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        gdi32.CreateRectRgn.restype = wintypes.HRGN
        user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        if cloak:
            rgn = gdi32.CreateRectRgn(0, 0, 0, 0)
            if rgn:
                if user32.SetWindowRgn(h, rgn, False):
                    _RGN_CLOAKED_HWNDS.add(hwnd)
                    return True
                gdi32.DeleteObject(rgn)
        elif hwnd in _RGN_CLOAKED_HWNDS:
            user32.SetWindowRgn(h, None, True)
            _RGN_CLOAKED_HWNDS.discard(hwnd)
            return True
    except Exception:
        pass
    return False


def boss_hide_window(hwnd):
    if os.name != 'nt' or not hwnd:
        return
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return

    GWL_EXSTYLE = -20
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    SW_HIDE = 0

    try:
        set_window_cloak(hwnd, True)

        get_long, set_long = _get_window_long_funcs()
        style = get_long(hwnd, GWL_EXSTYLE)
        new_style = (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        if new_style != style:
            set_long(hwnd, GWL_EXSTYLE, new_style)
            user32.SetWindowPos(
                h, 0, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
            )

        if user32.IsWindowVisible(h):
            user32.ShowWindow(h, SW_HIDE)
    except Exception:
        pass


def boss_restore_window(hwnd, saved_rect=None):
    if os.name != 'nt' or not hwnd:
        return
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return

    GWL_EXSTYLE = -20
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    SW_SHOW = 5

    try:
        get_long, set_long = _get_window_long_funcs()
        style = get_long(hwnd, GWL_EXSTYLE)
        new_style = (style & ~(WS_EX_APPWINDOW | WS_EX_NOACTIVATE)) | WS_EX_TOOLWINDOW
        if new_style != style:
            set_long(hwnd, GWL_EXSTYLE, new_style)
            user32.SetWindowPos(
                h, 0, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
            )

        # Move back to saved spot BEFORE showing/uncloaking so it never flashes at the default spot
        if saved_rect:
            x, y, w, h_px = saved_rect
            user32.SetWindowPos(
                h, 0, int(x), int(y), int(w), int(h_px),
                SWP_NOZORDER | SWP_NOACTIVATE
            )

        user32.ShowWindow(h, SW_SHOW)

        # Re-apply once more in case mpv nudged coordinates during WM_SHOWWINDOW
        if saved_rect:
            x, y, w, h_px = saved_rect
            user32.SetWindowPos(
                h, 0, int(x), int(y), int(w), int(h_px),
                SWP_NOZORDER | SWP_NOACTIVATE
            )

        set_window_cloak(hwnd, False)
    except Exception:
        pass


def set_window_rect(hwnd, rect_tuple, is_boss_key_active=False):
    if os.name != 'nt' or not hwnd or not rect_tuple:
        return
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return
    x, y, w, h_px = rect_tuple
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    try:
        user32.SetWindowPos(h, 0, int(x), int(y), int(w), int(h_px), SWP_NOZORDER | SWP_NOACTIVATE)
        if is_boss_key_active:
            boss_hide_window(hwnd)
    except Exception:
        pass


def hide_taskbar_icon(hwnd, is_boss_key_active):
    if os.name != 'nt' or not hwnd:
        return None
    user32 = ctypes.windll.user32
    h = wintypes.HWND(hwnd)
    if not user32.IsWindow(h):
        return None

    if is_boss_key_active:
        boss_hide_window(hwnd)
        return hwnd

    GWL_EXSTYLE = -20
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020

    try:
        get_long, set_long = _get_window_long_funcs()
        style = get_long(hwnd, GWL_EXSTYLE)
        style = (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW
        set_long(hwnd, GWL_EXSTYLE, style)
        user32.SetWindowPos(
            h, 0, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        )
    except Exception:
        pass

    return hwnd


class AppConfig:
    def __init__(self):
        self.ini_path = APP_DIR / 'stream_downloader_V2.ini'
        self.config = configparser.ConfigParser(interpolation=None)
        self.default_path = Path('.')
        self.metadata_map = {}
        self.mpv_kwargs = {}
        self.auto_domains = []
        self.yt_dlp_path = 'yt-dlp'
        self._load_configuration()

    def _load_configuration(self):
        if not self.ini_path.exists():
            log(f"WARNING: Configuration file not found at {self.ini_path}")

        self.config.read(self.ini_path)
        self.default_path = Path(self.config.get('Default', 'path', fallback='.'))

        if 'Metadata' in self.config:
            for domain, keys_str in self.config.items('Metadata'):
                self.metadata_map[domain] = [k.strip() for k in keys_str.split(',')]

        if 'MPV' in self.config:
            for key, value in self.config.items('MPV'):
                val_lower = value.lower()
                if val_lower in ('true', 'yes'):
                    self.mpv_kwargs[key] = True
                elif val_lower in ('false', 'no'):
                    self.mpv_kwargs[key] = False
                elif value.lstrip('-').isdigit():
                    self.mpv_kwargs[key] = int(value)
                else:
                    self.mpv_kwargs[key] = value

        if 'AutoDomains' in self.config:
            for key, value in self.config.items('AutoDomains'):
                self.auto_domains.append(value.lower())

        if not self.auto_domains:
            log("WARNING: AutoDomains list is empty. Clipboard monitoring will not trigger.")
        else:
            log(f"Config loaded. AutoDomains listening for: {', '.join(self.auto_domains)}")

        self.yt_dlp_path = 'yt-dlp'
        for candidate_dir in (APP_DIR, RUNTIME_DIR):
            yt_path = candidate_dir / ('yt-dlp.exe' if os.name == 'nt' else 'yt-dlp')
            if yt_path.exists():
                self.yt_dlp_path = str(yt_path)
                break

    def get_output_dir(self, url):
        output_dir = self.default_path
        if 'Keywords' in self.config:
            for keyword, path_str in self.config.items('Keywords'):
                if keyword in url.lower():
                    output_dir = Path(path_str)
                    break
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir


class ConsoleManager:
    def __init__(self):
        if os.name == 'nt':
            kernel32 = ctypes.WinDLL('kernel32')
            self.user32 = ctypes.WinDLL('user32')
            self.hwnd = kernel32.GetConsoleWindow()
        else:
            self.user32 = None
            self.hwnd = None

    def hide(self):
        if self.hwnd and self.user32:
            self.user32.ShowWindow(self.hwnd, 0)
            log("Console window hidden on startup. Press CTRL+C on the stream list to toggle visibility.")

    def toggle(self):
        if self.hwnd and self.user32:
            if self.user32.IsWindowVisible(self.hwnd):
                self.user32.ShowWindow(self.hwnd, 0)
                log("Console window manually hidden.")
            else:
                self.user32.ShowWindow(self.hwnd, 5)
                log("Console window manually revealed.")


class OverlayUI:
    def __init__(self, toggle_console_callback, quit_callback, boss_key_callback):
        self.toggle_console_callback = toggle_console_callback
        self.quit_callback = quit_callback
        self.boss_key_callback = boss_key_callback
        self.root = tk.Tk()
        self._drag_data = {"x": 0, "y": 0}
        self.text_widget = None
        self.border_frame = None
        self.compact_canvas = None
        self.is_compact = False
        self._last_rendered_text = None
        self._setup_window()

    def _setup_window(self):
        target_x, target_y = get_secondary_monitor_pos()
        self.root.overrideredirect(True)
        self.root.attributes("-alpha", 0.8)
        self.root.attributes("-topmost", True)
        self.root.geometry(f"+{target_x + 10}+{target_y + 10}")

        self.border_frame = tk.Frame(self.root, bg="#050505", padx=1, pady=1)
        self.border_frame.pack(fill=tk.BOTH, expand=True)

        self.text_widget = tk.Text(
            self.border_frame,
            bg="#1a1a1a",
            fg="#d8b4e2",
            font=("Consolas", 10),
            borderwidth=0,
            highlightthickness=0,
            padx=10,
            pady=10,
            width=112,
            height=3
        )
        self.text_widget.pack(fill=tk.BOTH, expand=True)

        self.compact_canvas = tk.Canvas(
            self.root,
            width=21,
            height=21,
            bg="#1a1a1a",
            highlightthickness=1,
            highlightbackground="#050505"
        )
        self.compact_canvas.create_oval(7, 7, 15, 15, fill="#d8b4e2", outline="")

        self._bind_events()
        log(f"Overlay GUI initialized at position ({target_x + 10}, {target_y + 10}).")

    def _bind_events(self):
        def start_drag_text(event):
            self.text_widget.focus_set()
            self._drag_data["x"] = event.x
            self._drag_data["y"] = event.y

        def start_drag_canvas(event):
            self.compact_canvas.focus_set()
            self._drag_data["x"] = event.x
            self._drag_data["y"] = event.y

        def do_drag(event):
            x = self.root.winfo_x() - self._drag_data["x"] + event.x
            y = self.root.winfo_y() - self._drag_data["y"] + event.y
            self.root.geometry(f"+{x}+{y}")

        def local_toggle_console(event):
            self.toggle_console_callback()
            return "break"

        def local_toggle_compact(event):
            self.is_compact = not self.is_compact
            if self.is_compact:
                self.border_frame.pack_forget()
                self.compact_canvas.pack()
                self.compact_canvas.focus_set()
            else:
                self.compact_canvas.pack_forget()
                self.border_frame.pack(fill=tk.BOTH, expand=True)
                self.text_widget.focus_set()
            return "break"

        def local_quit_with_q(event):
            log("Q pressed on GUI. Exiting program...")
            self.quit_callback()
            return "break"

        def local_toggle_boss(event):
            self.boss_key_callback()
            return "break"

        self.text_widget.bind("<ButtonPress-1>", start_drag_text)
        self.text_widget.bind("<B1-Motion>", do_drag)
        self.compact_canvas.bind("<ButtonPress-1>", start_drag_canvas)
        self.compact_canvas.bind("<B1-Motion>", do_drag)

        for w in (self.text_widget, self.compact_canvas, self.root):
            w.bind("<Control-c>", local_toggle_console)
            w.bind("<Control-h>", local_toggle_compact)
            w.bind("<Button-3>", local_toggle_compact)
            w.bind("<q>", local_quit_with_q)
            w.bind("<Q>", local_quit_with_q)
            w.bind("<Alt-grave>", local_toggle_boss)
            w.bind("<Control-grave>", local_toggle_boss)
            w.bind("<Alt-asciitilde>", local_toggle_boss)
            w.bind("<Control-asciitilde>", local_toggle_boss)

    def update_streams_display(self, streams):
        lines = [
            "GUI: Q Quit | Alt/Ctrl+` Panic | Ctrl+H Compact | Ctrl+C Console",
            "MPV: Q Save&Quit | Alt+Q Delete&Quit | Alt+C Live | Alt+E Clip | Alt+B Browser | Alt+1/2/3 Resize"
        ]

        if not streams:
            lines.append("Waiting for streams...")
        else:
            for i, worker in enumerate(streams, 1):
                lines.append(f"{i}. {worker.status_line}")

        rendered_text = "\n".join(lines) + "\n"
        if self._last_rendered_text == rendered_text:
            return

        self._last_rendered_text = rendered_text
        line_count = rendered_text.count("\n")
        self.text_widget.delete(1.0, tk.END)
        self.text_widget.configure(height=max(3, line_count))
        self.text_widget.insert(tk.END, rendered_text)

    def set_boss_key_state(self, is_active):
        if is_active:
            self.root.withdraw()
        else:
            self.root.deiconify()


class StreamWorker(threading.Thread):
    def __init__(self, url, stream_id, output_dir, metadata_map, mpv_kwargs, yt_dlp_path, manager):
        super().__init__()
        self.url = url
        self.stream_id = stream_id
        self.output_dir = output_dir
        self.metadata_map = metadata_map
        self.mpv_kwargs = mpv_kwargs
        self.yt_dlp_path = yt_dlp_path
        self.manager = manager

        self.current_stream_queue = queue.Queue()
        self._stream_generation = 1
        self._stop_event = threading.Event()
        self._muxer_lock = threading.Lock()

        self.active = True
        self.recording = True
        self.abandon = False
        self.is_live = True
        self.stream_ended = False
        self.stall_seconds = 0
        self.checking_resume = False
        self.next_check_in = int(RESUME_CHECK_INTERVAL_SEC)

        self.bytes_written = 0
        self.recorded_duration_sec = 0.0
        self._session_first_packet_time = None
        self.recorded_segments = []  # list of tuples: (part_path, final_path)

        self.hwnd = None
        self.downloader = None
        self.probe_proc = None
        self.muxer = None
        self._muxer_failed = False

        self.streamer_name = f"Stream_{self.stream_id}"
        self.file_path = None        # active .mp4.part path
        self.final_file_path = None  # target .mp4 path
        self.resolution = "?x?"
        self.fps = "?"
        self.player = None
        self._refresh_overlay_callback = None
        self._intermission_overlay = None

        self.clip_menu_active = False
        self.clip_start_time = 0.0
        self.clip_end_time = None
        self.clip_start_marked = False
        self.record_start_pos = None

        log(f"[Stream {self.stream_id}] Worker spawned for URL: {self.url}")

    def _get_recorded_size_bytes(self) -> int:
        total = 0
        seen = set()
        for part_path, _ in list(self.recorded_segments):
            seen.add(part_path)
            try:
                if part_path.exists():
                    total += part_path.stat().st_size
            except OSError:
                pass
        if self.file_path and self.file_path not in seen:
            try:
                if self.file_path.exists():
                    total += self.file_path.stat().st_size
            except OSError:
                pass
        return total if total > 0 else self.bytes_written

    def _get_recorded_duration_sec(self) -> float:
        total = self.recorded_duration_sec
        if not self.stream_ended and self._session_first_packet_time is not None:
            total += max(0.0, time.monotonic() - self._session_first_packet_time)
        return total

    @property
    def status_line(self):
        total_bytes = self._get_recorded_size_bytes()
        size_mb = total_bytes / (1024 * 1024)
        display_name = self.final_file_path.name if self.final_file_path else "Fetching..."

        if self.stream_ended:
            check_info = "Checking now..." if self.checking_resume else f"Next check: {self.next_check_in}s"
            seg_count = len(self.recorded_segments)
            if total_bytes > 0:
                part_suffix = f" ({seg_count} parts)" if seg_count > 1 else ""
                dur_str = seconds_to_hhmmss(self._get_recorded_duration_sec())
                rec_info = (
                    f"Recorded: \"{display_name}\"{part_suffix} | "
                    f"{size_mb:.1f}MB | {dur_str} | {self.resolution} @ {self.fps}fps"
                )
            else:
                rec_info = "Recorded: 0.0MB (no data recorded)"
            return (
                f"[STREAM ENDED] {self.streamer_name} ({check_info}) | Q: Save / Alt+Q: Delete\n"
                f"   {rec_info}"
            )

        size_str = "PAUSED" if not self.recording else "WAITING"
        if total_bytes > 0:
            size_str = f"{size_mb:.1f}MB"

        stall_prefix = f"[NO PACKETS {self.stall_seconds}s/{int(STALL_TIMEOUT_SEC)}s] " if self.stall_seconds >= 5 else ""
        return f"{stall_prefix}[{size_str}] - \"{display_name}\" - {self.resolution} - {self.fps}fps"

    def stop(self):
        self.active = False
        self._stop_event.set()
        self._terminate_probe()
        self._terminate_downloader()
        self._close_muxer_gracefully()
        if self.player:
            try:
                self.player.terminate()
            except Exception:
                pass

    def _kill_process(self, proc):
        if proc and proc.poll() is None:
            try:
                if os.name == 'nt':
                    subprocess.run(
                        ['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=CREATION_FLAGS
                    )
                else:
                    proc.terminate()
            except Exception:
                pass

    def _terminate_downloader(self):
        proc = self.downloader
        self.downloader = None
        self._kill_process(proc)

    def _terminate_probe(self):
        proc = self.probe_proc
        self.probe_proc = None
        self._kill_process(proc)

    def _terminate_muxer(self):
        with self._muxer_lock:
            mux = self.muxer
            self.muxer = None
            if mux:
                try:
                    if mux.stdin:
                        mux.stdin.close()
                except Exception:
                    pass
                self._kill_process(mux)

    def _close_muxer_gracefully(self):
        with self._muxer_lock:
            mux = self.muxer
            self.muxer = None
            if mux:
                try:
                    if mux.stdin:
                        mux.stdin.close()
                    mux.wait(timeout=4.0)
                except subprocess.TimeoutExpired:
                    self._kill_process(mux)
                except Exception:
                    pass

    def _prepare_new_recording_segment(self):
        timestamp = datetime.now().strftime("%Y-%m-%d__%H-%M-%S")
        final_path = get_unique_path(self.output_dir / f'{self.streamer_name}_{timestamp}.mp4')
        part_path = get_unique_path(final_path.with_name(f'{final_path.name}.part'))
        self.final_file_path = final_path
        self.file_path = part_path
        self.record_start_pos = None
        self._muxer_failed = False
        log(f"[Stream {self.stream_id}] Target save path: {self.final_file_path} (staging: {self.file_path.name})")

    def _start_muxer(self):
        with self._muxer_lock:
            if self.muxer is not None and self.muxer.poll() is None:
                return

            if not self.file_path:
                self._prepare_new_recording_segment()

            mux_cmd = [
                FFMPEG_PATH, '-y', '-nostdin',
                '-fflags', '+genpts+discardcorrupt+igndts',
                '-err_detect', 'ignore_err',
                '-i', 'pipe:0',
                '-c', 'copy',
                '-avoid_negative_ts', 'make_zero',
                '-f', 'mp4',
                '-movflags', '+frag_keyframe+default_base_moof',
                '-flush_packets', '1',
                str(self.file_path)
            ]

            try:
                mux = subprocess.Popen(
                    mux_cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=CREATION_FLAGS
                )
                self.muxer = mux
                segment_entry = (self.file_path, self.final_file_path)
                if segment_entry not in self.recorded_segments:
                    self.recorded_segments.append(segment_entry)

                if self.record_start_pos is None and self.player:
                    try:
                        self.record_start_pos = self.player.time_pos or 0.0
                    except Exception:
                        self.record_start_pos = 0.0

                def read_muxer_err(p):
                    while p and p.poll() is None:
                        try:
                            line = p.stderr.readline()
                            if not line:
                                break
                            decoded = line.decode('utf-8', errors='replace').strip()
                            if decoded and 'error' in decoded.lower():
                                log(f"[Stream {self.stream_id}] [FFmpeg Muxer] {decoded}")
                        except Exception:
                            break

                threading.Thread(target=read_muxer_err, args=(mux,), daemon=True).start()
                log(f"[Stream {self.stream_id}] MP4 fragmented muxer active: {self.file_path.name}")
            except Exception as e:
                log(f"[Stream {self.stream_id}] Failed to spawn direct MP4 muxer: {e}")
                self.muxer = None

    def _fetch_metadata(self):
        log(f"[Stream {self.stream_id}] Fetching yt-dlp metadata...")
        cmd = [self.yt_dlp_path, '--dump-json', '--no-playlist', self.url]
        try:
            result = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, creationflags=CREATION_FLAGS)
            meta = json.loads(result)
        except FileNotFoundError:
            log(f"[Stream {self.stream_id}] CRITICAL: yt-dlp executable not found!")
            meta = {}
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            log(f"[Stream {self.stream_id}] Failed to fetch metadata. Using defaults.")
            meta = {}

        keys_to_check = self.metadata_map.get('default', ['id'])
        for domain, keys in self.metadata_map.items():
            if domain in self.url.lower():
                keys_to_check = keys
                break

        for key in keys_to_check:
            raw_val = meta.get(key)
            if raw_val:
                self.streamer_name = sanitize_filename(str(raw_val))
                break

        width = meta.get('width')
        height = meta.get('height')
        if width and height:
            self.resolution = f"{width}x{height}"

        raw_fps = meta.get('fps')
        if raw_fps is not None:
            try:
                self.fps = round(float(raw_fps))
            except (ValueError, TypeError):
                self.fps = '?'
        else:
            self.fps = '?'

        live_status = meta.get('live_status')
        is_live_flag = meta.get('is_live')

        if live_status in ['not_live', 'was_live', 'is_upcoming', 'post_live']:
            self.is_live = False
        elif is_live_flag is False:
            self.is_live = False
        else:
            self.is_live = True

        log(f"[Stream {self.stream_id}] Metadata acquired: {self.streamer_name} ({self.resolution} @ {self.fps}fps) - Live Status: {self.is_live}")

    def _check_stream_live(self) -> bool:
        if not self.active:
            return False

        cmd = [self.yt_dlp_path, '--dump-json', '--no-playlist', '--socket-timeout', '15', self.url]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=CREATION_FLAGS
            )
            self.probe_proc = proc
            stdout, _ = proc.communicate(timeout=30)
            self.probe_proc = None

            if not self.active or proc.returncode != 0 or not stdout:
                return False

            meta = json.loads(stdout.decode('utf-8', errors='replace'))
            live_status = meta.get('live_status')
            is_live_flag = meta.get('is_live')

            if live_status in ('not_live', 'was_live', 'is_upcoming', 'post_live'):
                return False
            if is_live_flag is False:
                return False

            width = meta.get('width')
            height = meta.get('height')
            if width and height:
                self.resolution = f"{width}x{height}"
            raw_fps = meta.get('fps')
            if raw_fps is not None:
                try:
                    self.fps = round(float(raw_fps))
                except (ValueError, TypeError):
                    pass

            return True
        except subprocess.TimeoutExpired:
            self._terminate_probe()
            return False
        except Exception:
            self.probe_proc = None
            return False

    def _show_player_text(self, message: str, duration: int = 2500):
        try:
            if self.player and self.active:
                self.player.show_text(message, duration=duration)
                if callable(self._refresh_overlay_callback):
                    timer = threading.Timer(duration / 1000.0 + 0.1, self._refresh_overlay_callback)
                    timer.daemon = True
                    timer.start()
        except Exception:
            pass

    def _set_intermission_overlay(self, show: bool):
        if not self.player:
            return

        if not show:
            if self._intermission_overlay is not None:
                try:
                    self._intermission_overlay.remove()
                except Exception:
                    pass
                self._intermission_overlay = None
            if callable(self._refresh_overlay_callback):
                try:
                    self._refresh_overlay_callback()
                except Exception:
                    pass
            return

        try:
            self.player.osd_msg1 = ""
        except Exception:
            pass

        ass_name = escape_ass_text(self.streamer_name)
        ass_data = r"{\an7\pos(18,14)\fs28\bord2\shad1\1c&HFFFFFF&\3c&H000000&}" + ass_name

        try:
            if self._intermission_overlay is None:
                self._intermission_overlay = self.player.create_osd_overlay('ass-events')
            self._intermission_overlay.data = ass_data
            self._intermission_overlay.update()
        except Exception:
            try:
                self.player.osd_align_x = 'left'
                self.player.osd_align_y = 'top'
                self.player.osd_msg1 = self.streamer_name
            except Exception:
                pass

    def _ensure_hwnd(self):
        if os.name != 'nt':
            return 0
        user32 = ctypes.windll.user32
        if self.hwnd and user32.IsWindow(wintypes.HWND(self.hwnd)):
            return self.hwnd

        hwnd = find_mpv_hwnd(self.streamer_name)
        if not hwnd:
            known_hwnds = {s.hwnd for s in self.manager.streams if s is not self and s.hwnd}
            unassigned = [h for h in get_all_mpv_hwnds() if h not in known_hwnds]
            if unassigned:
                hwnd = unassigned[0]
        if hwnd:
            self.hwnd = hwnd
            hide_taskbar_icon(hwnd, self.manager.boss_key_active)
        return self.hwnd

    def _restore_window_rect_async(self, saved_rect):
        if not saved_rect or os.name != 'nt':
            return

        def restore_pass():
            for delay in (0.05, 0.25, 0.65):
                if self._stop_event.wait(delay):
                    return
                hwnd = self._ensure_hwnd()
                if hwnd:
                    set_window_rect(hwnd, saved_rect, self.manager.boss_key_active)

        threading.Thread(target=restore_pass, daemon=True).start()

    def _enter_intermission(self):
        log(f"[Stream {self.stream_id}] Stream declared ended (no packets for {int(STALL_TIMEOUT_SEC)}s). Switching to intermission.")
        self.stream_ended = True
        self.recording = False
        self.stall_seconds = 0
        self.clip_menu_active = False

        # Close current python_stream generator cleanly without exiting MPV
        old_queue = self.current_stream_queue
        self._stream_generation += 1
        try:
            old_queue.put_nowait(None)
        except Exception:
            pass

        hwnd = self._ensure_hwnd()
        saved_rect = (
            self.manager.get_saved_boss_rect(hwnd)
            if self.manager.boss_key_active
            else None
        ) or get_window_rect(hwnd)
        intermission_path = find_intermission_video_path()

        if self.player and self.active:
            try:
                self.player.auto_window_resize = False
            except Exception:
                pass

            if intermission_path:
                try:
                    self.player.keep_open = 'no'
                    self.player.loop_file = 'inf'
                    self.player.pause = False
                    self.player.play(str(intermission_path))
                except Exception as e:
                    log(f"[Stream {self.stream_id}] Failed to load intermission video: {e}")
            else:
                log(f"[Stream {self.stream_id}] WARNING: '{INTERMISSION_FILENAME}' not found in {APP_DIR} or {RUNTIME_DIR}.")
                try:
                    self.player.command('stop')
                except Exception:
                    pass

            self._set_intermission_overlay(True)
            self._restore_window_rect_async(saved_rect)

    def _resume_from_intermission(self):
        log(f"[Stream {self.stream_id}] Stream resumed! Returning to live playback and starting a new recording segment.")
        hwnd = self._ensure_hwnd()
        saved_rect = (
            self.manager.get_saved_boss_rect(hwnd)
            if self.manager.boss_key_active
            else None
        ) or get_window_rect(hwnd)

        self.stream_ended = False
        self.recording = True
        self.stall_seconds = 0
        self._prepare_new_recording_segment()

        self.current_stream_queue = queue.Queue()
        self._stream_generation += 1

        if self.player and self.active:
            self._set_intermission_overlay(False)
            try:
                self.player.loop_file = 'no'
                self.player.keep_open = 'yes'
                self.player.pause = False
                self.player.play(f'python://pystream{self.stream_id}')
            except Exception as e:
                log(f"[Stream {self.stream_id}] Failed to switch back to live stream: {e}")
            self._restore_window_rect_async(saved_rect)

    def _export_clip_worker(self, start_pos: float, end_pos: float, format_type: str):
        if not self.file_path or not self.file_path.exists():
            self._show_player_text("Clip export failed: source file missing", duration=3000)
            return

        offset = max(0.0, start_pos - (self.record_start_pos or 0.0))
        clip_duration = end_pos - start_pos
        if clip_duration <= 0:
            self._show_player_text("Clip export failed: invalid duration", duration=3000)
            return

        ext = 'mp4' if format_type == 'mp4' else 'webp'
        timestamp = datetime.now().strftime("%Y-%m-%d__%H-%M-%S")
        target_path = get_unique_path(self.output_dir / f"{self.streamer_name}_clip_{timestamp}.{ext}")

        self._show_player_text(f"Exporting {format_type.upper()} clip...", duration=2500)
        log(f"[Stream {self.stream_id}] Exporting {format_type.upper()} clip to {target_path.name}")

        cmd = [
            FFMPEG_PATH, '-y', '-nostdin', '-v', 'error',
            '-ss', f"{offset:.3f}",
            '-i', str(self.file_path),
            '-t', f"{clip_duration:.3f}"
        ]

        if format_type == 'mp4':
            cmd.extend([
                '-c', 'copy',
                '-avoid_negative_ts', 'make_zero',
                '-movflags', '+faststart'
            ])
        else:
            cmd.extend([
                '-an',
                '-vf', 'fps=30',
                '-c:v', 'libwebp',
                '-lossless', '0',
                '-compression_level', '6',
                '-q:v', '75',
                '-loop', '0'
            ])

        cmd.append(str(target_path))

        try:
            result = subprocess.run(cmd, creationflags=CREATION_FLAGS)
            if result.returncode == 0 and target_path.exists() and target_path.stat().st_size > 0:
                log(f"[Stream {self.stream_id}] Clip exported: {target_path.name}")
                self._show_player_text(f"Clip exported: {target_path.name}", duration=3500)
            else:
                log(f"[Stream {self.stream_id}] FFmpeg clip export failed with code {result.returncode}")
                self._show_player_text("Clip export failed", duration=3000)
        except Exception as e:
            log(f"[Stream {self.stream_id}] Exception during clip export: {e}")
            self._show_player_text("Clip export error", duration=3000)

    def _setup_player(self):
        default_mpv_options = {
            'vo': 'gpu',
            'hwdec': 'auto-safe',
            'framedrop': 'vo',
            'scale': 'spline36',
            'cscale': 'spline36',
            'dscale': 'mitchell',
            'correct_downscaling': 'yes',
            'linear_downscaling': 'yes',
            'idle': 'yes',
            'keep_open': 'yes',
            'force_seekable': 'yes',
            'demuxer_seekable_cache': 'yes',
            'hr_seek': 'no',
            'hr_seek_framedrop': 'no',
            'cache': 'yes',
            'demuxer_max_bytes': '2048MiB',
            'demuxer_max_back_bytes': '2048MiB',
            'demuxer_lavf_o': 'fflags=+genpts+igndts',
            'demuxer_lavf_probesize': 32000000,
            'demuxer_lavf_analyzeduration': 10
        }
        kwargs = {**default_mpv_options, **self.mpv_kwargs}
        kwargs['title'] = self.streamer_name
        self.player = mpv.MPV(**kwargs)

        @self.player.event_callback('shutdown')
        def on_shutdown(event):
            if self.active:
                log(f"[Stream {self.stream_id}] MPV window closed. Terminating stream.")
                self.active = False
                self._stop_event.set()
                self._terminate_probe()
                self._terminate_downloader()

        def update_overlay():
            if self.stream_ended:
                return
            lines = []
            if self.recording:
                lines.append('Rec...')

            if self.clip_menu_active:
                lines.append("=== CLIP EXPORT MENU ===")
                start_display = seconds_to_hhmmss(self.clip_start_time) if self.clip_start_marked else "Not set"
                end_display = seconds_to_hhmmss(self.clip_end_time) if self.clip_end_time is not None else "Not set"
                lines.append(f"[s] Set Start : {start_display}")
                lines.append(f"[e] Set End   : {end_display}")
                lines.append("[3] Export MP4")
                lines.append("[4] Export WebP")
                lines.append("[Esc] Close Menu")
                if self.bytes_written == 0:
                    lines.append("[!] Recording is enabled by default.")

            self.player.osd_msg1 = "\n".join(lines)

        self._refresh_overlay_callback = update_overlay

        @self.player.python_stream(f'pystream{self.stream_id}')
        def read_stream():
            gen = self._stream_generation
            q = self.current_stream_queue
            while self.active and self._stream_generation == gen:
                try:
                    chunk = q.get(timeout=0.2)
                    if chunk is None:
                        break
                    if chunk:
                        yield chunk
                except queue.Empty:
                    continue
                except Exception:
                    break

        @self.player.on_key_press('q')
        def quit_stream():
            log(f"[Stream {self.stream_id}] Closed via 'q' key. Saving recording and exiting...")
            self.abandon = False
            self.active = False
            self._stop_event.set()
            self._terminate_probe()
            self._terminate_downloader()
            try:
                self.player.quit()
            except Exception:
                pass

        @self.player.on_key_press('alt+q')
        def delete_vod():
            log(f"[Stream {self.stream_id}] Stream deleted via 'alt+q' hotkey.")
            self.abandon = True
            self.active = False
            self._stop_event.set()
            self._terminate_probe()
            self._terminate_downloader()
            try:
                self.player.quit()
            except Exception:
                pass

        @self.player.on_key_press('alt+c')
        def skip_to_live():
            if self.stream_ended:
                self._show_player_text("Stream ended (waiting for resume)")
                return
            try:
                self.player.pause = False
                state = getattr(self.player, 'demuxer_cache_state', None) or {}
                ranges = state.get('seekable-ranges') or []
                if ranges:
                    target = ranges[-1].get('end')
                    if target is not None:
                        self.player.seek(max(0.0, target - 1.0), 'absolute')
                        self._show_player_text("Live")
                        return
                self.player.command('seek', 999999, 'absolute')
                self._show_player_text("Live")
            except Exception as e:
                log(f"[Stream {self.stream_id}] Live skip error: {e}")

        def set_start_point():
            self.clip_start_time = self.player.time_pos or 0.0
            self.clip_start_marked = True
            self._show_player_text(f"Start marked at: {seconds_to_hhmmss(self.clip_start_time)}")
            update_overlay()

        def set_end_point():
            self.clip_end_time = self.player.time_pos or 0.0
            self._show_player_text(f"End marked at:   {seconds_to_hhmmss(self.clip_end_time)}")
            update_overlay()

        def trigger_export(format_type: str):
            if not self.clip_start_marked:
                self._show_player_text("Warning: Start time not marked!", duration=3000)
                return

            if self.clip_end_time is None:
                self._show_player_text("Warning: End time not marked!", duration=3000)
                return

            if self.clip_start_time >= self.clip_end_time:
                self._show_player_text("Warning: Start time must be before End time!", duration=3000)
                return

            if not self.file_path or not self.file_path.exists():
                self._show_player_text("Error: No recorded stream data yet.", duration=3500)
                return

            with self._muxer_lock:
                if self.muxer and self.muxer.stdin:
                    try:
                        self.muxer.stdin.flush()
                    except Exception:
                        pass

            self.clip_menu_active = False
            update_overlay()

            threading.Thread(
                target=self._export_clip_worker,
                args=(self.clip_start_time, self.clip_end_time, format_type),
                daemon=True
            ).start()

        @self.player.on_key_press('alt+e')
        def toggle_clip_menu():
            if self.stream_ended:
                self._show_player_text("Stream ended - clip menu unavailable")
                return
            self.clip_menu_active = not self.clip_menu_active
            update_overlay()

        @self.player.on_key_press('e')
        def on_press_e():
            if self.clip_menu_active and not self.stream_ended:
                set_end_point()

        @self.player.on_key_press('s')
        def on_press_s():
            if self.clip_menu_active and not self.stream_ended:
                set_start_point()

        @self.player.on_key_press('3')
        def on_press_3():
            if self.clip_menu_active and not self.stream_ended:
                trigger_export('mp4')

        @self.player.on_key_press('4')
        def on_press_4():
            if self.clip_menu_active and not self.stream_ended:
                trigger_export('webp')

        @self.player.on_key_press('esc')
        def on_press_esc():
            if self.clip_menu_active:
                self.clip_menu_active = False
                update_overlay()

        @self.player.on_key_press('alt+b')
        def open_in_browser():
            log(f"[Stream {self.stream_id}] Opening URL in browser.")
            webbrowser.open(self.url)

        @self.player.on_key_press('alt+1')
        def resize_1():
            geo = str(self.mpv_kwargs.get('geometry', '40%'))
            self.player.geometry = geo
            log(f"[Stream {self.stream_id}] Resized to default ({geo})")

        @self.player.on_key_press('alt+2')
        def resize_2():
            w = self.player.osd_width
            h = self.player.osd_height
            if w and h:
                self.player.geometry = f"{int(w * 0.5)}x{int(h * 0.5)}"
                log(f"[Stream {self.stream_id}] Resized to 50% of current size")

        @self.player.on_key_press('alt+3')
        def resize_3():
            w = self.player.osd_width
            h = self.player.osd_height
            if w and h:
                self.player.geometry = f"{int(w / 3)}x{int(h / 3)}"
                log(f"[Stream {self.stream_id}] Resized to 33% of current size")

        for panic_key in ('alt+`', 'ctrl+`', 'alt+~', 'ctrl+~'):
            @self.player.on_key_press(panic_key)
            def on_mpv_panic():
                self.manager.request_boss_key_toggle()

    def _execute_taskbar_hiding(self):
        for _ in range(40):
            if not self.active:
                return
            if self._ensure_hwnd():
                return
            time.sleep(0.25)

    def _start_downloader_session(self):
        dl_queue = queue.Queue(maxsize=256)
        session_stop = threading.Event()
        dl_cmd = [self.yt_dlp_path, '-o', '-', self.url]

        try:
            proc = subprocess.Popen(
                dl_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=CREATION_FLAGS
            )
        except FileNotFoundError:
            log(f"[Stream {self.stream_id}] CRITICAL: yt-dlp executable not found at {self.yt_dlp_path}")
            return None, None, None

        self.downloader = proc

        def reader():
            try:
                while self.active and not session_stop.is_set():
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        break
                    while self.active and not session_stop.is_set():
                        try:
                            dl_queue.put(chunk, timeout=0.5)
                            break
                        except queue.Full:
                            continue
            except Exception:
                pass
            finally:
                if self.active and not session_stop.is_set():
                    while self.active and not session_stop.is_set():
                        try:
                            dl_queue.put(None, timeout=0.5)
                            break
                        except queue.Full:
                            try:
                                dl_queue.get_nowait()
                            except queue.Empty:
                                pass

        threading.Thread(target=reader, daemon=True).start()
        return proc, dl_queue, session_stop

    def _finalize_or_delete_recordings(self):
        time.sleep(0.1)
        all_paths = list(self.recorded_segments)
        if self.file_path and all(p != self.file_path for p, _ in all_paths):
            all_paths.append((self.file_path, self.final_file_path))

        for part_path, final_path in all_paths:
            if not part_path or not part_path.exists():
                continue
            try:
                file_size = part_path.stat().st_size
            except OSError:
                file_size = 0

            if self.abandon or file_size == 0:
                try:
                    part_path.unlink(missing_ok=True)
                    if self.abandon:
                        log(f"[Stream {self.stream_id}] Deleted abandoned file: {part_path.name}")
                except OSError:
                    log(f"[Stream {self.stream_id}] Error deleting file: {part_path.name}")
            else:
                target = get_unique_path(final_path) if final_path else part_path.with_suffix('')
                try:
                    part_path.replace(target)
                    log(f"[Stream {self.stream_id}] Saved recording: {target.name}")
                except OSError as e:
                    log(f"[Stream {self.stream_id}] Error finalizing {part_path.name} -> {target.name}: {e}")

    def _process_download_stream(self):
        try:
            while self.active:
                proc, dl_queue, session_stop = self._start_downloader_session()
                if proc is None:
                    self.active = False
                    if self.player:
                        try:
                            self.player.quit()
                        except Exception:
                            pass
                    return

                log(f"[Stream {self.stream_id}] Active and waiting for data chunks...")
                last_packet_time = time.monotonic()
                self._session_first_packet_time = None
                downloader_eof = False
                self.stall_seconds = 0

                if callable(self._refresh_overlay_callback):
                    try:
                        self._refresh_overlay_callback()
                    except Exception:
                        pass

                # Active receiving phase
                while self.active:
                    if not downloader_eof:
                        try:
                            item = dl_queue.get(timeout=0.5)
                        except queue.Empty:
                            elapsed = time.monotonic() - last_packet_time
                            self.stall_seconds = int(elapsed) if elapsed >= 5.0 else 0
                            if elapsed >= STALL_TIMEOUT_SEC:
                                log(f"[Stream {self.stream_id}] No packets received for {int(STALL_TIMEOUT_SEC)}s.")
                                break
                            continue

                        if item is None:
                            downloader_eof = True
                            log(f"[Stream {self.stream_id}] Source stream EOF. Waiting {int(STALL_TIMEOUT_SEC)}s since last packet...")
                            elapsed = time.monotonic() - last_packet_time
                            self.stall_seconds = int(elapsed) if elapsed >= 5.0 else 0
                            if elapsed >= STALL_TIMEOUT_SEC:
                                break
                            continue

                        now = time.monotonic()
                        if self._session_first_packet_time is None:
                            self._session_first_packet_time = now
                        last_packet_time = now
                        self.stall_seconds = 0

                        if self.active and self.recording and not self._muxer_failed:
                            if self.muxer is None:
                                self._start_muxer()
                            with self._muxer_lock:
                                mux = self.muxer
                                if mux and mux.stdin:
                                    try:
                                        mux.stdin.write(item)
                                        mux.stdin.flush()
                                        self.bytes_written += len(item)
                                    except (OSError, ValueError) as e:
                                        if self.active:
                                            log(f"[Stream {self.stream_id}] Muxer pipe closed: {e}. Preserving recorded data.")
                                        self._muxer_failed = True
                            if self._muxer_failed:
                                self._terminate_muxer()

                        self.current_stream_queue.put(item)
                    else:
                        if self._stop_event.wait(0.5):
                            break
                        elapsed = time.monotonic() - last_packet_time
                        self.stall_seconds = int(elapsed) if elapsed >= 5.0 else 0
                        if elapsed >= STALL_TIMEOUT_SEC:
                            break

                # Cleanly stop current downloader and finalize current muxer chunk without writing empty frames
                session_stop.set()
                if self._session_first_packet_time is not None:
                    self.recorded_duration_sec += max(0.0, last_packet_time - self._session_first_packet_time)
                    self._session_first_packet_time = None

                self._terminate_downloader()
                if self.abandon:
                    self._terminate_muxer()
                else:
                    self._close_muxer_gracefully()

                if not self.active:
                    break

                # Enter intermission and poll every 60 seconds for resume
                self._enter_intermission()

                while self.active and self.stream_ended:
                    wait_deadline = time.monotonic() + RESUME_CHECK_INTERVAL_SEC
                    while self.active and self.stream_ended:
                        remaining = wait_deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self.next_check_in = max(1, int(remaining))
                        if self._stop_event.wait(min(0.5, remaining)):
                            break

                    if not self.active:
                        break

                    self.checking_resume = True
                    self.next_check_in = 0
                    log(f"[Stream {self.stream_id}] Checking if stream resumed...")
                    resumed = self._check_stream_live()
                    self.checking_resume = False

                    if not self.active:
                        break

                    if resumed:
                        self._resume_from_intermission()
                        break
                    else:
                        self.next_check_in = int(RESUME_CHECK_INTERVAL_SEC)
                        log(f"[Stream {self.stream_id}] Stream still offline. Next check in {int(RESUME_CHECK_INTERVAL_SEC)}s.")
        finally:
            self.active = False
            self._stop_event.set()
            self._terminate_probe()
            self._terminate_downloader()
            if self.abandon:
                self._terminate_muxer()
            else:
                self._close_muxer_gracefully()

            if self.player:
                try:
                    self.player.terminate()
                except Exception:
                    pass

            self._finalize_or_delete_recordings()
            log(f"[Stream {self.stream_id}] Thread gracefully terminated.")

    def run(self):
        self._fetch_metadata()

        if not self.is_live:
            log(f"[Stream {self.stream_id}] Aborting: URL is a standard VOD, not an active live stream.")
            self.active = False
            return

        self._setup_player()
        self._prepare_new_recording_segment()

        self.player.play(f'python://pystream{self.stream_id}')
        threading.Thread(target=self._execute_taskbar_hiding, daemon=True).start()
        self._process_download_stream()


class StreamManager:
    def __init__(self):
        log("Initializing StreamManager...")
        self.streams = []
        self.counter = 0
        self.url_queue = queue.Queue()
        self.last_clipboard = ""
        self.last_clipboard_check = 0.0
        self.boss_key_active = False
        self.boss_key_toggle_requested = False
        self._last_boss_toggle_time = 0.0
        self._backtick_down = False
        self._boss_saved_rects = {}
        self._win_event_hook = None
        self._win_event_proc = None

        self.config = AppConfig()
        self.console = ConsoleManager()
        self.ui = OverlayUI(self.console.toggle, self.quit_program, self.request_boss_key_toggle)
        self.console.hide()

    def quit_program(self):
        self.ui.root.quit()

    def request_boss_key_toggle(self):
        now = time.time()
        if now - self._last_boss_toggle_time < 0.35:
            return
        self._last_boss_toggle_time = now
        self.boss_key_toggle_requested = True

    def get_saved_boss_rect(self, hwnd):
        return self._boss_saved_rects.get(hwnd)

    def _collect_mpv_hwnds(self):
        all_hwnds = set(get_all_mpv_hwnds())
        for s in self.streams:
            if s.hwnd:
                all_hwnds.add(s.hwnd)
        return all_hwnds

    def _enforce_boss_hide_on_hwnd(self, hwnd):
        if os.name != 'nt' or not hwnd:
            return
        user32 = ctypes.windll.user32
        h = wintypes.HWND(hwnd)
        if not user32.IsWindow(h):
            return
        # Save original rect only once per hidden session (ignore minimized/offscreen coords)
        if hwnd not in self._boss_saved_rects:
            rect = get_window_rect(hwnd)
            if rect and not user32.IsIconic(h) and rect[0] > -10000 and rect[1] > -10000:
                self._boss_saved_rects[hwnd] = rect
        boss_hide_window(hwnd)

    def _enforce_boss_hide_all(self):
        if os.name != 'nt' or not self.boss_key_active:
            return
        user32 = ctypes.windll.user32
        for hwnd in self._collect_mpv_hwnds():
            self._enforce_boss_hide_on_hwnd(hwnd)

        # Prune closed HWNDs
        for hwnd in list(self._boss_saved_rects.keys()):
            if not user32.IsWindow(wintypes.HWND(hwnd)):
                self._boss_saved_rects.pop(hwnd, None)
                _RGN_CLOAKED_HWNDS.discard(hwnd)

    def _setup_win_event_hook(self):
        if os.name != 'nt':
            return
        try:
            user32 = ctypes.windll.user32
            EVENT_OBJECT_SHOW = 0x8002
            OBJID_WINDOW = 0
            CHILDID_SELF = 0
            WINEVENT_OUTOFCONTEXT = 0x0000

            WINEVENTPROC = ctypes.WINFUNCTYPE(
                None,
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.HWND,
                wintypes.LONG,
                wintypes.LONG,
                wintypes.DWORD,
                wintypes.DWORD,
            )

            def win_event_callback(hWinEventHook, event, hwnd, idObject, idChild, dwEventThread, dwmsEventTime):
                try:
                    if not self.boss_key_active:
                        return
                    if idObject != OBJID_WINDOW or idChild != CHILDID_SELF or not hwnd:
                        return
                    if is_mpv_hwnd(hwnd):
                        self._enforce_boss_hide_on_hwnd(hwnd)
                except Exception:
                    pass

            self._win_event_proc = WINEVENTPROC(win_event_callback)
            user32.SetWinEventHook.argtypes = [
                wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                WINEVENTPROC, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD
            ]
            user32.SetWinEventHook.restype = wintypes.HANDLE
            self._win_event_hook = user32.SetWinEventHook(
                EVENT_OBJECT_SHOW,
                EVENT_OBJECT_SHOW,
                0,
                self._win_event_proc,
                os.getpid(),
                0,
                WINEVENT_OUTOFCONTEXT
            )
        except Exception as e:
            log(f"[Manager] WinEventHook setup warning: {e}")

    def _teardown_win_event_hook(self):
        if os.name == 'nt' and self._win_event_hook:
            try:
                user32 = ctypes.windll.user32
                user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
                user32.UnhookWinEvent.restype = wintypes.BOOL
                user32.UnhookWinEvent(self._win_event_hook)
            except Exception:
                pass
            self._win_event_hook = None
            self._win_event_proc = None

    def _process_boss_key(self):
        if self.boss_key_toggle_requested:
            self.boss_key_toggle_requested = False
            self.boss_key_active = not self.boss_key_active
            self.ui.set_boss_key_state(self.boss_key_active)

            if os.name == 'nt':
                all_hwnds = self._collect_mpv_hwnds()
                if self.boss_key_active:
                    self._boss_saved_rects.clear()
                    for hwnd in all_hwnds:
                        self._enforce_boss_hide_on_hwnd(hwnd)
                else:
                    for hwnd in all_hwnds:
                        saved_rect = self._boss_saved_rects.pop(hwnd, None)
                        boss_restore_window(hwnd, saved_rect)
                    self._boss_saved_rects.clear()

            state_str = "ACTIVATED: All windows hidden." if self.boss_key_active else "DEACTIVATED: Windows restored."
            log(f"Boss Key {state_str}")

    def _monitor_clipboard(self):
        now = time.time()
        if now - self.last_clipboard_check < 0.5:
            return
        self.last_clipboard_check = now

        try:
            current_clipboard = pyperclip.paste()
            if not current_clipboard:
                return

            current_clipboard = current_clipboard.strip()
            if current_clipboard == self.last_clipboard:
                return

            self.last_clipboard = current_clipboard
            if validators.url(current_clipboard):
                url_lower = current_clipboard.lower()
                if any(domain in url_lower for domain in self.config.auto_domains):
                    compare_url = current_clipboard.rstrip('/')
                    is_active = any(s.url.rstrip('/') == compare_url for s in self.streams if s.is_alive())
                    in_queue = compare_url in [u.rstrip('/') for u in list(self.url_queue.queue)]

                    if not is_active and not in_queue:
                        log(f"[Manager] AutoDomain matched from clipboard: {url_lower}")
                        self.url_queue.put(current_clipboard)
                    else:
                        log(f"[Manager] Ignored duplicate URL: {current_clipboard}")
        except Exception as e:
            log(f"[Manager] Clipboard access warning: {e}")

    def _spawn_workers(self):
        while not self.url_queue.empty():
            url = self.url_queue.get()
            self.counter += 1
            output_dir = self.config.get_output_dir(url)
            worker = StreamWorker(
                url,
                self.counter,
                output_dir,
                self.config.metadata_map,
                self.config.mpv_kwargs,
                self.config.yt_dlp_path,
                self
            )
            self.streams.append(worker)
            worker.start()

    def update_loop(self):
        self._process_boss_key()
        if self.boss_key_active:
            self._enforce_boss_hide_all()
        self._monitor_clipboard()
        self._spawn_workers()

        self.streams = [s for s in self.streams if s.is_alive()]
        self.ui.update_streams_display(self.streams)
        self.ui.root.after(100, self.update_loop)

    def _setup_hotkeys(self):
        backtick_scans = {41, 0x29}
        try:
            for sc in keyboard.key_to_scan_codes('`'):
                backtick_scans.add(sc)
            for sc in keyboard.key_to_scan_codes('~'):
                backtick_scans.add(sc)
        except Exception:
            pass

        if os.name == 'nt':
            try:
                sc_mapped = ctypes.windll.user32.MapVirtualKeyW(0xC0, 0)
                if sc_mapped:
                    backtick_scans.add(sc_mapped)
            except Exception:
                pass

        def is_backtick(e):
            if getattr(e, 'name', None) in ('`', '~', 'grave', 'asciitilde'):
                return True
            sc = getattr(e, 'scan_code', None)
            if sc in backtick_scans:
                return True
            if os.name == 'nt' and sc:
                try:
                    if ctypes.windll.user32.MapVirtualKeyW(sc, 1) == 0xC0:
                        return True
                except Exception:
                    pass
            return getattr(e, 'vk', None) == 192

        def is_alt_pressed():
            if os.name == 'nt':
                u32 = ctypes.windll.user32
                return bool(
                    (u32.GetAsyncKeyState(0x12) & 0x8000)
                    or (u32.GetAsyncKeyState(0xA4) & 0x8000)
                    or (u32.GetAsyncKeyState(0xA5) & 0x8000)
                )
            return keyboard.is_pressed('alt') or keyboard.is_pressed('alt gr')

        def is_ctrl_pressed():
            if os.name == 'nt':
                u32 = ctypes.windll.user32
                return bool(
                    (u32.GetAsyncKeyState(0x11) & 0x8000)
                    or (u32.GetAsyncKeyState(0xA2) & 0x8000)
                    or (u32.GetAsyncKeyState(0xA3) & 0x8000)
                )
            return keyboard.is_pressed('ctrl')

        def on_key_event(e):
            if not is_backtick(e):
                return

            if e.event_type == keyboard.KEY_DOWN:
                if not self._backtick_down:
                    self._backtick_down = True
                    if is_ctrl_pressed() or is_alt_pressed():
                        self.request_boss_key_toggle()
            elif e.event_type == keyboard.KEY_UP:
                self._backtick_down = False

        keyboard.hook(on_key_event)

        for hk in ('alt+`', 'ctrl+`', 'alt+~', 'ctrl+~'):
            try:
                keyboard.add_hotkey(hk, self.request_boss_key_toggle)
            except Exception:
                pass

    def run(self):
        self._setup_hotkeys()
        self._setup_win_event_hook()
        log("Starting main update loop...")
        self.update_loop()

        try:
            self.ui.root.mainloop()
        except KeyboardInterrupt:
            log("Keyboard interrupt received. Initiating cleanup...")
        finally:
            self.cleanup()

    def cleanup(self):
        log("Initiating cleanup sequence...")
        self._teardown_win_event_hook()
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        for s in self.streams:
            s.stop()
        for s in self.streams:
            if s.is_alive():
                s.join(timeout=3)
        log("Cleanup complete. Shutting down.")


manager = None


def emergency_exit_handler():
    global manager
    if manager:
        manager.cleanup()


if __name__ == '__main__':
    signal.signal(signal.SIGINT, lambda sig, frame: manager.quit_program() if manager else sys.exit(0))
    signal.signal(signal.SIGTERM, lambda sig, frame: manager.quit_program() if manager else sys.exit(0))
    atexit.register(emergency_exit_handler)

    if os.name == 'nt':
        def win_ctrl_handler(ctrl_type):
            emergency_exit_handler()
            return False

        WIN_CTRL_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        _win_handler = WIN_CTRL_PROC(win_ctrl_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_win_handler, True)

    try:
        manager = StreamManager()
        manager.run()
    except Exception as e:
        log(f"FATAL ERROR: {str(e)}")
        traceback.print_exc()
        input("\nPress Enter to exit...")