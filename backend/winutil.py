"""
winutil.py - thin ctypes wrappers around the Win32 functions Mochi needs:
single-instance mutex, "show yourself" event, window placement on multi-
monitor / high-DPI setups, native Windows 11 rounded corners and the island's overlay window.

All coordinates here are PHYSICAL pixels (what Win32 uses). To turn a CSS/
logical size into physical pixels multiply by scale_for(hwnd).
"""

from __future__ import annotations

import ctypes
import os
import threading
import zlib
from ctypes import wintypes
from typing import Callable

from .logger import get_logger

log = get_logger("winutil")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:
    dwmapi = None

HANDLE = wintypes.HANDLE
kernel32.CreateMutexW.restype = HANDLE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenMutexW.restype = HANDLE
kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.SetEvent.argtypes = [HANDLE]
kernel32.WaitForSingleObject.argtypes = [HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [HANDLE]
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.MonitorFromRect.restype = HANDLE
user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
user32.MonitorFromPoint.restype = HANDLE
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [HANDLE, ctypes.c_void_p]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.MonitorFromWindow.restype = HANDLE
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

gdi32.CreateRectRgn.restype = wintypes.HANDLE
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0
MONITOR_DEFAULTTONULL, MONITOR_DEFAULTTOPRIMARY, MONITOR_DEFAULTTONEAREST = 0, 1, 2
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x4, 0x10
SW_RESTORE = 9

MUTEX_NAME = "Local\\Mochi.SingleInstance"      # held by the watchdog
APP_MUTEX_NAME = "Local\\Mochi.App"              # held by the app itself: the watchdog can die, the app lives on
SHOW_EVENT_NAME = "Local\\Mochi.ShowWindow"
QUIT_EVENT_NAME = "Local\\Mochi.Quit"             # the installer asks Mochi to close (farewell.py)


def own_name(name: str) -> str:
    """A test profile (MOCHI_HOME) gets names of its own, so it never talks to the real Mochi."""
    home = os.environ.get("MOCHI_HOME")
    return f"{name}.{zlib.crc32(home.encode()):08x}" if home else name


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


# --------------------------------------------------------------------------- #
# Single instance
# --------------------------------------------------------------------------- #
class SingleInstance:
    """Named mutex: only the first process to create it 'owns' Mochi."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = own_name(name)
        self.handle = None

    def acquire(self) -> bool:
        self.handle = kernel32.CreateMutexW(None, False, self.name)
        already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        if already:
            self.release()
            return False
        return bool(self.handle)

    def release(self) -> None:
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


def is_held(name: str) -> bool:
    """Does a running Mochi hold this lock?"""
    h = kernel32.OpenMutexW(SYNCHRONIZE, False, own_name(name))
    if h:
        kernel32.CloseHandle(h)
    return bool(h)


def signal_existing_instance(name: str = SHOW_EVENT_NAME) -> bool:
    """Second launch: ask the running Mochi to show its window, then we exit."""
    try:
        user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: let it take focus
    except Exception:
        pass
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, own_name(name))
    if not h:
        return False
    kernel32.SetEvent(h)
    kernel32.CloseHandle(h)
    return True


class ShowEventListener:
    """Running instance: waits for the named event and calls `callback`."""

    def __init__(self, callback: Callable[[], None], name: str = SHOW_EVENT_NAME) -> None:
        self.callback = callback
        self.handle = kernel32.CreateEventW(None, False, False, own_name(name))  # auto-reset
        self._stop = False

    def start(self) -> None:
        threading.Thread(target=self._run, name="show-event", daemon=True).start()

    def _run(self) -> None:
        while not self._stop and self.handle:
            if kernel32.WaitForSingleObject(self.handle, 1000) == WAIT_OBJECT_0:
                try:
                    self.callback()
                except Exception:
                    log.exception("show callback failed")

    def stop(self) -> None:
        self._stop = True


# --------------------------------------------------------------------------- #
# Windows & monitors
# --------------------------------------------------------------------------- #
def find_hwnd(title: str) -> int:
    """Our own window with this title. Another Mochi (say a test run beside the installed app)
    has windows with the same titles, so check that it belongs to this process."""
    hwnd = user32.FindWindowExW(None, None, None, title)
    while hwnd:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value == os.getpid():
            return hwnd
        hwnd = user32.FindWindowExW(None, hwnd, None, title)
    return 0


def scale_for(hwnd: int) -> float:
    """DPI scale of the monitor the window is on (1.0 = 100%, 1.5 = 150%)."""
    try:
        dpi = user32.GetDpiForWindow(wintypes.HWND(hwnd))
        return (dpi or 96) / 96
    except Exception:
        return 1.0


def get_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def move(hwnd: int, x: int, y: int, w: int | None = None, h: int | None = None) -> None:
    flags = SWP_NOZORDER | SWP_NOACTIVATE
    if w is None or h is None:
        flags |= SWP_NOSIZE
        w = h = 0
    user32.SetWindowPos(hwnd, None, int(x), int(y), int(w), int(h), flags)


def _monitor_info(hmon) -> MONITORINFO:
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    return mi


def primary_work_area() -> tuple[int, int, int, int]:
    hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    w = _monitor_info(hmon).rcWork
    return w.left, w.top, w.right, w.bottom


def is_on_screen(rect: tuple[int, int, int, int]) -> bool:
    """True if at least part of the rect is on some connected monitor."""
    r = wintypes.RECT(*rect)
    return bool(user32.MonitorFromRect(ctypes.byref(r), MONITOR_DEFAULTTONULL))


def center_in(area: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int]:
    l, t, r, b = area
    return l + (r - l - w) // 2, t + (b - t - h) // 2


def top_center_in(area: tuple[int, int, int, int], w: int, margin: int) -> tuple[int, int]:
    l, t, r, _ = area
    return l + (r - l - w) // 2, t + margin


def _monitor_of(hwnd: int) -> MONITORINFO:
    return _monitor_info(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST))


def work_area_for(hwnd: int) -> tuple[int, int, int, int]:
    """Screen area of the window's monitor, minus the taskbar ("maximised")."""
    w = _monitor_of(hwnd).rcWork
    return w.left, w.top, w.right, w.bottom


def monitor_rect_for(hwnd: int) -> tuple[int, int, int, int]:
    """The whole monitor the window is on ("fullscreen")."""
    m = _monitor_of(hwnd).rcMonitor
    return m.left, m.top, m.right, m.bottom


def round_corners(hwnd: int, rounded: bool = True) -> None:
    """Native Windows 11 rounded corners + shadow on a frameless window
    (square corners when maximised/fullscreen, like real Windows apps)."""
    if not dwmapi:
        return
    DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND, DWMWCP_ROUND = 33, 1, 2
    pref = ctypes.c_int(DWMWCP_ROUND if rounded else DWMWCP_DONOTROUND)
    dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE,
                                 ctypes.byref(pref), ctypes.sizeof(pref))


