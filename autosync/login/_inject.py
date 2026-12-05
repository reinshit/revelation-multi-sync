"""DLL injection via classic CreateRemoteThread + LoadLibraryW.

Ported verbatim from the proven revlogin/launch.py prototype's inject(), including the
`GetModuleHandleW.restype = HMODULE` fix (without it ctypes truncates the 64-bit module
handle, LoadLibraryW resolution fails, and the remote thread crashes).
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_ALL_ACCESS = 0x1F0FFF
MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x04


def inject(pid: int, dll_path: str) -> None:
    dll_path = os.path.abspath(dll_path)
    if not os.path.isfile(dll_path):
        raise FileNotFoundError(dll_path)
    buf = ctypes.create_unicode_buffer(dll_path)
    size = ctypes.sizeof(buf)

    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not h:
        err = ctypes.get_last_error()
        hint = "  (run as Administrator?)" if err == 5 else ""
        raise OSError(f"OpenProcess({pid}) failed, error {err}{hint}")
    try:
        k32.VirtualAllocEx.restype = wintypes.LPVOID
        k32.VirtualAllocEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID,
                                       ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
        remote = k32.VirtualAllocEx(h, None, size, MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not remote:
            raise OSError(f"VirtualAllocEx failed, error {ctypes.get_last_error()}")
        k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPCVOID,
                                           ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        written = ctypes.c_size_t(0)
        if not k32.WriteProcessMemory(h, remote, buf, size, ctypes.byref(written)):
            raise OSError(f"WriteProcessMemory failed, error {ctypes.get_last_error()}")

        k32.GetModuleHandleW.restype = wintypes.HMODULE
        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kmod = k32.GetModuleHandleW("kernel32.dll")
        k32.GetProcAddress.restype = wintypes.LPVOID
        k32.GetProcAddress.argtypes = [wintypes.HMODULE, wintypes.LPCSTR]
        load_library = k32.GetProcAddress(kmod, b"LoadLibraryW")

        k32.CreateRemoteThread.restype = wintypes.HANDLE
        k32.CreateRemoteThread.argtypes = [wintypes.HANDLE, wintypes.LPVOID, ctypes.c_size_t,
                                           wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD,
                                           wintypes.LPVOID]
        thread = k32.CreateRemoteThread(h, None, 0, load_library, remote, 0, None)
        if not thread:
            raise OSError(f"CreateRemoteThread failed, error {ctypes.get_last_error()}")
        k32.WaitForSingleObject(thread, 10000)
        k32.CloseHandle(thread)
    finally:
        k32.CloseHandle(h)
