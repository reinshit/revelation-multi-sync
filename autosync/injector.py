"""Load syncinput.dll into a target process (classic CreateRemoteThread).

Writes the DLL path into the target, then runs LoadLibraryW there. LoadLibraryW
lives at the same address in every process of the same architecture, so the
remote thread can call it directly. No code or memory of the game is modified.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
from ctypes import wintypes as wt
from pathlib import Path

from . import win32

PROCESS_CREATE_THREAD = 0x0002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_READ = 0x0010
INJECT_RIGHTS = (PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION
                 | PROCESS_VM_OPERATION | PROCESS_VM_WRITE | PROCESS_VM_READ)

MEM_COMMIT_RESERVE = 0x3000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
INFINITE = 0xFFFFFFFF

k = win32.kernel32
VirtualAllocEx = win32._fn(k, "VirtualAllocEx", wt.LPVOID, wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD, wt.DWORD)
VirtualFreeEx = win32._fn(k, "VirtualFreeEx", wt.BOOL, wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD)
WriteProcessMemory = win32._fn(
    k, "WriteProcessMemory", wt.BOOL, wt.HANDLE, wt.LPVOID, wt.LPCVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
)
CreateRemoteThread = win32._fn(
    k, "CreateRemoteThread", wt.HANDLE,
    wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.LPVOID, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD),
)
WaitForSingleObject = win32._fn(k, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
GetExitCodeThread = win32._fn(k, "GetExitCodeThread", wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
GetProcAddress = win32._fn(k, "GetProcAddress", wt.LPVOID, wt.HMODULE, wt.LPCSTR)

def _default_dll() -> Path:
    """Locate syncinput.dll both when run from source and when frozen into an .exe.

    When frozen, the DLL is bundled under _MEIPASS/native. We copy it once to a
    stable per-user folder so its path stays valid across runs (and after the
    app exits, while a game may still hold it) instead of a temp extraction dir.
    """
    if getattr(sys, "frozen", False):
        bundled = Path(getattr(sys, "_MEIPASS", ".")) / "native" / "syncinput.dll"
        stable_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RevelationMultiSync"
        stable = stable_dir / "syncinput.dll"
        try:
            stable_dir.mkdir(parents=True, exist_ok=True)
            if bundled.exists() and (not stable.exists()
                                     or stable.stat().st_size != bundled.stat().st_size):
                shutil.copy2(bundled, stable)
            return stable
        except OSError:
            return bundled
    return Path(__file__).resolve().parent.parent / "native" / "syncinput.dll"


DEFAULT_DLL = _default_dll()


class InjectionError(RuntimeError):
    pass


def inject(pid: int, dll_path: str | os.PathLike = DEFAULT_DLL) -> None:
    dll = Path(dll_path).resolve()
    if not dll.exists():
        raise InjectionError(f"DLL not found: {dll}  (run native/build.ps1 first)")
    path_bytes = (str(dll) + "\0").encode("utf-16-le")

    process = win32.OpenProcess(INJECT_RIGHTS, False, pid)
    if not process:
        raise InjectionError(
            f"OpenProcess failed for pid {pid} (error {ctypes.get_last_error()}). "
            "If the game runs as Administrator, run Revelation Multi Sync as Administrator too."
        )
    remote = None
    try:
        load_library = GetProcAddress(win32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
        if not load_library:
            raise InjectionError("Could not resolve LoadLibraryW.")
        remote = VirtualAllocEx(process, None, len(path_bytes), MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not remote:
            raise InjectionError(f"VirtualAllocEx failed (error {ctypes.get_last_error()}).")
        written = ctypes.c_size_t(0)
        if not WriteProcessMemory(process, remote, path_bytes, len(path_bytes), ctypes.byref(written)):
            raise InjectionError(f"WriteProcessMemory failed (error {ctypes.get_last_error()}).")
        thread = CreateRemoteThread(process, None, 0, load_library, remote, 0, None)
        if not thread:
            raise InjectionError(f"CreateRemoteThread failed (error {ctypes.get_last_error()}).")
        try:
            WaitForSingleObject(thread, 10000)
            exit_code = wt.DWORD(0)
            GetExitCodeThread(thread, ctypes.byref(exit_code))
            if exit_code.value == 0:
                raise InjectionError("LoadLibraryW in the target process returned 0 (DLL failed to load).")
        finally:
            win32.CloseHandle(thread)
    finally:
        if remote:
            VirtualFreeEx(process, remote, 0, MEM_RELEASE)
        win32.CloseHandle(process)
