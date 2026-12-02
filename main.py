"""Start Revelation Multi Sync:  python main.py

By default the app relaunches itself as Administrator (via UAC) if it is not
already elevated. To run without admin:  python main.py --no-admin
"""
import os
import sys

if sys.platform != "win32":
    sys.exit("Revelation Multi Sync only runs on Windows.")

from autosync import win32


def _maybe_elevate() -> None:
    """Relaunch as Administrator unless already elevated or asked not to."""
    if "--no-admin" in sys.argv or win32.is_admin():
        return
    script = os.path.abspath(sys.argv[0])
    if win32.relaunch_as_admin(script):
        sys.exit(0)  # the new elevated process takes over; this one exits
    print("Continuing without Administrator (UAC declined or failed). A game running "
          "as Administrator may reject the input.")


if __name__ == "__main__":
    _maybe_elevate()
    win32.set_dpi_aware()  # before any window is created
    from autosync.gui import main
    main()
