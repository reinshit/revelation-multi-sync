"""Minimal ctypes bindings for the Win32 APIs AutoSync uses.

Only the Python standard library is needed. Every prototype declares its
argument and return types so the calls are correct on 64-bit Python.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HRESULT = ctypes.c_long

# --- Messages -------------------------------------------------------------
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A

MOUSE_MESSAGES = {
    WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN,
    WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP, WM_MOUSEWHEEL,
}
KEY_MESSAGES = {WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP}

# Same display names the original recorder uses for each message.
MESSAGE_NAMES = {
    WM_MOUSEMOVE: "MOUSE MOVE",
    WM_LBUTTONDOWN: "LEFT MOUSE DOWN",
    WM_LBUTTONUP: "LEFT MOUSE UP",
    WM_RBUTTONDOWN: "RIGHT MOUSE DOWN",
    WM_RBUTTONUP: "RIGHT MOUSE UP",
    WM_MBUTTONDOWN: "MIDDLE MOUSE DOWN",
    WM_MBUTTONUP: "MIDDLE MOUSE UP",
    WM_MOUSEWHEEL: "MOUSE WHEEL",
    WM_KEYDOWN: "KEY DOWN",
    WM_KEYUP: "KEY UP",
    WM_SYSKEYDOWN: "KEY DOWN",
    WM_SYSKEYUP: "KEY UP",
    WM_CHAR: "SEND CHAR",
}

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_SHIFT = 0x0004
MK_CONTROL = 0x0008
MK_MBUTTON = 0x0010

# --- Hooks ------------------------------------------------------------------
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10
LLKHF_ALTDOWN = 0x20
LLMHF_INJECTED = 0x01

# --- Window helpers -----------------------------------------------------------
GA_PARENT = 1
GA_ROOT = 2
GW_HWNDNEXT = 2
GW_OWNER = 4
GW_CHILD = 5
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
CWP_SKIPTRANSPARENT = 0x0004
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
ERROR_ACCESS_DENIED = 5

# --- DWM thumbnails -------------------------------------------------------------
DWM_TNP_RECTDESTINATION = 0x01
DWM_TNP_RECTSOURCE = 0x02
DWM_TNP_OPACITY = 0x04
DWM_TNP_VISIBLE = 0x08
DWM_TNP_SOURCECLIENTAREAONLY = 0x10


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    ]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wt.DWORD)]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wt.DWORD),
        ("rcDestination", wt.RECT),
        ("rcSource", wt.RECT),
        ("opacity", ctypes.c_ubyte),
        ("fVisible", wt.BOOL),
        ("fSourceClientAreaOnly", wt.BOOL),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _fn(dll, name, restype, *argtypes):
    func = getattr(dll, name)
    func.restype = restype
    func.argtypes = argtypes
    return func


# user32
EnumWindows = _fn(user32, "EnumWindows", wt.BOOL, WNDENUMPROC, wt.LPARAM)
GetWindowTextLengthW = _fn(user32, "GetWindowTextLengthW", ctypes.c_int, wt.HWND)
GetWindowTextW = _fn(user32, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
SetWindowTextW = _fn(user32, "SetWindowTextW", wt.BOOL, wt.HWND, wt.LPCWSTR)
GetClassNameW = _fn(user32, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
IsWindow = _fn(user32, "IsWindow", wt.BOOL, wt.HWND)
IsWindowVisible = _fn(user32, "IsWindowVisible", wt.BOOL, wt.HWND)
IsIconic = _fn(user32, "IsIconic", wt.BOOL, wt.HWND)
IsChild = _fn(user32, "IsChild", wt.BOOL, wt.HWND, wt.HWND)
GetWindow = _fn(user32, "GetWindow", wt.HWND, wt.HWND, wt.UINT)
GetAncestor = _fn(user32, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
GetWindowLongPtrW = _fn(user32, "GetWindowLongPtrW", ctypes.c_ssize_t, wt.HWND, ctypes.c_int)
GetWindowThreadProcessId = _fn(user32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
GetClientRect = _fn(user32, "GetClientRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
GetWindowRect = _fn(user32, "GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
ClientToScreen = _fn(user32, "ClientToScreen", wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT))
ScreenToClient = _fn(user32, "ScreenToClient", wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT))
ChildWindowFromPointEx = _fn(user32, "ChildWindowFromPointEx", wt.HWND, wt.HWND, wt.POINT, wt.UINT)
PhysicalToLogicalPointForPerMonitorDPI = _fn(
    user32, "PhysicalToLogicalPointForPerMonitorDPI", wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT)
)
GetForegroundWindow = _fn(user32, "GetForegroundWindow", wt.HWND)
SetForegroundWindow = _fn(user32, "SetForegroundWindow", wt.BOOL, wt.HWND)
ShowWindow = _fn(user32, "ShowWindow", wt.BOOL, wt.HWND, ctypes.c_int)
SetWindowPos = _fn(
    user32, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT,
)
PostMessageW = _fn(user32, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
GetGUIThreadInfo = _fn(user32, "GetGUIThreadInfo", wt.BOOL, wt.DWORD, ctypes.POINTER(GUITHREADINFO))
GetAsyncKeyState = _fn(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
SetWindowsHookExW = _fn(user32, "SetWindowsHookExW", wt.HHOOK, ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
UnhookWindowsHookEx = _fn(user32, "UnhookWindowsHookEx", wt.BOOL, wt.HHOOK)
CallNextHookEx = _fn(user32, "CallNextHookEx", LRESULT, wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
GetMessageW = _fn(user32, "GetMessageW", wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
TranslateMessage = _fn(user32, "TranslateMessage", wt.BOOL, ctypes.POINTER(wt.MSG))
DispatchMessageW = _fn(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(wt.MSG))
PostThreadMessageW = _fn(user32, "PostThreadMessageW", wt.BOOL, wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)

# kernel32
GetModuleHandleW = _fn(kernel32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
GetCurrentThreadId = _fn(kernel32, "GetCurrentThreadId", wt.DWORD)
GetCurrentProcessId = _fn(kernel32, "GetCurrentProcessId", wt.DWORD)
OpenProcess = _fn(kernel32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
CloseHandle = _fn(kernel32, "CloseHandle", wt.BOOL, wt.HANDLE)
QueryFullProcessImageNameW = _fn(
    kernel32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
)

# advapi32 / shell32
OpenProcessToken = _fn(advapi32, "OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE))
GetTokenInformation = _fn(
    advapi32, "GetTokenInformation", wt.BOOL, wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
    ctypes.POINTER(wt.DWORD),
)
IsUserAnAdmin = _fn(shell32, "IsUserAnAdmin", wt.BOOL)
ShellExecuteW = _fn(
    shell32, "ShellExecuteW", wt.HINSTANCE, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int
)

# dwmapi
DwmRegisterThumbnail = _fn(dwmapi, "DwmRegisterThumbnail", HRESULT, wt.HWND, wt.HWND, ctypes.POINTER(wt.HANDLE))
DwmUnregisterThumbnail = _fn(dwmapi, "DwmUnregisterThumbnail", HRESULT, wt.HANDLE)
DwmUpdateThumbnailProperties = _fn(
    dwmapi, "DwmUpdateThumbnailProperties", HRESULT, wt.HANDLE, ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES)
)


# --- Convenience wrappers -------------------------------------------------------

def set_dpi_aware() -> None:
    """Use physical pixels everywhere so coordinates from all windows agree."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_ssize_t]
        if user32.SetProcessDpiAwarenessContext(-4):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def hwnd_int(hwnd) -> int:
    return int(hwnd or 0)


