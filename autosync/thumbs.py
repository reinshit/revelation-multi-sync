"""Live previews of every window using DWM thumbnails (like CThumbnailViewerDlg)."""
from __future__ import annotations

import ctypes
import math
import tkinter as tk
from ctypes import wintypes as wt
from typing import Callable

from . import win32
from .windows import GameWindow

LABEL_HEIGHT = 22
PADDING = 6


class ThumbnailViewer(tk.Toplevel):
    def __init__(self, master, windows: list[GameWindow],
                 on_activate: Callable[[GameWindow], None],
                 on_make_master: Callable[[GameWindow], None]) -> None:
        super().__init__(master)
        self.title("AutoSync - Thumbnail")
        self.geometry("900x560")
        self.windows = [w for w in windows if w.alive]
        self.on_activate = on_activate
        self.on_make_master = on_make_master
        self.canvas = tk.Canvas(self, bg="#1e1e1e", highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._thumbs: list[wt.HANDLE] = []
        self._cells: list[tuple[int, int, int, int]] = []
        self.canvas.bind("<Configure>", lambda _e: self._layout())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Double-Button-1>", self._double_click)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(50, self._register)

    def _register(self) -> None:
        dest = win32.hwnd_int(win32.GetAncestor(self.winfo_id(), win32.GA_ROOT))
        for window in self.windows:
            handle = wt.HANDLE()
            if win32.DwmRegisterThumbnail(dest, window.hwnd, ctypes.byref(handle)) == 0:
                self._thumbs.append(handle)
            else:
                self._thumbs.append(wt.HANDLE())
        self._layout()

    def _layout(self) -> None:
        count = len(self.windows)
        if not count:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        cols = max(1, math.ceil(math.sqrt(count)))
        rows = math.ceil(count / cols)
        cell_w, cell_h = width // cols, height // rows
        self.canvas.delete("all")
        self._cells = []
        for index, window in enumerate(self.windows):
            x0 = (index % cols) * cell_w
            y0 = (index // cols) * cell_h
            self._cells.append((x0, y0, x0 + cell_w, y0 + cell_h))
            self.canvas.create_text(
                x0 + cell_w // 2, y0 + cell_h - LABEL_HEIGHT // 2,
                text=f"{index + 1}. {window.title}", fill="#e0e0e0",
            )
            if index < len(self._thumbs) and self._thumbs[index]:
                props = win32.DWM_THUMBNAIL_PROPERTIES()
                props.dwFlags = (win32.DWM_TNP_RECTDESTINATION | win32.DWM_TNP_VISIBLE
                                 | win32.DWM_TNP_SOURCECLIENTAREAONLY | win32.DWM_TNP_OPACITY)
                props.rcDestination = wt.RECT(
                    x0 + PADDING, y0 + PADDING, x0 + cell_w - PADDING, y0 + cell_h - LABEL_HEIGHT
                )
                props.opacity = 255
                props.fVisible = True
                props.fSourceClientAreaOnly = True
                win32.DwmUpdateThumbnailProperties(self._thumbs[index], ctypes.byref(props))

    def _hit(self, event) -> GameWindow | None:
        for (x0, y0, x1, y1), window in zip(self._cells, self.windows):
            if x0 <= event.x < x1 and y0 <= event.y < y1:
                return window
        return None

    def _click(self, event) -> None:
        window = self._hit(event)
        if window:
            self.on_activate(window)

    def _double_click(self, event) -> None:
        window = self._hit(event)
        if window:
            self.on_make_master(window)

    def close(self) -> None:
        for handle in self._thumbs:
            if handle:
                win32.DwmUnregisterThumbnail(handle)
        self._thumbs.clear()
        self.destroy()
