"""Modern customtkinter user interface for Revelation Multi Sync."""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

from . import config, layout, win32
from .macro import Player, list_macros, load_macro, save_macro
from .sync import SyncEngine
from .thumbs import ThumbnailViewer
from .windows import CaptionRenamer, GameWindow, find_game_windows

APP_NAME = "Revelation Multi Sync"
HOTKEY_HELP = "Hotkeys:  Ctrl+Alt+S sync   ·   Ctrl+Alt+R record   ·   Ctrl+Alt+X stop"

# Row colors for the window list
ROW_BG = "#242731"
ROW_SEL = "#2b4a7e"
ROW_HOVER = "#2c3040"
CARD = "#1f222a"
MUTED = "#8b8f9a"
OK = "#46c08a"
WARN = "#e0a84a"
ACCENT = "#3a7afe"


class App:
    def __init__(self, root: ctk.CTk) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.root = root
        root.title(APP_NAME + ("   ·   Administrator" if win32.is_admin() else ""))
        root.geometry("1020x660")
        root.minsize(900, 560)
        try:
            root.configure(fg_color="#17191f")
        except (tk.TclError, ValueError):
            pass

        self.settings = config.load()
        self.inbox: queue.Queue = queue.Queue()
        self.engine = SyncEngine(lambda kind, text: self.inbox.put((kind, text)))
        self.renamer = CaptionRenamer()
        self.windows: list[GameWindow] = []
        self.excluded: set[int] = set()
        self.master_hwnd: int | None = None
        self._selected_hwnd: int | None = None
        self.rows: dict[int, dict] = {}
        self.player: Player | None = None
        self._last_check = 0.0

        self.include_all = tk.BooleanVar(value=self.settings["include_all_windows"])
        self.filter_var = tk.StringVar(value=self.settings["title_filter"])
        self.move_var = tk.BooleanVar(value=self.settings["sync_mouse_move"])
        self.inject_var = tk.BooleanVar(value=self.settings.get("inject_mode", False))

        self._build()
        error = self.engine.start()
        self.engine.sync_mouse_move = self.settings["sync_mouse_move"]
        self.engine.move_interval = 1.0 / max(10, int(self.settings["move_hz"]))
        self.log("Input hooks active." if not error else error)
        self.refresh()
        self.refresh_macros()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self._poll)

    # --- UI construction --------------------------------------------------------
    def _build(self) -> None:
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(1, weight=1)

        # Toolbar
        bar = ctk.CTkFrame(self.root, corner_radius=0, fg_color="#1b1e25", height=56)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        ctk.CTkLabel(bar, text="⟳  " + APP_NAME, font=ctk.CTkFont(size=15, weight="bold")).pack(
            side="left", padx=(16, 20))
        ctk.CTkButton(bar, text="Scan", width=72, command=self.refresh).pack(side="left", padx=4, pady=10)
        ctk.CTkButton(bar, text="Set master", width=92, command=self.set_master_from_selection).pack(
            side="left", padx=4)
        ctk.CTkButton(bar, text="Thumbnails", width=96, fg_color="transparent", border_width=1,
                      command=self.open_thumbnails).pack(side="left", padx=4)
        ctk.CTkSwitch(bar, text="All windows", variable=self.include_all,
                      command=self.refresh).pack(side="left", padx=(16, 6))
        ctk.CTkEntry(bar, textvariable=self.filter_var, placeholder_text="Filter title…",
                     width=150).pack(side="left", padx=6)
        self.filter_entry_hint = True
        if not win32.is_admin():
            ctk.CTkButton(bar, text="Run as Admin", width=110, fg_color="#7a4d16",
                          hover_color="#935d1b", command=self.relaunch_admin).pack(side="right", padx=16)

        # Body: window list | tabs
        body = ctk.CTkFrame(self.root, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(10, 6))
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        self._build_window_list(body)

        tabs = ctk.CTkTabview(body, fg_color=CARD, segmented_button_selected_color=ACCENT)
        tabs.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        for name in ("Sync", "Macro", "Layout"):
            tabs.add(name)
        self._build_sync_tab(tabs.tab("Sync"))
        self._build_macro_tab(tabs.tab("Macro"))
        self._build_layout_tab(tabs.tab("Layout"))

        # Log
        logwrap = ctk.CTkFrame(self.root, fg_color=CARD)
        logwrap.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        ctk.CTkLabel(logwrap, text="Log", text_color=MUTED, font=ctk.CTkFont(size=11)).pack(
            anchor="w", padx=12, pady=(6, 0))
        self.log_text = ctk.CTkTextbox(logwrap, height=140, fg_color="transparent", wrap="word",
                                       font=ctk.CTkFont(family="Consolas", size=12))
        self.log_text.pack(fill="x", padx=8, pady=(0, 8))
        self.log_text.configure(state="disabled")

    def _build_window_list(self, parent) -> None:
        wrap = ctk.CTkFrame(parent, fg_color=CARD)
        wrap.grid(row=0, column=0, sticky="nsew")
        header = ctk.CTkFrame(wrap, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(10, 2))
        ctk.CTkLabel(header, text="WINDOWS", text_color=MUTED,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        self.count_label = ctk.CTkLabel(header, text="", text_color=MUTED, font=ctk.CTkFont(size=11))
        self.count_label.pack(side="right")
        self.list_frame = ctk.CTkScrollableFrame(wrap, fg_color="transparent")
        self.list_frame.pack(fill="both", expand=True, padx=6, pady=(0, 8))

    def _add_row(self, window: GameWindow) -> None:
        selected = window.hwnd == self._selected_hwnd
        row = ctk.CTkFrame(self.list_frame, fg_color=ROW_SEL if selected else ROW_BG, corner_radius=8)
        row.pack(fill="x", pady=3, padx=2)
        row.grid_columnconfigure(1, weight=1)

        var = tk.BooleanVar(value=window.hwnd not in self.excluded)
        chk = ctk.CTkCheckBox(row, text="", width=24, variable=var, checkbox_width=18, checkbox_height=18,
                              command=lambda h=window.hwnd, v=var: self._toggle_include(h, v))
        chk.grid(row=0, column=0, rowspan=2, padx=(10, 6), pady=8)

        title = ctk.CTkLabel(row, text=window.title or "(no title)", anchor="w",
                             font=ctk.CTkFont(size=13, weight="bold"))
        title.grid(row=0, column=1, sticky="w", pady=(8, 0))
        w, h = window.size() if window.alive else (0, 0)
        sub = f"{window.kind}  ·  {window.process}  ·  pid {window.pid}  ·  {w}×{h}"
        subtitle = ctk.CTkLabel(row, text=sub, anchor="w", text_color=MUTED, font=ctk.CTkFont(size=11))
        subtitle.grid(row=1, column=1, sticky="w", pady=(0, 8))

        badge = ctk.CTkLabel(row, text="", width=66, font=ctk.CTkFont(size=11, weight="bold"))
        badge.grid(row=0, column=2, rowspan=2, padx=10)
        if window.hwnd == self.master_hwnd:
            badge.configure(text="MASTER", text_color=ACCENT)

        for widget in (row, title, subtitle, badge):
            widget.bind("<Button-1>", lambda _e, h=window.hwnd: self.select_window(h))
            widget.bind("<Double-Button-1>", lambda _e, w=window: self.set_master(w))
        self.rows[window.hwnd] = {"frame": row, "var": var, "badge": badge}

    def _build_sync_tab(self, frame) -> None:
        pad = {"padx": 14}
        self.master_label = ctk.CTkLabel(frame, text="Master:  —", anchor="w",
                                         font=ctk.CTkFont(size=14, weight="bold"))
        self.master_label.pack(fill="x", pady=(14, 0), **pad)
        self.slave_label = ctk.CTkLabel(frame, text="Slaves:  0", anchor="w", text_color=MUTED)
        self.slave_label.pack(fill="x", pady=(2, 12), **pad)
        self.sync_button = ctk.CTkButton(frame, text="Start Sync", height=40,
                                         font=ctk.CTkFont(size=14, weight="bold"), command=self.toggle_sync)
        self.sync_button.pack(fill="x", **pad)
        ctk.CTkCheckBox(frame, text="Sync mouse movement (not just clicks)", variable=self.move_var,
                        command=self._apply_move_setting).pack(anchor="w", pady=(14, 4), **pad)
        ctk.CTkCheckBox(frame, text="Injection mode (PC / Unity game)",
                        variable=self.inject_var).pack(anchor="w", pady=4, **pad)
        ctk.CTkLabel(frame, wraplength=300, justify="left", text_color=MUTED, text=(
            "Double-click a window to make it the master, tick the others in the list, "
            "then Start Sync. Input on the master is mirrored to every joined window. "
            "Match window sizes in Layout for the most accurate clicks."
        )).pack(anchor="w", pady=(12, 10), **pad)
        ctk.CTkLabel(frame, text=HOTKEY_HELP, text_color=MUTED,
                     font=ctk.CTkFont(size=11)).pack(anchor="w", **pad)

    def _build_macro_tab(self, frame) -> None:
        m = self.settings["macro"]
        top = ctk.CTkFrame(frame, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(14, 6))
        self.macro_name = tk.StringVar()
        ctk.CTkEntry(top, textvariable=self.macro_name, placeholder_text="Macro name…").pack(
            side="left", fill="x", expand=True)
        self.record_button = ctk.CTkButton(top, text="Record", width=80, command=self.toggle_record)
        self.record_button.pack(side="left", padx=(8, 0))

        self.macro_list = tk.Listbox(frame, height=8, exportselection=False, bg="#191c22", fg="#e8e8ea",
                                     relief="flat", borderwidth=0, highlightthickness=0,
                                     selectbackground=ROW_SEL, selectforeground="#ffffff",
                                     activestyle="none", font=("Segoe UI", 10))
        self.macro_list.pack(fill="both", expand=True, padx=12, pady=6)

        opts = ctk.CTkFrame(frame, fg_color="transparent")
        opts.pack(fill="x", padx=12)
        self.loops_var = tk.IntVar(value=m["loops"])
        self.delay_var = tk.DoubleVar(value=m["delay"])
        self.speed_var = tk.StringVar(value=str(m["speed"]))
        ctk.CTkLabel(opts, text="Loops", text_color=MUTED).grid(row=0, column=0, sticky="w")
        ctk.CTkEntry(opts, textvariable=self.loops_var, width=56).grid(row=0, column=1, padx=(6, 14))
        ctk.CTkLabel(opts, text="Delay s", text_color=MUTED).grid(row=0, column=2, sticky="w")
        ctk.CTkEntry(opts, textvariable=self.delay_var, width=56).grid(row=0, column=3, padx=(6, 14))
        ctk.CTkLabel(opts, text="Speed", text_color=MUTED).grid(row=0, column=4, sticky="w")
        ctk.CTkComboBox(opts, variable=self.speed_var, values=("0.5", "1", "1.5", "2", "4"),
                        width=70).grid(row=0, column=5, padx=6)
        self.play_master = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(frame, text="Also play on the master window", variable=self.play_master).pack(
            anchor="w", padx=12, pady=8)

        buttons = ctk.CTkFrame(frame, fg_color="transparent")
        buttons.pack(fill="x", padx=12, pady=(0, 12))
        ctk.CTkButton(buttons, text="Play", width=70, command=self.play_macro).pack(side="left")
        ctk.CTkButton(buttons, text="Stop", width=60, fg_color="transparent", border_width=1,
                      command=self.stop_macro).pack(side="left", padx=6)
        ctk.CTkButton(buttons, text="Delete", width=70, fg_color="transparent", border_width=1,
                      command=self.delete_macro).pack(side="left")
        ctk.CTkButton(buttons, text="Open folder", width=96, fg_color="transparent", border_width=1,
                      command=self.open_macro_folder).pack(side="right")

    def _build_layout_tab(self, frame) -> None:
        lay = self.settings["layout"]
        grid = ctk.CTkFrame(frame, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(14, 6))
        grid.grid_columnconfigure(1, weight=1)
        self.layout_vars: dict[str, tk.IntVar] = {}
        labels = [("columns", "Columns"), ("left", "Left (px)"), ("top", "Top (px)"),
                  ("width", "Width (0 = keep)"), ("height", "Height (0 = keep)"), ("gap", "Gap (px)")]
        for r, (key, text) in enumerate(labels):
            ctk.CTkLabel(grid, text=text, anchor="w", text_color=MUTED).grid(row=r, column=0, sticky="w", pady=3)
            var = tk.IntVar(value=lay[key])
            self.layout_vars[key] = var
            ctk.CTkEntry(grid, textvariable=var, width=90).grid(row=r, column=1, sticky="e", pady=3)
        ctk.CTkButton(frame, text="Arrange joined windows", command=self.arrange).pack(
            fill="x", padx=14, pady=(10, 16))

        ctk.CTkLabel(frame, text="Name pattern   ({n} = number, {title} = original)",
                     text_color=MUTED).pack(anchor="w", padx=14)
        self.rename_var = tk.StringVar(value=self.settings["rename_pattern"])
        ctk.CTkEntry(frame, textvariable=self.rename_var).pack(fill="x", padx=14, pady=6)
        rn = ctk.CTkFrame(frame, fg_color="transparent")
        rn.pack(fill="x", padx=14)
        ctk.CTkButton(rn, text="Rename", command=self.rename).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ctk.CTkButton(rn, text="Restore names", fg_color="transparent", border_width=1,
                      command=self.restore_names).pack(side="left", expand=True, fill="x", padx=(4, 0))

    # --- helpers --------------------------------------------------------------------
    def log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {text}\n")
        try:
            if int(self.log_text.index("end-1c").split(".")[0]) > 400:
                self.log_text.delete("1.0", "100.0")
        except (tk.TclError, ValueError):
            pass
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def included(self) -> list[GameWindow]:
        return [w for w in self.windows if w.hwnd not in self.excluded and w.alive]

    def master(self) -> GameWindow | None:
        return next((w for w in self.windows if w.hwnd == self.master_hwnd and w.alive), None)

    def slaves(self) -> list[GameWindow]:
        return [w for w in self.included() if w.hwnd != self.master_hwnd]

    def _push_targets(self) -> None:
        self.engine.set_targets(self.master(), self.slaves())
        master = self.master()
        self.master_label.configure(text=f"Master:  {master.title if master else '—'}")
        self.slave_label.configure(text=f"Slaves:  {len(self.slaves())}")

    def _render_list(self) -> None:
        for info in self.rows.values():
            info["frame"].destroy()
        self.rows = {}
        for window in self.windows:
            self._add_row(window)
        self.count_label.configure(text=f"{len(self.windows)} found")
        self._push_targets()

    def _toggle_include(self, hwnd: int, var: tk.BooleanVar) -> None:
        if var.get():
            self.excluded.discard(hwnd)
        else:
            self.excluded.add(hwnd)
        self._push_targets()

    def select_window(self, hwnd: int) -> None:
        self._selected_hwnd = hwnd
        for h, info in self.rows.items():
            info["frame"].configure(fg_color=ROW_SEL if h == hwnd else ROW_BG)

    def _selected_window(self) -> GameWindow | None:
        return next((w for w in self.windows if w.hwnd == self._selected_hwnd), None)

    # --- actions ----------------------------------------------------------------------
    def refresh(self) -> None:
        self.windows = find_game_windows(
            include_all=self.include_all.get(),
            title_filter=self.filter_var.get(),
            extra_processes=self.settings["extra_process_names"],
        )
        hwnds = {w.hwnd for w in self.windows}
        self.excluded &= hwnds
        if self.master_hwnd not in hwnds:
            self.master_hwnd = None
        if self._selected_hwnd not in hwnds:
            self._selected_hwnd = None
        self._render_list()
        self.log(f"Found {len(self.windows)} window(s).")
        if not self.windows and not self.include_all.get():
            self.log("No emulator detected. Turn on 'All windows' or type a title filter.")

    def set_master_from_selection(self) -> None:
        window = self._selected_window()
        if window is None:
            messagebox.showinfo(APP_NAME, "Select a window first (click a row).")
            return
        self.set_master(window)

    def set_master(self, window: GameWindow) -> None:
        self.master_hwnd = window.hwnd
        self._selected_hwnd = window.hwnd
        self.excluded.discard(window.hwnd)
        self._render_list()
        self.log(f"Master set:  {window.title}")

    def toggle_sync(self) -> None:
        if self.engine.sync_enabled:
            self._stop_sync()
            return
        if self.master() is None:
            self.log("Pick a master window first.")
            return
        if not self.slaves():
            self.log("No other windows are joined yet.")
            return
        self._push_targets()
        self.engine.inject_mode = self.inject_var.get()
        if self.engine.inject_mode:
            slaves = self.slaves()
            self.sync_button.configure(state="disabled", text="Injecting…")
            self.log(f"Injecting {len(slaves)} slave window(s) (injection mode)…")
            threading.Thread(target=self._arm_worker, args=(slaves,), daemon=True).start()
        else:
            self._start_sync()

    def _arm_worker(self, slaves) -> None:
        results = self.engine.arm_injection(slaves)
        self.inbox.put(("armed", results))

    def _on_armed(self, results) -> None:
        self.sync_button.configure(state="normal")
        ok = 0
        for slave, good, msg in results:
            self.log(("OK    " if good else "FAIL  ") + f"{slave.title}: {msg}")
            ok += 1 if good else 0
        if ok:
            self._start_sync(injected=ok)
        else:
            self.sync_button.configure(text="Start Sync")
            self.log("No slave is ready. If the game runs as Administrator, "
                     "run Revelation Multi Sync as Administrator too.")

    def _start_sync(self, injected: int = 0) -> None:
        self.engine.sync_enabled = True
        self.sync_button.configure(text="Stop Sync", fg_color="#b23b3b", hover_color="#c54444")
        mode = f"injection, {injected} slave(s)" if self.engine.inject_mode else f"{len(self.slaves())} window(s)"
        self.log(f"Sync ON ({mode}):  master {self.master().title}.")

    def _stop_sync(self) -> None:
        self.engine.sync_enabled = False
        if self.engine.inject_mode:
            self.engine.clear_injection()
        self.sync_button.configure(text="Start Sync", fg_color=["#3a7ebf", "#1f538d"], hover_color=["#325882", "#14375e"])
        self.log("Sync stopped.")

    def _apply_move_setting(self) -> None:
        self.engine.sync_mouse_move = self.move_var.get()

    def toggle_record(self) -> None:
        if self.engine.recorder is None:
            if self.master() is None:
                self.log("Pick a master window first; recording is captured from the master.")
                return
            self.engine.start_recording()
            self.record_button.configure(text="Stop & Save")
            self.log("Recording input on the master window… (Ctrl+Alt+R to stop)")
            return
        events = self.engine.stop_recording()
        self.record_button.configure(text="Record")
        if not events:
            self.log("Empty recording, nothing saved.")
            return
        path = save_macro(config.MACRO_DIR, self.macro_name.get(), events)
        self.log(f"Macro saved: {path.name} ({len(events)} events, {events[-1].t:.1f} s)")
        self.refresh_macros()

    def refresh_macros(self) -> None:
        self._macro_paths = list_macros(config.MACRO_DIR)
        self.macro_list.delete(0, "end")
        for path in self._macro_paths:
            self.macro_list.insert("end", path.stem)

    def _selected_macro(self) -> Path | None:
        selection = self.macro_list.curselection()
        return self._macro_paths[selection[0]] if selection else None

    def play_macro(self) -> None:
        path = self._selected_macro()
        if path is None:
            self.log("Select a macro from the list first.")
            return
        if self.player and self.player.is_alive():
            self.log("Another macro is still running.")
            return
        targets = [w.hwnd for w in self.slaves()]
        master = self.master()
        if self.play_master.get() and master:
            targets.insert(0, master.hwnd)
        if not targets:
            self.log("No target window.")
            return
        try:
            speed = float(self.speed_var.get())
            events = load_macro(path)
        except (ValueError, OSError) as exc:
            self.log(f"Failed to load macro: {exc}")
            return
        self.player = Player(events, targets, self.loops_var.get(), self.delay_var.get(), speed,
                             on_done=lambda reason: self.inbox.put(("log", f"Macro playback {reason}.")))
        self.player.start()
        self.log(f"Playing '{path.stem}' on {len(targets)} window(s), {self.loops_var.get()}x.")

    def stop_macro(self) -> None:
        if self.player and self.player.is_alive():
            self.player.stop()

    def delete_macro(self) -> None:
        path = self._selected_macro()
        if path and messagebox.askyesno(APP_NAME, f"Delete macro '{path.stem}'?"):
            path.unlink(missing_ok=True)
            self.refresh_macros()

    def open_macro_folder(self) -> None:
        config.MACRO_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(config.MACRO_DIR)

    def _layout_values(self) -> dict:
        values = {}
        for key, var in self.layout_vars.items():
            try:
                values[key] = int(var.get())
            except (tk.TclError, ValueError):
                values[key] = config.DEFAULTS["layout"][key]
        return values

    def arrange(self) -> None:
        values = self._layout_values()
        moved = layout.arrange(self.included(), **values)
        self.log(f"Arranged {moved} window(s) in {values['columns']} column(s).")
        self.root.after(300, self._render_list)

    def rename(self) -> None:
        self.renamer.rename(self.included(), self.rename_var.get() or "Window {n}")
        self._render_list()
        self.log("Window titles renamed.")

    def restore_names(self) -> None:
        count = self.renamer.restore()
        self.root.after(200, self.refresh)
        self.log(f"{count} title(s) restored.")

    def open_thumbnails(self) -> None:
        windows = self.included()
        if not windows:
            self.log("No window to display.")
            return
        ThumbnailViewer(self.root, windows, on_activate=self.activate, on_make_master=self.set_master)

    def activate(self, window: GameWindow) -> None:
        if win32.IsIconic(window.hwnd):
            win32.ShowWindow(window.hwnd, win32.SW_RESTORE)
        win32.SetForegroundWindow(window.hwnd)

    def relaunch_admin(self) -> None:
        script = str(Path(sys.argv[0]).resolve())
        if win32.relaunch_as_admin(script):
            self.on_close()

    # --- event pump -------------------------------------------------------------------
    def _poll(self) -> None:
        try:
            while True:
                kind, text = self.inbox.get_nowait()
                if kind == "hotkey":
                    {"toggle_sync": self.toggle_sync,
                     "toggle_record": self.toggle_record,
                     "stop_playback": self.stop_macro}[text]()
                elif kind == "armed":
                    self._on_armed(text)
                else:
                    self.log(text)
        except queue.Empty:
            pass
        now = time.monotonic()
        if now - self._last_check > 1.0:
            self._last_check = now
            if self.engine.sync_enabled and self.master() is None:
                self.toggle_sync()
                self.log("Master window closed; sync stopped.")
        self.root.after(30, self._poll)

    def _save_settings(self) -> None:
        s = self.settings
        s["include_all_windows"] = self.include_all.get()
        s["title_filter"] = self.filter_var.get()
        s["sync_mouse_move"] = self.move_var.get()
        s["inject_mode"] = self.inject_var.get()
        s["rename_pattern"] = self.rename_var.get()
        s["layout"] = self._layout_values()
        try:
            s["macro"] = {"loops": int(self.loops_var.get()), "delay": float(self.delay_var.get()),
                          "speed": float(self.speed_var.get())}
        except (tk.TclError, ValueError):
            pass
        config.save(s)

    def on_close(self) -> None:
        self.stop_macro()
        self.engine.sync_enabled = False
        self.engine.close_injection()
        self.renamer.restore()
        try:
            self._save_settings()
        finally:
            self.engine.shutdown()
            self.root.destroy()


def main() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    App(root)
    root.mainloop()
