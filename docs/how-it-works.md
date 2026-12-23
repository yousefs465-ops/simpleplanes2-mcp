# How it works

```
AI app <-> MCP server (Python) <-> 127.0.0.1 + token <-> SP2Link (BepInEx plugin in the game)
                 |
                 +-- craft files in the game's save folder
```

| Path | What it is |
|---|---|
| `src/simpleplanes2_mcp/server.py` | The MCP tools and their descriptions |
| `src/simpleplanes2_mcp/craftlib.py` | Reads, edits and compares craft files |
| `src/simpleplanes2_mcp/live.py` | Talks to the plugin |
| `src/simpleplanes2_mcp/paths.py` | Finds the game and its save folder |
| `src/simpleplanes2_mcp/installer.py`, `cli.py` | The `setup`, `check` and `uninstall` commands |
| `src/simpleplanes2_mcp/SP2Link.dll` | The built plugin that setup installs |
| `plugin/` | The plugin's source, build script and tests |

## Craft files

A craft is an XML file. Files are written the way the game writes them (same header, line endings and
escapes), so an unchanged craft comes out byte for byte the same. The game recalculates drag, mass and the
specification figures when it loads a craft.

## SP2Link

SP2Link listens on 127.0.0.1 on a random port and writes `BepInEx/SP2Link/connection.json` with the port, a
random token and the game's process id. It deletes the file when the game quits. Every request needs the
token, and requests from web pages are refused. On macOS the file is readable only by the user who started
the game. On Windows it has the same permissions as the game folder.

Work runs on Unity's main thread. A request gives up with an explanation after about 5 seconds, for example
if the game is paused in the background.

All game access is by reflection. If a game update renames something, that feature reports an error and the
rest keeps working.

**Reading** walks properties and fields only. The one game method it calls is the one that produces the
designer craft's XML, which the game's own autosave also uses.

**Designer changes** call the designer's own functions, so parts snap, mirror and undo as they do by hand.
Every change records an undo step and a line in the BepInEx log. Changes are refused when the designer isn't
open, in multiplayer, when `AllowDesignerChanges` is false, or when any of that can't be determined.

Good to know:

- Speeds are in m/s, heights in metres, fuel in litres. `CurrentMass` is in units of 100 kg.
- Craft coordinates are x right, y up, z forward. The designer can move a craft's origin when it loads.
- Some designer items, such as Primary Wing and Small Prop, arrive as several connected parts.

## Settings

| Variable | Meaning |
|---|---|
| `SP2_GAME_DIR` | The folder with the game in it |
| `SP2_DATA_DIR` | The game's save folder |
| `SP2_BACKUP_DIR` | Where backups go |

`setup --game-dir` and `setup --data-dir` remember the first two.

## Build the plugin

Only needed if you change its code. The script is for macOS. It needs the .NET SDK, the game and BepInEx,
and copies the result into the Python package.

```bash
plugin/build.sh
```

## Run the tests

```bash
uv run python -m unittest discover -s tests
```

```bash
uv run --script tests/smoke_mcp.py
```

```bash
plugin/tests/run_harness.sh
```

The first tests the library and the installer. The second starts the server the way an AI app does. The third
builds the plugin (macOS, .NET 11 SDK) and tests it outside the game, using stand-ins for the game's classes.
Tests that need game files are skipped if the game isn't installed. None of them changes your save folder.
