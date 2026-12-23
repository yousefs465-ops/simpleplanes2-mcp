"""MCP server for SimplePlanes 2 craft files, telemetry and single-player designer builds.

It never starts the game. SP2Link, the in-game plugin, provides live reads and designer changes.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import __version__
from . import craftlib as cl
from . import live

INSTRUCTIONS = """\
Reads and edits SimplePlanes 2 craft files on this computer. With SP2Link it can also build in the
single-player designer. Never launch the game or Steam. The user opens the designer and flies.

- 'designer' means the craft open in the game's designer, as of the game's last autosave. It's
  read-only here, but save_as copies it into a craft of the user's own.
- Stock and other built-in crafts are read-only: use copy_craft, or pass save_as, to make a copy first.
- Changing one of the user's own crafts in place always backs it up first; undo_last_change restores it.
- If an open craft is edited on disk with the file tools, the user must reload it from the Load
  menu before saving over it. Live designer edits are visible immediately.
- Mirrored parts are separate parts that share a symmetryId. For size or power changes, change both
  sides (include_mirrored), but side-specific settings such as invert or flipped differ between sides.
- Start with describe_craft, then list_parts or get_part for exact setting names before editing.
  Drag, mass and the Specifications figures are recalculated by the game when it loads the craft.
- Control logic uses Funky Trees expressions (Pitch, Roll, Yaw, Throttle, Brake, VTOL, Trim,
  Activate1-8, IAS, Altitude, AngleOfAttack, smooth(), clamp01() and more):
  https://snowflake0s.github.io/funkytrees/

Live link (live_* tools and the craft name 'live'): SP2Link provides status, flight data, the unsaved
designer craft and screenshots. It can also change the open craft, as described below.
- live_status first. If it says the live link isn't available, the game isn't running with it: ask the
  user to start it; never start it yourself.
- 'live' works as a craft name in describe_craft, list_parts, get_part, query_craft and compare_crafts
  (e.g. compare 'live' with 'designer' to see changes since the last autosave), and as the source of
  copy_craft or any edit with save_as. File tools treat it as read-only. Use live_edit_parts for in-designer edits.
- If the game's window isn't in front and the game doesn't keep running in the background, live reads
  wait and can time out; ask the user to click on the game.
- live_read and live_inspect explore the game's objects by path when the fixed tools don't cover
  something. Paths start with aircraft, player, flight, designer or gamestate, e.g.
  'aircraft.Controls.Throttle' or 'designer.SelectedPart.Part.Name'.

