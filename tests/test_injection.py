"""Verify the injection + pipe + IAT-hook chain end to end.

Uses native/probe.exe as a stand-in for the Unity game: it polls the same input
APIs (GetForegroundWindow, GetCursorPos, GetAsyncKeyState) and logs them. The
test injects syncinput.dll, sends commands over the pipe, and asserts the
polled values flip to the virtual ones. No real game and no real input needed.

Run from the autosync_py folder:  python -m unittest tests.test_injection -v
"""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from autosync import ipc, win32  # noqa: E402
from autosync.injector import DEFAULT_DLL, inject  # noqa: E402

win32.set_dpi_aware()
NATIVE = ROOT / "native"
PROBE = NATIVE / "probe.exe"
TITLE = f"AutoSyncProbe-{os.getpid()}"


def build_if_needed() -> None:
    import shutil
    gcc = shutil.which("gcc")
    if not gcc:
        raise unittest.SkipTest("gcc (MinGW) not on PATH")
    if not DEFAULT_DLL.exists():
        subprocess.run([gcc, "-O2", "-shared", "-o", str(DEFAULT_DLL), str(NATIVE / "syncinput.c"),
                        "-lkernel32", "-luser32"], check=True, cwd=NATIVE)
    if not PROBE.exists():
        subprocess.run([gcc, "-O2", "-o", str(PROBE), str(NATIVE / "probe.c"), "-luser32", "-lgdi32"],
                       check=True, cwd=NATIVE)


