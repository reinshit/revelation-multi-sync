"""Per-instance lightweight / performance control for Revelation Multi Sync.

Two layers:
  * litebox.dll (native, injected) — quality clamp + render toggle + render
    distance + dynamic resolution, driven at runtime through a tiny text file
    the game process polls every 500 ms.  Source: lite_mod/litebox.c.
  * window / process perf (this module) — hide the window (GPU compositing
    stops) and suspend the process (CPU to zero), the same mechanisms as the
    reference app's "Ultra Mode", using only AutoSync's own win32 bindings.

Roles for a multi-box setup:
  active       render ON  + lite ON
  background   render OFF + lite ON    (bot still ticks, GPU ~0 — the big win)
  idle         suspend                 (frozen; resume periodically to stay online)

The control file keys must match litebox.c exactly:
    render / lite / fps / resscale / farclip
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import tempfile
from ctypes import wintypes as wt
from pathlib import Path

from . import win32
from .injector import inject as _inject_dll, InjectionError  # noqa: F401 (re-exported)

# --- ShowWindow constants (win32.py only defines SW_RESTORE) ------------------
SW_HIDE = 0
SW_SHOW = 5
SW_MINIMIZE = 6

# --- NtSuspendProcess / NtResumeProcess --------------------------------------
PROCESS_SUSPEND_RESUME = 0x0800
_ntdll = ctypes.WinDLL("ntdll")
_NtSuspendProcess = _ntdll.NtSuspendProcess
_NtSuspendProcess.restype = ctypes.c_long
_NtSuspendProcess.argtypes = [wt.HANDLE]
_NtResumeProcess = _ntdll.NtResumeProcess
_NtResumeProcess.restype = ctypes.c_long
_NtResumeProcess.argtypes = [wt.HANDLE]


def _default_litebox() -> Path:
    """Locate litebox.dll from source and when frozen (mirrors injector._default_dll)."""
    if getattr(sys, "frozen", False):
        bundled = Path(getattr(sys, "_MEIPASS", ".")) / "native" / "litebox.dll"
        stable_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RevelationMultiSync"
        stable = stable_dir / "litebox.dll"
        try:
            stable_dir.mkdir(parents=True, exist_ok=True)
            if bundled.exists() and (not stable.exists()
                                     or stable.stat().st_size != bundled.stat().st_size):
                shutil.copy2(bundled, stable)
            return stable
        except OSError:
            return bundled
    return Path(__file__).resolve().parent.parent / "native" / "litebox.dll"


LITEBOX_DLL = _default_litebox()


def control_path(pid: int) -> Path:
    return Path(tempfile.gettempdir()) / f"revlite_{pid}.txt"


def inject(pid: int) -> None:
    """Load litebox.dll into the game process.

    Raises InjectionError on failure. A second load of the same DLL into the
    same process is a harmless no-op (Windows ref-counts the module).
    """
    _inject_dll(pid, LITEBOX_DLL)


class LiteController:
    """Writes the control file that litebox.dll (in `pid`) polls every 500 ms."""

    _FIELDS = ("render", "lite", "fps", "resscale", "farclip")

    def __init__(self, pid: int, *, render: bool = True, lite: bool = True,
                 fps: int = 30, resscale: float = 1.0, farclip: int = 0) -> None:
        self.pid = pid
        self.render = bool(render)
        self.lite = bool(lite)
        self.fps = int(fps)
        self.resscale = float(resscale)
        self.farclip = int(farclip)

    @property
    def path(self) -> Path:
        return control_path(self.pid)

    def write(self) -> None:
        text = (
            f"render={1 if self.render else 0}\n"
            f"lite={1 if self.lite else 0}\n"
            f"fps={self.fps}\n"
            f"resscale={self.resscale:.2f}\n"
            f"farclip={self.farclip}\n"
        )
        p = self.path
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(text, encoding="ascii")
        os.replace(tmp, p)  # atomic swap: the DLL never reads a half-written file

    def set(self, **kw) -> "LiteController":
        for key, value in kw.items():
            if key not in self._FIELDS:
                raise AttributeError(key)
            setattr(self, key, value)
        # keep types consistent regardless of widget source
        self.render = bool(self.render)
        self.lite = bool(self.lite)
        self.fps = int(self.fps)
        self.resscale = float(self.resscale)
        self.farclip = int(self.farclip)
        self.write()
        return self

    # convenience toggles
    def render_on(self) -> None:  self.set(render=True)
    def render_off(self) -> None: self.set(render=False)
    def lite_on(self) -> None:    self.set(lite=True)
    def lite_off(self) -> None:   self.set(lite=False)

    def remove(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


# --- window / process performance -------------------------------------------
def hide_window(hwnd: int) -> None:
    """Hide the window — the GPU stops compositing it entirely."""
    win32.ShowWindow(hwnd, SW_HIDE)


def unhide_window(hwnd: int) -> None:
    win32.ShowWindow(hwnd, SW_SHOW)


def minimize_window(hwnd: int) -> None:
    win32.ShowWindow(hwnd, SW_MINIMIZE)


def _proc_handle(pid: int):
    return win32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)


def suspend_process(pid: int) -> bool:
    """Freeze every thread in the process. CPU drops to ~zero (game pauses)."""
    h = _proc_handle(pid)
    if not h:
        return False
    try:
        return _NtSuspendProcess(h) == 0
    finally:
        win32.CloseHandle(h)


def resume_process(pid: int) -> bool:
    h = _proc_handle(pid)
    if not h:
        return False
    try:
        return _NtResumeProcess(h) == 0
    finally:
        win32.CloseHandle(h)


def process_cpu_percent(pid: int, interval: float = 0.5) -> float:
    """Rough CPU% so savings can be proven. Returns -1.0 if psutil is absent."""
    try:
        import time

        import psutil
        p = psutil.Process(pid)
        p.cpu_percent(None)
        time.sleep(interval)
        return p.cpu_percent(None)
    except Exception:
        return -1.0


if __name__ == "__main__":  # quick self-test (no game needed)
    print("litebox.dll:", LITEBOX_DLL, "| exists:", LITEBOX_DLL.exists())
    c = LiteController(12345, render=False, lite=True, fps=24, resscale=0.6, farclip=120)
    c.write()
    print("control file:", c.path)
    print(c.path.read_text(encoding="ascii"))
    assert c.path.read_text().splitlines() == [
        "render=0", "lite=1", "fps=24", "resscale=0.60", "farclip=120"], "format mismatch"
    c.set(render=True, resscale=1.0)
    assert "render=1" in c.path.read_text() and "resscale=1.00" in c.path.read_text()
    c.remove()
    print("ok")