Building in the single-player designer (live_add_part, live_attach, live_connect, live_move, live_delete,
live_edit_parts, live_load_craft, live_undo) changes the open craft. Use only at the user's request.
Each command backs up the open craft first. Loads replace the current craft. Use live_undo to step back.
These changes are refused outside the designer and in multiplayer. live_select changes only the selection.
After a timeout, check live_designer and live_part before retrying. Save the result with copy_craft from
'live' to a new name. Nothing here flies the aircraft.
- Workflow: live_add_part (from part_catalog names; returns the new part's id and its attach points), then
  live_attach to snap it onto another part (the game aligns and connects them), live_part to see attach
  points, live_screenshot to look at the result. live_edit_parts changes settings (sizes, power, inputs)
  like edit_parts and reloads the craft. To start from scratch, live_load_craft a minimal craft or delete
  parts down to the cockpit.
- part_catalog includes legacy names the designer may not offer. Some choices add several connected
  parts at once. Position those assemblies with live_add_part, then use live_connect at the joint.
  live_attach moves only an unconnected part. Check live_part and live_screenshot after each step.
- Coordinates are craft coordinates in metres: x right, y up, z forward. Rotations are Euler degrees.
  Recheck positions after loads. The designer may recenter the craft, so XML and live_part may differ.
- Attach points face outward (their normal). live_attach turns the moving part so its attach point faces
  the target's, then 'roll' spins it around that axis. Mirror a side part by adding a second one and
  attaching it to the opposite attach point.
"""

mcp = FastMCP("simpleplanes2", instructions=INSTRUCTIONS, log_level="WARNING")
mcp._mcp_server.version = __version__  # otherwise apps are told the MCP library's version
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

CRAFT = ("Craft name as shown in the game, its file name, 'designer' for the one open in the designer "
         "(as last autosaved), or 'live' for the designer's craft right now (needs the live link).")
SAVE_AS = ("Save the result as a new craft with this name and leave the original untouched. "
           "Required for stock crafts and the designer copy.")


class PartEdit(BaseModel):
    part_ids: list[int] | None = Field(None, description="Ids of the parts to change, from describe_craft or list_parts.")
    part_type: str | None = Field(None, description="Or every part of this type, e.g. 'JWing-1'. * wildcards work, e.g. 'Engine-Jet-*'.")
    name_contains: str | None = Field(None, description="Or parts whose name contains this text.")
    include_mirrored: bool = Field(False, description="Also change each selected part's mirror twin (same symmetryId).")
    element: str | None = Field(None, description=(
        "What to change inside each part. Omit for the part's own attributes (position, rotation, scale, "
        "massScale, name…). Otherwise a state such as 'JetEngine.State' (or just 'JetEngine'), or a path "
        "such as 'JWing.State/Slice[2]' (1-based)."))
    set: dict[str, str | int | float | bool | list[float]] | None = Field(None, description=(
        "Settings to give new values, e.g. {\"afterburner\": true} or {\"input\": \"Pitch*0.5\"}. "
        "Vectors as \"x,y,z\" strings or lists."))
    multiply: dict[str, float] | None = Field(None, description=(
        "Settings to multiply by a factor, e.g. {\"horsePower\": 1.5}. Works on numbers and x,y,z lists."))
    allow_new_attributes: bool = Field(False, description="Allow adding a setting the element doesn't have yet. Only if you're sure the game reads it.")


class ColorChange(BaseModel):
    index: int = Field(description="Palette slot, as numbered in describe_craft's paint section.")
    color: str | None = Field(None, description=(
        "Hex colour, e.g. 'FF0000' or '#1E90FF'. On a texture slot this sets the texture's main (first) colour."))
    texture_colors: list[str | None] | None = Field(None, description=(
        "For texture slots only: new colours in order; null keeps that one, e.g. ['C8102E', null, 'FFFFFF']."))
    smoothness: float | None = Field(None, description="0 (matte) to 1 (glossy).")
    metallic: float | None = Field(None, description="0 to 1.")
    name: str | None = Field(None, description="Optional label for the slot.")


@mcp.tool(annotations=READ)
def game_status() -> str:
    """Where the game's files are, what's open in the designer, and whether the game is running. Reads only."""
    return cl.game_status()


@mcp.tool(annotations=READ)
def list_crafts(include_stock: bool = False) -> str:
    """List the user's crafts, the designer's current craft and autosaves; optionally the stock crafts too."""
    return cl.list_crafts(include_stock)


@mcp.tool(annotations=READ)
def describe_craft(craft: str = Field(description=CRAFT)) -> str:
    """Overview of a craft: specs, description, part types, engines, weapons, controls, activation groups,
    Funky Trees variables and paint colours."""
    return cl.describe_craft(craft)


@mcp.tool(annotations=READ)
def list_parts(craft: str = Field(description=CRAFT),
               part_type: str | None = Field(None, description="Only this part type; * wildcards work."),
               name_contains: str | None = Field(None, description="Only parts whose name contains this."),
               limit: int = 150) -> str:
    """One line per part: id, type, name, mirror group, input and its main settings."""
    return cl.list_parts(craft, part_type, name_contains, limit)


@mcp.tool(annotations=READ)
def get_part(craft: str = Field(description=CRAFT), part_id: int = Field(description="The part's id.")) -> str:
    """A part's full XML with every setting, plus what it's attached to."""
    return cl.get_part(craft, part_id)


@mcp.tool(annotations=READ)
def query_craft(craft: str = Field(description=CRAFT),
                xpath: str = Field(description="ElementTree path from <Aircraft>, e.g. \"Assembly/Parts/Part[@partType='JWing-1']\" or './/Gun.State'."),
                limit: int = 20) -> str:
    """Raw XML of whatever matches a path, for anything the other tools don't show."""
    return cl.query_craft(craft, xpath, limit)


@mcp.tool(annotations=READ)
def part_catalog(search: str | None = Field(None, description="Filter by name, category, part type or description.")) -> str:
    """The game's designer parts: names, categories, part types and descriptions."""
    return cl.part_catalog(search)


@mcp.tool(annotations=READ)
def compare_crafts(a: str = Field(description=CRAFT), b: str = Field(description=CRAFT),
                   include_computed: bool = Field(False, description="Also show drag/mass values the game recalculates.")) -> str:
    """What differs between two crafts, part by part, plus variables, paint and connections.
    Useful to see what the user changed in the game, or to check an edit."""
    return cl.compare_crafts(a, b, include_computed)


@mcp.tool(annotations=WRITE)
def copy_craft(source: str = Field(description=CRAFT),
               new_name: str = Field(description="Name for the new craft."),
               description: str | None = Field(None, description="Optional new description.")) -> str:
    """Copy any craft (stock, designer or the user's) to a new craft of the user's own."""
    return cl.copy_craft(source, new_name, description)


@mcp.tool(annotations=WRITE)
def edit_parts(craft: str = Field(description=CRAFT),
               edits: list[PartEdit] = Field(description="One or more changes, applied in order."),
               save_as: str | None = Field(None, description=SAVE_AS)) -> str:
    """Change settings on parts: engine power, wing shape, control inputs, activation groups, weapons,
    sizes, positions and so on. Reports every old → new value."""
    return cl.edit_parts(craft, [e.model_dump() for e in edits], save_as)


@mcp.tool(annotations=WRITE)
def set_variables(craft: str = Field(description=CRAFT),
                  set: dict[str, str] | None = Field(None, description="Variable name → Funky Trees expression; adds or replaces."),
                  remove: list[str] | None = Field(None, description="Variable names to delete."),
                  save_as: str | None = Field(None, description=SAVE_AS)) -> str:
    """Add, change or remove the craft's Funky Trees variables (shared control logic parts can use as inputs)."""
    return cl.set_variables(craft, set, remove, save_as)


@mcp.tool(annotations=WRITE)
def edit_colors(craft: str = Field(description=CRAFT),
                changes: list[ColorChange] = Field(description="Palette slots to change."),
                save_as: str | None = Field(None, description=SAVE_AS)) -> str:
    """Repaint a craft by changing its palette colours, smoothness or metalness."""
    return cl.edit_colors(craft, [c.model_dump() for c in changes], save_as)


@mcp.tool(annotations=WRITE)
def set_craft_info(craft: str = Field(description=CRAFT),
                   tags: str | None = Field(None, description="Comma-separated tags."),
                   description: str | None = Field(None, description="The craft's description text."),
                   save_as: str | None = Field(None, description=SAVE_AS)) -> str:
    """Change a craft's tags or description."""
    return cl.set_craft_info(craft, tags, description, save_as)


@mcp.tool(annotations=WRITE)
def undo_last_change(craft: str = Field(description="One of the user's own crafts.")) -> str:
    """Put back the version of a craft from before the most recent change made here."""
    return cl.undo_last_change(craft)


# --------------------------------------------------------------------------- live link (read-only)

@mcp.tool(annotations=READ)
def live_status() -> str:
    """Whether the live link to the running game is up, which screen the game is on, and whether the
    game is in front or paused. Reads only."""
    return live.status_text()


@mcp.tool(annotations=READ)
def live_flight() -> str:
    """Live flight data for the player's aircraft: speeds, altitude, heading and attitude, control
    inputs, landing gear, activation groups, fuel, mass and damage. Reads only."""
    return live.flight_text()


@mcp.tool(annotations=READ)
def live_designer(include_selected_part: bool = Field(True, description="Also show the selected part's full settings.")) -> str:
    """The craft in the game's designer right now, including changes not yet autosaved, plus which part
    is selected. Same overview as describe_craft. Reads only."""
    xml, selected = live.designer_xml()
    craft = cl.craft_from_xml(xml, cl.LIVE_LABEL)
    text = cl.describe_loaded(craft)
    if selected is None:
        return text + "\n\nNo part is selected."
    part = next((p for p in craft.parts() if p.get("id") == str(selected)), None)
    if part is None:
        return text + f"\n\nSelected part id {selected} (not in the craft's XML)."
    text += f"\n\nSelected part: {cl.part_label(part)}"
    if include_selected_part:
        text += "\n" + cl.get_part_loaded(craft, selected)
    return text


@mcp.tool(annotations=READ)
def live_screenshot(max_width: int = Field(1280, description="Width to scale the picture down to, 320-2560.")) -> list:
    """A screenshot of the game as it is now, including its menus and HUD. Reads only."""
    data, info = live.screenshot(max(320, min(2560, max_width)))
    return [f"Screenshot {info['width']}×{info['height']} (game window {info['screenWidth']}×{info['screenHeight']}).",
            Image(data=data, format="jpeg")]


@mcp.tool(annotations=READ)
def live_read(paths: list[str] = Field(description=(
                  "Paths to read, e.g. 'aircraft.AirSpeed', 'aircraft.Controls.Throttle', 'designer.SelectedPart.Part.Name', "
                  "'aircraft.Parts[0].Name', 'flight.AllPlayers'. Start with aircraft, player, flight, designer or gamestate, "
                  "or a full type name followed by ::, e.g. 'Assets.Scripts.GameState::Instance.IsPaused'.")),
              depth: int = Field(0, description="0 gives single values; 1-3 also expands objects and lists that many levels.")) -> str:
    """Read any values from the running game's objects by path, for things the other live tools don't show.
    Only property and field values are read; no game code is run, so this can't change the game."""
    return live.read_text(paths, max(0, min(3, depth)))


@mcp.tool(annotations=READ)
def live_inspect(path: str = Field(description="Object to look at, e.g. 'aircraft', 'aircraft.Controls', 'designer', or a type name such as 'Assets.Scripts.GameState'."),
                 include_methods: bool = Field(False, description="Also list the object's methods (never called).")) -> str:
    """List an object's properties and fields with their current values, to find paths for live_read. Reads only."""
    return live.inspect_text(path, include_methods)


# --------------------------------------------------------------------------- building in the designer (changes the game)

ID = "Part id, from live_designer, live_part or the tool that added the part."
AP = "Attach point id on that part, from live_part."


@mcp.tool(annotations=READ)
def live_part(part_ids: list[int] = Field(description="Part ids to describe.")) -> str:
    """Parts in the designer right now: type, name, position, rotation, what they're connected to, and every
    attach point with its position, outward direction and whether it's free. Reads only."""
    return live.part_info(part_ids)


@mcp.tool(annotations=WRITE)
def live_add_part(part: str = Field(description="Part name as in the designer's part list (part_catalog), e.g. 'Fuselage', 'Primary Wing', 'Small Prop'."),
                  position: list[float] | None = Field(None, description="[x, y, z] in craft metres (x right, y up, z forward). Default the origin."),
                  rotation: list[float] | None = Field(None, description="[x, y, z] Euler degrees. Default none.")) -> str:
    """Add a new part to the designer's craft, as if dragged from the part list. Changes the game's designer
    (undoable). Returns the new part's id and attach points; attach it with live_attach."""
    return live.add_part(part, position, rotation)


@mcp.tool(annotations=WRITE)
def live_attach(part: int = Field(description="The part to move (it must not be connected to anything yet). " + ID),
                attach_point: int = Field(description=AP),
                target: int = Field(description="The part to attach it to. " + ID),
                target_attach_point: int = Field(description=AP),
                roll: float = Field(0, description="Degrees to spin the part around the joint's axis after aligning."),
                keep_rotation: bool = Field(False, description="Only slide the part into place; don't turn it."),
                at: list[float] | None = Field(None, description="For surface attach points: the [x, y, z] spot on the target's surface to attach at.")) -> str:
    """Snap a part onto another: turn and move it so its attach point meets the target's, then connect them
    with the game's own connection code. Changes the game's designer (undoable)."""
    return live.attach(part, attach_point, target, target_attach_point, roll, keep_rotation, at)


@mcp.tool(annotations=WRITE)
def live_connect(part: int = Field(description=ID), attach_point: int = Field(description=AP),
                 target: int = Field(description=ID), target_attach_point: int = Field(description=AP)) -> str:
    """Connect two attach points that already touch, without moving anything (e.g. the second end of a part
    that bridges two others). Changes the game's designer (undoable)."""
    return live.connect(part, attach_point, target, target_attach_point)


@mcp.tool(annotations=WRITE)
def live_move(part: int = Field(description=ID),
              position: list[float] | None = Field(None, description="New [x, y, z] in craft metres."),
              rotation: list[float] | None = Field(None, description="New [x, y, z] Euler degrees."),
              with_attached: bool = Field(True, description="Move the parts attached beyond it too, as the move tool does.")) -> str:
    """Move or rotate a part with the designer's move tool. Changes the game's designer (undoable)."""
    return live.move(part, position, rotation, with_attached)


@mcp.tool(annotations=WRITE)
def live_delete(part: int = Field(description=ID),
                with_mirrored: bool = Field(False, description="Also delete its mirror twin.")) -> str:
    """Delete a part from the designer's craft (never the main cockpit). Changes the game's designer (undoable)."""
    return live.delete(part, with_mirrored)


@mcp.tool(annotations=READ)
def live_select(part: int = Field(description=ID)) -> str:
    """Select a part in the designer so the user sees it highlighted with its properties. Changes nothing in the craft."""
    return live.select(part)


@mcp.tool(annotations=WRITE)
def live_edit_parts(edits: list[PartEdit] = Field(description="Changes, as for edit_parts.")) -> str:
    """Change settings of parts in the designer's craft right now (sizes, shapes, power, inputs…), like
    edit_parts, and reload the result into the designer. Changes the game's designer (undoable)."""
    return live.edit_parts_live([e.model_dump() for e in edits])


@mcp.tool(annotations=WRITE)
def live_load_craft(craft: str = Field(description="Any craft name the file tools accept, e.g. one made with copy_craft or save_as.")) -> str:
    """Load a craft into the designer right now, replacing what's open (the Load menu, without the menu).
    Changes the game's designer (undoable); the replaced craft is backed up first."""
    return live.load_craft(craft)


@mcp.tool(annotations=WRITE)
def live_undo() -> str:
    """Undo the designer's last step (same as Ctrl+Z in the designer)."""
    return live.undo()
