"""Tests for craftlib. They work on a temporary copy of a few game files.

The only tests that read the real save folder are read-only checks, and they
are skipped if the game isn't installed.
"""

import importlib
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from simpleplanes2_mcp import craftlib as cl, paths  # noqa: E402

REAL = paths.data_dir()
HAVE_GAME = (REAL / "Crafts/Stock Craft/Bush Plane.xml").is_file()


@unittest.skipUnless(HAVE_GAME, "SimplePlanes 2 save folder not found")
class RealFilesReadOnly(unittest.TestCase):
    """Reads every real craft; never writes."""

    def setUp(self):
        os.environ.pop("SP2_DATA_DIR", None)

    def test_every_file_round_trips_byte_for_byte(self):
        files = sorted((REAL / "Crafts").rglob("*.xml"))
        self.assertGreater(len(files), 80)
        for f in files:
            with self.subTest(f=f.name):
                self.assertEqual(cl.serialize(cl.load(f)), f.read_bytes())

    def test_describe_and_list_every_stock_craft(self):
        for f in sorted((REAL / "Crafts/Stock Craft").glob("*.xml")):
            with self.subTest(f=f.name):
                self.assertIn("Parts (", cl.describe_craft(f"Stock Craft/{f.stem}"))
                self.assertIn("part(s)", cl.list_parts(f"Stock Craft/{f.stem}", limit=5))


