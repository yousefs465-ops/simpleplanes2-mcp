"""Tests for the live link on the server's side (live.py, and the 'live' craft name).

The end-to-end tests start the plugin's test harness in --serve mode: SP2Link's real server and reader,
answering for stand-in game objects. They're skipped if the harness isn't built
(build it with plugin/tests/run_harness.sh). The game is never involved.
Run:  python3 -m unittest tests/test_live.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))

from simpleplanes2_mcp import craftlib as cl  # noqa: E402
from simpleplanes2_mcp import live, paths  # noqa: E402

REAL = paths.data_dir()
HARNESS = HERE / "plugin/tests/harness/bin/Debug/net11.0/SP2LinkHarness.dll"
BUSH = REAL / "Crafts/Stock Craft/Bush Plane.xml"


class WithoutTheGame(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sp2live-"))
        os.environ["SP2_GAME_DIR"] = str(self.tmp)

    def tearDown(self):
        os.environ.pop("SP2_GAME_DIR", None)
        shutil.rmtree(self.tmp)

    def test_designer_can_persist_in_flight(self):
        both = {"flightScene": True, "designer": True}
        for flag in (False, True, None):
            st = {**both, "gameState": {"IsInDesigner": False}}
            with patch.object(live, "read", return_value=[{"value": flag}]) as reader:
                self.assertEqual(live._screen(st) == "the designer", flag is True)
                reader.assert_called_once_with(["flight.Designer.Active"])
        with patch.object(live, "status", return_value={"state": both}), patch.object(live, "request") as req:
            for result in ({"value": False}, {"error": "unavailable"}):
                req.return_value = {"values": [result]}
                with self.assertRaisesRegex(live.LiveError, "No change sent"):
                    live.undo()
                self.assertEqual(req.call_args.args[0], "read")
            req.return_value = {"values": [{"value": True}]}
            live._require_designer()
            self.assertEqual(req.call_count, 3)

    @patch.object(live, "status", return_value={"state": {"designer": True}})
    def test_no_designer_change_if_snapshot_fails(self, status):
        with patch.object(live, "request", side_effect=live.LiveError("snapshot failed")) as request:
            with self.assertRaisesRegex(live.LiveError, "snapshot failed"):
                live.load_xml("<Aircraft />", "test")
            request.assert_called_once_with("craft-xml", {"source": "designer"})

    def test_not_running_is_explained(self):
        with self.assertRaises(live.LiveError) as ctx:
            live.status()
        self.assertIn("isn't running with it", str(ctx.exception))
        self.assertEqual(live.status_line(), "Live link: not connected")

    @unittest.skipUnless(paths.MAC, "only checked on macOS")
    def test_details_left_by_a_closed_game_are_ignored(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        f = live.connection_file()
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"port": 1, "token": "x", "pid": dead.pid}))
        with self.assertRaises(live.LiveError) as ctx:
            live.status()
        self.assertIn("closed", str(ctx.exception))

    def test_nobody_listening(self):
        f = live.connection_file()
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"port": 9, "token": "x", "pid": os.getpid()}))
        with self.assertRaises(live.LiveError) as ctx:
            live.status()
        self.assertIn("Couldn't reach", str(ctx.exception))

    def test_short_path_names(self):
        self.assertEqual(live.expand("aircraft.Controls.Throttle"),
                         "Assets.Scripts.Flight.FlightSceneScript::Instance.LocalPlayer.Aircraft.Controls.Throttle")
        self.assertEqual(live.expand("Designer.SelectedPart"), "Assets.Scripts.Design.Designer::Instance.SelectedPart")
        self.assertEqual(live.expand("aircraft[0]"), "Assets.Scripts.Flight.FlightSceneScript::Instance.LocalPlayer.Aircraft[0]")
        self.assertEqual(live.expand("aircraftX"), "aircraftX")
        self.assertEqual(live.expand("GameState::Instance"), "GameState::Instance")

    def test_live_craft_name_without_the_game(self):
        with self.assertRaises(cl.CraftError) as ctx:
            cl.describe_craft("live")
        self.assertIn("isn't running with it", str(ctx.exception))


@unittest.skipUnless(HARNESS.is_file() and shutil.which("dotnet") and BUSH.is_file(),
                     "plugin harness not built, dotnet missing, or no game files")
class AgainstThePluginHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="sp2live-e2e-"))
        data = cls.tmp / "data/Crafts"
        (data / "Stock Craft").mkdir(parents=True)
        shutil.copy2(BUSH, data / "Stock Craft")
        os.environ["SP2_GAME_DIR"] = str(cls.tmp / "game")
        os.environ["SP2_DATA_DIR"] = str(cls.tmp / "data")
        os.environ["SP2_BACKUP_DIR"] = str(cls.tmp / "backups")
        cls.proc = subprocess.Popen(["dotnet", str(HARNESS), "--serve", str(cls.tmp / "game"), str(BUSH)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        deadline = time.time() + 30
        while not live.connection_file().is_file():
            if time.time() > deadline or cls.proc.poll() is not None:
                raise RuntimeError("harness didn't start")
            time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.stdin.close()
        cls.proc.wait(timeout=10)
        cls.proc.stdout.close()
        for k in ("SP2_GAME_DIR", "SP2_DATA_DIR", "SP2_BACKUP_DIR"):
            os.environ.pop(k, None)
        shutil.rmtree(cls.tmp)

    def test_connection_file_goes_when_the_game_quits(self):
        self.assertTrue(live.connection_file().is_file())  # removed on shutdown; checked by the harness itself

    def test_status(self):
        text = live.status_text()
        self.assertIn("Live link connected: SP2Link 0.2.0", text)
        self.assertIn("Screen: flying", text)
        self.assertIn("Map: Wright Isles", text)
        self.assertIn("Live link: connected", live.status_line())

    def test_flight(self):
        text = live.flight_text()
        self.assertIn("Flying 'Fake Plane'", text)
        self.assertIn("Airspeed: 51.4 m/s (100 kn, 185 km/h)", text)
        self.assertIn("indicated 50.0, true 52.0, ground 51.0 m/s", text)
        self.assertIn("Altitude: 1,000 m (3,281 ft); above ground 300 m (984 ft); vertical speed 2.5 m/s", text)
        self.assertIn("Heading 270°, pitch 5.0°, roll -2.0°", text)
        self.assertIn("throttle 75%, pitch 0.10", text)
        self.assertIn("Landing gear: down; parking brake: off", text)
        self.assertIn("Activation groups: 1 on, 2 off, 3 off, 4 off, 5 off, 6 off, 7 off, 8 on", text)
        self.assertIn("Fuel: 50% (135.0 of 270.0 litres, 35.7 of 71.3 US gal)", text)
        self.assertIn("mass 123,400 kg", text)  # 1234 in the game's 100 kg units
        self.assertIn("Map position: x 46 m, z 12 m", text)
        self.assertEqual(f"{-119.0 % 360:.0f}", "241")  # negative headings are shown the HUD's way
        self.assertIn("engine 1 2,400 rpm", text)
        self.assertNotIn("Couldn't read", text)

    def test_read_and_inspect(self):
        text = live.read_text(["aircraft.Controls.Throttle", "aircraft.Nope", "gamestate.CurrentMapName"])
        self.assertIn("aircraft.Controls.Throttle = 0.75", text)
        self.assertIn("aircraft.Nope: ERROR", text)
        self.assertIn('gamestate.CurrentMapName = "Wright Isles"', text)
        deep = live.read_text(["aircraft.Controls"], depth=1)
        self.assertIn('"Throttle": 0.75', deep)
        text = live.inspect_text("aircraft")
        self.assertIn("Heading: Single private = 270", text)
        self.assertIn("Controls: AircraftControls = \"<AircraftControls>\"", text)

    def test_live_craft_name(self):
        text = cl.describe_craft("live")
        self.assertIn("live: designer right now", text)
        self.assertIn("(read-only)", text)
        diff = cl.compare_crafts("live", "Bush Plane")
        self.assertIn("Comparing 'live: designer right now' (A) with 'Stock Craft/Bush Plane' (B)", diff)
        self.assertIn("JPropEngineFlat", cl.get_part("live", 2))
        with self.assertRaises(cl.CraftError) as ctx:
            cl.edit_parts("live", [{"part_ids": [2], "element": "JEngine", "multiply": {"horsePower": 2}}])
        self.assertIn("the craft in the running game's designer", str(ctx.exception))
        out = cl.copy_craft("live", "From Live")
        self.assertIn("Copied 'live: designer right now'", out)
        saved = Path(os.environ["SP2_DATA_DIR"]) / "Crafts/From Live.xml"
        self.assertTrue(saved.read_bytes().startswith(b"\xef\xbb\xbf<?xml"))
        self.assertIn('name="From Live"', saved.read_text("utf-8-sig"))

    def test_flight_status_blocks_writes(self):
        with self.assertRaisesRegex(live.LiveError, "single-player designer"):
            live.undo()

    # Simulate the designer screen to exercise the real snapshot and plugin refusal paths.
    @patch.object(live, "status", return_value={"state": {"designer": True}})
    def test_designer_changes_back_up_first_and_fail_cleanly(self, status):
        # The stand-in game has none of the designer's building code, so every change must fail with an
        # explanation, after saving a backup of the designer's craft.
        folder = Path(os.environ["SP2_BACKUP_DIR"]) / "live-designer"
        for call in (lambda: live.add_part("Fuselage", [0, 1, 2]),
                     lambda: live.attach(1, 0, 2, 0),
                     lambda: live.edit_parts_live([{"part_ids": [2], "element": "JEngine", "multiply": {"horsePower": 2}}])):
            with self.assertRaises(live.LiveError) as ctx:
                call()
            self.assertIn("This game version has no", str(ctx.exception))
        backups = sorted(folder.glob("*.xml"))
        self.assertEqual(len(backups), 3)
        self.assertTrue(backups[0].read_bytes().startswith(b"\xef\xbb\xbf<?xml"))
        self.assertIn("before-add-Fuselage", backups[0].name)
        self.assertIn('name="Bush Plane"', backups[0].read_text("utf-8-sig"))

    def test_part_text(self):
        text = live.parts_text({"done": "added 1 part(s)", "parts": [{
            "id": 170, "partType": "JFuselage-1", "name": "Fuselage", "position": {"x": 0, "y": 2.5, "z": 1},
            "rotation": {"x": 0, "y": 0, "z": 0}, "connectedParts": [3],
            "attachPoints": [{"id": 0, "position": {"x": 0, "y": 2.5, "z": 2}, "normal": {"x": 0, "y": 0, "z": 1}, "free": True, "connectedTo": []},
                             {"id": 1, "position": {"x": 0, "y": 2.5, "z": 0}, "normal": {"x": 0, "y": 0, "z": -1}, "free": False, "connectedTo": [3]},
                             {"id": 2, "position": {"x": 0.5, "y": 2.5, "z": 1}, "normal": {"x": 1, "y": 0, "z": 0}, "free": True, "surface": True, "connectedTo": []}]}]})
        self.assertIn('Part 170 JFuselage-1 "Fuselage" at (0, 2.5, 1), rotation (0, 0, 0); connected to 3', text)
        self.assertIn("attach point 0 at (0, 2.5, 2) facing (0, 0, 1): free", text)
        self.assertIn("attach point 1 at (0, 2.5, 0) facing (0, 0, -1): in use → 3", text)
        self.assertIn("attach point 2 surface", text)

    def test_designer_xml_and_screenshot(self):
        xml, selected = live.designer_xml()
        self.assertTrue(xml.startswith("<Aircraft"))
        self.assertEqual(selected, 2)
        data, info = live.screenshot(800)
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertEqual(info["screenWidth"], 2560)


if __name__ == "__main__":
    unittest.main()
