"""Set up the live link (BepInEx plus the SP2Link plugin) and add the server to AI apps.

Nothing inside the game's own files is changed: the mod loader sits next to the game, and only starts
with it when it's set up to. Standard library only.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from . import live, paths

SERVER_NAME = "simpleplanes2"
BEPINEX_VERSION = "5.4.23.6"
BEPINEX_URL = "https://github.com/BepInEx/BepInEx/releases/download/v{v}/BepInEx_{build}_{v}.zip"
# SHA-256 of the official downloads. A file that doesn't match is never unpacked.
BEPINEX_SHA256 = {
    "macos_universal": "2e711e21f6570da964fce4654b1976500dbe043f61778bce0008500078564638",
    "win_x64": "6c57a714a892efb4e9e1fef63d608a3391f30ec984031c465404e4ee381a0755",
}


class SetupError(Exception):
    """A problem worth showing to the user as-is."""


# --------------------------------------------------------------------------- live link

def is_mac_build(game: Path) -> bool:
    return (game / "SimplePlanes 2.app").is_dir()


def loader_installed(game: Path) -> bool:
    return (game / "BepInEx/core/BepInEx.dll").is_file()


def plugin_file(game: Path) -> Path:
    return game / "BepInEx/plugins/SP2Link/SP2Link.dll"


def bundled_plugin() -> bytes:
    return resources.files(__package__).joinpath("SP2Link.dll").read_bytes()


def find_game() -> Path:
    game = paths.game_dir()
    if not paths.looks_like_game(game):
        raise SetupError(f"SimplePlanes 2 wasn't found at {game}.\n"
                         "In Steam, right-click the game > Manage > Browse local files, then run:\n"
                         '  simpleplanes2-mcp setup --game-dir "<that folder>"')
    return game


def download_loader(build: str) -> bytes:
    url = BEPINEX_URL.format(v=BEPINEX_VERSION, build=build)
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (fixed https address)
            return resp.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SetupError(f"Couldn't download the mod loader ({exc}).\nDownload {url} yourself, then run setup "
                         "again with --bepinex-zip <file>.") from None


def install_loader(game: Path, zip_file: Path | None = None) -> None:
    build = "macos_universal" if is_mac_build(game) else "win_x64"
    data = zip_file.read_bytes() if zip_file else download_loader(build)
    if hashlib.sha256(data).hexdigest() != BEPINEX_SHA256[build]:
        raise SetupError(f"The mod loader download isn't the official BepInEx {BEPINEX_VERSION} ({build}) file, "
                         "so nothing was installed.")
    root = game.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for item in z.infolist():
            dest = (root / item.filename).resolve()
            if item.is_dir() or not dest.is_relative_to(root) or dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(item))


def prepare_mac_script(game: Path) -> None:
    script = game / "run_bepinex.sh"
    if not script.is_file():
        raise SetupError(f"BepInEx is installed, but {script} is missing. Reinstall BepInEx for macOS.")
    text = script.read_text("utf-8")
    fixed = re.sub(r'^executable_name=""', 'executable_name="SimplePlanes 2.app"', text, count=1, flags=re.M)
    if fixed != text:
        script.write_text(fixed, "utf-8")
    script.chmod(0o755)


def install_live_link(game: Path, zip_file: Path | None = None) -> list[str]:
    if paths.game_running():
        raise SetupError("SimplePlanes 2 is running. Quit it, then run setup again.")
    if (game / "BepInEx/core/BepInEx.Core.dll").is_file():
        raise SetupError("This game folder has BepInEx 6. SP2Link needs BepInEx 5.")
    lines = []
    if loader_installed(game):
        lines.append("Mod loader: BepInEx was already there, so it was left as it is.")
    else:
        install_loader(game, zip_file)
        lines.append(f"Mod loader: installed BepInEx {BEPINEX_VERSION} next to the game.")
    if is_mac_build(game):
        prepare_mac_script(game)
    target = plugin_file(game)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(bundled_plugin())
    lines.append(f"Plugin: installed {target}")
    return lines


def launch_option(game: Path) -> str | None:
    """What to paste into Steam's launch options; None on Windows, where nothing is needed."""
    if is_mac_build(game):
        return f'"{game / "run_bepinex.sh"}" %command%'
    return None if paths.WINDOWS else 'WINEDLLOVERRIDES="winhttp=n,b" %command%'


def remove_live_link(game: Path) -> list[str]:
    if paths.game_running():
        raise SetupError("SimplePlanes 2 is running. Quit it, then try again.")
    lines = []
    for folder in (plugin_file(game).parent, game / "BepInEx/SP2Link"):
        if folder.is_dir():
            shutil.rmtree(folder)
            lines.append(f"Removed {folder}")
    config = game / "BepInEx/config/sp2link.cfg"
    if config.is_file():
        config.unlink()
        lines.append(f"Removed {config}")
    return lines or ["The plugin wasn't installed."]


