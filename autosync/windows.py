"""Find emulator / game windows to synchronise."""
from __future__ import annotations

import os
from dataclasses import dataclass

from . import win32

# Process names of the Android emulators the original tool links guides for
# (BlueStacks, LDPlayer, NoxPlayer, MEmu) plus MuMu.
KNOWN_EMULATORS = {
    "hd-player.exe": "BlueStacks",
    "bluestacks.exe": "BlueStacks",
    "dnplayer.exe": "LDPlayer",
    "ldplayer.exe": "LDPlayer",
    "nox.exe": "NoxPlayer",
    "memu.exe": "MEmu",
    "mumuplayer.exe": "MuMu",
    "mumunxdevice.exe": "MuMu",
}


@dataclass
class GameWindow:
    hwnd: int
    title: str
    class_name: str
    pid: int
    process: str
    kind: str

    @property
    def alive(self) -> bool:
        return bool(win32.IsWindow(self.hwnd))

    def size(self) -> tuple[int, int]:
        _, _, w, h = win32.window_rect(self.hwnd)
        return w, h


def _is_candidate(hwnd: int) -> bool:
    if not win32.IsWindowVisible(hwnd):
        return False
    if win32.GetWindow(hwnd, win32.GW_OWNER):
        return False
    if win32.GetWindowLongPtrW(hwnd, win32.GWL_EXSTYLE) & win32.WS_EX_TOOLWINDOW:
        return False
    return win32.GetWindowTextLengthW(hwnd) > 0


def list_top_windows() -> list[int]:
    found: list[int] = []

    @win32.WNDENUMPROC
    def callback(hwnd, _lparam):
        if _is_candidate(hwnd):
            found.append(win32.hwnd_int(hwnd))
        return True

    win32.EnumWindows(callback, 0)
    return found


def find_game_windows(
    include_all: bool = False,
    title_filter: str = "",
    extra_processes: list[str] | None = None,
) -> list[GameWindow]:
    """Return candidate windows, emulators first, in a stable order.

    ``include_all`` lists every normal window instead of only known emulators.
    ``title_filter`` keeps windows whose title or process contains the text.
    """
    own_pid = win32.GetCurrentProcessId()
    extra = {name.lower() for name in (extra_processes or [])}
    needle = title_filter.strip().lower()
    image_cache: dict[int, str] = {}
    results: list[GameWindow] = []

    for hwnd in list_top_windows():
        pid, _tid = win32.window_pid_tid(hwnd)
        if pid == own_pid:
            continue
        if pid not in image_cache:
            image_cache[pid] = win32.process_image(pid)
        exe = os.path.basename(image_cache[pid]).lower()
        kind = KNOWN_EMULATORS.get(exe, "Custom" if exe in extra else "")
        title = win32.window_text(hwnd)
        if needle and needle not in title.lower() and needle not in exe:
            continue
        if not kind and not include_all and not needle:
            continue
        results.append(
            GameWindow(
                hwnd=hwnd,
                title=title,
                class_name=win32.class_name(hwnd),
                pid=pid,
                process=exe or "?",
                kind=kind or "Window",
            )
        )

    results.sort(key=lambda w: (w.kind == "Window", w.title.lower(), w.hwnd))
    return results


class CaptionRenamer:
    """Rename window captions (auto_rename_window_caption) and restore them."""

    def __init__(self) -> None:
        self._original: dict[int, str] = {}

    def rename(self, windows: list[GameWindow], pattern: str) -> None:
        for index, window in enumerate(windows, start=1):
            if not window.alive:
                continue
            self._original.setdefault(window.hwnd, window.title)
            new_title = pattern.format(n=index, title=self._original[window.hwnd])
            win32.SetWindowTextW(window.hwnd, new_title)
            window.title = new_title

    def restore(self) -> int:
        restored = 0
        for hwnd, title in self._original.items():
            if win32.IsWindow(hwnd):
                win32.SetWindowTextW(hwnd, title)
                restored += 1
        self._original.clear()
        return restored