def hide_from_taskbar(hwnd: int) -> None:
    """Make a window a 'tool window': no taskbar button, no Alt+Tab entry."""
    GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)


# --------------------------------------------------------------------------- #
# The island: a transparent, click-through overlay
# --------------------------------------------------------------------------- #
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x8, 0x20, 0x80
WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x40000, 0x80000, 0x8000000
WS_CAPTION = 0xC00000


class DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [("dwFlags", wintypes.DWORD), ("fEnable", wintypes.BOOL),
                ("hRgnBlur", wintypes.HANDLE), ("fTransitionOnMaximized", wintypes.BOOL)]


class MONITORINFOEX(ctypes.Structure):
    _fields_ = MONITORINFO._fields_ + [("szDevice", wintypes.WCHAR * 32)]


MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


def list_monitors() -> list[dict]:
    """[{id, primary, rect, work}], in Windows' own order. Never empty."""
    found: list[dict] = []

    def add(hmon, _hdc, _rect, _param):
        mi = MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(MONITORINFOEX)
        if user32.GetMonitorInfoW(wintypes.HMONITOR(hmon), ctypes.byref(mi)):
            m, w = mi.rcMonitor, mi.rcWork
            found.append({"id": mi.szDevice, "primary": bool(mi.dwFlags & 1),
                          "rect": (m.left, m.top, m.right, m.bottom), "work": (w.left, w.top, w.right, w.bottom)})
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(add), 0)
    if not found:   # can happen for a moment while a monitor is being unplugged
        area = primary_work_area()
        found.append({"id": "primary", "primary": True, "rect": area, "work": area})
    return found


def cursor_pos() -> tuple[int, int]:
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def left_button_down() -> bool:
    return bool(user32.GetAsyncKeyState(0x01) & 0x8000)


def is_window(hwnd: int) -> bool:
    return bool(hwnd and user32.IsWindow(wintypes.HWND(hwnd)))


def animations_enabled() -> bool:
    """Settings > Accessibility > Visual effects > Animation effects."""
    SPI_GETCLIENTAREAANIMATION = 0x1042
    on = wintypes.BOOL(True)
    user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0)
    return bool(on.value)


def make_glass(hwnd: int) -> None:
    """Let the desktop show through every pixel the page leaves transparent."""
    h = wintypes.HWND(hwnd)
    # 38 = system backdrop, 1 = none (pywebview turns Mica on); 33 = corners, 1 = square;
    # 34 = border colour, 0xFFFFFFFE = no border; 2 = frame rendering, 1 = off: without it Windows
    # draws a faint shadow around the whole invisible window.
    for attribute, value in ((38, 1), (33, 1), (34, 0xFFFFFFFE), (2, 1)):
        v = wintypes.DWORD(value)
        dwmapi.DwmSetWindowAttribute(h, attribute, ctypes.byref(v), ctypes.sizeof(v))
    # "Blur behind" with an EMPTY region: nothing is blurred, but Windows starts to respect the
    # window's transparent pixels. (Extending the frame over the window also looks transparent,
    # until Windows paints its title bar colour there.)
    region = gdi32.CreateRectRgn(0, 0, -1, -1)
    blur = DWM_BLURBEHIND(0x1 | 0x2, True, region, False)   # flags: enable + region are filled in
    dwmapi.DwmEnableBlurBehindWindow(h, ctypes.byref(blur))
    gdi32.DeleteObject(wintypes.HANDLE(region))
    fix_overlay_styles(hwnd, click_through=True)
    user32.SetLayeredWindowAttributes(h, 0, 255, 2)   # LWA_ALPHA: a layered window is invisible without this