# --------------------------------------------------------------------------- AI apps

@dataclass
class App:
    name: str
    command: str | None = None  # command-line app that has its own `mcp add`
    config: Path | None = None  # or a settings file, JSON or TOML


def server_command() -> Path:
    """The installed program, by full path, because desktop apps don't see the terminal's PATH."""
    folder = Path(sys.prefix) / ("Scripts" if paths.WINDOWS else "bin")
    exe = folder / ("simpleplanes2-mcp.exe" if paths.WINDOWS else "simpleplanes2-mcp")
    if not exe.is_file():
        raise SetupError(f"The simpleplanes2-mcp program wasn't found in {folder}. Install it with `uv tool install`.")
    if "archive-v0" in exe.parts or "environments-v2" in exe.parts:
        raise SetupError("This is a temporary copy started with uvx. Install it with `uv tool install` first "
                         "(see the README), so your apps can find it later.")
    return exe


def find_apps() -> list[App]:
    apps = []
    claude = shutil.which("claude")
    if claude:
        apps.append(App("Claude Code", command=claude))
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if codex.is_dir():  # shared by the Codex app, command line and editor extension
        apps.append(App("Codex", config=codex / "config.toml"))
    if paths.MAC:
        folder = Path.home() / "Library/Application Support/Claude"
    elif paths.WINDOWS:
        folder = Path.home() / "AppData/Roaming/Claude"
    else:
        folder = Path.home() / ".config/Claude"
    if folder.is_dir():
        apps.append(App("Claude Desktop", config=folder / "claude_desktop_config.json"))
    return apps


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=60)


def _servers_key(path: Path) -> str:
    return "mcp_servers" if path.suffix == ".toml" else "mcpServers"


def _parse_config(path: Path, text: str) -> dict:
    if not text.strip():
        return {}
    try:
        data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    except ValueError:  # both decoders' errors are ValueErrors
        data = None
    if not isinstance(data, dict) or not isinstance(data.get(_servers_key(path), {}), dict):
        raise SetupError(f"{path} isn't in the expected format, so it was left alone.")
    return data


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8") if path.is_file() else ""


def app_has_server(app: App) -> bool:
    if app.command:
        return _run(app.command, "mcp", "get", SERVER_NAME).returncode == 0
    return SERVER_NAME in _parse_config(app.config, _read_text(app.config)).get(_servers_key(app.config), {})


def add_to_app(app: App, exe: Path) -> None:
    if app.command:
        done = _run(app.command, "mcp", "add", "--scope", "user", SERVER_NAME, "--", str(exe))
        if done.returncode:
            raise SetupError(f"{app.name} refused: {(done.stderr or done.stdout).strip()[:300]}")
        return
    path = app.config
    text = _read_text(path)
    data = _parse_config(path, text)
    if path.suffix == ".toml":  # add to the end, so comments and layout stay as they are
        gap = "" if not text else "\n" if text.endswith("\n") else "\n\n"
        text += f"{gap}[mcp_servers.{SERVER_NAME}]\ncommand = {json.dumps(str(exe), ensure_ascii=False)}\n"
    else:
        data.setdefault("mcpServers", {})[SERVER_NAME] = {"command": str(exe), "args": []}
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    _parse_config(path, text)  # never save something the app couldn't read
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + ".before-simpleplanes2"))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    if path.is_file():
        shutil.copymode(path, tmp)
    tmp.replace(path)


# --------------------------------------------------------------------------- check

def check() -> tuple[bool, list[str]]:
    """Whether everything needed is in place, with one line for each thing looked at."""
    ok = True
    lines = []

    def row(good: bool, text: str, needed: bool = True) -> None:
        nonlocal ok
        ok = ok and (good or not needed)
        lines.append(f"[{'ok' if good else 'missing' if needed else '--'}] {text}")

    saves = paths.data_dir()
    row((saves / "Crafts").is_dir(), f"Save folder: {saves}")
    game = paths.game_dir()
    found = paths.looks_like_game(game)
    row(found, f"Game folder: {game}")
    if found:
        row(loader_installed(game), "Mod loader (BepInEx)")
        installed = plugin_file(game)
        same = installed.is_file() and installed.read_bytes() == bundled_plugin()
        row(same, "SP2Link plugin" + ("" if same or not installed.is_file() else " (a different version is installed: run setup again)"))
        try:
            live.status()
            row(True, "Live link: connected to the running game")
        except live.LiveError:
            row(False, "Live link: not connected (normal when the game is closed)", needed=False)
        option = launch_option(game)
        if option:
            lines.append(f"\nSteam launch option (can't be checked from here):\n  {option}")
    return ok, lines