class InjectionChainTest(unittest.TestCase):
    _counter = 0

    def setUp(self):
        build_if_needed()
        InjectionChainTest._counter += 1
        self.title = f"{TITLE}-{InjectionChainTest._counter}"
        self.log = ROOT / "native" / f"probe_{os.getpid()}_{InjectionChainTest._counter}.log"
        self.log.unlink(missing_ok=True)
        self.proc = subprocess.Popen([str(PROBE), self.title, str(self.log)])
        self.hwnd = self._wait_window()
        if not self.hwnd:
            self.proc.terminate()
            raise RuntimeError("probe window did not appear")

    def tearDown(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.unlink(missing_ok=True)

    def _wait_window(self):
        from autosync.windows import find_game_windows
        deadline = time.time() + 10
        while time.time() < deadline:
            for w in find_game_windows(include_all=True, title_filter=self.title):
                return w.hwnd
            time.sleep(0.1)
        return 0

    def _rows(self):
        rows = []
        for line in self.log.read_text().splitlines():
            if not line.startswith("fg="):
                continue
            # line form: fg=<hex> cur=<x>,<y> A=<0|1> L=<0|1>
            d = {}
            for tok in line.split():
                if tok.startswith("fg="):
                    d["fg"] = int(tok[3:], 16)
                elif tok.startswith("cur="):
                    x, y = tok[4:].split(",")
                    d["cur"] = (int(x), int(y))
                elif tok.startswith("A="):
                    d["A"] = int(tok[2:])
                elif tok.startswith("L="):
                    d["L"] = int(tok[2:])
            if {"fg", "cur", "A", "L"} <= d.keys():
                rows.append(d)
        return rows

    def _wait_rows(self, predicate, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = [r for r in self._rows() if predicate(r)]
            if rows:
                return rows
            time.sleep(0.05)
        return []

    def test_injection_overrides_input_apis(self):
        inject(self.proc.pid)
        time.sleep(0.4)  # let the DLL install hooks and open the pipe

        client = ipc.PipeClient(self.proc.pid)
        deadline = time.time() + 5
        while not client.connect() and time.time() < deadline:
            time.sleep(0.1)
        self.assertTrue(client.connected, "DLL pipe did not open (injection failed?)")

        self.assertTrue(client.configure(self.hwnd))
        # Expected virtual cursor: client (123,45) of probe -> screen.
        ox, oy, _, _ = win32.client_rect_screen(self.hwnd)
        exp = (ox + 123, oy + 45)
        # Hold left button down (keeps the hooks "active") and press 'A'.
        self.assertTrue(client.send_mouse(win32.WM_LBUTTONDOWN, 123, 45, win32.MK_LBUTTON))
        self.assertTrue(client.send_key(win32.WM_KEYDOWN, ord("A"), 0x1E))

        fg_rows = self._wait_rows(lambda r: r["fg"] == self.hwnd)
        self.assertTrue(fg_rows, "GetForegroundWindow not hooked to the game window")
        self.assertTrue(self._wait_rows(lambda r: r["L"] == 1), "GetAsyncKeyState(LBUTTON) not active")
        self.assertTrue(self._wait_rows(lambda r: r["A"] == 1), "GetAsyncKeyState('A') not active")
        cur_rows = self._wait_rows(lambda r: abs(r["cur"][0] - exp[0]) <= 2 and abs(r["cur"][1] - exp[1]) <= 2)
        self.assertTrue(cur_rows, f"GetCursorPos not hooked to {exp}")

        # Release: virtual state clears, real APIs return.
        self.assertTrue(client.send_mouse(win32.WM_LBUTTONUP, 123, 45, 0))
        self.assertTrue(client.send_key(win32.WM_KEYUP, ord("A"), 0x1E))
        client.clear()
        time.sleep(0.3)
        released = self._rows()[-1]
        self.assertEqual(released["L"], 0)
        self.assertEqual(released["A"], 0)
        client.close()

    def _ri_rows(self):
        rows = []
        for line in self.log.read_text().splitlines():
            if line.startswith("ri mouse"):
                p = dict(tok.split("=") for tok in line.split()[2:] if "=" in tok)
                rows.append(("mouse", int(p["btn"], 16)))
            elif line.startswith("ri key"):
                p = dict(tok.split("=") for tok in line.split()[2:] if "=" in tok)
                rows.append(("key", int(p["vk"]), int(p["flags"])))
        return rows

    def _wait_ri(self, predicate, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = [r for r in self._ri_rows() if predicate(r)]
            if rows:
                return rows
            time.sleep(0.05)
        return []

    def test_raw_input_synthesis(self):
        """DLL posts WM_INPUT + serves synthetic RAWINPUT; the consumer reads it.

        This is the mechanism a Unity game uses, so success here means our
        synthesis is correct (the game still has to accept it, tested live).
        """
        inject(self.proc.pid)
        time.sleep(0.4)
        client = ipc.PipeClient(self.proc.pid)
        deadline = time.time() + 5
        while not client.connect() and time.time() < deadline:
            time.sleep(0.1)
        self.assertTrue(client.connected, "DLL pipe did not open")
        self.assertTrue(client.configure(self.hwnd))

        client.send_mouse(win32.WM_LBUTTONDOWN, 50, 50, win32.MK_LBUTTON)
        client.send_mouse(win32.WM_LBUTTONUP, 50, 50, 0)
        client.send_key(win32.WM_KEYDOWN, ord("A"), 0x1E)

        # RI_MOUSE_LEFT_BUTTON_DOWN=0x1, _UP=0x2; RI_KEY_MAKE flags=0.
        self.assertTrue(self._wait_ri(lambda r: r[0] == "mouse" and r[1] == 0x1),
                        "raw input: left click DOWN not received")
        self.assertTrue(self._wait_ri(lambda r: r[0] == "mouse" and r[1] == 0x2),
                        "raw input: left click UP not received")
        self.assertTrue(self._wait_ri(lambda r: r[0] == "key" and r[1] == 65 and r[2] == 0),
                        "raw input: key 'A' not received")
        client.close()

    def test_engine_injection_delivery(self):
        """Full controller path: SyncEngine inject-mode delivers to the slave."""
        import time as _t

        from autosync.mapping import InputEvent
        from autosync.sync import SyncEngine
        from autosync.windows import find_game_windows

        gw = find_game_windows(include_all=True, title_filter=self.title)[0]
        engine = SyncEngine(lambda k, t: None)
        engine.inject_mode = True
        try:
            results = engine.arm_injection([gw])
            self.assertTrue(results[0][1], f"arm failed: {results[0][2]}")
            engine.set_targets(None, [gw])
            engine.sync_enabled = True

            ox, oy, w, h = win32.client_rect_screen(self.hwnd)
            exp = (ox + round(0.25 * w), oy + round(0.5 * h))
            event = InputEvent(kind="mouse", msg=win32.WM_LBUTTONDOWN, tfx=0.25, tfy=0.5, mk=win32.MK_LBUTTON)
            engine._emit(event, _t.perf_counter())

            self.assertTrue(
                self._wait_rows(lambda r: abs(r["cur"][0] - exp[0]) <= 2 and abs(r["cur"][1] - exp[1]) <= 2),
                f"engine did not send the cursor to {exp}",
            )
            self.assertTrue(self._wait_rows(lambda r: r["L"] == 1), "engine did not press the left button")
        finally:
            engine.close_injection()


if __name__ == "__main__":
    unittest.main()
