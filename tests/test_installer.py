"""Tests for finding the game, the live link installer and adding the server to AI apps.

They use pretend game folders and a pretend mod loader download. Nothing real is touched.
"""

import hashlib
import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from simpleplanes2_mcp import installer, paths  # noqa: E402

SCRIPT = '#!/bin/sh\nexecutable_name=""\necho hi\n'


def loader_zip(**extra: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in {"BepInEx/core/BepInEx.dll": "loader", "run_bepinex.sh": SCRIPT, **extra}.items():
            z.writestr(name, text)
    return out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sp2setup-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        clean = {k: v for k, v in os.environ.items() if not k.startswith("SP2_") and k not in ("XDG_DATA_HOME", "LOCALAPPDATA")}
        for p in (patch.dict(os.environ, clean, clear=True), patch.object(Path, "home", return_value=self.home),
                  patch.object(paths, "game_running", return_value=False)):
            p.start()
            self.addCleanup(p.stop)

    def system(self, name):
        for key, value in (("MAC", name == "mac"), ("WINDOWS", name == "windows")):
            p = patch.object(paths, key, value)
            p.start()
            self.addCleanup(p.stop)

    def game(self, folder: Path, mac=False) -> Path:
        if mac:
            (folder / "SimplePlanes 2.app").mkdir(parents=True)
        else:
            folder.mkdir(parents=True)
            (folder / "SimplePlanes 2.exe").write_bytes(b"")
        return folder

    def download(self, data: bytes, build: str):
        for p in (patch.object(installer, "download_loader", return_value=data),
                  patch.dict(installer.BEPINEX_SHA256, {build: hashlib.sha256(data).hexdigest()})):
            p.start()
            self.addCleanup(p.stop)


class Finding(Base):
    def test_windows_game_on_another_drive(self):
        self.system("windows")
        steam, other = self.home / "Steam", self.home / "D drive/SteamLibrary"
        (steam / "steamapps").mkdir(parents=True)
        escaped = str(other).replace("\\", "\\\\")
        (steam / "steamapps/libraryfolders.vdf").write_text(f'"libraryfolders" {{ "1" {{ "path"  "{escaped}" }} }}', "utf-8")
        game = self.game(other / "steamapps/common/SimplePlanes 2")
        with patch.object(paths, "_steam_roots", return_value=[steam]):
            self.assertEqual(paths.game_dir(), game)
        self.assertEqual(paths.data_dir(), self.home / "AppData/LocalLow/Jundroo/SimplePlanes 2")

    def test_linux_save_folder_is_inside_proton(self):
        self.system("linux")
        saves = (self.home / ".local/share/Steam/steamapps/compatdata/2840470/pfx/drive_c/users/steamuser"
                 "/AppData/LocalLow/Jundroo/SimplePlanes 2")
        saves.mkdir(parents=True)
        self.assertEqual(paths.data_dir(), saves)

    def test_remembered_folder_then_environment(self):
        self.system("mac")
        paths.remember(game_dir="/remembered")
        self.assertEqual(paths.game_dir(), Path("/remembered"))
        with patch.dict(os.environ, {"SP2_GAME_DIR": "/env"}):
            self.assertEqual(paths.game_dir(), Path("/env"))

    def test_missing_game_is_explained(self):
        self.system("mac")
        with self.assertRaisesRegex(installer.SetupError, "--game-dir"):
            installer.find_game()


class LiveLink(Base):
    def test_mac(self):
        self.system("mac")
        game = self.game(self.home / "game", mac=True)
        self.download(loader_zip(), "macos_universal")
        installer.install_live_link(game)
        self.assertEqual(installer.plugin_file(game).read_bytes(), installer.bundled_plugin())
        script = game / "run_bepinex.sh"
        self.assertIn('executable_name="SimplePlanes 2.app"', script.read_text())
        if os.name == "posix":
            self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(installer.launch_option(game), f'"{script}" %command%')

    def test_windows_and_proton(self):
        for name, option in (("windows", None), ("linux", 'WINEDLLOVERRIDES="winhttp=n,b" %command%')):
            with self.subTest(name):
                self.system(name)
                game = self.game(self.home / name)
                self.download(loader_zip(**{"winhttp.dll": "x"}), "win_x64")
                installer.install_live_link(game)
                self.assertTrue((game / "winhttp.dll").is_file())
                self.assertEqual(installer.launch_option(game), option)

    def test_a_changed_download_is_refused(self):
        self.system("windows")
        game = self.game(self.home / "game")
        with patch.object(installer, "download_loader", return_value=loader_zip()):
            with self.assertRaisesRegex(installer.SetupError, "isn't the official"):
                installer.install_live_link(game)
        self.assertFalse((game / "BepInEx").exists())

    def test_existing_loader_and_mods_are_kept(self):
        self.system("windows")
        game = self.game(self.home / "game")
        for name in ("BepInEx/core/BepInEx.dll", "BepInEx/plugins/Other/Other.dll"):
            (game / name).parent.mkdir(parents=True)
            (game / name).write_text("theirs")
        with patch.object(installer, "download_loader", side_effect=AssertionError("must not download")):
            installer.install_live_link(game)
        installer.remove_live_link(game)
        self.assertFalse(installer.plugin_file(game).parent.exists())
        self.assertEqual((game / "BepInEx/core/BepInEx.dll").read_text(), "theirs")
        self.assertEqual((game / "BepInEx/plugins/Other/Other.dll").read_text(), "theirs")

    def test_refused_while_the_game_runs(self):
        game = self.game(self.home / "game")
        with patch.object(paths, "game_running", return_value=True):
            for action in (installer.install_live_link, installer.remove_live_link):
                with self.assertRaisesRegex(installer.SetupError, "running"):
                    action(game)

    def test_files_outside_the_game_folder_are_not_written(self):
        self.system("windows")
        game = self.game(self.home / "game")
        self.download(loader_zip(**{"../escaped.txt": "x"}), "win_x64")
        installer.install_live_link(game)
        self.assertFalse((self.home / "escaped.txt").exists())


class Apps(Base):
    def desktop(self, text: str | None) -> installer.App:
        config = self.home / "claude_desktop_config.json"
        if text is not None:
            config.write_text(text, "utf-8")
        return installer.App("Claude Desktop", config=config)

    def test_other_settings_are_kept(self):
        before = {"theme": "dark", "mcpServers": {"other": {"command": "x"}}}
        app = self.desktop(json.dumps(before))
        self.assertFalse(installer.app_has_server(app))
        installer.add_to_app(app, Path("/bin/simpleplanes2-mcp"))
        after = json.loads(app.config.read_text("utf-8"))
        self.assertEqual(after["theme"], "dark")
        self.assertEqual(set(after["mcpServers"]), {"other", "simpleplanes2"})
        self.assertTrue(installer.app_has_server(app))
        saved = app.config.with_name(app.config.name + ".before-simpleplanes2")
        self.assertEqual(json.loads(saved.read_text("utf-8")), before)

    def test_codex_settings_keep_their_comments(self):
        config = self.home / "config.toml"
        before = '# my notes\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "y"'
        config.write_text(before, "utf-8")
        app = installer.App("Codex", config=config)
        self.assertFalse(installer.app_has_server(app))
        exe = PureWindowsPath(r"C:\Users\Zoë\bin\simpleplanes2-mcp.exe")  # backslashes must survive
        installer.add_to_app(app, exe)
        text = config.read_text("utf-8")
        self.assertTrue(text.startswith(before))
        servers = tomllib.loads(text)["mcp_servers"]
        self.assertEqual(servers["simpleplanes2"]["command"], str(exe))
        self.assertEqual(servers["other"]["command"], "y")

    def test_no_settings_file_yet(self):
        app = self.desktop(None)
        installer.add_to_app(app, Path("/bin/simpleplanes2-mcp"))
        self.assertTrue(installer.app_has_server(app))

    def test_unreadable_settings_are_left_alone(self):
        app = self.desktop("{ not json")
        with self.assertRaisesRegex(installer.SetupError, "left alone"):
            installer.add_to_app(app, Path("/bin/simpleplanes2-mcp"))
        self.assertEqual(app.config.read_text("utf-8"), "{ not json")


if __name__ == "__main__":
    unittest.main()
