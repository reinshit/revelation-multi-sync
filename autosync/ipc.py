"""Command packing and the named-pipe client that talks to syncinput.dll.

The controller computes, per slave window, the target client coordinate (via
``mapping.locate``) and sends a packed command over that window's pipe. The
injected DLL replays it inside the game process.
"""
from __future__ import annotations

import struct
from ctypes import wintypes as wt

from . import win32

# Must match the Cmd struct in native/syncinput.c (packed, little-endian, 40 bytes).
_FMT = struct.Struct("<IIiiIiIIQ")
assert _FMT.size == 40

CMD_MOUSE = 1
CMD_KEY = 2
CMD_CONFIG = 3
CMD_CLEAR = 4

PIPE_ACCESS = 0x40000000  # GENERIC_WRITE
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0  # synchronous writes are fine for our small commands

CreateFileW = win32._fn(
    win32.kernel32, "CreateFileW", wt.HANDLE,
    wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE,
)
WriteFile = win32._fn(
    win32.kernel32, "WriteFile", wt.BOOL,
    wt.HANDLE, wt.LPCVOID, wt.DWORD, win32.ctypes.POINTER(wt.DWORD), wt.LPVOID,
)
INVALID_HANDLE_VALUE = wt.HANDLE(-1).value


def pack(cmd_type: int, msg: int = 0, x: int = 0, y: int = 0, flags: int = 0,
         wheel: int = 0, vk: int = 0, scan: int = 0, hwnd: int = 0) -> bytes:
    return _FMT.pack(cmd_type & 0xFFFFFFFF, msg & 0xFFFFFFFF, x, y,
                     flags & 0xFFFFFFFF, wheel, vk & 0xFFFFFFFF, scan & 0xFFFFFFFF, hwnd & 0xFFFFFFFFFFFFFFFF)


def pipe_name(pid: int) -> str:
    return rf"\\.\pipe\autosync_{pid}"


class PipeClient:
    """Write-only client to one injected process's command pipe."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.name = pipe_name(pid)
        self._handle = None

    def connect(self) -> bool:
        handle = CreateFileW(self.name, PIPE_ACCESS, 0, None, OPEN_EXISTING, 0, None)
        if not handle or handle == INVALID_HANDLE_VALUE:
            self._handle = None
            return False
        self._handle = handle
        return True

    @property
    def connected(self) -> bool:
        return self._handle is not None

    def send(self, payload: bytes) -> bool:
        if self._handle is None and not self.connect():
            return False
        written = wt.DWORD(0)
        ok = WriteFile(self._handle, payload, len(payload), win32.ctypes.byref(written), None)
        if not ok or written.value != len(payload):
            self.close()
            return False
        return True

    def configure(self, hwnd: int) -> bool:
        return self.send(pack(CMD_CONFIG, hwnd=hwnd))

    def send_mouse(self, msg: int, x: int, y: int, flags: int = 0, wheel: int = 0) -> bool:
        return self.send(pack(CMD_MOUSE, msg=msg, x=x, y=y, flags=flags, wheel=wheel))

    def send_key(self, msg: int, vk: int, scan: int = 0) -> bool:
        return self.send(pack(CMD_KEY, msg=msg, vk=vk, scan=scan))

    def clear(self) -> bool:
        return self.send(pack(CMD_CLEAR))

    def close(self) -> None:
        if self._handle is not None:
            win32.CloseHandle(self._handle)
            self._handle = None
