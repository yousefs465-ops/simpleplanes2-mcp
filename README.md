# SimplePlanes 2 MCP

Let AI assistants read, edit and build SimplePlanes 2 aircraft. This is an
[MCP](https://modelcontextprotocol.io) server, so it works with Claude Code, Claude Desktop, Codex and
other apps that support MCP.

Ask things like:

- "What's in my plane, and why does it roll to the left?"
- "Make a copy of Bush Plane with 50% more power."
- "Watch my next takeoff and tell me what the elevator is doing."
- "Add two fuel tanks under the wings of the plane I have open."

Unofficial. Not made or endorsed by Jundroo.

## Install

You need SimplePlanes 2 on Steam, started at least once, and
[uv](https://docs.astral.sh/uv/getting-started/installation/), a small tool that installs Python programs.

**1. Install the server**

```bash
uv tool install git+https://github.com/yousefs465-ops/simpleplanes2-mcp
```

**2. Quit the game, then run setup**

```bash
simpleplanes2-mcp setup
```

It finds your game, installs the live link and adds the server to Claude Code, Codex and Claude Desktop if
you have them. It asks before each step. If the command isn't found, run `uv tool update-shell` and open a
new terminal.

**3. Mac and Linux only: set the Steam launch option**

Setup shows one line to paste into Steam: right-click SimplePlanes 2 > Properties > General > Launch
Options. Windows doesn't need this.

**4. Try it**

Restart your AI app, start the game, and ask: *"What's the live link status?"*

For any other MCP app, add a local (stdio) server with the command setup prints.

## What works where

| System | Craft files | Live link |
|---|---|---|
| Mac (Apple silicon) | Tested in the game | Tested in the game with SP2Link 0.3.1 |
| Windows | Should work, not tested in the game | Should work, not tested in the game |
| Linux (Proton) | Should work, not tested in the game | Should work, not tested in the game |

Game version tested: 0.7.11.104. If you try it on Windows or Linux, please open an issue and say how it went.

## What it can do

**Without the live link**, it works on saved crafts: list and describe them, find and change part settings,
Funky Trees variables and paint, copy crafts, compare two versions, and undo.

**With the live link**, it also reads the running game: flight data, screenshots and the craft open in the
designer, saved or not. In the single-player designer it can add, attach, move and delete parts, and load
crafts.

It can't start the game or fly the plane.

## Safety

- Stock crafts are never changed. Your own crafts are backed up before every change.
- The open craft is backed up before every change in the designer.
- Designer changes are refused in multiplayer. Even so, please keep mods out of public multiplayer.
- The live link only listens on your own computer and needs a secret key that changes each time the game
  starts.
- The server doesn't send your crafts anywhere itself. Your AI app sees whatever it reads, including
  screenshots, and handles it under its own privacy terms.
- Setup changes none of the game's own files. It downloads [BepInEx](https://github.com/BepInEx/BepInEx), a
  widely used mod loader, from its official page and checks that the file is genuine.

To stop designer changes and keep the rest, set `AllowDesignerChanges = false` in
`BepInEx/config/sp2link.cfg` in the game folder, then restart the game.

## If something doesn't work

```bash
simpleplanes2-mcp check
```

| Problem | Fix |
|---|---|
| Game not found | `simpleplanes2-mcp setup --game-dir "<folder with SimplePlanes 2 in it>"` |
| Crafts not found | `simpleplanes2-mcp setup --data-dir "<folder with Crafts in it>"` |
| Live link not connected | Start the game from Steam and wait for the main menu. On Mac and Linux, check the launch option. |
| Still not connected | Look in `BepInEx/LogOutput.log` in the game folder for lines with `SP2Link`. No file means BepInEx didn't start. |
| It broke after a game update | The craft tools should still work. Please open an issue with the log. |

## Update or remove

```bash
uv tool upgrade simpleplanes2-mcp
```

Then quit the game and run `simpleplanes2-mcp setup` again to update the plugin.

To remove it, run `simpleplanes2-mcp uninstall`, clear the Steam launch option, then:

```bash
uv tool uninstall simpleplanes2-mcp
```

Backups stay in `~/Library/Application Support/simpleplanes2-mcp` (Mac), `%LOCALAPPDATA%\simpleplanes2-mcp`
(Windows) or `~/.local/share/simpleplanes2-mcp` (Linux).

## For developers

[How it works](docs/how-it-works.md) covers the design, how to build the plugin and how to run the tests.

## License

[MIT](LICENSE). BepInEx is a separate project under LGPL-2.1. Setup downloads it, and it isn't included here.
