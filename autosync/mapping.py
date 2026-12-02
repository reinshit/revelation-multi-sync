"""Translate input on the master window into window messages for other windows.

The original 360AutoSync records and replays input as window messages
(WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_KEYDOWN, ...). This module does the same
from outside the target process: a point on the master is expressed as a
fraction of the child window it lands on, then replayed on the child at the
same position in the child tree of every other window, so windows of
different sizes still receive the click at the matching spot.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass, field

from . import win32

CWP_FLAGS = win32.CWP_SKIPINVISIBLE | win32.CWP_SKIPTRANSPARENT


@dataclass
class InputEvent:
    """One normalised input event; also the macro file record format."""

    kind: str  # "mouse" or "key"
    msg: int
    t: float = 0.0  # seconds since the start of a recording
    path: list = field(default_factory=list)  # [[class, index], ...] from the top window
    fx: float = 0.0  # position inside the child at ``path`` (0..1)
    fy: float = 0.0
    tfx: float = 0.0  # position inside the top window's client area (fallback)
    tfy: float = 0.0
    mk: int = 0  # MK_* button / modifier flags
    wheel: int = 0
    vk: int = 0
    scan: int = 0
    ext: bool = False
    alt: bool = False

    @property
    def name(self) -> str:
        return win32.MESSAGE_NAMES.get(self.msg, hex(self.msg))

    def to_json(self) -> dict:
        data = asdict(self)
        data["name"] = self.name
        return data

    @classmethod
    def from_json(cls, data: dict) -> "InputEvent":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        known["path"] = [list(step) for step in known.get("path", [])]
        return cls(**known)


# --- Child window tree helpers -------------------------------------------------

def children(hwnd: int) -> list[int]:
    result = []
    child = win32.GetWindow(hwnd, win32.GW_CHILD)
    while child:
        result.append(win32.hwnd_int(child))
        child = win32.GetWindow(child, win32.GW_HWNDNEXT)
    return result


def deepest_child_at(top: int, x: int, y: int) -> int:
    """Deepest visible child of ``top`` containing screen point (x, y)."""
    current = top
    for _ in range(32):
        pt = wt.POINT(x, y)
        win32.ScreenToClient(current, ctypes.byref(pt))
        child = win32.hwnd_int(win32.ChildWindowFromPointEx(current, pt, CWP_FLAGS))
        if not child or child == current:
            return current
        current = child
    return current


def child_path(top: int, child: int) -> list[list]:
    """Path from ``top`` to ``child`` as (class name, index among same-class siblings)."""
    path: list[list] = []
    current = child
    for _ in range(32):
        if current == top or not current:
            break
        parent = win32.hwnd_int(win32.GetAncestor(current, win32.GA_PARENT))
        if not parent:
            break
        cls = win32.class_name(current)
        same = [h for h in children(parent) if win32.class_name(h) == cls]
        index = same.index(current) if current in same else 0
        path.append([cls, index])
        current = parent
    path.reverse()
    return path


def resolve_path(top: int, path: list) -> int | None:
    current = top
    for cls, index in path:
        same = [h for h in children(current) if win32.class_name(h) == cls]
        if index >= len(same):
            return None
        current = same[index]
    return current


def scale(frac: float, size: int) -> int:
    """Pixel inside a span of ``size`` pixels for a 0..1 fraction."""
    if size <= 0:
        return 0
    return max(0, min(size - 1, round(frac * size)))


def _fraction(value: int, origin: int, size: int) -> float:
    return (value - origin) / size if size > 0 else 0.0


# --- Master capture -> InputEvent -----------------------------------------------

def normalize_mouse(master: int, x: int, y: int, msg: int, mk: int = 0, wheel: int = 0) -> InputEvent:
    child = deepest_child_at(master, x, y)
    cx, cy, cw, ch = win32.client_rect_screen(child)
    tx, ty, tw, th = win32.client_rect_screen(master)
    return InputEvent(
        kind="mouse",
        msg=msg,
        path=child_path(master, child),
        fx=_fraction(x, cx, cw),
        fy=_fraction(y, cy, ch),
        tfx=_fraction(x, tx, tw),
        tfy=_fraction(y, ty, th),
        mk=mk,
        wheel=wheel,
    )


def thread_focus(top: int) -> int:
    """Window holding keyboard focus in ``top``'s thread (0 when unknown)."""
    _pid, tid = win32.window_pid_tid(top)
    info = win32.GUITHREADINFO()
    info.cbSize = ctypes.sizeof(win32.GUITHREADINFO)
    if win32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return win32.hwnd_int(info.hwndFocus)
    return 0


