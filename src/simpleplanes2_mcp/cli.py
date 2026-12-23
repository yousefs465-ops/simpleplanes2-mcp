"""Command line: with no command it runs the MCP server, which is how AI apps start it."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from . import __version__, installer, paths


def _yes(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def _copy(text: str) -> bool:
    command = ["pbcopy"] if paths.MAC else None
    if not command:
        return False
    try:
        return subprocess.run(command, input=text, text=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _setup(args: argparse.Namespace) -> int:
    chosen = {}
    for key in ("game_dir", "data_dir"):
        value = getattr(args, key)
        if value:
            folder = Path(value).expanduser().resolve()
            good = paths.looks_like_game(folder) if key == "game_dir" else (folder / "Crafts").is_dir()
            if not good:
                raise installer.SetupError(f"{folder} isn't the right folder: it should contain "
                                           + ("SimplePlanes 2.app or SimplePlanes 2.exe." if key == "game_dir" else "Crafts."))
            chosen[key] = str(folder)
    if chosen:
        paths.remember(**chosen)

    option = None
    if not args.no_plugin:
        game = installer.find_game()
        print(f"Game: {game}\n")
        if _yes("Install the live link (the BepInEx mod loader and the SP2Link plugin)?", args.yes):
            print("\n".join(installer.install_live_link(game, args.bepinex_zip)))
            option = installer.launch_option(game)
        print()

    if not args.no_apps:
        exe = installer.server_command()
        apps = installer.find_apps()
        for app in apps:
            try:
                if installer.app_has_server(app):
                    print(f"{app.name}: already set up.")
                elif _yes(f"Add it to {app.name}?", args.yes):
                    installer.add_to_app(app, exe)
                    print(f"{app.name}: added. Restart it to see the tools.")
            except (installer.SetupError, OSError, subprocess.SubprocessError) as exc:
                print(f"{app.name}: not added. {exc}")
        print(("" if apps else "No supported AI app was found. ") + f"For any other MCP app, use this command:\n  {exe}\n")

    if option:
        copied = _copy(option)
        print("One step left, in Steam: right-click SimplePlanes 2 > Properties > General > Launch Options, and paste"
              + (" (it's already copied):" if copied else ":") + f"\n  {option}\n")
    print("Then start the game and ask your AI app: \"What's the live link status?\"")
    return 0


def _check(_: argparse.Namespace) -> int:
    ok, lines = installer.check()
    print("\n".join(lines))
    return 0 if ok else 1


def _uninstall(args: argparse.Namespace) -> int:
    game = installer.find_game()
    if not _yes(f"Remove the SP2Link plugin from {game}?", args.yes):
        return 1
    print("\n".join(installer.remove_live_link(game)))
    print("\nBepInEx was left in place, because other mods may use it. If you set a Steam launch option, clear it "
          "before deleting BepInEx, or the game won't start.\n"
          f"Backups of your crafts are still in {paths.app_dir()}.\n"
          "To remove the server itself: uv tool uninstall simpleplanes2-mcp")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="simpleplanes2-mcp", description="Unofficial MCP server for SimplePlanes 2. "
                                     "With no command, it runs the server for an AI app.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    setup = sub.add_parser("setup", help="install the live link and add the server to your AI apps")
    setup.add_argument("--yes", "-y", action="store_true", help="don't ask, do everything")
    setup.add_argument("--no-plugin", action="store_true", help="skip the live link; craft-file tools still work")
    setup.add_argument("--no-apps", action="store_true", help="don't change any AI app's settings")
    setup.add_argument("--game-dir", help="folder with SimplePlanes 2.app or SimplePlanes 2.exe, if it isn't found")
    setup.add_argument("--data-dir", help="the game's save folder (the one with Crafts in it), if it isn't found")
    setup.add_argument("--bepinex-zip", type=Path, help="use this BepInEx download instead of fetching it")
    setup.set_defaults(run=_setup)
    sub.add_parser("check", help="show what's installed and what's missing").set_defaults(run=_check)
    remove = sub.add_parser("uninstall", help="remove the plugin from the game")
    remove.add_argument("--yes", "-y", action="store_true", help="don't ask")
    remove.set_defaults(run=_uninstall)
    args = parser.parse_args()

    if not args.command:
        from .server import mcp  # noqa: PLC0415 (slow import, only needed here)
        mcp.run()
        return
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    try:
        sys.exit(args.run(args))
    except (installer.SetupError, OSError) as exc:
        print(f"\n{exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
