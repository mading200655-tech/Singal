"""Embed the real Signal Desktop window (or its official download page)."""

from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import time
import tkinter as tk
import webbrowser
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox
from typing import TYPE_CHECKING

import app_config
import browser_extension
import cdp
from plugin_utils import terminate_stale_signal
from ui_kit import COLORS, UI_FONT
from web_login import find_browser_executable

if TYPE_CHECKING:
    from login_instances import LoginInstance
    from workspace import Workspace

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_USER32 = ctypes.windll.user32
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_USER32.EnumWindows.argtypes = [_ENUM, wintypes.LPARAM]
_USER32.EnumWindows.restype = wintypes.BOOL
_USER32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_USER32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
_USER32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_USER32.GetAncestor.restype = wintypes.HWND
_USER32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_USER32.IsZoomed.argtypes = [wintypes.HWND]
_USER32.IsZoomed.restype = wintypes.BOOL
_USER32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


_USER32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
_USER32.SetWindowPlacement.restype = wintypes.BOOL
_USER32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_USER32.MoveWindow.argtypes = [
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.BOOL,
]
_SIGNAL_URL = "https://signal.org/download/"

_SIGNAL_GUIDE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>安装 Signal 桌面版</title>
<style>
body{margin:0;background:#f7f9fc;color:#1f2937;
 font:15px "Microsoft YaHei UI",sans-serif;display:flex;
 align-items:center;justify-content:center;min-height:100vh}
.box{max-width:640px;padding:36px 40px;background:#fff;border-radius:14px;
 box-shadow:0 8px 30px rgba(0,0,0,.08)}