@unittest.skipUnless(HAVE_GAME, "SimplePlanes 2 save folder not found")
class Editing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sp2test-"))
        data = self.tmp / "data"
        stock = data / "Crafts/Stock Craft"
        stock.mkdir(parents=True)
        for name in ("Bush Plane", "Fennec"):
            shutil.copy2(REAL / f"Crafts/Stock Craft/{name}.xml", stock)
        shutil.copy2(REAL / "Crafts/__editor__.xml", data / "Crafts")
        shutil.copy2(REAL / "DesignerParts.xml", data)
        os.environ["SP2_DATA_DIR"] = str(data)
        os.environ["SP2_BACKUP_DIR"] = str(self.tmp / "backups")
        importlib.reload(cl)
        self.stock_bytes = (stock / "Bush Plane.xml").read_bytes()
        self.crafts = data / "Crafts"

    def tearDown(self):
        os.environ.pop("SP2_DATA_DIR", None)
        os.environ.pop("SP2_BACKUP_DIR", None)
        shutil.rmtree(self.tmp)

    def engine(self, craft="Test Bush"):
        root = cl.load(self.crafts / f"{craft}.xml").root
        return next(p for p in root.iter("Part") if p.get("partType") == "JPropEngineFlat")

    def test_stock_crafts_are_never_changed(self):
        with self.assertRaises(cl.CraftError):
            cl.edit_parts("Bush Plane", [{"part_type": "JPropEngineFlat", "element": "JEngine", "set": {"rpm": 3000}}])
        self.assertEqual((self.crafts / "Stock Craft/Bush Plane.xml").read_bytes(), self.stock_bytes)

    def test_save_as_multiplies_and_keeps_original(self):
        out = cl.edit_parts("Bush Plane", [{"part_type": "JPropEngineFlat", "element": "JEngine",
                                            "multiply": {"horsePower": 1.5}}], save_as="Test Bush")
        self.assertIn("horsePower 220.068787 → 330.1032", out)
        self.assertEqual(self.engine().find("JEngine.State").get("horsePower"), "330.1032")
        root = cl.load(self.crafts / "Test Bush.xml").root
        self.assertEqual(root.get("name"), "Test Bush")
        self.assertEqual(root.get("url"), "")
        self.assertEqual((self.crafts / "Stock Craft/Bush Plane.xml").read_bytes(), self.stock_bytes)
        # Only the edited value and the name/url differ from the original.
        diff = cl.compare_crafts("Stock Craft/Bush Plane", "Test Bush")
        self.assertIn("horsePower: 220.068787 → 330.1032", diff)
        self.assertIn("craft name: Bush Plane → Test Bush", diff)
        self.assertEqual(sum(line.startswith("  part ") for line in diff.splitlines()), 1)

    def test_in_place_edit_backs_up_and_undo_restores(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        before = (self.crafts / "Test Bush.xml").read_bytes()
        out = cl.edit_parts("Test Bush", [{"part_type": "JPropEngineFlat", "element": "JEngine.State", "set": {"rpm": 3000}}])
        self.assertIn("Backup of the previous version", out)
        self.assertEqual(self.engine().find("JEngine.State").get("rpm"), "3000")
        self.assertEqual(len(list((self.tmp / "backups").glob("Test Bush__*.xml"))), 1)
        cl.undo_last_change("Test Bush")
        self.assertEqual((self.crafts / "Test Bush.xml").read_bytes(), before)

    def test_undo_steps_back_through_several_changes(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        versions = [(self.crafts / "Test Bush.xml").read_bytes()]
        for rpm in (3000, 3100):
            cl.edit_parts("Test Bush", [{"part_type": "JPropEngineFlat", "element": "JEngine", "set": {"rpm": rpm}}])
            versions.append((self.crafts / "Test Bush.xml").read_bytes())
        cl.undo_last_change("Test Bush")
        self.assertEqual((self.crafts / "Test Bush.xml").read_bytes(), versions[1])
        cl.undo_last_change("Test Bush")
        self.assertEqual((self.crafts / "Test Bush.xml").read_bytes(), versions[0])
        with self.assertRaises(cl.CraftError):
            cl.undo_last_change("Test Bush")

    def test_unknown_setting_is_refused_unless_allowed(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        with self.assertRaises(cl.CraftError) as ctx:
            cl.edit_parts("Test Bush", [{"part_type": "JPropEngineFlat", "element": "JEngine", "set": {"horsepower": 1}}])
        self.assertIn("horsePower", str(ctx.exception))  # lists the real names
        with self.assertRaises(cl.CraftError):
            cl.edit_parts("Test Bush", [{"part_ids": [2], "set": {"partType": "Gun-1"}}])

    def test_booleans_keep_the_files_style(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        cl.edit_parts("Test Bush", [{"part_type": "JPropEngineFlat", "element": "JEngine", "set": {"supercharger": True}}])
        self.assertEqual(self.engine().find("JEngine.State").get("supercharger"), "true")

    def test_mirrored_parts(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        out = cl.edit_parts("Test Bush", [{"part_ids": [19], "include_mirrored": True, "element": "JWing.State/Slice[1]",
                                           "multiply": {"scale": 1.1}}])
        self.assertIn("part 19", out)
        self.assertIn("part 22", out)

    def test_variables(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        cl.set_variables("Test Bush", set={"Boost": "Throttle*1.2", "Spin": "smooth(Roll,1)"})
        cl.set_variables("Test Bush", set={"Boost": "Throttle*1.5"}, remove=["Spin"])
        setters = cl.load(self.crafts / "Test Bush.xml").root.findall("Variables/Setter")
        self.assertEqual([(s.get("variable"), s.get("function")) for s in setters][-1], ("Boost", "Throttle*1.5"))
        self.assertNotIn("Spin", [s.get("variable") for s in setters])
        with self.assertRaises(cl.CraftError):
            cl.set_variables("Test Bush", set={"bad name": "1"})
        raw = (self.crafts / "Test Bush.xml").read_bytes()
        self.assertIn(b'\r\n    <Setter variable="Boost"', raw)  # indented and CRLF like the game
        self.assertIn("variable Boost: ∅ → Throttle*1.5", cl.compare_crafts("Stock Craft/Bush Plane", "Test Bush"))

    def test_colors(self):
        cl.copy_craft("Bush Plane", "Test Bush")
        mats = cl.load(self.crafts / "Test Bush.xml").root.findall("Theme/Material")
        solid = next(i for i, m in enumerate(mats) if m.get("color") and m.get("hidden") != "true")
        texture = next(i for i, m in enumerate(mats) if m.get("color") is None)
        out = cl.edit_colors("Test Bush", [{"index": solid, "color": "#ff0000", "metallic": 0.3}])
        self.assertIn("FF0000FF", out)
        mat = cl.load(self.crafts / "Test Bush.xml").root.findall("Theme/Material")[solid]
        self.assertEqual((mat.get("color"), mat.get("m")), ("FF0000FF", "0.3"))
        with self.assertRaises(cl.CraftError):
            cl.edit_colors("Test Bush", [{"index": 999, "color": "FF0000"}])
        with self.assertRaises(cl.CraftError):
            cl.edit_colors("Test Bush", [{"index": solid, "texture_colors": ["FF0000"]}])
        cl.edit_colors("Test Bush", [{"index": texture, "color": "112233"},
                                     {"index": texture, "texture_colors": [None, "445566"]}])
        tex = cl.load(self.crafts / "Test Bush.xml").root.findall("Theme/Material")[texture].findall("Color")
        self.assertEqual([c.get("c") for c in tex[:2]], ["112233FF", "445566FF"])
        self.assertIn("with colours 112233FF, 445566FF", cl.describe_craft("Test Bush"))

    def test_designer_is_read_only_but_copyable(self):
        self.assertIn("Craft '", cl.describe_craft("designer"))
        with self.assertRaises(cl.CraftError):
            cl.set_craft_info("designer", tags="x")
        cl.set_craft_info("designer", tags="Test", description="From the designer", save_as="My Design")
        root = cl.load(self.crafts / "My Design.xml").root
        self.assertEqual((root.get("tags"), root.findtext("Instructions")), ("Test", "From the designer"))

    def test_names_and_lookup(self):
        with self.assertRaises(cl.CraftError):
            cl.copy_craft("Bush Plane", "__sneaky")
        cl.copy_craft("Bush Plane", "Test Bush")
        with self.assertRaises(cl.CraftError):
            cl.copy_craft("Bush Plane", "Test Bush")  # already exists
        self.assertEqual(cl.resolve("test bush").name, "Test Bush.xml")
        self.assertEqual(cl.resolve("bush plane").parent.name, "Stock Craft")
        with self.assertRaises(cl.CraftError):
            cl.resolve("../../etc/passwd")

    def test_float_noise_is_not_a_change(self):
        self.assertTrue(cl.same_value("3.697722E-06,-3.546791E-06,90", "3.697721E-06,-3.546791E-06,90"))
        self.assertTrue(cl.same_value("271.498,0,270", "271.498,6.531931E-05,269.9999"))
        self.assertFalse(cl.same_value("1,2,3", "1,2,3.01"))
        self.assertFalse(cl.same_value("75,50,77", "50,77,75"))
        self.assertFalse(cl.same_value("Throttle", "Pitch"))
        self.assertFalse(cl.same_value("1", None))

    def test_read_tools(self):
        self.assertIn("JPropEngineFlat", cl.describe_craft("Bush Plane"))
        self.assertIn("Connected to:", cl.get_part("Bush Plane", 2))
        self.assertIn("match(es)", cl.query_craft("Bush Plane", ".//JEngine.State"))
        self.assertIn("Fuselage", cl.part_catalog("fuselage"))
        self.assertIn("Your crafts", cl.list_crafts())
        self.assertIn("Save folder", cl.game_status())


if __name__ == "__main__":
    unittest.main()
