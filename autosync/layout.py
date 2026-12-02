"""Arrange windows in a grid (the original's "sort windows" feature)."""
from __future__ import annotations

from . import win32
from .windows import GameWindow


def grid_positions(
    count: int, columns: int, left: int, top: int, cell_w: int, cell_h: int, gap: int = 0
) -> list[tuple[int, int]]:
    """Top-left corner of each of ``count`` cells, filled row by row."""
    columns = max(1, columns)
    return [
        (left + (i % columns) * (cell_w + gap), top + (i // columns) * (cell_h + gap))
        for i in range(count)
    ]


def arrange(windows: list[GameWindow], columns: int, left: int, top: int,
            width: int = 0, height: int = 0, gap: int = 0) -> int:
    """Move (and optionally resize) windows into a grid. Returns how many moved.

    ``width``/``height`` of 0 keep each window's size; the grid cell then uses
    the largest current window so nothing overlaps.
    """
    alive = [w for w in windows if w.alive]
    for window in alive:
        if win32.IsIconic(window.hwnd):
            win32.ShowWindow(window.hwnd, win32.SW_RESTORE)
    keep_size = width <= 0 or height <= 0
    if keep_size:
        sizes = [w.size() for w in alive] or [(0, 0)]
        cell_w = max(s[0] for s in sizes)
        cell_h = max(s[1] for s in sizes)
    else:
        cell_w, cell_h = width, height

    flags = win32.SWP_NOZORDER | win32.SWP_NOACTIVATE | (win32.SWP_NOSIZE if keep_size else 0)
    moved = 0
    for window, (x, y) in zip(alive, grid_positions(len(alive), columns, left, top, cell_w, cell_h, gap)):
        if win32.SetWindowPos(window.hwnd, None, x, y, cell_w, cell_h, flags):
            moved += 1
    return moved