def normalize_key(master: int, msg: int, vk: int, scan: int, flags: int) -> InputEvent:
    """Key event plus the path of the master's focused child, replayed on the same child."""
    focus = thread_focus(master) if master else 0
    path = child_path(master, focus) if focus and focus != master and win32.IsChild(master, focus) else []
    return InputEvent(
        kind="key",
        msg=msg,
        path=path,
        vk=vk,
        scan=scan,
        ext=bool(flags & win32.LLKHF_EXTENDED),
        alt=bool(flags & win32.LLKHF_ALTDOWN),
    )


# --- InputEvent -> window messages on a target ----------------------------------

@dataclass
class Target:
    hwnd: int  # child window that receives the message
    x: int  # client coordinates as the target sees them
    y: int
    sx: int  # screen coordinates as the target sees them (for WM_MOUSEWHEEL)
    sy: int


def locate(top: int, event: InputEvent) -> Target | None:
    child = resolve_path(top, event.path) if event.path else top
    if child:
        cx, cy, cw, ch = win32.client_rect_screen(child)
        sx, sy = cx + scale(event.fx, cw), cy + scale(event.fy, ch)
    else:
        # Different child layout: fall back to the top-level client area.
        tx, ty, tw, th = win32.client_rect_screen(top)
        sx, sy = tx + scale(event.tfx, tw), ty + scale(event.tfy, th)
        child = deepest_child_at(top, sx, sy)
        cx, cy, _, _ = win32.client_rect_screen(child)
    lx, ly = win32.to_logical(child, sx, sy)
    ox, oy = win32.to_logical(child, cx, cy)
    return Target(child, lx - ox, ly - oy, lx, ly)


def keyboard_target(top: int) -> int:
    """Best guess for the window inside ``top`` that handles keyboard input.

    A focused child wins. A background window's thread often reports no
    focus or only the outer frame, so then the largest visible child (the
    emulator's render surface) is used, and ``top`` only when it has none.
    """
    focus = thread_focus(top)
    if focus and focus != top and win32.IsChild(top, focus):
        return focus
    best, best_area = top, 0
    for child in children(top):
        if not win32.IsWindowVisible(child):
            continue
        _, _, w, h = win32.client_rect_screen(child)
        if w * h > best_area:
            best, best_area = child, w * h
    return best


def key_lparam(event: InputEvent) -> int:
    up = event.msg in (win32.WM_KEYUP, win32.WM_SYSKEYUP)
    value = 1 | ((event.scan & 0xFF) << 16)
    if event.ext:
        value |= 1 << 24
    if event.alt:
        value |= 1 << 29
    if up:
        value |= (1 << 30) | (1 << 31)
    return value


def dispatch(event: InputEvent, top: int) -> int:
    """Post ``event`` to window ``top``.

    Returns 0 on success, or the Win32 error code. ERROR_ACCESS_DENIED means
    the target runs elevated (UIPI) and AutoSync must run as administrator.
    """
    if not win32.IsWindow(top):
        return -1
    if event.kind == "mouse":
        target = locate(top, event)
        if target is None:
            return -1
        if event.msg == win32.WM_MOUSEWHEEL:
            wparam = ((event.wheel & 0xFFFF) << 16) | (event.mk & 0xFFFF)
            lparam = win32.make_lparam(target.sx, target.sy)
        else:
            wparam = event.mk
            lparam = win32.make_lparam(target.x, target.y)
        ok = win32.PostMessageW(target.hwnd, event.msg, wparam, lparam)
    else:
        target = (resolve_path(top, event.path) if event.path else None) or keyboard_target(top)
        ok = win32.PostMessageW(target, event.msg, event.vk, key_lparam(event))
    return 0 if ok else ctypes.get_last_error()
