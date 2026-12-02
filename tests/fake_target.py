"""A stand-in "emulator" window used by the tests.

It is a plain Win32 window with a render child and a 40 px sidebar on the
right (similar to LDPlayer's toolbar). The render child logs every mouse and
keyboard message it receives as JSON lines, in its own client coordinates.

Usage: python fake_target.py TITLE X Y WIDTH HEIGHT LOGFILE
"""
import ctypes
import json
import sys
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WM_DESTROY = 0x0002
WM_SIZE = 0x0005
SIDEBAR = 40
NAMES = {
    0x0100: "keydown", 0x0101: "keyup", 0x0104: "syskeydown", 0x0105: "syskeyup",
    0x0200: "move", 0x0201: "down", 0x0202: "up", 0x0204: "rdown", 0x0205: "rup", 0x020A: "wheel",
}

title, x, y, width, height, log_path = sys.argv[1:7]
children = {}


def write(record: dict) -> None:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def client_size(hwnd) -> tuple[int, int]:
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right, rect.bottom


def signed16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


@WNDPROC
def render_proc(hwnd, msg, wparam, lparam):
    if msg in NAMES:
        w, h = client_size(hwnd)
        record = {"ev": NAMES[msg], "w": w, "h": h, "wparam": int(wparam)}
        if msg in (0x0100, 0x0101, 0x0104, 0x0105):
            record["vk"] = int(wparam)
        else:
            record["x"] = signed16(lparam)
            record["y"] = signed16(lparam >> 16)
        write(record)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


@WNDPROC
def frame_proc(hwnd, msg, wparam, lparam):
    if msg == WM_SIZE and children:
        w, h = signed16(lparam), signed16(lparam >> 16)
        user32.MoveWindow(children["render"], 0, 0, max(1, w - SIDEBAR), h, True)
        user32.MoveWindow(children["sidebar"], max(1, w - SIDEBAR), 0, SIDEBAR, h, True)
        return 0
    if msg == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


@WNDPROC
def sidebar_proc(hwnd, msg, wparam, lparam):
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def register(name: str, proc) -> None:
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hbrBackground = wt.HBRUSH(6)  # COLOR_WINDOW + 1
    wc.lpszClassName = name
    user32.RegisterClassW(ctypes.byref(wc))


def main() -> None:
    instance = kernel32.GetModuleHandleW(None)
    register("FakeEmuFrame", frame_proc)
    register("FakeEmuRender", render_proc)
    register("FakeEmuSidebar", sidebar_proc)
    frame = user32.CreateWindowExW(0, "FakeEmuFrame", title, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                                   int(x), int(y), int(width), int(height), None, None, instance, None)
    children["render"] = user32.CreateWindowExW(0, "FakeEmuRender", "", WS_CHILD | WS_VISIBLE,
                                                0, 0, 10, 10, frame, None, instance, None)
    children["sidebar"] = user32.CreateWindowExW(0, "FakeEmuSidebar", "", WS_CHILD | WS_VISIBLE,
                                                 0, 0, 10, 10, frame, None, instance, None)
    w, h = client_size(frame)
    frame_proc(frame, WM_SIZE, 0, (h << 16) | w)
    user32.SetFocus(children["render"])
    rw, rh = client_size(children["render"])
    write({"ev": "ready", "w": rw, "h": rh})
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


main()
