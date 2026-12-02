"""Settings stored as JSON next to the program (like Settings/AppConfig.json)."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    # Packaged as a single .exe: keep user data in a stable per-user folder,
    # not next to the temporary extraction dir (which is wiped on exit).
    APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RevelationMultiSync"
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        APP_DIR = Path.home()
else:
    APP_DIR = Path(__file__).resolve().parent.parent
SETTINGS_PATH = APP_DIR / "settings.json"
MACRO_DIR = APP_DIR / "macros"

DEFAULTS: dict = {
    "include_all_windows": False,
    "title_filter": "",
    "extra_process_names": [],
    "sync_mouse_move": True,
    "inject_mode": False,
    "move_hz": 60,
    "rename_pattern": "AutoSync {n}",
    "layout": {"columns": 4, "left": 0, "top": 0, "width": 0, "height": 0, "gap": 0},
    "macro": {"loops": 1, "delay": 2.0, "speed": 1.0},
}


def _merge(base: dict, override: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load(path: Path = SETTINGS_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return _merge(DEFAULTS, data if isinstance(data, dict) else {})


def save(settings: dict, path: Path = SETTINGS_PATH) -> None:
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
