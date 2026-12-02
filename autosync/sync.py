"""Mirror input from a master window to the other windows.

Low-level mouse/keyboard hooks observe the real input. While the master is
the foreground window, every event is normalised against the master and
posted as a window message to each slave window (see ``mapping``). Hook
callbacks only enqueue; a worker thread does the window work so the hooks
never slow down the system's input.
"""
from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import wintypes as wt
from typing import Callable

from . import win32
from .injector import InjectionError, inject
from .ipc import PipeClient
from .macro import Recorder
from .mapping import InputEvent, dispatch, normalize_key, normalize_mouse
from .windows import GameWindow

Notify = Callable[[str, str], None]

# Ctrl+Alt+<key> global hotkeys, handled inside the keyboard hook.
HOTKEYS = {ord("S"): "toggle_sync", ord("R"): "toggle_record", ord("X"): "stop_playback"}

BUTTON_BITS = {
    win32.WM_LBUTTONDOWN: win32.MK_LBUTTON,
    win32.WM_LBUTTONUP: win32.MK_LBUTTON,
    win32.WM_RBUTTONDOWN: win32.MK_RBUTTON,
    win32.WM_RBUTTONUP: win32.MK_RBUTTON,
    win32.WM_MBUTTONDOWN: win32.MK_MBUTTON,
    win32.WM_MBUTTONUP: win32.MK_MBUTTON,
}
BUTTON_DOWN = {win32.WM_LBUTTONDOWN, win32.WM_RBUTTONDOWN, win32.WM_MBUTTONDOWN}


class HookThread(threading.Thread):
    """Owns the low-level hooks and the message loop they require."""

    def __init__(self, on_mouse, on_key) -> None:
        super().__init__(daemon=True, name="input-hooks")
        self.on_mouse = on_mouse
        self.on_key = on_key
        self.tid = 0
        self.installed = threading.Event()
        self.error = ""
        self._mouse_hook = None
        self._key_hook = None
        # Keep references so the callbacks are not garbage collected.
        self._mouse_proc = win32.HOOKPROC(self._mouse_cb)
        self._key_proc = win32.HOOKPROC(self._key_cb)

    def run(self) -> None:
        self.tid = win32.GetCurrentThreadId()
        module = win32.GetModuleHandleW(None)
        self._mouse_hook = win32.SetWindowsHookExW(win32.WH_MOUSE_LL, self._mouse_proc, module, 0)
        self._key_hook = win32.SetWindowsHookExW(win32.WH_KEYBOARD_LL, self._key_proc, module, 0)
        if not self._mouse_hook or not self._key_hook:
            self.error = f"SetWindowsHookExW failed (error {ctypes.get_last_error()})"
        self.installed.set()
        msg = wt.MSG()
        while win32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            win32.TranslateMessage(ctypes.byref(msg))
            win32.DispatchMessageW(ctypes.byref(msg))
        for hook in (self._mouse_hook, self._key_hook):
            if hook:
                win32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        if self.tid:
            win32.PostThreadMessageW(self.tid, win32.WM_QUIT, 0, 0)

    def _mouse_cb(self, code, wparam, lparam):
        if code == win32.HC_ACTION:
            info = ctypes.cast(lparam, ctypes.POINTER(win32.MSLLHOOKSTRUCT)).contents
            try:
                self.on_mouse(int(wparam), info.pt.x, info.pt.y, info.mouseData, info.flags)
            except Exception:  # never let an exception escape into the hook chain
                pass
        return win32.CallNextHookEx(None, code, wparam, lparam)

    def _key_cb(self, code, wparam, lparam):
        if code == win32.HC_ACTION:
            info = ctypes.cast(lparam, ctypes.POINTER(win32.KBDLLHOOKSTRUCT)).contents
            try:
                if self.on_key(int(wparam), info.vkCode, info.scanCode, info.flags):
                    return 1  # swallow our own hotkeys
            except Exception:
                pass
        return win32.CallNextHookEx(None, code, wparam, lparam)


