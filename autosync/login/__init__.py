r"""Per-account auto-login for the Revelation PC client, as a FUNCTION (no CLI).

Ported from the proven revlogin/autologin.py prototype and made multi-account-safe.
`login_account(account, ...)` launches one tym.exe instance with the game's own login
browser suppressed, injects the OAuth-capture hook, auto-clicks the calibrated login
method, and drives the Playwright login -- all driven by a GUI (status callback), one
account at a time (or several concurrently, since each launch uses its own URL file).

Flow per account:
  1. set REVLOGIN_SUPPRESS=1, REVLOGIN_METHOD=<method>, REVLOGIN_URLFILE=<unique path>,
     launch  tym.exe "" --tid <tid> --cid client_<cid>
  2. inject oauth_hook.dll -> it captures the OAuth URL+port into REVLOGIN_URLFILE AND
     replaces the browser popup with a no-op (never fails the game's callback listener)
  3. auto-click the calibrated More->Zing sequence so the game opens that method's listener
  4. wait for the unique URL file, then run the Playwright login -> game logs in

MULTI-ACCOUNT SAFETY: the prototype wrote the captured URL to ONE shared file
(%TEMP%\revlogin_hook\oauth_url.txt), which two concurrent logins would clobber. Each
launch here sets a UNIQUE REVLOGIN_URLFILE (cid + uuid, under %TEMP%\revlogin_hook) that
the hook writes and this launch alone reads, so N accounts can log in at once safely.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from .. import config
from . import _input as gameinput
from . import _playwright
from ._inject import inject

DEFAULT_GAME = r"G:\LVLUP\Revelation\tym.exe"
DEFAULT_WAIT = 45  # seconds to wait for the OAuth URL capture

# The click-sequence calibration lives next to the app's other settings.
CONFIG_PATH = config.APP_DIR / "revlogin_config.json"

__all__ = ["login_account", "CONFIG_PATH", "DEFAULT_GAME"]


def _default_dll() -> str:
    """Locate oauth_hook.dll both from source and when frozen into an .exe (mirrors
    autosync.injector._default_dll for syncinput.dll)."""
    if getattr(sys, "frozen", False):
        bundled = Path(getattr(sys, "_MEIPASS", ".")) / "native" / "oauth_hook.dll"
        stable_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RevelationMultiSync"
        stable = stable_dir / "oauth_hook.dll"
        try:
            stable_dir.mkdir(parents=True, exist_ok=True)
            if bundled.exists() and (not stable.exists()
                                     or stable.stat().st_size != bundled.stat().st_size):
                shutil.copy2(bundled, stable)
            return str(stable)
        except OSError:
            return str(bundled)
    # .../autosync/login/__init__.py -> up 3 -> autosync_py, then native/oauth_hook.dll
    return str(Path(__file__).resolve().parent.parent.parent / "native" / "oauth_hook.dll")


def _emit(on_status, msg: str) -> None:
    print(msg)
    if on_status:
        try:
            on_status(msg)
        except Exception:
            pass


def _inject_with_retry(pid: int, dll: str, tries: int = 6) -> None:
    last = None
    for _ in range(tries):
        try:
            inject(pid, dll)
            return
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.5)
    raise last if last else RuntimeError("inject failed")


def _load_sequence(method: str) -> list | None:
    """Read the calibrated click sequence for `method` from the config, or None."""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    seq = cfg.get(f"{method}_sequence")
    if not seq:
        b = cfg.get(f"{method}_button")
        seq = [b] if b else None
    return seq


def _auto_click_method(pid: int, method: str, delay: float, on_status) -> bool:
    """Auto-click the login-method button sequence (the game doesn't auto-open Zing).
    Needs a one-time calibration (calibrate.py). Returns True if it clicked."""
    seq = _load_sequence(method)
    if not seq:
        _emit(on_status, f"[*] now click  More -> Login by {method}  in the game yourself; "
                         f"it will capture the login and continue.")
        return False
    hwnd = None
    for _ in range(15):
        hwnd = gameinput.find_main_window(pid)
        if hwnd:
            break
        time.sleep(1.0)
    if not hwnd:
        _emit(on_status, "[*] game window not found; click the button manually.")
        return False
    _emit(on_status, f"[*] waiting {delay:.0f}s for the login screen, then clicking "
                     f"{method} ({len(seq)} step(s))...")
    time.sleep(delay)
    for i, pt in enumerate(seq):
        x, y = gameinput.click_fraction(hwnd, pt["fx"], pt["fy"])
        _emit(on_status, f"[OK] click {i + 1}/{len(seq)} at screen ({x},{y})")
        if i < len(seq) - 1:
            time.sleep(1.5)   # let the 'More' menu expand before clicking Zing
    return True


def _build_login_url(captured: str | None, method: str) -> str | None:
    """Use the captured /oauth/<method> URL as-is (it carries that method's own port).
    Each method opens a DIFFERENT callback port, so mixing them breaks the handoff."""
    if captured and f"/oauth/{method}" in captured:
        return captured
    return None


def login_account(account: dict, window: str = "hidden", method: str = "zing",
                  game: str = DEFAULT_GAME, click_delay: float = 9.0,
                  on_status=None) -> bool:
    """Launch one Revelation instance and auto-login `account`, browser suppressed.

    account keys: name, user, password, cid (int), tid (str), proxy (optional, ignored).
    window: "show" | "hidden" (headed off-screen, best reCAPTCHA) | "headless".
    method: login method the game opens and we drive (default "zing").
    on_status(message:str): optional progress callback (also printed).

    Returns True if credentials were submitted / the browser closed cleanly; False on a
    clear failure (game/dll missing, inject failed, or no OAuth URL captured within the
    wait). Intended to be run in a BACKGROUND THREAD by the GUI -- it blocks for the
    whole launch+inject+click+login sequence.
    """
    dll = _default_dll()
    if not os.path.isfile(game):
        _emit(on_status, f"[!!] game not found: {game}")
        return False
    if not os.path.isfile(dll):
        _emit(on_status, f"[!!] oauth_hook.dll not found: {dll} "
                         f"(build it: powershell native\\build_oauth.ps1)")
        return False

    cid = account.get("cid", 0)
    name = account.get("name") or f"client_{cid}"
    tid = account.get("tid")
    if not tid:
        _emit(on_status, f"[!!] account {name!r} has no tid (stable per-account GUID required).")
        return False

    # UNIQUE per-launch URL file -> concurrent logins never clash. The hook creates
    # %TEMP%\revlogin_hook itself; we create it too so our read side always has the dir.
    hook_dir = os.path.join(tempfile.gettempdir(), "revlogin_hook")
    try:
        os.makedirs(hook_dir, exist_ok=True)
    except OSError:
        pass
    url_file = os.path.join(hook_dir, f"oauth_url_{cid}_{uuid.uuid4().hex}.txt")
    try:
        os.remove(url_file)   # never react to a stale file (defensive; uuid is unique)
    except OSError:
        pass

    env = os.environ.copy()
    env["REVLOGIN_SUPPRESS"] = "1"
    env["REVLOGIN_METHOD"] = method
    env["REVLOGIN_URLFILE"] = url_file

    cid_arg = f"client_{cid}"
    cmd = f'"{game}" "" --tid {tid} --cid {cid_arg}'
    _emit(on_status, f"[*] launching {name}: {cmd}")
    try:
        proc = subprocess.Popen(cmd, cwd=os.path.dirname(game), env=env)
    except OSError as e:
        _emit(on_status, f"[!!] launch failed: {e}")
        return False
    _emit(on_status, f"[*] pid {proc.pid} (--cid {cid_arg}); injecting hook (suppress=on)...")

    time.sleep(1.5)
    try:
        _inject_with_retry(proc.pid, dll)
        _emit(on_status, "[OK] hook injected")
    except Exception as e:  # noqa: BLE001
        _emit(on_status, f"[!!] inject failed: {e}")
        return False

    _auto_click_method(proc.pid, method, click_delay, on_status)

    _emit(on_status, "[*] waiting for the game to open login (URL capture)...")
    captured = None
    for i in range(DEFAULT_WAIT):
        if os.path.isfile(url_file):
            try:
                with open(url_file, "r", encoding="utf-8") as f:
                    captured = f.read().strip()
            except OSError:
                captured = None
            if captured:
                break
        if i == 10:
            _emit(on_status, f"    (if the game is at the login screen, click the {method} option once)")
        time.sleep(1.0)

    url = _build_login_url(captured, method)
    if not url:
        _emit(on_status, f"[!!] no {method}-login URL captured in {DEFAULT_WAIT}s. "
                         f"Click the {method} option in-game so it opens that listener, then retry.")
        _cleanup(url_file)
        return False

    _emit(on_status, f"[*] captured; logging in {name} via /oauth/{method} (port in URL)...")
    profile_dir = os.path.join(str(config.APP_DIR), "login_profiles", name)
    try:
        _playwright.login(
            url=url,
            user=account.get("user", ""),
            password=account.get("password", ""),
            profile_dir=profile_dir,
            mode="fill",
            visibility=window,
            on_status=on_status,
        )
    except Exception as e:  # noqa: BLE001
        _emit(on_status, f"[!!] login failed: {e}")
        return False
    finally:
        _cleanup(url_file)

    _emit(on_status, f"[OK] login flow complete for {name}.")
    return True


def _cleanup(url_file: str) -> None:
    try:
        os.remove(url_file)
    except OSError:
        pass
