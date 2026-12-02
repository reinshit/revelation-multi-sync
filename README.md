# Revelation Multi Sync

Revelation Multi Sync mirrors input from one **master** game window to multiple
**slave** windows for multi-boxing. It was built by studying how 360AutoSync
works (reverse-engineering notes in [TEMUAN_REA.md](TEMUAN_REA.md)) and targets
**Revelation Mobile** (and other Unity PC games), but also works with Android
emulators.

Windows only, Python 3.10+. The UI is a modern compact dark theme built with
[customtkinter](https://github.com/TomSchimansky/CustomTkinter) — install it once:

```powershell
python -m pip install customtkinter
```

Everything else uses the standard library (`tkinter`, `ctypes`).

## Running

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; python main.py
```

By default the app asks for Administrator rights via UAC (recommended, and
required if the game itself runs as Administrator). To run without elevation:

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; python main.py --no-admin
```

You can also double-click **`Revelation Multi Sync (Admin).bat`**.

## Injection mode (Unity PC games such as Revelation Mobile)

A Unity game ignores plain clicks posted from outside, because it only processes
input while its window is focused and reads the cursor/keyboard through Win32
APIs. For these games, tick **Injection mode** in the Sync tab.

Injection mode injects `native\syncinput.dll` into each **slave** process. Inside
the game the DLL:

- hooks `GetCursorPos` / `GetAsyncKeyState` / `GetKeyState` so the game sees the
  virtual cursor and key state (these are the APIs the game actually reads);
- subclasses the game window to swallow focus-loss messages, so the game keeps
  processing input while it is in the background;
- posts the matching window messages (and synthetic raw input) for the click.

The DLL does not read or modify the game's code or memory; it only redirects a
few of the process's own Windows input calls. The master window is not injected.

Build the DLL once (needs 64-bit MinGW `gcc` on PATH):

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; powershell native\build.ps1
```

Before you wire up full sync, you can verify the DLL loads into the game without
crashing it (no clicks are sent):

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; python inject_test.py "Revelation Mobile"
```

Notes:
- If the game runs as Administrator, run Revelation Multi Sync as Administrator too.
- An injected DLL stays until the game window is closed. To rebuild the DLL,
  close every game window that was injected first (a loaded file cannot be
  overwritten), then reopen fresh windows so they load the new build.
- One game window = one process (Revelation runs each window as its own process),
  which is what this targets.

## Build a shareable .exe

To give the app to someone who does not have Python, build a single standalone
`.exe` (needs `pip install pyinstaller` and the DLL already built):

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; powershell build_exe.ps1
```

The result is `dist\Revelation Multi Sync.exe` (~13 MB). Your friend just runs
that one file — Python, customtkinter and the DLL are all bundled inside. On
launch it asks for Administrator via UAC. Settings and macros are saved under
`%LOCALAPPDATA%\RevelationMultiSync`.

Note: because the app injects a DLL into other processes, Windows SmartScreen or
antivirus may warn about the unsigned exe ("unknown publisher") — that is a
common false positive for this kind of tool; choose "Run anyway" / allow it.

## Features

| Feature | How to use |
|---|---|
| Window scan | Auto-detects BlueStacks, LDPlayer, NoxPlayer, MEmu, MuMu. For other apps, tick **All windows** or type part of the title in **Filter**. |
| Input sync | Double-click a row to make it the master. Tick the other windows in the **Sync** column, then **Start Sync**. Clicks, drags, scrolls and keys on the master are mirrored to every slave. |
| Macros | Press **Record**, act on the master, then **Stop & Save**. Play back to every window with loops, delay and speed. Files live in `macros\*.json`. |
| Arrange windows | Set columns, origin, size and gap, then **Arrange joined windows**. |
| Rename | Rename window titles with a pattern, e.g. `Account {n}`. Titles are restored on exit. |
| Thumbnails | Live preview of every window. Single-click brings a window forward; double-click makes it the master. |

Global hotkeys:

- `Ctrl+Alt+S` — sync on/off
- `Ctrl+Alt+R` — start/stop recording
- `Ctrl+Alt+X` — stop macro playback

## Tests

```powershell
cd "F:\claude dump\Ai\rea\autosync_py"; python -m unittest discover -s tests -v
```

The end-to-end tests spin up fake game windows (`native\probe.exe`, which reads
input the way a game does) and post messages to them; they never move your real
mouse or type keys.

## Disclaimer

For personal use only. This tool injects a DLL into each game process to mirror
input across windows for multi-boxing. It may violate the game's Terms of
Service and can trigger anti-cheat (NetEase). Use at your own risk — the author
is not responsible for any account action taken against you.
