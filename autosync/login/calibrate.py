"""Record the SEQUENCE of button positions to reach 'Login by Zing', ONCE, so
login_account can click them each launch. On this game Zing is hidden behind a "More"
button, so the sequence is: More -> Zing (2 clicks).

Positions are stored as fractions of the game window (resolution-proof) in
<config.APP_DIR>/revlogin_config.json under "zing_sequence" -- the SAME file
login_account reads.

Usage (runnable CLI, either form works):
    python -m autosync.login.calibrate
    python autosync/login/calibrate.py

    1. Launch the game so its login screen (method buttons) is visible.
    2. Run this.
    3. For each step, hover the mouse over the button and HOLD during the countdown.
       Between steps the tool clicks the previous button (e.g. More) so the next one
       (Zing) becomes visible. It does NOT click the last button (Zing itself).
"""
from __future__ import annotations

import json
import os
import time

try:  # run as a module: python -m autosync.login.calibrate
    from .. import config
    from . import _input as gameinput
except ImportError:  # run as a plain script: python calibrate.py
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from autosync import config
    from autosync.login import _input as gameinput

CONFIG = config.APP_DIR / "revlogin_config.json"


def capture(hwnd, label: str):
    print(f"\n>> Hover the mouse over {label} and HOLD it there.")
    for n in range(5, 0, -1):
        print(f"   capturing in {n}...")
        time.sleep(1.0)
    frac = gameinput.cursor_fraction_in(hwnd)
    if not frac or not (0 <= frac[0] <= 1 and 0 <= frac[1] <= 1):
        print(f"   cursor was outside the game window ({frac}).")
        return None
    pt = {"fx": round(frac[0], 4), "fy": round(frac[1], 4)}
    print(f"   captured {label}: {pt}")
    return pt


def main() -> int:
    pids = gameinput.find_pids("tym.exe")
    if not pids:
        print("tym.exe not running. Launch the game to its login screen first.")
        return 1
    hwnd = gameinput.find_main_window(pids[0])
    if not hwnd:
        print("Could not find the game window.")
        return 1

    try:
        n = int(input("How many clicks to reach Zing (More then Zing = 2) [2]: ").strip() or "2")
    except ValueError:
        n = 2
    n = max(1, min(n, 5))

    seq = []
    for i in range(n):
        last = (i == n - 1)
        label = "the Zing button" if last else ("the 'More' button" if i == 0 else f"button #{i+1}")
        pt = capture(hwnd, label)
        if not pt:
            print("Aborting -- re-run and keep the mouse on the button.")
            return 1
        seq.append(pt)
        if not last:
            print(f"   clicking {label} so the next button appears...")
            gameinput.click_fraction(hwnd, pt["fx"], pt["fy"])
            time.sleep(2.0)

    cfg = {}
    if os.path.exists(CONFIG):
        try:
            with open(CONFIG, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    cfg["zing_sequence"] = seq
    cfg.pop("zing_button", None)
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    print(f"\nSaved click sequence ({len(seq)} steps) -> {CONFIG}")
    print("login_account will click these in order each launch. Re-run if the layout changes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