class SyncEngine:
    def __init__(self, notify: Notify) -> None:
        self.notify = notify
        self.master: GameWindow | None = None
        self.slaves: list[GameWindow] = []
        self.sync_enabled = False
        self.sync_mouse_move = True
        self.move_interval = 1 / 60
        self.inject_mode = False
        self.pipes: dict[int, PipeClient] = {}  # keyed by slave hwnd
        self.recorder: Recorder | None = None
        self._queue: queue.Queue = queue.Queue(maxsize=4096)
        self._running = threading.Event()
        self._hooks = HookThread(self._on_mouse, self._on_key)
        self._worker = threading.Thread(target=self._work, daemon=True, name="sync-worker")
        self._buttons = 0
        self._last_move = 0.0
        self._swallowed: set[int] = set()
        self._blocked: set[int] = set()
        self._lock = threading.Lock()

    # --- lifecycle ---------------------------------------------------------------
    def start(self) -> str:
        self._running.set()
        self._hooks.start()
        self._worker.start()
        self._hooks.installed.wait(5)
        return self._hooks.error

    def shutdown(self) -> None:
        self._running.clear()
        self._hooks.stop()
        self._queue.put(None)

    @property
    def hooks_active(self) -> bool:
        return self._hooks.installed.is_set() and not self._hooks.error

    # --- configuration (called from the GUI thread) -----------------------------
    def set_targets(self, master: GameWindow | None, slaves: list[GameWindow]) -> None:
        with self._lock:
            self.master = master
            self.slaves = [s for s in slaves if master is None or s.hwnd != master.hwnd]
            self._blocked.clear()
            live = {s.hwnd for s in self.slaves}
            for hwnd in [h for h in self.pipes if h not in live]:
                self.pipes.pop(hwnd).close()

    # --- injection delivery -----------------------------------------------------
    def arm_injection(self, slaves: list[GameWindow]) -> list[tuple[GameWindow, bool, str]]:
        """Inject syncinput.dll into each slave and open its command pipe.

        Returns (slave, ok, message) per slave. Re-injecting an already-injected
        process is a harmless no-op (the DLL guards against double init).
        """
        results = []
        for slave in slaves:
            if not slave.alive:
                results.append((slave, False, "window already closed"))
                continue
            try:
                inject(slave.pid)
            except InjectionError as exc:
                results.append((slave, False, str(exc)))
                continue
            pipe = self.pipes.get(slave.hwnd) or PipeClient(slave.pid)
            ok = pipe.connected
            for _ in range(25):
                if ok or pipe.connect():
                    ok = True
                    break
                time.sleep(0.1)
            if ok and pipe.configure(slave.hwnd):
                with self._lock:
                    self.pipes[slave.hwnd] = pipe
                results.append((slave, True, "siap"))
            else:
                results.append((slave, False, "DLL pipe did not open"))
        return results

    def clear_injection(self) -> None:
        with self._lock:
            pipes = list(self.pipes.values())
        for pipe in pipes:
            pipe.clear()

    def close_injection(self) -> None:
        with self._lock:
            pipes, self.pipes = list(self.pipes.values()), {}
        for pipe in pipes:
            pipe.clear()
            pipe.close()

    def _deliver_injected(self, event: InputEvent, slave: GameWindow) -> None:
        pipe = self.pipes.get(slave.hwnd)
        if pipe is None:
            return
        if event.kind == "mouse":
            _, _, w, h = win32.client_rect_screen(slave.hwnd)
            cx = max(0, min(w - 1, round(event.tfx * w)))
            cy = max(0, min(h - 1, round(event.tfy * h)))
            pipe.send_mouse(event.msg, cx, cy, event.mk, event.wheel)
        else:
            pipe.send_key(event.msg, event.vk, event.scan)

    def start_recording(self) -> None:
        self.recorder = Recorder()

    def stop_recording(self) -> list[InputEvent]:
        recorder, self.recorder = self.recorder, None
        return recorder.take() if recorder else []

    # --- hook callbacks (hook thread: keep fast) --------------------------------
    def _on_mouse(self, msg, x, y, data, flags) -> None:
        if flags & win32.LLMHF_INJECTED or msg not in win32.MOUSE_MESSAGES:
            return
        try:
            self._queue.put_nowait(("m", msg, x, y, data, time.perf_counter()))
        except queue.Full:
            pass

    def _on_key(self, msg, vk, scan, flags) -> bool:
        if flags & win32.LLKHF_INJECTED:
            return False
        down = msg in (win32.WM_KEYDOWN, win32.WM_SYSKEYDOWN)
        if not down and vk in self._swallowed:
            self._swallowed.discard(vk)
            return True
        if down and vk in HOTKEYS and win32.key_down(win32.VK_CONTROL) and win32.key_down(win32.VK_MENU):
            self._swallowed.add(vk)
            self._queue.put_nowait(("h", HOTKEYS[vk]))
            return True
        try:
            self._queue.put_nowait(("k", msg, vk, scan, flags, time.perf_counter()))
        except queue.Full:
            pass
        return False

    # --- worker ------------------------------------------------------------------
    def _work(self) -> None:
        while self._running.is_set():
            item = self._queue.get()
            if item is None:
                break
            try:
                if item[0] == "h":
                    self.notify("hotkey", item[1])
                elif item[0] == "m":
                    self._handle_mouse(*item[1:])
                else:
                    self._handle_key(*item[1:])
            except Exception as exc:  # keep the worker alive
                self.notify("log", f"Sync error: {exc!r}")

    def _master_active(self) -> GameWindow | None:
        master = self.master
        if master is None or not (self.sync_enabled or self.recorder):
            return None
        if not master.alive:
            return None
        foreground = win32.hwnd_int(win32.GetAncestor(win32.GetForegroundWindow(), win32.GA_ROOT))
        return master if foreground == master.hwnd else None

    def _modifier_flags(self) -> int:
        flags = self._buttons
        if win32.key_down(win32.VK_SHIFT):
            flags |= win32.MK_SHIFT
        if win32.key_down(win32.VK_CONTROL):
            flags |= win32.MK_CONTROL
        return flags

    def _handle_mouse(self, msg, x, y, data, stamp) -> None:
        bit = BUTTON_BITS.get(msg, 0)
        was_dragging = self._buttons != 0
        if msg in BUTTON_DOWN:
            self._buttons |= bit
        elif bit:
            self._buttons &= ~bit

        master = self._master_active()
        if master is None:
            return
        mx, my, mw, mh = win32.client_rect_screen(master.hwnd)
        inside = mx <= x < mx + mw and my <= y < my + mh
        if not inside and not was_dragging:
            return
        if msg == win32.WM_MOUSEMOVE:
            if not self.sync_mouse_move and not self._buttons:
                return
            if stamp - self._last_move < self.move_interval:
                return
            self._last_move = stamp

        wheel = ctypes.c_short((data >> 16) & 0xFFFF).value if msg == win32.WM_MOUSEWHEEL else 0
        mk = self._modifier_flags() | (bit if msg in BUTTON_DOWN else 0)
        if msg not in BUTTON_DOWN and bit:
            mk &= ~bit
        event = normalize_mouse(master.hwnd, x, y, msg, mk, wheel)
        self._emit(event, stamp)

    def _handle_key(self, msg, vk, scan, flags, stamp) -> None:
        master = self._master_active()
        if master is None:
            return
        self._emit(normalize_key(master.hwnd, msg, vk, scan, flags), stamp)

    def _emit(self, event: InputEvent, stamp: float) -> None:
        recorder = self.recorder
        if recorder is not None:
            recorder.add(InputEvent(**{**event.__dict__, "path": [list(p) for p in event.path]}), stamp)
        if not self.sync_enabled:
            return
        with self._lock:
            slaves = list(self.slaves)
        for slave in slaves:
            if self.inject_mode:
                self._deliver_injected(event, slave)
                continue
            error = dispatch(event, slave.hwnd)
            if error == win32.ERROR_ACCESS_DENIED and slave.hwnd not in self._blocked:
                self._blocked.add(slave.hwnd)
                self.notify(
                    "log",
                    f"Input to '{slave.title}' is blocked by Windows (UIPI). The game runs as "
                    "Administrator: run Revelation Multi Sync as Administrator too.",
                )
