"""Tests for AutoSync. Run from the autosync_py folder:

    python -m unittest discover -s tests -v

The end-to-end tests start three fake emulator windows (tests/fake_target.py)
and post messages to them; they never move the real mouse or type keys.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from autosync import win32  # noqa: E402

win32.set_dpi_aware()

from autosync import layout, macro, mapping  # noqa: E402
from autosync.mapping import InputEvent  # noqa: E402
from autosync.sync import SyncEngine  # noqa: E402
from autosync.windows import CaptionRenamer, find_game_windows  # noqa: E402

TOKEN = f"FakeEmu-{os.getpid()}"


class PureLogicTests(unittest.TestCase):
    def test_grid_positions_fill_rows(self):
        cells = layout.grid_positions(5, 2, 10, 20, 100, 50, gap=5)
        self.assertEqual(cells, [(10, 20), (115, 20), (10, 75), (115, 75), (10, 130)])

    def test_scale_clamps_inside_span(self):
        self.assertEqual(mapping.scale(0.5, 200), 100)
        self.assertEqual(mapping.scale(1.0, 200), 199)
        self.assertEqual(mapping.scale(-0.1, 200), 0)
        self.assertEqual(mapping.scale(0.5, 0), 0)

    def test_key_lparam_bits(self):
        down = InputEvent(kind="key", msg=win32.WM_KEYDOWN, vk=0x41, scan=0x1E)
        up = InputEvent(kind="key", msg=win32.WM_KEYUP, vk=0x41, scan=0x1E, ext=True)
        self.assertEqual(mapping.key_lparam(down), 0x001E0001)
        self.assertEqual(mapping.key_lparam(up), 0xC11E0001)

    def test_make_lparam_masks_negative(self):
        self.assertEqual(win32.make_lparam(-1, 2), 0x0002FFFF)

    def test_macro_round_trip(self):
        events = [
            InputEvent(kind="mouse", msg=win32.WM_LBUTTONDOWN, t=0.0, path=[["A", 0]], fx=0.25, fy=0.5, mk=1),
            InputEvent(kind="key", msg=win32.WM_KEYDOWN, t=0.5, vk=65, scan=30),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = macro.save_macro(Path(folder), "tes/makro", events)
            self.assertEqual(path.name, "tes_makro.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["events"][0]["name"], "LEFT MOUSE DOWN")
            self.assertEqual(macro.load_macro(path), events)
            second = macro.save_macro(Path(folder), "tes/makro", events)
            self.assertEqual(second.name, "tes_makro_2.json")

    def test_recorder_relative_times(self):
        recorder = macro.Recorder()
        recorder.add(InputEvent(kind="key", msg=win32.WM_KEYDOWN), 100.0)
        recorder.add(InputEvent(kind="key", msg=win32.WM_KEYUP), 100.25)
        self.assertEqual([e.t for e in recorder.take()], [0.0, 0.25])
        self.assertEqual(recorder.take(), [])


class HookTests(unittest.TestCase):
    def test_hooks_install_and_stop(self):
        engine = SyncEngine(lambda kind, text: None)
        error = engine.start()
        try:
            self.assertEqual(error, "")
            self.assertTrue(engine.hooks_active)
        finally:
            engine.shutdown()


class EndToEndTests(unittest.TestCase):
    """Fake emulators of different sizes: master 400x300, slaves 640x480 and 320x260."""

    SPECS = [(40, 40, 400, 300), (480, 40, 640, 480), (1160, 40, 320, 260)]

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.logs = []
        cls.procs = []
        script = Path(__file__).with_name("fake_target.py")
        for index, (x, y, w, h) in enumerate(cls.SPECS, start=1):
            log = Path(cls.tmp.name) / f"fake{index}.jsonl"
            cls.logs.append(log)
            cls.procs.append(subprocess.Popen(
                [sys.executable, str(script), f"{TOKEN} {index}", str(x), str(y), str(w), str(h), str(log)]
            ))
        deadline = time.time() + 15
        cls.windows = []
        while time.time() < deadline:
            found = find_game_windows(include_all=True, title_filter=TOKEN)
            ready = all(log.exists() and "ready" in log.read_text() for log in cls.logs)
            if len(found) == len(cls.SPECS) and ready:
                cls.windows = sorted(found, key=lambda w: w.title)
                break
            time.sleep(0.2)
        if len(cls.windows) != len(cls.SPECS):
            cls.tearDownClass()
            raise RuntimeError("fake windows did not start")

    @classmethod
    def tearDownClass(cls):
        for proc in cls.procs:
            proc.terminate()
        for proc in cls.procs:
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        cls.tmp.cleanup()

    def records(self, index, ev=None):
        lines = self.logs[index].read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in lines if line.strip()]
        return [r for r in rows if ev is None or r["ev"] == ev]

    def wait_for(self, index, ev, count, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = self.records(index, ev)
            if len(rows) >= count:
                return rows
            time.sleep(0.05)
        return self.records(index, ev)

    def master_point(self, fx, fy):
        master = self.windows[0].hwnd
        render = mapping.resolve_path(master, [["FakeEmuRender", 0]])
        x, y, w, h = win32.client_rect_screen(render)
        return master, x + round(fx * w), y + round(fy * h)

    def test_click_lands_at_same_relative_spot(self):
        before = [len(self.records(i, "down")) for i in range(3)]
        master, x, y = self.master_point(0.25, 0.75)
        down = mapping.normalize_mouse(master, x, y, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON)
        up = mapping.normalize_mouse(master, x, y, win32.WM_LBUTTONUP, 0)
        self.assertEqual(down.path, [["FakeEmuRender", 0]])
        for window in self.windows:
            self.assertEqual(mapping.dispatch(down, window.hwnd), 0)
            self.assertEqual(mapping.dispatch(up, window.hwnd), 0)
        for index in range(3):
            rows = self.wait_for(index, "down", before[index] + 1)
            self.assertEqual(len(rows), before[index] + 1, f"window {index + 1} got no click")
            row = rows[-1]
            self.assertAlmostEqual(row["x"] / row["w"], 0.25, delta=0.02, msg=row)
            self.assertAlmostEqual(row["y"] / row["h"], 0.75, delta=0.02, msg=row)
            self.assertEqual(row["wparam"], win32.MK_LBUTTON)

    def test_keys_reach_focused_render_window(self):
        before = [len(self.records(i, "keydown")) for i in range(3)]
        down = InputEvent(kind="key", msg=win32.WM_KEYDOWN, vk=0x41, scan=0x1E)
        up = InputEvent(kind="key", msg=win32.WM_KEYUP, vk=0x41, scan=0x1E)
        for window in self.windows[1:]:
            self.assertEqual(mapping.dispatch(down, window.hwnd), 0)
            self.assertEqual(mapping.dispatch(up, window.hwnd), 0)
        for index in (1, 2):
            rows = self.wait_for(index, "keydown", before[index] + 1)
            self.assertEqual(rows[-1]["vk"], 0x41)

    def test_key_follows_master_focus_path(self):
        before = len(self.records(2, "keydown"))
        event = InputEvent(kind="key", msg=win32.WM_KEYDOWN, vk=0x43, scan=0x2E, path=[["FakeEmuRender", 0]])
        self.assertEqual(mapping.dispatch(event, self.windows[2].hwnd), 0)
        rows = self.wait_for(2, "keydown", before + 1)
        self.assertEqual(rows[-1]["vk"], 0x43)

    def test_wheel_uses_screen_coordinates(self):
        master, x, y = self.master_point(0.5, 0.5)
        wheel = mapping.normalize_mouse(master, x, y, win32.WM_MOUSEWHEEL, 0, wheel=-120)
        before = len(self.records(1, "wheel"))
        self.assertEqual(mapping.dispatch(wheel, self.windows[1].hwnd), 0)
        rows = self.wait_for(1, "wheel", before + 1)
        self.assertEqual(rows[-1]["wparam"] >> 16, (-120) & 0xFFFF)

    def test_macro_player_repeats_on_all_targets(self):
        before = [len(self.records(i, "down")) for i in (1, 2)]
        master, x, y = self.master_point(0.6, 0.4)
        events = [
            mapping.normalize_mouse(master, x, y, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON),
            mapping.normalize_mouse(master, x, y, win32.WM_LBUTTONUP, 0),
        ]
        events[1].t = 0.05
        done = []
        player = macro.Player(events, [w.hwnd for w in self.windows[1:]], loops=3, delay=0.1,
                              on_done=done.append)
        player.start()
        player.join(5)
        self.assertEqual(done, ["finished"])
        for slot, index in enumerate((1, 2)):
            rows = self.wait_for(index, "down", before[slot] + 3)
            self.assertEqual(len(rows), before[slot] + 3)
            self.assertAlmostEqual(rows[-1]["x"] / rows[-1]["w"], 0.6, delta=0.02)

    def test_player_stop(self):
        events = [InputEvent(kind="key", msg=win32.WM_KEYDOWN, vk=0x42, scan=0x30, t=5.0)]
        done = []
        player = macro.Player(events, [self.windows[1].hwnd], on_done=done.append)
        player.start()
        time.sleep(0.1)
        player.stop()
        player.join(2)
        self.assertEqual(done, ["stopped"])

    def test_engine_mirrors_raw_mouse_and_records(self):
        """Raw hook events -> engine -> slaves, without touching the real mouse."""
        engine = SyncEngine(lambda kind, text: None)
        master = self.windows[0]
        engine.set_targets(master, self.windows)
        engine.sync_enabled = True
        engine._master_active = lambda: master  # stands in for "master is the foreground window"
        engine.start_recording()
        before = [len(self.records(i, "down")) for i in (1, 2)]
        _, x, y = self.master_point(0.1, 0.9)
        now = time.perf_counter()
        engine._handle_mouse(win32.WM_LBUTTONDOWN, x, y, 0, now)
        engine._handle_mouse(win32.WM_LBUTTONUP, x, y, 0, now + 0.05)
        recorded = engine.stop_recording()
        self.assertEqual([e.name for e in recorded], ["LEFT MOUSE DOWN", "LEFT MOUSE UP"])
        self.assertEqual([e.mk & win32.MK_LBUTTON for e in recorded], [win32.MK_LBUTTON, 0])
        for slot, index in enumerate((1, 2)):
            rows = self.wait_for(index, "down", before[slot] + 1)
            self.assertAlmostEqual(rows[-1]["x"] / rows[-1]["w"], 0.1, delta=0.02)
            self.assertAlmostEqual(rows[-1]["y"] / rows[-1]["h"], 0.9, delta=0.02)
        # Clicks outside the master's client area are ignored.
        mx, my, mw, mh = win32.client_rect_screen(master.hwnd)
        engine._handle_mouse(win32.WM_LBUTTONDOWN, mx + mw + 50, my, 0, now + 1)
        time.sleep(0.3)
        self.assertEqual(len(self.records(1, "down")), before[0] + 1)

    def test_gui_builds_and_lists_windows(self):
        import customtkinter as ctk
        from autosync.gui import App

        root = ctk.CTk()
        root.withdraw()
        app = App(root)
        try:
            app.filter_var.set(TOKEN)
            app.refresh()
            self.assertEqual(len(app.rows), 3)
            app.select_window(self.windows[0].hwnd)
            app.set_master_from_selection()
            self.assertEqual(app.master().hwnd, self.windows[0].hwnd)
            self.assertEqual(len(app.slaves()), 2)
            app.inject_var.set(False)  # direct path (PostMessage), synchronous; injection mode is tested in test_injection
            app.toggle_sync()
            self.assertTrue(app.engine.sync_enabled)
            app.toggle_sync()
            self.assertFalse(app.engine.sync_enabled)
            root.update()
        finally:
            app.engine.shutdown()
            root.destroy()

    def test_z_arrange_grid(self):  # runs last: it gives every window the same size
        moved = layout.arrange(self.windows, columns=2, left=30, top=30, width=360, height=280, gap=10)
        self.assertEqual(moved, 3)
        time.sleep(0.3)
        rects = [win32.window_rect(w.hwnd) for w in self.windows]
        self.assertEqual([r[:2] for r in rects], [(30, 30), (400, 30), (30, 320)])
        self.assertTrue(all(r[2:] == (360, 280) for r in rects))

    def test_rename_and_restore(self):
        renamer = CaptionRenamer()
        originals = [win32.window_text(w.hwnd) for w in self.windows]
        renamer.rename(self.windows, "Akun {n}")
        self.assertEqual([win32.window_text(w.hwnd) for w in self.windows], ["Akun 1", "Akun 2", "Akun 3"])
        self.assertEqual(renamer.restore(), 3)
        self.assertEqual([win32.window_text(w.hwnd) for w in self.windows], originals)
        for window, title in zip(self.windows, originals):
            window.title = title


if __name__ == "__main__":
    unittest.main()
