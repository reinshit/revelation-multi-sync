"""Record and replay macros as JSON files (like the original's recorder/*.json)."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .mapping import InputEvent, dispatch

FORMAT_VERSION = 1


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\- ]+", "_", name, flags=re.UNICODE).strip()
    return cleaned or datetime.now().strftime("macro_%Y%m%d_%H%M%S")


def save_macro(folder: Path, name: str, events: list[InputEvent]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_name(name)
    path = folder / f"{name}.json"
    counter = 2
    while path.exists():
        path = folder / f"{name}_{counter}.json"
        counter += 1
    data = {
        "version": FORMAT_VERSION,
        "name": path.stem,
        "created": datetime.now().isoformat(timespec="seconds"),
        "duration": events[-1].t if events else 0.0,
        "events": [e.to_json() for e in events],
    }
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return path


def load_macro(path: Path) -> list[InputEvent]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [InputEvent.from_json(e) for e in data.get("events", [])]


def list_macros(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)


class Recorder:
    """Collects events with timestamps relative to the first recorded one."""

    def __init__(self) -> None:
        self.events: list[InputEvent] = []
        self._t0: float | None = None
        self._lock = threading.Lock()

    def add(self, event: InputEvent, now: float) -> None:
        with self._lock:
            if self._t0 is None:
                self._t0 = now
            event.t = round(now - self._t0, 4)
            self.events.append(event)

    def take(self) -> list[InputEvent]:
        with self._lock:
            events, self.events = self.events, []
            self._t0 = None
            return events


class Player(threading.Thread):
    """Replay events on target windows ``loops`` times with a pause between loops."""

    def __init__(
        self,
        events: list[InputEvent],
        targets: list[int],
        loops: int = 1,
        delay: float = 0.0,
        speed: float = 1.0,
        on_done: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(daemon=True, name="macro-player")
        self.events = events
        self.targets = targets
        self.loops = max(1, int(loops))
        self.delay = max(0.0, float(delay))
        self.speed = max(0.05, float(speed))
        self.on_done = on_done
        self._halt = threading.Event()  # not "_stop": Thread uses that name internally

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        reason = "finished"
        try:
            for loop in range(self.loops):
                start = time.perf_counter()
                for event in self.events:
                    wait = event.t / self.speed - (time.perf_counter() - start)
                    if wait > 0 and self._halt.wait(wait):
                        reason = "stopped"
                        return
                    if self._halt.is_set():
                        reason = "stopped"
                        return
                    for hwnd in self.targets:
                        dispatch(event, hwnd)
                if loop + 1 < self.loops and self._halt.wait(self.delay):
                    reason = "stopped"
                    return
        finally:
            if self.on_done:
                self.on_done(reason)