h1{color:#3a76f0;margin:0 0 8px;font-size:24px}
p{line-height:1.8;color:#4b5563}
ol{line-height:2;color:#374151;padding-left:22px}
a.btn{display:inline-block;margin:8px 8px 0 0;padding:10px 18px;
 background:#3a76f0;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold}
a.alt{background:#e8eefc;color:#1d4ed8}
.note{margin-top:22px;padding:12px 14px;background:#fff7ed;
 border-left:4px solid #f59e0b;border-radius:6px;font-size:13px;color:#92400e}
</style></head><body><div class="box">
<h1>便携 Signal 运行时缺失</h1>
<p>插件目录中的 <strong>runtime 文件夹</strong> 没有找到完整的 Signal 程序。
本插件设计上<strong>不需要在电脑上安装 Signal 桌面版</strong>，
请把插件包里的 runtime 文件夹放回插件目录（或重新复制整个插件文件夹）。</p>
<ol>
  <li>确认插件目录结构：插件文件夹 / runtime / Signal.exe、resources.pak。</li>
  <li>放好后点击页面顶部的 <strong>【重新检测】</strong>按钮。</li>
</ol>
<p style="color:#b91c1c"><strong>注意：请保持 Signal 8.36.0 或更新版本。</strong>
旧版本（如 8.28.0）存在点击聊天打不开会话的问题。</p>
<a class="btn" href="https://updates.signal.org/desktop/signal-desktop-win-x64-8.36.0.exe" target="_blank">直接下载 Signal 8.36.0（官方）</a>
<a class="btn alt" href="https://signal.org/download/" target="_blank">Signal 官方下载页</a>
<a class="btn alt" href="https://github.com/signalapp/Signal-Desktop/releases/latest" target="_blank">GitHub（备用）</a>
<div class="note">安装完成并打开过一次 Signal 后，回到本程序点击顶部
【重新检测】。如果官网打不开，请直接使用上面的“直接下载”按钮。</div>
</div></body></html>"""


def _write_signal_guide(profile: Path) -> str:
    path = profile / "signal_install_guide.html"
    try:
        path.write_text(_SIGNAL_GUIDE_HTML, encoding="utf-8")
        return path.as_uri()
    except OSError:
        return _SIGNAL_URL


_GA_PARENT = 1
_WS_MAXIMIZE = 0x01000000
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_FRAMECHANGED = 0x0020
_SW_SHOWNORMAL = 1


def _windows() -> set[int]:
    found: set[int] = set()

    def callback(hwnd, _lparam):
        # Include hidden windows: Signal sometimes starts with a hidden
        # window; filtering by IsWindowVisible made it undetectable.
        buffer = ctypes.create_unicode_buffer(64)
        _USER32.GetClassNameW(hwnd, buffer, 64)
        if buffer.value == "Chrome_WidgetWin_1":
            found.add(hwnd)
        return True

    _USER32.EnumWindows(_ENUM(callback), 0)
    return found


def _all_visible() -> set[int]:
    found: set[int] = set()

    def callback(hwnd, _lparam):
        if _USER32.IsWindowVisible(hwnd):
            found.add(hwnd)
        return True

    _USER32.EnumWindows(_ENUM(callback), 0)
    return found


_SIGNAL_EXE_CACHE: str | None | bool = None
# Portable runtime shipped inside the plugin folder. CrossBorder Desk starts
# this private copy directly, so Signal Desktop never has to be installed on
# the computer. All chat data is kept in the instance profile directory.
_PLUGIN_DIR = Path(__file__).resolve().parent
_PORTABLE_EXE = _PLUGIN_DIR / "runtime" / "Signal.exe"
# Signal 8.28.0 (and older) has a bug where clicking a chat does not open the
# conversation. Official 8.36.0+ fixes it.
_MIN_SIGNAL_VERSION = (8, 36)


def _file_version(path: Path) -> tuple[int, ...]:
    try:
        version = ctypes.windll.version
        size = version.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ()
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(path), None, size, buffer):
            return ()

        class FixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        pointer = ctypes.c_void_p()
        length = wintypes.DWORD()
        if not version.VerQueryValueW(
            buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)
        ):
            return ()
        info = ctypes.cast(pointer, ctypes.POINTER(FixedFileInfo)).contents
        return (
            info.dwFileVersionMS >> 16,
            info.dwFileVersionMS & 0xFFFF,
            info.dwFileVersionLS >> 16,
        )
    except Exception:  # noqa: BLE001
        return ()


def find_signal_executable() -> str | None:
    """Locate the real Signal Desktop executable quickly and reliably.

    Only standard install locations and the Windows uninstall registry are
    checked. Recursive scanning of Program Files / LOCALAPPDATA is avoided:
    it took 15-60 seconds and could pick up an unrelated Signal.exe bundled
    inside another application, which then fails to launch (the "retry" bug).
    """
    global _SIGNAL_EXE_CACHE
    # Support override: useful for testing/forcing the install-guide fallback.
    if os.environ.get("CBD_FORCE_SIGNAL_WEB", "").strip() == "1":
        _SIGNAL_EXE_CACHE = ""
        return None
    if _SIGNAL_EXE_CACHE is not None:
        return _SIGNAL_EXE_CACHE or None

    # Highest priority: the portable runtime bundled with this plugin.
    # It is an official Signal 8.36.0 build, so no version rejection needed.
    if _PORTABLE_EXE.is_file() and (_PORTABLE_EXE.parent / "resources.pak").is_file():
        _SIGNAL_EXE_CACHE = str(_PORTABLE_EXE)
        return _SIGNAL_EXE_CACHE

    local = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    candidates = [
        Path(pf) / "Signal" / "Signal.exe",
        Path(pf86) / "Signal" / "Signal.exe",
        Path(local) / "Programs" / "signal-desktop" / "Signal.exe",
        Path(local) / "Programs" / "Signal" / "Signal.exe",
        Path(local) / "Signal" / "Signal.exe",
    ]

    # Windows uninstall registry is the authoritative source for installed apps.
    try:
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (
                r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
            ):
                try:
                    key = winreg.OpenKey(hive, sub)
                except OSError:
                    continue
                index = 0
                while True:
                    try:
                        child = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        ckey = winreg.OpenKey(key, child)
                        name = str(winreg.QueryValueEx(ckey, "DisplayName")[0])
                        if "signal" in name.lower():
                            for value in ("InstallLocation", "DisplayIcon"):
                                try:
                                    raw = (
                                        str(winreg.QueryValueEx(ckey, value)[0])
                                        .strip()
                                        .strip('"')
                                    )
                                except OSError:
                                    continue
                                if value == "DisplayIcon":
                                    raw = raw.split(",")[0]
                                path = Path(raw)
                                if path.is_dir():
                                    candidates.insert(0, path / "Signal.exe")
                                elif path.is_file():
                                    candidates.insert(0, path)
                        winreg.CloseKey(ckey)
                    except OSError:
                        pass
                winreg.CloseKey(key)
    except Exception:  # noqa: BLE001, S110 - registry is best-effort only
        pass

    # Shallow, bounded search for per-user installs (no recursive rglob).
    try:
        programs = Path(local) / "Programs"
        if programs.is_dir():
            candidates.extend(sorted(programs.glob("*/Signal.exe"))[:8])
            candidates.extend(sorted(programs.glob("*/signal/Signal.exe"))[:8])
    except OSError:
        pass

    seen: set[str] = set()
    for candidate in candidates:
        try:
            path = candidate.resolve()
        except OSError:
            continue
        key = str(path).lower()
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        # A real Signal/Electron install always ships resources.pak. This
        # rejects stray Signal.exe files that cannot actually run.
        if not (path.parent / "resources.pak").is_file():
            continue
        # Reject old Signal builds with the broken chat-click behaviour.
        ver = _file_version(path)
        if ver and ver[:2] < _MIN_SIGNAL_VERSION:
            continue
        _SIGNAL_EXE_CACHE = str(path)
        return _SIGNAL_EXE_CACHE
    _SIGNAL_EXE_CACHE = ""
    return None


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


def process_tree(root_pid: int) -> set[int]:
    """Return root pid plus all descendants, using an in-process snapshot."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == -1:
        return {root_pid}
    pids = {root_pid}
    try:
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        if kernel32.Process32First(snapshot, ctypes.byref(entry)):
            while True:
                if entry.th32ParentProcessID in pids:
                    pids.add(int(entry.th32ProcessID))
                if not kernel32.Process32Next(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


class SignalLoginView(tk.Frame):
    """A normal app tab that hosts the real Signal desktop window."""

    def __init__(
        self, master: tk.Misc, workspace: Workspace, instance: LoginInstance
    ):
        super().__init__(master, bg=COLORS["content_top"])
        self.ws = workspace
        self.instance = instance
        self.proc: subprocess.Popen | None = None
        self.hwnd: int | None = None
        self._poll_after: str | None = None
        self._watchdog_after: str | None = None
        self._watchdog_deadline = 0.0
        self._container: tk.Frame | None = None
        self._status = tk.StringVar(value="正在启动 Signal…")
        self._closed = False
        self._translator: cdp.TranslatorBridge | None = None

        # Signal already renders its own logo; keep this tab free of extra
        # chrome so the embedded page gets the maximum usable height.
        self._outer = tk.Frame(self, bg=COLORS["content_top"])
        self._outer.pack(fill="both", expand=True, padx=14, pady=(8, 10))
        self._container = tk.Frame(
            self._outer,
            bg=COLORS["content_top"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self._container.pack_propagate(False)
        self._container.pack(side="top", anchor="nw")
        # Visible progress / failure overlay (the old status variable was
        # never shown anywhere, so failures looked like a frozen blank tab).
        self._status_label = tk.Label(
            self._container,
            textvariable=self._status,
            bg=COLORS["content_top"],
            fg="#cbd5e1",
            font=(UI_FONT, 11),
            wraplength=420,
            justify="center",
        )
        self._status_label.place(relx=0.5, rely=0.48, anchor="center")
        self._retry_button = tk.Button(
            self._container,
            text="重试",
            command=self._retry_start,
            bg="#2563eb",
            fg="#ffffff",
            relief="flat",
            font=(UI_FONT, 10, "bold"),
            padx=18,
            pady=6,
        )
        # Persistent guidance banner for the "Signal Desktop not installed"
        # fallback. Without it the user only sees a download webpage and has
        # no idea that an install + re-detect is required.
        self._banner_height = 0
        self._banner = tk.Frame(self._container, bg="#1e3a5f")
        tk.Label(
            self._banner,
            text="便携 Signal 运行时缺失：请确认插件目录内有 runtime 文件夹，然后点击【重新检测】",
            bg="#1e3a5f",
            fg="#ffffff",
            font=(UI_FONT, 10),
            wraplength=520,
            justify="left",
        ).pack(side="left", padx=10, pady=6, fill="x", expand=True)
        tk.Button(
            self._banner,
            text="重新检测",
            command=self._redetect_signal,
            bg="#2563eb",
            fg="#ffffff",
            relief="flat",
            font=(UI_FONT, 9, "bold"),
            padx=10,
            pady=3,
        ).pack(side="right", padx=(4, 8), pady=6)
        self._grip = tk.Label(
            self._outer,
            text="◢",
            bg="#7ea6d8",
            fg="#ffffff",
            font=(UI_FONT, 10, "bold"),
            cursor="bottom_right_corner",
            padx=2,
            pady=0,
        )
        self._grip.place(relx=1.0, rely=1.0, anchor="se")
        # Escape hatch for a corrupted Signal profile (empty chat rows that
        # cannot be opened): back up and rebuild the profile on demand.
        tk.Button(
            self._outer,
            text="重置 Signal 数据",
            command=self._reset_signal_data,
            bg="#7f1d1d",
            fg="#ffffff",
            relief="flat",
            font=(UI_FONT, 9),
            padx=8,
            pady=3,
        ).place(relx=1.0, rely=0.0, anchor="ne")
        self._grip.bind("<Button-1>", self._start_resize)
        self._grip.bind("<B1-Motion>", self._on_resize)
        self._grip.bind("<Double-Button-1>", lambda _event: self.fit_host())
        self._outer.bind("<Configure>", self._on_outer_configure, add="+")
        self._manual_size = False
        toplevel = self.winfo_toplevel()
        toplevel.bind("<Map>", self._on_root_map, add="+")
        toplevel.bind("<Configure>", self._on_root_configure, add="+")
        self.after(120, self.fit_host)
        self.after(160, self._start)

    def _on_root_map(self, _event=None) -> None:
        self.after(180, self._refresh_embed)

    def _on_root_configure(self, _event=None) -> None:
        self.after_idle(self._refresh_embed)

    def _refresh_embed(self) -> None:
        if not self.winfo_exists() or not self._container.winfo_exists():
            return
        if not self._manual_size:
            self.fit_host()
        self._resize()
        if self.hwnd and _USER32.IsWindow(self.hwnd):
            _USER32.ShowWindow(self.hwnd, 9)
            _USER32.ShowWindow(self.hwnd, 5)
            width = self._container.winfo_width()
            height = self._container.winfo_height()
            if width > 20 and height > 20:
                offset = getattr(self, "_banner_height", 0)
                _USER32.MoveWindow(
                    self.hwnd, 0, offset, width - 1, height - offset - 1, True
                )
                self.after(80, self._resize)

    def _place_grip(self) -> None:
        if not self._grip.winfo_exists():
            return
        width = self._container.winfo_width()
        height = self._container.winfo_height()
        self._grip.place(x=max(0, width - 16), y=max(0, height - 14))

    def fit_host(self) -> None:
        """Size the embedded window to the available page area."""
        if not self._outer.winfo_exists():
            return
        width = max(480, self._outer.winfo_width() - 2)
        height = max(660, self._outer.winfo_height() - 2)
        self._container.configure(width=width, height=height)
        self._manual_size = False
        self._place_grip()
        self._resize()

    def _on_outer_configure(self, _event=None) -> None:
        if self._manual_size:
            self._place_grip()
            return
        self.after_idle(self.fit_host)

    def _start_resize(self, event) -> None:
        self._resize_origin = (
            event.x_root,
            event.y_root,
            self._container.winfo_width(),
            self._container.winfo_height(),
        )

    def _on_resize(self, event) -> None:
        if not hasattr(self, "_resize_origin"):
            return
        start_x, start_y, width, height = self._resize_origin
        new_width = max(400, width + event.x_root - start_x)
        new_height = max(300, height + event.y_root - start_y)
        self._manual_size = True
        self._container.configure(width=int(new_width), height=int(new_height))
        self._place_grip()
        self._resize()

    @staticmethod
    def _reset_signal_window_state(profile: Path, width: int, height: int) -> None:
        """Force Signal to launch with a normal-sized window, not a saved one."""
        path = profile / "ephemeral.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        window = data.get("window") if isinstance(data.get("window"), dict) else {}
        window.update(
            {
                "maximized": False,
                "fullscreen": False,
                "width": width,
                "height": height,
                "x": -32000,
                "y": -32000,
            }
        )
        data["window"] = window
        try:
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def _reset_signal_data(self) -> None:
        """Back up and rebuild the Signal profile to repair corrupted chats."""
        if not messagebox.askyesno(
            "重置 Signal 数据",
            "这会清除本电脑的 Signal 登录和本地缓存，之后需要用手机重新扫码登录。\n"
            "原数据会自动备份到同级目录，不会直接删除。\n\n确定继续吗？",
        ):
            return
        profile = self.instance.profile_dir / "signal-desktop"
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                (
                    "Get-CimInstance Win32_Process -Filter \"Name='Signal.exe'\" | "
                    "Where-Object { $_.CommandLine -and $_.CommandLine.Contains('signal-desktop') } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                ),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
            timeout=10,
            check=False,
        )
        time.sleep(2)
        if profile.exists():
            backup = profile.parent / (
                "signal-desktop-backup-" + time.strftime("%Y%m%d-%H%M%S")
            )
            try:
                profile.rename(backup)
            except OSError as exc:
                messagebox.showerror("重置失败", str(exc))
                return
        global _SIGNAL_EXE_CACHE
        _SIGNAL_EXE_CACHE = None
        self.hwnd = None
        self.proc = None
        self._status.set("Signal 数据已重置，正在重新打开…")
        self.after(600, self._start)

    def _redetect_signal(self) -> None:
        """Re-run detection so an install completed after opening is picked up."""
        global _SIGNAL_EXE_CACHE
        _SIGNAL_EXE_CACHE = None
        self._banner.place_forget()
        self._banner_height = 0
        self._retry_start()

    def _retry_start(self) -> None:
        self._retry_button.place_forget()
        self._status.set("正在重新启动 Signal…")
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass
        self.hwnd = None
        self.after(120, self._start)

    def _start(self) -> None:
        terminate_stale_signal(self.instance.profile_dir.parent)
        before = _windows()
        signal_exe = find_signal_executable()
        profile = self.instance.profile_dir / "signal-desktop"
        profile.mkdir(parents=True, exist_ok=True)
        width = max(900, self._container.winfo_width())
        height = max(660, self._container.winfo_height())
        self._reset_signal_window_state(profile, width, height)

        self._fallback = not signal_exe
        self._banner.place_forget()
        self._banner_height = 0
        if signal_exe:
            args = [
                signal_exe,
                "--windowMode=embed",
                "--window-position=-32000,-32000",
                f"--window-size={width},{height}",
                f"--user-data-dir={profile}",
            ]
            deadline = time.time() + 75
            keyword = "signal"
            self._status.set("正在启动插件内置的便携版 Signal…")
        else:
            browser = find_browser_executable()
            if not browser:
                webbrowser.open(_SIGNAL_URL, new=2)
                self._status.set("未找到浏览器，已在默认浏览器打开 Signal 下载页。")
                return
            guide_url = _write_signal_guide(profile)
            args = [
                browser,
                f"--app={guide_url}",
                f"--user-data-dir={profile}",
                "--no-first-run",
                "--no-default-browser-check",
                "--window-size=1180,860",
            ]
            deadline = time.time() + 25
            keyword = "signal"
            self._status.set("便携运行时不可用，已打开说明页…")

        # Expose CDP so the same translation bridge used by WhatsApp can be
        # injected into Signal (it is a Chromium/Electron app).
        debug_port = 0
        if app_config.TRANSLATION_CONFIG and app_config.TRANSLATION_CONFIG.get("token"):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                debug_port = probe.getsockname()[1]
            args.append(f"--remote-debugging-port={debug_port}")

        try:
            self.proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            self._status.set(f"无法启动：{exc}")
            return
        self._before = before
        self._keyword = keyword
        self._deadline = deadline
        # Electron apps often spawn the real window from a child process, so
        # track the whole tree instead of only the launcher PID.
        self._pids = process_tree(self.proc.pid)
        self._watchdog_deadline = time.time() + 120
        self._poll_after = self.after(150, self._poll)
        if debug_port:
            self._start_translator(debug_port)

    def _start_translator(self, port: int) -> None:
        config = dict(app_config.TRANSLATION_CONFIG or {})
        config.pop("api_key", None)
        script = browser_extension.script_for_config(config)

        def do_translate(text: str, target: str) -> str:
            from translation import translate_google_free

            return translate_google_free(text, target)

        def config_provider() -> dict:
            return {
                key: value
                for key, value in (app_config.TRANSLATION_CONFIG or {}).items()
                if key != "api_key"
            }

        self._translator = cdp.TranslatorBridge(
            port,
            "background.html",
            script,
            do_translate,
            stop=lambda: self._closed,
            config_provider=config_provider,
        )
        self._translator.start()

    def _window_pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _pid_exe(self, pid: int) -> str:
        if not pid:
            return ""
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return ""
            buffer = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            ok = kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            )
            kernel32.CloseHandle(handle)
            return buffer.value if ok else ""
        except Exception:  # noqa: BLE001
            return ""

    def _window_matches(self, hwnd: int) -> bool:
        """Only accept our own Signal/Chrome window - never a random window.

        A previous 'new window' fallback wrongly embedded an unrelated Chrome
        window (the OpenCode page) into the Signal tab.
        """
        pid = self._window_pid(hwnd)
        if pid and pid in getattr(self, "_pids", set()):
            return True
        title = ctypes.create_unicode_buffer(256)
        _USER32.GetWindowTextW(hwnd, title, 256)
        if "signal" not in title.value.lower():
            return False
        exe = self._pid_exe(pid).lower()
        return exe.endswith(("signal.exe", "chrome.exe"))

    def _find_window(self) -> int | None:
        matches: list[tuple[int, int, int]] = []
        for hwnd in sorted(_windows()):
            rect = wintypes.RECT()
            _USER32.GetWindowRect(hwnd, ctypes.byref(rect))
            area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
            if area < 240 * 180:
                continue
            if not self._window_matches(hwnd):
                continue
            pid = self._window_pid(hwnd)
            score = 3 if pid in getattr(self, "_pids", set()) else 2
            matches.append((score, area, hwnd))
        if not matches:
            return None
        matches.sort(reverse=True)
        return matches[0][2]

    def _poll(self) -> None:
        self._poll_after = None
        hwnd = self._find_window()
        if hwnd:
            self._attach(hwnd)
            self._status.set("Signal 已嵌入程序 · 请用手机扫码登录")
            self._watchdog_after = self.after(1500, self._watchdog)
            return
        if (
            self.proc is not None
            and self.proc.poll() is not None
            and len(getattr(self, "_pids", set())) <= 1
        ):
            self._status.set(
                "Signal 启动失败，请点击“重试”，或检查插件 runtime 文件夹是否完整"
            )
            self._retry_button.place(relx=0.5, rely=0.58, anchor="center")
            return
        if time.time() < self._deadline:
            self._poll_after = self.after(150, self._poll)
        else:
            self._status.set("启动超时，请点击“重试”；运行时缺失时会打开说明页")
            self._retry_button.place(relx=0.5, rely=0.58, anchor="center")

    def _watchdog(self) -> None:
        self._watchdog_after = None
        if time.time() >= self._watchdog_deadline:
            return
        if self._container is None or not self._container.winfo_exists():
            return
        container_id = self._container.winfo_id()
        attached = bool(
            self.hwnd
            and _USER32.IsWindow(self.hwnd)
            and _USER32.GetAncestor(self.hwnd, _GA_PARENT) == container_id
        )
        if not attached:
            hwnd = self._find_window()
            if hwnd:
                self._attach(hwnd)
        elif not self._window_matches(self.hwnd):
            # Self-heal: an older build may have embedded an unrelated window.
            try:
                _USER32.SetParent(self.hwnd, None)
            except OSError:
                pass
            self.hwnd = None
            self._last_size = None
            self._placement_done = False
            self._status.set("正在重新识别 Signal 窗口…")
        else:
            self._resize()
        self._watchdog_after = self.after(1500, self._watchdog)

    def _attach(self, hwnd: int) -> None:
        # Final guard: never embed a window that isn't ours.
        if not self._window_matches(hwnd):
            return
        GWL_STYLE = -16
        WS_CAPTION = 0x00C00000
        WS_THICKFRAME = 0x00040000
        style = _USER32.GetWindowLongW(hwnd, GWL_STYLE)
        # Do NOT add WS_CHILD: Chromium/Electron renders blank with it.
        style &= ~(WS_CAPTION | WS_THICKFRAME | _WS_MAXIMIZE)
        _USER32.SetWindowLongW(hwnd, GWL_STYLE, style)
        _USER32.SetWindowPos(
            hwnd,
            0,
            0,
            0,
            0,
            0,
            _SWP_NOSIZE | _SWP_NOMOVE | _SWP_FRAMECHANGED,
        )
        if self._container is None:
            return
        _USER32.ShowWindow(hwnd, 9)
        try:
            container_id = self._container.winfo_id()
        except tk.TclError:
            return
        _USER32.SetParent(hwnd, container_id)
        self.hwnd = hwnd
        self._last_size = None
        self._placement_done = False
        self._status_label.place_forget()
        self._retry_button.place_forget()
        if getattr(self, "_fallback", False):
            self._banner.place(x=0, y=0, relwidth=1, height=44)
            self._banner_height = 44
        _USER32.ShowWindow(hwnd, 9)
        _USER32.ShowWindow(hwnd, 5)
        self._resize()
        self._place_grip()
        self.after(250, self._reapply_size)
        self.after(1500, self._reapply_size)
        for sequence in ("<Configure>", "<Map>", "<Visibility>"):
            self._container.bind(sequence, lambda _event: self._resize(), add="+")

    def _reapply_size(self) -> None:
        """Force a fresh WM_SIZE so Electron relayouts after reparenting."""
        if self.hwnd is None or not _USER32.IsWindow(self.hwnd):
            return
        self._last_size = None
        self._placement_done = False
        self._resize()

    def _normalize_placement(self, width: int, height: int) -> None:
        if self.hwnd is None:
            return
        if _USER32.IsZoomed(self.hwnd):
            _USER32.ShowWindow(self.hwnd, 9)
        placement = WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(WINDOWPLACEMENT)
        placement.flags = 0
        placement.showCmd = 1
        placement.ptMinPosition = wintypes.POINT(-1, -1)
        placement.ptMaxPosition = wintypes.POINT(-1, -1)
        placement.rcNormalPosition = wintypes.RECT(0, 0, width, height)
        _USER32.SetWindowPlacement(self.hwnd, ctypes.byref(placement))

    def _resize(self) -> None:
        if self.hwnd is None or self._container is None:
            return
        try:
            width = self._container.winfo_width()
            height = self._container.winfo_height()
        except tk.TclError:
            return
        if width <= 10 or height <= 10:
            return
        offset = getattr(self, "_banner_height", 0)
        usable = max(10, height - offset)
        self._normalize_placement(width, usable)
        _USER32.MoveWindow(self.hwnd, 0, offset, width, usable, True)

    def destroy(self) -> None:
        self._closed = True
        for attribute in ("_poll_after", "_watchdog_after"):
            after_id = getattr(self, attribute)
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attribute, None)
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass
        if self.hwnd and _USER32.IsWindow(self.hwnd):
            try:
                _USER32.SetParent(self.hwnd, None)
            except OSError:
                pass
        super().destroy()


def instance_label_fallback(instance: LoginInstance) -> str:
    return instance.meta.get("display_name", "").strip() or instance.platform
