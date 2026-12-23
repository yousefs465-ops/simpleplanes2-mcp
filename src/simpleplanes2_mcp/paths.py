"""Find the game, its save folder and this tool's own folder on macOS, Windows and Linux (Proton).

Order for the game and save folders: environment variable, then what `setup --game-dir` / `--data-dir`
remembered, then the usual places. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

APP_ID = "2840470"  # SimplePlanes 2 on Steam
GAME_FOLDER = "SimplePlanes 2"
MAC, WINDOWS = sys.platform == "darwin", sys.platform == "win32"


# --------------------------------------------------------------------------- this tool's folder

def app_dir() -> Path:
    """Where backups and remembered settings live. Survives updates of the package."""
    if MAC:
        return Path.home() / "Library/Application Support/simpleplanes2-mcp"
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "simpleplanes2-mcp"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "simpleplanes2-mcp"


def _settings_file() -> Path:
    return app_dir() / "settings.json"


def settings() -> dict:
    try:
        data = json.loads(_settings_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember(**values: str) -> None:
    data = {**settings(), **values}
    app_dir().mkdir(parents=True, exist_ok=True)
    _settings_file().write_text(json.dumps(data, indent=2) + "\n", "utf-8")


def _chosen(env: str, key: str) -> Path | None:
    value = os.environ.get(env) or settings().get(key)
    return Path(value).expanduser() if value else None


# --------------------------------------------------------------------------- Steam

def _steam_roots() -> list[Path]:
    home = Path.home()
    if MAC:
        return [home / "Library/Application Support/Steam"]
    if WINDOWS:
        roots = []
        try:
            import winreg  # noqa: PLC0415 (Windows only)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                roots.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        except (ImportError, OSError):
            pass
        for var in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(var):
                roots.append(Path(os.environ[var]) / "Steam")
        return roots
    return [home / ".local/share/Steam", home / ".steam/steam",
            home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"]


def steam_libraries() -> list[Path]:
    """Every Steam library folder, including ones on other drives."""
    found: list[Path] = []
    for root in _steam_roots():
        candidates = [root]
        try:
            text = (root / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
            candidates += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
        except OSError:
            pass
        found += [c for c in candidates if c not in found]
    return found


# --------------------------------------------------------------------------- the game

def looks_like_game(folder: Path) -> bool:
    return (folder / "SimplePlanes 2.app").is_dir() or (folder / "SimplePlanes 2.exe").is_file()


def game_dir() -> Path:
    """The folder that holds SimplePlanes 2.app or SimplePlanes 2.exe (it may not exist)."""
    chosen = _chosen("SP2_GAME_DIR", "game_dir")
    if chosen:
        return chosen
    options = [lib / "steamapps/common" / GAME_FOLDER for lib in steam_libraries()]
    return next((p for p in options if looks_like_game(p)), options[0] if options else Path(GAME_FOLDER))


def data_dir() -> Path:
    """The game's save folder, the one that holds Crafts (it may not exist)."""
    chosen = _chosen("SP2_DATA_DIR", "data_dir")
    if chosen:
        return chosen
    if MAC:
        return Path.home() / "Library/Application Support/com.jundroo.SimplePlanes2"
    local_low = Path("AppData/LocalLow/Jundroo") / GAME_FOLDER
    if WINDOWS:
        return Path.home() / local_low
    options = [lib / "steamapps/compatdata" / APP_ID / "pfx/drive_c/users/steamuser" / local_low
               for lib in steam_libraries()]
    return next((p for p in options if p.is_dir()), options[0] if options else Path.home() / local_low)


def game_running() -> bool | None:
    """True or False, or None if it can't be told."""
    try:
        if WINDOWS:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SimplePlanes 2.exe", "/NH"],
                                 capture_output=True, text=True, timeout=10).stdout
            return "SimplePlanes 2" in out
        pattern = "SimplePlanes 2.app/Contents/MacOS" if MAC else r"SimplePlanes 2\.exe"
        return subprocess.run(["pgrep", "-f", pattern], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None