def window_text(hwnd: int) -> str:
    length = GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid_tid(hwnd: int) -> tuple[int, int]:
    pid = wt.DWORD()
    tid = GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value, tid


def process_image(pid: int) -> str:
    handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        CloseHandle(handle)


def client_rect_screen(hwnd: int) -> tuple[int, int, int, int]:
    """Client area of ``hwnd`` in screen pixels as (x, y, width, height)."""
    rect = wt.RECT()
    GetClientRect(hwnd, ctypes.byref(rect))
    origin = wt.POINT(0, 0)
    ClientToScreen(hwnd, ctypes.byref(origin))
    return origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wt.RECT()
    GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def to_logical(hwnd: int, x: int, y: int) -> tuple[int, int]:
    """Convert a physical screen point to the coordinates ``hwnd`` itself sees.

    DPI-unaware windows (common for emulators) read message coordinates in
    their own logical pixels, so physical pixels must be converted first.
    """
    pt = wt.POINT(x, y)
    PhysicalToLogicalPointForPerMonitorDPI(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def key_down(vk: int) -> bool:
    return bool(GetAsyncKeyState(vk) & 0x8000)


def is_admin() -> bool:
    try:
        return bool(IsUserAnAdmin())
    except OSError:
        return False


def relaunch_as_admin(script: str | None = None) -> bool:
    """Start this program again elevated. Returns True when the request was accepted.

    Handles both a frozen .exe (relaunch the exe itself) and running from source
    (relaunch the Python interpreter with the script).
    """
    import os

    if getattr(sys, "frozen", False):
        target = sys.executable  # the packaged .exe
        args = sys.argv[1:]
    else:
        target = sys.executable  # python.exe
        args = [script or os.path.abspath(sys.argv[0]), *sys.argv[1:]]
    params = " ".join(f'"{a}"' for a in args)
    result = ShellExecuteW(None, "runas", target, params, None, 1)
    return hwnd_int(result) > 32
