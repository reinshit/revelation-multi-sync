"""Test injection into the real game BEFORE wiring up full sync.

Injects syncinput.dll into a single game process, then prints the log from
inside that process. The goal is only to confirm the DLL loads and installs
its hooks without crashing the game. It does not send any clicks.

Usage:
    python inject_test.py "Revelation Mobile"      # match the window title
    python inject_test.py 6084                      # or a PID directly

Run as Administrator if the game runs as Administrator.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from autosync import win32
from autosync.injector import DEFAULT_DLL, inject
from autosync.windows import find_game_windows

win32.set_dpi_aware()


def resolve_pid(arg: str) -> tuple[int, str]:
    if arg.isdigit():
        return int(arg), f"PID {arg}"
    matches = find_game_windows(include_all=True, title_filter=arg)
    if not matches:
        raise SystemExit(f"No window whose title contains '{arg}'.")
    for w in matches:
        print(f"  found: pid={w.pid} '{w.title}' ({w.process})")
    return matches[0].pid, matches[0].title


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if not DEFAULT_DLL.exists():
        raise SystemExit(f"Build it first: powershell native\\build.ps1  ({DEFAULT_DLL} does not exist yet)")

    pid, label = resolve_pid(sys.argv[1])
    print(f"\nInjecting {DEFAULT_DLL.name} into {label} (pid {pid})...")
    print("Admin:", "yes" if win32.is_admin() else "no")
    inject(pid)
    print("Injection sent. Waiting for the DLL to install its hooks...")
    time.sleep(1.0)

    log = Path(os.environ["TEMP"]) / f"autosync_inject_{pid}.log"
    if log.exists():
        print(f"\n--- log from inside the process ({log}) ---")
        print(log.read_text(encoding="utf-8", errors="replace").strip())
        print("--- end ---")
        if "installed" in log.read_text(errors="replace"):
            print("\nOK: DLL loaded and hooks installed. Is the game still running? If so, injection is safe.")
    else:
        print("No log yet. The DLL may have failed to load; check whether the game is still running.")


if __name__ == "__main__":
    main()
