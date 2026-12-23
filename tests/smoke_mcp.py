# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["mcp>=1.9,<2"]
# ///
"""Start the server over stdio, as an AI app does, and call its tools.

Works on a temporary copy of a few game files; the real save folder is only read.
Run:  uv run --script tests/smoke_mcp.py
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parents[1]
HARNESS = HERE / "plugin/tests/harness/bin/Debug/net11.0/SP2LinkHarness.dll"
sys.path.insert(0, str(HERE / "src"))
from simpleplanes2_mcp import paths  # noqa: E402

REAL = paths.data_dir()


async def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sp2smoke-"))
    try:
        stock = tmp / "data/Crafts/Stock Craft"
        stock.mkdir(parents=True)
        shutil.copy2(REAL / "Crafts/Stock Craft/Bush Plane.xml", stock)
        shutil.copy2(REAL / "Crafts/__editor__.xml", tmp / "data/Crafts")
        shutil.copy2(REAL / "DesignerParts.xml", tmp / "data")
        game = tmp / "game"
        env = {**os.environ, "SP2_DATA_DIR": str(tmp / "data"), "SP2_BACKUP_DIR": str(tmp / "backups"),
               "SP2_GAME_DIR": str(game)}
        params = StdioServerParameters(command=sys.executable, args=["-m", "simpleplanes2_mcp"],
                                       env={**env, "PYTHONPATH": str(HERE / "src")})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as s:
                init = await s.initialize()
                print("server:", init.serverInfo.name, "| has instructions:", bool(init.instructions))
                tools = (await s.list_tools()).tools
                print("tools:", ", ".join(t.name for t in tools))
                edit_schema = next(t for t in tools if t.name == "edit_parts").inputSchema
                assert "PartEdit" in str(edit_schema), "edit schema missing"

                async def call(name, args, expect_error=False):
                    res = await s.call_tool(name, args)
                    text = res.content[0].text if res.content else ""
                    assert res.isError == expect_error, f"{name}: isError={res.isError}\n{text}"
                    print(f"\n== {name} {'(refused as expected)' if expect_error else ''}\n{text[:700]}")
                    return text

                await call("describe_craft", {"craft": "Bush Plane"})
                await call("edit_parts", {"craft": "Bush Plane", "edits": [
                    {"part_type": "JPropEngineFlat", "element": "JEngine", "set": {"rpm": 3000}}]}, expect_error=True)
                await call("edit_parts", {"craft": "Bush Plane", "save_as": "Smoke Bush", "edits": [
                    {"part_type": "JPropEngineFlat", "element": "JEngine", "multiply": {"horsePower": 1.5}}]})
                await call("set_variables", {"craft": "Smoke Bush", "set": {"Boost": "Throttle*1.2"}})
                await call("compare_crafts", {"a": "Bush Plane", "b": "Smoke Bush"})
                await call("undo_last_change", {"craft": "Smoke Bush"})
                await call("list_crafts", {})

                # Live link: first with no game, then with the plugin harness standing in for the game.
                await call("live_status", {}, expect_error=True)
                if not HARNESS.is_file():
                    print("\n(plugin harness not built; skipping live tools)")
                else:
                    harness = subprocess.Popen(["dotnet", str(HARNESS), "--serve", str(game), str(stock / "Bush Plane.xml")],
                                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
                    try:
                        conn = game / "BepInEx/SP2Link/connection.json"
                        for _ in range(300):
                            if conn.is_file():
                                break
                            time.sleep(0.1)
                        assert "Live link connected" in await call("live_status", {})
                        assert "Flying 'Fake Plane'" in await call("live_flight", {})
                        text = await call("live_designer", {})
                        assert "Selected part: " in text and "JPropEngineFlat" in text, text
                        assert "0.75" in await call("live_read", {"paths": ["aircraft.Controls.Throttle"]})
                        assert "Heading" in await call("live_inspect", {"path": "aircraft"})
                        assert "Comparing 'live" in await call("compare_crafts", {"a": "live", "b": "Bush Plane"})
                        shot = await s.call_tool("live_screenshot", {"max_width": 800})
                        kinds = [c.type for c in shot.content]
                        assert not shot.isError and kinds == ["text", "image"], (kinds, shot)
                        assert shot.content[1].mimeType == "image/jpeg"
                        print("\n== live_screenshot\n" + shot.content[0].text + " + image/jpeg")
                    finally:
                        harness.stdin.close()
                        harness.wait(timeout=10)
        print("\nSMOKE TEST PASSED")
    finally:
        shutil.rmtree(tmp)


asyncio.run(main())