def _overlay_style(current: int, click_through: bool) -> int:
    style = (current | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~(WS_EX_APPWINDOW | WS_EX_TRANSPARENT)
    return style | (WS_EX_TRANSPARENT if click_through else 0)


def fix_overlay_styles(hwnd: int, click_through: bool) -> bool:
    """Layered, no taskbar button, no Alt+Tab, never takes focus, on top. True if something was wrong."""
    h = wintypes.HWND(hwnd)
    now = user32.GetWindowLongW(h, GWL_EXSTYLE)
    want = _overlay_style(now, click_through)
    if want != now:
        user32.SetWindowLongW(h, GWL_EXSTYLE, want)
    on_top = bool(now & WS_EX_TOPMOST)
    if not on_top:
        set_topmost(hwnd)
    return want != now or not on_top


def set_click_through(hwnd: int, on: bool) -> None:
    """WS_EX_TRANSPARENT on a layered window: the mouse goes to whatever is underneath."""
    h = wintypes.HWND(hwnd)
    user32.SetWindowLongW(h, GWL_EXSTYLE, _overlay_style(user32.GetWindowLongW(h, GWL_EXSTYLE), on))


def set_topmost(hwnd: int) -> None:
    HWND_TOPMOST, SWP_NOMOVE = wintypes.HWND(-1), 0x2
    user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def windows_of(exe_names: set[str]) -> dict[int, str]:
    """{window: title} of the visible top-level windows of these programs, e.g. {"spotify.exe"}."""
    import psutil

    found: dict[int, str] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        title = ctypes.create_unicode_buffer(300)
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextW(wintypes.HWND(hwnd), title, 300):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            try:
                if psutil.Process(pid.value).name().lower() in exe_names:
                    found[hwnd] = title.value
            except psutil.Error:
                pass                     # closed meanwhile
        return True

    user32.EnumWindows(visit, 0)
    return found


def close_window(hwnd: int) -> None:
    """Ask a window to close, like clicking its X."""
    WM_CLOSE = 0x0010
    user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)


def minimize(hwnd: int) -> None:
    SW_SHOWMINNOACTIVE = 7               # minimise without moving the keyboard focus around
    user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWMINNOACTIVE)


def show_no_activate(hwnd: int, on: bool) -> None:
    """Show/hide without stealing the keyboard from the app you're typing in."""
    SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
    user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE if on else SW_HIDE)


def covers(rect: tuple[int, int, int, int], monitor: tuple[int, int, int, int]) -> bool:
    return rect[0] <= monitor[0] and rect[1] <= monitor[1] and rect[2] >= monitor[2] and rect[3] >= monitor[3]


def _is_fullscreen(hwnd: int, monitor: tuple[int, int, int, int]) -> bool:
    h = wintypes.HWND(hwnd)
    if not hwnd or not user32.IsWindowVisible(h) or user32.IsIconic(h) or not covers(get_rect(hwnd), monitor):
        return False
    # With an auto-hiding taskbar a normal maximised window also fills the screen, but it keeps its title bar.
    if user32.IsZoomed(h) and user32.GetWindowLongW(h, GWL_STYLE) & WS_CAPTION == WS_CAPTION:
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(h, name, 64)
    return name.value not in ("Progman", "WorkerW", "Shell_TrayWnd", "XamlExplorerHostIslandWindow")


def fullscreen_on(monitor: tuple[int, int, int, int], previous: int, own_hwnd: int) -> int:
    """The window that is fullscreen on this monitor, or 0. `previous` is the last answer: a video
    stays fullscreen while you work on another monitor, even though it isn't the active window."""
    fg = foreground_hwnd()
    if fg and fg != own_hwnd and _is_fullscreen(fg, monitor):
        return fg
    if previous and fg != previous and _is_fullscreen(previous, monitor):
        l, t, r, b = get_rect(fg) if fg else (0, 0, 0, 0)
        x, y = (l + r) // 2, (t + b) // 2
        if not (monitor[0] <= x < monitor[2] and monitor[1] <= y < monitor[3]):
            return previous
    return 0


def is_minimized(hwnd: int) -> bool:
    """Minimised windows are parked at (-32000, -32000) by Windows - that isn't "off-screen"."""
    return bool(user32.IsIconic(wintypes.HWND(hwnd)))


def foreground_hwnd() -> int:
    user32.GetForegroundWindow.restype = wintypes.HWND
    return user32.GetForegroundWindow() or 0


def bring_to_front(hwnd: int, restore: bool = True) -> None:
    if restore:
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
