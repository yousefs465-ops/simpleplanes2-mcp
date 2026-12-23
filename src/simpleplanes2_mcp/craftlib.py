"""Read and edit SimplePlanes 2 craft files.

A craft is a plain XML file in the game's save folder. This module reads and
writes those files; it never starts the game. The one exception to "files only"
is the craft name 'live', which asks the SP2Link plugin in the running
game for the designer's craft (see live.py). Standard library only, so it can be
tested without the MCP server.
"""

from __future__ import annotations

import collections
import fnmatch
import os
import re
import shutil
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import paths

READ_ONLY_FOLDERS = ("Stock Craft", "Required Craft", "Autosave")
EDITOR_FILE = "__editor__.xml"
DESIGNER_ALIASES = ("designer", "__editor__", "current", "open")
LIVE_ALIASES = ("live", "live designer", "designer live", "designer (live)")
LIVE_LABEL = "live: designer right now"

# Attributes the game recalculates itself; hidden from comparisons by default.
COMPUTED_ATTRS = {"drag", "dragArea", "centerOfMass", "mass", "numColliders"}
# Part attributes that must never be changed through edits.
LOCKED_PART_ATTRS = {"id", "partType"}
# State elements that are bookkeeping rather than what a part "is".
SECONDARY_STATES = {
    "InputController.State", "Transparency.State", "FuelTank.State",
    "FloatingPart.State", "PartTargeting.State", "IKTarget.State",
    "CockpitSound.State", "CameraVantage.State", "Label.State",
}
ENGINE_STATES = {
    "JetEngine.State": ["afterburner", "size", "bypassRatio", "compressionRatio", "burnerTemp", "reverseThrust"],
    "JEngine.State": ["horsePower", "rpm", "cylinderRows", "engineConfiguration", "supercharger", "size"],
    "Turboshaft.State": ["horsePower", "rpm", "size"],
    "Engine.State": ["powerMultiplier", "throttleResponse"],
    "PropellerAssembly.State": ["bladeCount", "size", "maxPitch", "pitchControlType", "thrustScalar"],
    "HeliMainRotor.State": ["power", "maxRpm", "diameter", "propellerCount"],
    "HeliTailRotor.State": ["power", "diameter"],
}
WEAPON_STATES = {"Gun.State", "Cannon.State", "Missile.State", "ProceduralMissile.State", "Bomb.State", "RocketPod.State"}
GEAR_STATES = {"GearLeg.State", "JWheel.State", "JWheelAssembly.State", "Wheel.State",
               "RetractableLandingGear.State", "WingLandingGear.State", "ResizableWheel.State"}


class CraftError(Exception):
    """A problem worth showing to the user as-is."""


# --------------------------------------------------------------------------- paths

def data_dir() -> Path:
    return paths.data_dir()


def crafts_dir() -> Path:
    base = data_dir() / "Crafts"
    if not base.is_dir():
        raise CraftError(f"SimplePlanes 2's save folder wasn't found at {base}. Run the game once so it creates it. If your saves are somewhere else, run: simpleplanes2-mcp setup --data-dir "<folder>"")
    return base


def backup_dir() -> Path:
    return Path(os.environ.get("SP2_BACKUP_DIR") or paths.app_dir() / "backups").expanduser()


def _rel(path: Path) -> str:
    return path.relative_to(crafts_dir()).with_suffix("").as_posix()


def is_read_only(path: Path) -> bool:
    rel = path.relative_to(crafts_dir())
    return rel.parts[0] in READ_ONLY_FOLDERS or path.name == EDITOR_FILE


def _craft_files() -> list[Path]:
    return sorted(p for p in crafts_dir().rglob("*.xml") if p.is_file())


def _header_info(path: Path) -> dict:
    """Name and part count from the top of a file, without parsing all of it."""
    with open(path, "rb") as fh:
        head = fh.read(6000).decode("utf-8", "replace")
    name = re.search(r'<Aircraft\b[^>]*\bname="([^"]*)"', head)
    count = re.search(r'\bPartCount="(\d+)"', head)
    return {"name": _unescape(name.group(1)) if name else path.stem,
            "parts": int(count.group(1)) if count else None}


def _unescape(s: str) -> str:
    return s.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def resolve(name: str) -> Path:
    """Find a craft file by file name, folder/name, or the name shown in the game."""
    want = (name or "").strip()
    if not want:
        raise CraftError("Say which craft: its name, or 'designer' for the one open in the designer.")
    base = crafts_dir()
    if want.lower() in DESIGNER_ALIASES:
        path = base / EDITOR_FILE
        if not path.is_file():
            raise CraftError("Nothing is open in the designer yet (no __editor__.xml).")
        return path
    if want.lower().endswith(".xml"):
        want = want[:-4]
    files = _craft_files()
    low = want.lower()
    exact = [p for p in files if _rel(p).lower() == low and p.name != EDITOR_FILE]
    if len(exact) == 1:
        return exact[0]
    matches = [p for p in files if p.stem.lower() == low and p.name != EDITOR_FILE]
    if not matches:
        matches = [p for p in files if p.name != EDITOR_FILE and _header_info(p)["name"].lower() == low]
    if not matches:
        close = [p for p in files if low in p.stem.lower() and p.name != EDITOR_FILE][:8]
        hint = f" Close matches: {', '.join(_rel(p) for p in close)}." if close else ""
        raise CraftError(f"No craft called '{name}'.{hint}")
    own = [p for p in matches if not is_read_only(p)]
    if len(own) > 1:
        raise CraftError(f"'{name}' matches several of your crafts: {', '.join(_rel(p) for p in own)}. Use the folder/name form.")
    return own[0] if own else matches[0]


# --------------------------------------------------------------------------- load / save

@dataclass
class Craft:
    path: Path
    root: ET.Element
    bom: bool
    crlf: bool
    declaration: str
    label: str | None = None  # set for crafts that aren't files (the live designer)

    @property
    def rel(self) -> str:
        return self.label or _rel(self.path)

    @property
    def read_only(self) -> bool:
        return True if self.label else is_read_only(self.path)

    def parts(self) -> list[ET.Element]:
        holder = self.root.find("Assembly/Parts")
        return list(holder) if holder is not None else []


def load(path: Path) -> Craft:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if bom else raw
    first = body.split(b"\n", 1)[0].rstrip(b"\r").decode("utf-8", "replace")
    declaration = first if first.startswith("<?xml") else '<?xml version="1.0" encoding="utf-8"?>'
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise CraftError(f"{_rel(path)} isn't valid XML ({exc}).") from exc
    if root.tag != "Aircraft":
        raise CraftError(f"{_rel(path)} isn't a craft file (top element is <{root.tag}>).")
    return Craft(path, root, bom, b"\r\n" in body[:2000], declaration)


def is_live(name: str) -> bool:
    return name.strip().lower() in LIVE_ALIASES


def craft_from_xml(xml: str, label: str) -> Craft:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise CraftError(f"The game sent XML that doesn't parse ({exc}).") from exc
    if root.tag != "Aircraft":
        raise CraftError(f"The game sent <{root.tag}>, not a craft.")
    # Laid out like the game's own autosaves: BOM, LF line endings.
    return Craft(Path(label), root, True, False, '<?xml version="1.0" encoding="utf-8"?>', label)


def open_craft(name: str) -> Craft:
    """A craft by name; 'live' reads the designer's craft from the running game."""
    if is_live(name):
        from . import live  # noqa: PLC0415 (live.py imports this module)
        try:
            xml, _ = live.designer_xml()
        except live.LiveError as exc:
            raise CraftError(str(exc)) from None
        return craft_from_xml(xml, LIVE_LABEL)
    return load(resolve(name))


def serialize(craft: Craft) -> bytes:
    """Write the craft the way the game does: same header, line endings and escapes."""
    text = ET.tostring(craft.root, encoding="unicode")
    # .NET writes newline characters inside attributes as hex references.
    text = text.replace("&#10;", "&#xA;").replace("&#13;", "&#xD;").replace("&#09;", "&#x9;")
    text = craft.declaration + "\n" + text
    if craft.crlf:
        text = text.replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if craft.bom else b"") + text.encode("utf-8")


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")  # not .xml, so the game never lists it
    tmp.write_bytes(data)
    os.replace(tmp, path)


UNDO_MARK = "__before-undo"


def backup(path: Path, mark: str = "") -> Path:
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = folder / f"{path.stem}__{stamp}{mark}.xml"
    n = 1
    while dest.exists():
        dest = folder / f"{path.stem}__{stamp}-{n}{mark}.xml"
        n += 1
    shutil.copy2(path, dest)
    return dest


def _backup_order(path: Path) -> tuple[str, int]:
    """Sort key from a backup name: <craft>__YYYYmmdd-HHMMSS[-n].xml"""
    m = re.match(r"(\d{8}-\d{6})(?:-(\d+))?$", path.stem.rsplit("__", 1)[-1])
    return (m.group(1), int(m.group(2) or 0)) if m else ("", 0)


def safe_file_name(name: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip().strip(".")
    if not clean:
        raise CraftError("That craft name is empty after removing characters files can't use.")
    if clean.startswith("__"):
        raise CraftError("Names starting with __ are reserved by the game; pick another.")
    return clean


def _designer_name() -> str | None:
    path = crafts_dir() / EDITOR_FILE
    return _header_info(path)["name"] if path.is_file() else None


class Edit:
    """Open a craft for changes and save it safely.

    With save_as, the result goes to a new craft and the source is untouched.
    Without it, the craft is changed in place, after a backup, and only if it's
    one of the user's own crafts.
    """

    def __init__(self, craft: str, save_as: str | None = None):
        self.source = None if is_live(craft) else resolve(craft)
        self.craft = open_craft(craft) if self.source is None else load(self.source)
        self.notes: list[str] = []
        if save_as:
            self.dest = crafts_dir() / f"{safe_file_name(save_as)}.xml"
            if self.dest.exists():
                raise CraftError(f"A craft called '{save_as}' already exists. Edit it directly or pick another name.")
            self.craft.root.set("name", save_as)
            if self.craft.root.get("url"):
                self.craft.root.set("url", "")  # it's no longer the uploaded original
            self.new = True
        else:
            if self.craft.read_only:
                kind = ("the craft in the running game's designer" if self.source is None
                        else "the designer's working copy" if self.source.name == EDITOR_FILE else "a built-in craft")
                raise CraftError(f"'{self.craft.rel}' is {kind}, so I won't change it. "
                                 "Pass save_as to make your own copy with the change.")
            self.dest = self.source
            self.new = False

    def save(self) -> str:
        if self.new:
            _write(self.dest, serialize(self.craft))
            lines = [f"Saved as a new craft: '{self.craft.root.get('name')}' ({_rel(self.dest)})."]
        else:
            saved = backup(self.source)
            _write(self.dest, serialize(self.craft))
            lines = [f"Saved '{self.craft.rel}'. Backup of the previous version: {saved}"]
            if _designer_name() == self.craft.root.get("name"):
                lines.append("Note: this craft looks open in the designer. Reload it from the game's Load menu to see the "
                             "change, and don't save the in-game copy over it first, or the change is lost.")
        lines.append("In the game, open it from the Load menu to see the change.")
        return "\n".join(self.notes + lines)


# --------------------------------------------------------------------------- formatting helpers

def fmt_number(x: float) -> str:
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return format(x, ".7g").replace("e", "E")


def fmt_value(value, old: str | None = None) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
        return text.capitalize() if old in ("True", "False") else text
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return fmt_number(value)
    if isinstance(value, (list, tuple)):
        return ",".join(fmt_value(v) for v in value)
    if value is None:
        return ""
    return str(value)


def multiply_value(old: str, factor: float) -> str:
    try:
        nums = [float(x) for x in old.split(",")]
    except ValueError as exc:
        raise CraftError(f"Can't multiply '{old}': it isn't a number or list of numbers.") from exc
    return ",".join(fmt_number(n * factor) for n in nums)


def short(text: str | None, limit: int) -> str:
    text = (text or "").replace("\r", "").replace("\n", " ⏎ ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def part_label(part: ET.Element) -> str:
    name = part.get("name")
    return f"{part.get('id')} {part.get('partType')}" + (f' "{name}"' if name else "")


def main_state(part: ET.Element) -> ET.Element | None:
    for child in part:
        if child.tag.endswith(".State") and child.tag not in SECONDARY_STATES:
            return child
    return None


def attr_summary(el: ET.Element, keys: list[str] | None = None, limit: int = 8) -> str:
    items = [(k, el.get(k)) for k in keys if el.get(k) is not None] if keys else list(el.attrib.items())[:limit]
    return " ".join(f"{k}={short(v, 40)}" for k, v in items)


# --------------------------------------------------------------------------- read tools

def game_status() -> str:
    lines = []
    base = data_dir()
    lines.append(f"Save folder: {base} ({'found' if base.is_dir() else 'missing'})")
    try:
        files = _craft_files()
        own = [p for p in files if not is_read_only(p)]
        lines.append(f"Crafts: {len(own)} of yours, {len(files) - len(own)} built-in, autosave or designer files.")
        designer = crafts_dir() / EDITOR_FILE
        if designer.is_file():
            info = _header_info(designer)
            when = time.strftime("%d %b %H:%M", time.localtime(designer.stat().st_mtime))
            version = re.search(r'clientVersion="([^"]+)"', designer.read_text("utf-8", "replace")[:3000])
            lines.append(f"Open in the designer: '{info['name']}' (game autosaved it {when}).")
            if version:
                lines.append(f"Game version that wrote it: {version.group(1)}")
    except CraftError as exc:
        lines.append(str(exc))
    running = paths.game_running()
    lines.append("Couldn't tell whether the game is running." if running is None
                 else "The game is running." if running else "The game isn't running.")
    from . import live  # noqa: PLC0415 (live.py imports this module)
    lines.append(live.status_line())
    lines.append(f"Backups of changed crafts: {backup_dir()}")
    return "\n".join(lines)


def list_crafts(include_stock: bool = False) -> str:
    files = _craft_files()
    groups: dict[str, list[str]] = collections.OrderedDict(
        [("Your crafts", []), ("Open in the designer", []), ("Autosave", []), ("Stock Craft", []), ("Required Craft", [])])
    for p in files:
        info = _header_info(p)
        when = time.strftime("%d %b %H:%M", time.localtime(p.stat().st_mtime))
        parts = f"{info['parts']} parts" if info["parts"] is not None else "? parts"
        line = f"- {_rel(p)}" + (f" (name: {info['name']})" if info["name"] != p.stem else "") + f", {parts}, saved {when}"
        if p.name == EDITOR_FILE:
            groups["Open in the designer"].append(f"- designer: '{info['name']}', {parts}, saved {when}")
        elif is_read_only(p):
            folder = p.relative_to(crafts_dir()).parts[0]
            groups[folder].append(p.stem if folder != "Autosave" else line)
        else:
            groups["Your crafts"].append(line)
    out = []
    for title, items in groups.items():
        if title in ("Stock Craft", "Required Craft"):
            if include_stock and items:
                out.append(f"{title} ({len(items)}, read-only; copy one to change it): " + ", ".join(items))
            continue
        out.append(f"{title}:")
        out.extend(items or ["- (none)"])
    if not include_stock:
        out.append(f"Plus {len(groups['Stock Craft'])} stock crafts (pass include_stock to list them).")
    return "\n".join(out)


def describe_craft(name: str) -> str:
    return describe_loaded(open_craft(name))


def describe_loaded(craft: Craft) -> str:
    r = craft.root
    parts = craft.parts()
    out = [f"Craft '{r.get('name')}' ({craft.rel}){' (read-only)' if craft.read_only else ''}"]
    if r.get("tags"):
        out.append(f"Tags: {r.get('tags')}")
    spec = r.find("Specifications")
    if spec is not None:
        keys = ["PartCount", "WingSpan", "Length", "Height", "EmptyWeight", "LoadedWeight", "WingArea", "WingLoading",
                "PowerOutput", "HorsePower", "PowerToWeightRatio", "FuelAmount", "Drag", "PerformanceCost"]
        vals = []
        for k in keys:
            v = spec.get(k)
            if v not in (None, "0", "INF"):
                try:
                    v = fmt_number(round(float(v), 2))
                except ValueError:
                    pass
                vals.append(f"{k}={v}")
        if vals:
            out.append("Specs as the game last saved them (metres, kg): " + ", ".join(vals))
    text = r.findtext("Instructions")
    if text and text.strip():
        out.append("Description: " + short(text.strip(), 600))

    types = collections.Counter(p.get("partType") for p in parts)
    out.append(f"\nParts ({len(parts)}): " + ", ".join(f"{t}×{n}" for t, n in types.most_common(25))
               + (" …" if len(types) > 25 else ""))
    bodies = r.findall("Assembly/Bodies/Body")
    if len(bodies) > 1:
        out.append(f"Separate pieces (bodies): {len(bodies)}")

    def section(title: str, rows: list[str], limit: int = 30):
        if rows:
            out.append(f"\n{title} ({len(rows)}):")
            out.extend(rows[:limit])
            if len(rows) > limit:
                out.append(f"  … {len(rows) - limit} more (use list_parts)")

    engines, weapons, gear, inputs, groups = [], [], [], collections.defaultdict(list), collections.defaultdict(list)
    for p in parts:
        ic = p.find("InputController.State")
        for st in p:
            if st.tag in ENGINE_STATES:
                extra = f" | input={short(ic.get('input'), 60)}" if ic is not None else ""
                sym = f" sym={p.get('symmetryId')}" if p.get("symmetryId") else ""
                engines.append(f"  {part_label(p)}{sym}: {attr_summary(st, ENGINE_STATES[st.tag])}{extra}")
            elif st.tag in WEAPON_STATES:
                weapons.append(f"  {part_label(p)}: {attr_summary(st, limit=5)}")
            elif st.tag in GEAR_STATES:
                gear.append(f"  {part_label(p)}")
            ag = st.get("activationGroup")
            if ag not in (None, "0", ""):
                groups[ag].append(p.get("id"))
        if ic is not None and ic.get("input") not in (None, "", "Disabled", "None", "0"):
            inputs[ic.get("input")].append(p.get("id"))
    section("Engines and propellers", engines)
    section("Weapons", weapons, 15)
    section("Landing gear and wheels", gear, 12)
    if inputs:
        rows = [f"  {short(expr, 90)} → parts {', '.join(ids[:12])}{' …' if len(ids) > 12 else ''}"
                for expr, ids in sorted(inputs.items(), key=lambda kv: -len(kv[1]))]
        section("Controls (input → parts)", rows, 35)
    if groups:
        rows = [f"  AG{ag}: parts {', '.join(ids[:15])}{' …' if len(ids) > 15 else ''}"
                for ag, ids in sorted(groups.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 99)]
        section("Activation groups", rows)
    setters = r.findall("Variables/Setter")
    section("Funky Trees variables", [f"  {s.get('variable')} = {short(s.get('function'), 140)}" for s in setters], 40)

    usage = collections.Counter()
    for p in parts:
        for idx in (p.get("materials") or "").split(","):
            if idx.strip().isdigit():
                usage[int(idx)] += 1
    mats = r.findall("Theme/Material")
    rows = []
    for i, m in enumerate(mats):
        if usage[i] == 0 or m.get("hidden") == "true":
            continue
        look = m.get("color") or (f"texture {m.get('texture')} with colours "
                                  + ", ".join(c.get("c") or "?" for c in m.findall("Color")))
        rows.append(f"  #{i}: {look} smoothness={m.get('s')} metallic={m.get('m')}"
                    + (f' "{m.get("name")}"' if m.get("name") else "") + f" (used by {usage[i]} parts)")
    section("Paint colours in use", rows, 30)
    return "\n".join(out)


def list_parts(name: str, part_type: str | None = None, name_contains: str | None = None, limit: int = 150) -> str:
    craft = open_craft(name)
    rows = []
    for p in _select(craft, None, part_type, name_contains, require_filter=False):
        bits = [part_label(p)]
        if p.get("symmetryId"):
            bits.append(f"sym={p.get('symmetryId')}")
        ic = p.find("InputController.State")
        if ic is not None:
            ag = ic.get("activationGroup")
            bits.append(f"input={short(ic.get('input'), 50)}" + (f" AG{ag}" if ag not in (None, "0") else ""))
        st = main_state(p)
        if st is not None:
            bits.append(f"{st.tag}: {attr_summary(st, limit=7)}")
        rows.append("  " + short(" | ".join(bits), 260))
    if not rows:
        return "No parts match."
    head = f"{len(rows)} part(s) in '{craft.root.get('name')}'"
    if len(rows) > limit:
        rows = rows[:limit] + [f"  … {len(rows) - limit} more; narrow it with part_type or name_contains."]
    return head + ":\n" + "\n".join(rows)


def get_part(name: str, part_id: int) -> str:
    return get_part_loaded(open_craft(name), part_id)


def get_part_loaded(craft: Craft, part_id: int) -> str:
    part = next((p for p in craft.parts() if p.get("id") == str(part_id)), None)
    if part is None:
        raise CraftError(f"No part {part_id} in '{craft.root.get('name')}'.")
    xml = ET.tostring(part, encoding="unicode").strip()
    if len(xml) > 20000:
        xml = xml[:20000] + "\n… (cut; use query_craft for the rest)"
    by_id = {p.get("id"): p for p in craft.parts()}
    links = []
    for c in craft.root.findall("Assembly/Connections/Connection"):
        a, b = c.get("partA"), c.get("partB")
        if str(part_id) in (a, b):
            other = b if a == str(part_id) else a
            mine, theirs = ("attachPointsA", "attachPointsB") if a == str(part_id) else ("attachPointsB", "attachPointsA")
            label = part_label(by_id[other]) if other in by_id else other
            links.append(f"  → {label} (my attach point {c.get(mine)}, theirs {c.get(theirs)})")
    return f"{xml}\n\nConnected to:\n" + ("\n".join(links) if links else "  (nothing)")


def query_craft(name: str, xpath: str, limit: int = 20) -> str:
    craft = open_craft(name)
    try:
        found = craft.root.findall(xpath)
    except (SyntaxError, KeyError) as exc:
        raise CraftError(f"Bad path '{xpath}': {exc}. Paths are relative to <Aircraft>, e.g. "
                         "\"Assembly/Parts/Part[@partType='JWing-1']\" or \".//InputController.State\".") from exc
    if not found:
        return "Nothing matches."
    out, total = [f"{len(found)} match(es)"], 0
    for el in found[:limit]:
        text = ET.tostring(el, encoding="unicode").strip()
        text = text if len(text) <= 3000 else text[:3000] + " …(cut)"
        total += len(text)
        if total > 40000:
            out.append("… (stopping here; ask for fewer)")
            break
        out.append(text)
    if len(found) > limit:
        out.append(f"… {len(found) - limit} more not shown")
    return "\n\n".join(out)


_catalog: list[dict] | None = None


def part_catalog(search: str | None = None) -> str:
    global _catalog
    if _catalog is None:
        path = data_dir() / "DesignerParts.xml"
        if not path.is_file():
            raise CraftError("DesignerParts.xml wasn't found in the save folder.")
        root = ET.fromstring(path.read_bytes())
        _catalog = []
        for dp in root.iter("DesignerPart"):
            types = sorted({p.get("partType") for p in dp.iter("Part") if p.get("partType")})
            _catalog.append({"name": dp.get("name"), "category": dp.get("category") or "Other",
                             "description": dp.get("description") or "", "types": types})
    items = _catalog
    if search:
        s = search.lower()
        items = [i for i in items if s in i["name"].lower() or s in i["category"].lower()
                 or s in i["description"].lower() or any(s in t.lower() for t in i["types"])]
        return "\n".join(f"- {i['name']} [{i['category']}] partType={','.join(i['types'])}: {short(i['description'], 160)}"
                         for i in items) or "No designer parts match."
    by_cat = collections.defaultdict(list)
    for i in items:
        by_cat[i["category"]].append(f"{i['name']} ({','.join(i['types'])})")
    return "\n".join(f"{cat}: " + "; ".join(names) for cat, names in by_cat.items())


# --------------------------------------------------------------------------- edits

def _select(craft: Craft, part_ids, part_type, name_contains, require_filter=True) -> list[ET.Element]:
    if require_filter and not (part_ids or part_type or name_contains):
        raise CraftError("Each edit needs part_ids, part_type or name_contains to say which parts to change.")
    ids = {str(i) for i in part_ids} if part_ids else None
    out = []
    for p in craft.parts():
        if ids is not None and p.get("id") not in ids:
            continue
        if part_type and not fnmatch.fnmatchcase((p.get("partType") or "").lower(), part_type.lower()):
            continue
        if name_contains and name_contains.lower() not in (p.get("name") or "").lower():
            continue
        out.append(p)
    if ids:
        missing = ids - {p.get("id") for p in craft.parts()}
        if missing:
            raise CraftError(f"No part(s) {', '.join(sorted(missing, key=int))} in '{craft.root.get('name')}'.")
    if require_filter and not out:
        raise CraftError("No parts match that edit's filters.")
    return out


def _with_mirrors(craft: Craft, parts: list[ET.Element]) -> list[ET.Element]:
    """Add the mirror-image twins (same symmetryId) of the given parts."""
    sym = {p.get("symmetryId") for p in parts if p.get("symmetryId")}
    chosen = {id(p) for p in parts}
    extra = [p for p in craft.parts() if p.get("symmetryId") in sym and id(p) not in chosen]
    return parts + extra


def _targets(part: ET.Element, element: str | None) -> list[ET.Element]:
    if element in (None, "", ".", "Part"):
        return [part]
    path = element.strip().strip("/")
    first, _, rest = path.partition("/")
    tag = first.split("[")[0]
    if part.find(first) is None and "." not in tag and part.find(f"{tag}.State") is not None:
        path = f"{tag}.State{first[len(tag):]}" + (f"/{rest}" if rest else "")
    try:
        found = part.findall(path)
    except (SyntaxError, KeyError) as exc:
        raise CraftError(f"Bad element path '{element}': {exc}") from exc
    if not found:
        have = ", ".join(c.tag for c in part) or "nothing"
        raise CraftError(f"Part {part_label(part)} has no '{element}'. It has: {have}.")
    return found


def edit_parts(craft: str, edits: list[dict], save_as: str | None = None) -> str:
    session = Edit(craft, save_as)
    report = apply_part_edits(session.craft, edits)
    head = f"{len(report)} change(s):"
    if len(report) > 80:
        report = report[:80] + [f"… and {len(report) - 80} more"]
    return "\n".join([head, *report, "", session.save()])


def apply_part_edits(craft: Craft, edits: list[dict]) -> list[str]:
    """Apply edit_parts-style edits to a loaded craft in memory; returns one line per change."""
    report = []
    for n, edit in enumerate(edits, 1):
        sets = edit.get("set") or {}
        mults = edit.get("multiply") or {}
        if not sets and not mults:
            raise CraftError(f"Edit {n} has nothing to change (give set or multiply).")
        allow_new = bool(edit.get("allow_new_attributes"))
        parts = _select(craft, edit.get("part_ids"), edit.get("part_type"), edit.get("name_contains"))
        if edit.get("include_mirrored"):
            parts = _with_mirrors(craft, parts)
        changes = [(a, v, False) for a, v in sets.items()] + [(a, f, True) for a, f in mults.items()]
        for part in parts:
            for el in _targets(part, edit.get("element")):
                where = f"part {part_label(part)}" + ("" if el is part else f" {el.tag}")
                for attr, value, is_factor in changes:
                    if el is part and attr in LOCKED_PART_ATTRS:
                        raise CraftError(f"'{attr}' can't be changed: the game relies on it to identify the part.")
                    old = el.get(attr)
                    if old is None and not allow_new:
                        raise CraftError(f"{where} has no '{attr}' setting. It has: {', '.join(el.attrib) or 'none'}. "
                                         "Set allow_new_attributes if you're sure the game reads it.")
                    if is_factor:
                        if old is None:
                            raise CraftError(f"Can't multiply '{attr}' on {where}: it isn't set.")
                        new = multiply_value(old, float(value))
                    else:
                        new = fmt_value(value, old)
                    el.set(attr, new)
                    note = "" if old is not None else " (new setting)"
                    report.append(f"- {where}: {attr} {short(old, 70) if old is not None else '∅'} → {short(new, 70)}{note}")
    if not report:
        raise CraftError("Nothing changed.")
    return report


def set_variables(craft: str, set: dict[str, str] | None = None, remove: list[str] | None = None,
                  save_as: str | None = None) -> str:
    session = Edit(craft, save_as)
    root = session.craft.root
    holder = root.find("Variables")
    if holder is None:
        holder = ET.Element("Variables")
        spec_index = next((i for i, c in enumerate(root) if c.tag == "Specifications"), -1)
        holder.tail = root[spec_index].tail if spec_index >= 0 else "\n  "
        root.insert(spec_index + 1, holder)
    existing = {s.get("variable"): s for s in holder.findall("Setter")}
    report = []
    for var in remove or []:
        if var not in existing:
            raise CraftError(f"There's no variable '{var}' to remove. Existing: {', '.join(existing) or 'none'}.")
        holder.remove(existing.pop(var))
        report.append(f"- removed {var}")
    for var, expr in (set or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
            raise CraftError(f"'{var}' isn't a usable variable name (letters, digits and _ only, not starting with a digit).")
        if var in existing:
            report.append(f"- {var}: {short(existing[var].get('function'), 80)} → {short(expr, 80)}")
            existing[var].set("function", expr)
        else:
            ET.SubElement(holder, "Setter", {"variable": var, "function": expr, "priority": "0"})
            report.append(f"- added {var} = {short(expr, 120)}")
    if not report:
        raise CraftError("Nothing to change: give set and/or remove.")
    ET.indent(holder, space="  ", level=1)
    return "\n".join(["Funky Trees variables:", *report, "", session.save()])


def _norm_color(value: str) -> str:
    c = value.strip().lstrip("#").upper()
    if not re.fullmatch(r"[0-9A-F]{6}([0-9A-F]{2})?", c):
        raise CraftError(f"'{value}' isn't a colour. Use hex like FF0000 or #1E90FF.")
    return c if len(c) == 8 else c + "FF"


def edit_colors(craft: str, changes: list[dict], save_as: str | None = None) -> str:
    session = Edit(craft, save_as)
    root = session.craft.root
    mats = root.findall("Theme/Material")
    if not mats:
        raise CraftError("This craft has no paint palette (no <Theme>).")
    report = []
    for ch in changes:
        idx = ch.get("index")
        if not isinstance(idx, int) or not 0 <= idx < len(mats):
            raise CraftError(f"Colour index {idx!r} doesn't exist; this craft has 0–{len(mats) - 1}.")
        m = mats[idx]
        tex_colors = m.findall("Color")
        if ch.get("color") is not None:
            new = _norm_color(ch["color"])
            if m.get("color") is not None:
                report.append(f"- #{idx} colour {m.get('color')} → {new}")
                m.set("color", new)
            elif tex_colors:
                report.append(f"- #{idx} ({m.get('texture')}) main colour {tex_colors[0].get('c')} → {new}")
                tex_colors[0].set("c", new)
            else:
                raise CraftError(f"Colour #{idx} has no colour to change.")
        if ch.get("texture_colors") is not None:
            wanted = ch["texture_colors"]
            if not tex_colors:
                raise CraftError(f"Colour #{idx} is a plain colour, not a texture; use color instead.")
            if len(wanted) > len(tex_colors):
                raise CraftError(f"Texture #{idx} has only {len(tex_colors)} colours.")
            for i, value in enumerate(wanted):
                if value is None:
                    continue
                new = _norm_color(value)
                report.append(f"- #{idx} ({m.get('texture')}) colour {i + 1}: {tex_colors[i].get('c')} → {new}")
                tex_colors[i].set("c", new)
        for key, attr in (("smoothness", "s"), ("metallic", "m")):
            if ch.get(key) is not None:
                val = float(ch[key])
                if not 0 <= val <= 1:
                    raise CraftError(f"{key} must be between 0 and 1.")
                report.append(f"- #{idx} {key} {m.get(attr)} → {fmt_number(val)}")
                m.set(attr, fmt_number(val))
        if ch.get("name") is not None:
            report.append(f"- #{idx} name {m.get('name')} → {ch['name']}")
            m.set("name", ch["name"])
    if not report:
        raise CraftError("No colour changes given.")
    if root.get("theme") != "Custom":
        root.set("theme", "Custom")
        report.append("- switched the craft to its custom palette so the colours apply")
    return "\n".join(["Paint:", *report, "", session.save()])


def _apply_info(root: ET.Element, tags: str | None, description: str | None) -> list[str]:
    report = []
    if tags is not None:
        report.append(f"- tags: {root.get('tags') or '∅'} → {tags}")
        root.set("tags", tags)
    if description is not None:
        el = root.find("Instructions")
        if el is None:
            el = ET.SubElement(root, "Instructions")
            el.tail = "\n"
            prev = root[-2] if len(root) > 1 else None
            if prev is not None:
                prev.tail = "\n  "
        el.text = description
        report.append("- description updated")
    return report


def set_craft_info(craft: str, tags: str | None = None, description: str | None = None,
                   save_as: str | None = None) -> str:
    session = Edit(craft, save_as)
    report = _apply_info(session.craft.root, tags, description)
    if not report and not save_as:
        raise CraftError("Nothing to change: give tags or description (or save_as to just copy).")
    return "\n".join(["Craft info:", *report, "", session.save()])


def copy_craft(source: str, new_name: str, description: str | None = None) -> str:
    session = Edit(source, save_as=new_name)
    _apply_info(session.craft.root, None, description)
    return f"Copied '{session.craft.rel}'.\n" + session.save()


def undo_last_change(craft: str) -> str:
    path = resolve(craft)
    if is_read_only(path):
        raise CraftError("That's a built-in craft; I never change those, so there's nothing to undo.")
    backups = sorted((p for p in backup_dir().glob(f"{glob_escape(path.stem)}__*.xml")
                      if not p.stem.endswith(UNDO_MARK)), key=_backup_order)
    if not backups:
        raise CraftError(f"No earlier versions of '{_rel(path)}' left to go back to in {backup_dir()}.")
    latest = backups[-1]
    data = latest.read_bytes()
    try:
        ET.fromstring(data[3:] if data.startswith(b"\xef\xbb\xbf") else data)
    except ET.ParseError as exc:
        raise CraftError(f"The latest backup {latest} is damaged ({exc}).") from exc
    current = backup(path, UNDO_MARK)
    _write(path, data)
    latest.unlink()
    return (f"Restored '{_rel(path)}' from {latest.name}. "
            f"The version I replaced is kept as {current.name} in case you want it back.\n"
            "In the game, open it from the Load menu to see it.")


def glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


# --------------------------------------------------------------------------- compare

def _flatten(el: ET.Element, include_computed: bool) -> dict[str, str]:
    out: dict[str, str] = {}

    def walk(node: ET.Element, path: str):
        for k, v in node.attrib.items():
            if include_computed or k not in COMPUTED_ATTRS:
                out[f"{path}@{k}" if path else f"@{k}"] = v
        if len(node) == 0 and node.text and node.text.strip():
            out[f"{path}#text"] = node.text.strip()
        counts = collections.Counter(c.tag for c in node)
        seen = collections.Counter()
        for c in node:
            seen[c.tag] += 1
            tag = c.tag if counts[c.tag] == 1 else f"{c.tag}[{seen[c.tag]}]"
            walk(c, f"{path}/{tag}" if path else tag)

    walk(el, "")
    return out


NOISE = 1e-3  # numbers closer than this are the same value written twice (e.g. rotations re-derived from quaternions)


def same_value(a: str | None, b: str | None) -> bool:
    """Equal, or the same numbers apart from float noise. Order matters, so lists in another order differ."""
    if a == b:
        return True
    if a is None or b is None:
        return False
    try:
        xs, ys = [float(x) for x in a.split(",")], [float(y) for y in b.split(",")]
    except ValueError:
        return False
    return len(xs) == len(ys) and all(abs(x - y) <= NOISE for x, y in zip(xs, ys))


def compare_crafts(a: str, b: str, include_computed: bool = False, limit: int = 120) -> str:
    ca, cb = open_craft(a), open_craft(b)
    out = [f"Comparing '{ca.rel}' (A) with '{cb.rel}' (B):"]
    pa = {p.get("id"): p for p in ca.parts()}
    pb = {p.get("id"): p for p in cb.parts()}
    removed = [part_label(pa[i]) for i in pa if i not in pb]
    added = [part_label(pb[i]) for i in pb if i not in pa]
    if removed:
        out.append(f"Only in A ({len(removed)}): " + "; ".join(removed[:40]))
    if added:
        out.append(f"Only in B ({len(added)}): " + "; ".join(added[:40]))
    rows = []
    for i in pa:
        if i in pb:
            fa, fb = _flatten(pa[i], include_computed), _flatten(pb[i], include_computed)
            for k in sorted(set(fa) | set(fb)):
                if not same_value(fa.get(k), fb.get(k)):
                    rows.append(f"  part {part_label(pb[i])} {k}: {short(fa.get(k, '∅'), 60)} → {short(fb.get(k, '∅'), 60)}")
    va = {s.get("variable"): s.get("function") for s in ca.root.findall("Variables/Setter")}
    vb = {s.get("variable"): s.get("function") for s in cb.root.findall("Variables/Setter")}
    for k in sorted(set(va) | set(vb)):
        if va.get(k) != vb.get(k):
            rows.append(f"  variable {k}: {short(va.get(k, '∅'), 60)} → {short(vb.get(k, '∅'), 60)}")
    ma, mb = ca.root.findall("Theme/Material"), cb.root.findall("Theme/Material")
    for i in range(max(len(ma), len(mb))):
        fa = _flatten(ma[i], True) if i < len(ma) else {}
        fb = _flatten(mb[i], True) if i < len(mb) else {}
        for k in sorted(set(fa) | set(fb)):
            if not same_value(fa.get(k), fb.get(k)):
                rows.append(f"  paint #{i} {k.lstrip('@') or 'slot'}: {short(fa.get(k, '∅'), 40)} → {short(fb.get(k, '∅'), 40)}")
    for title, xa, xb in (("Connections", ca.root.find("Assembly/Connections"), cb.root.find("Assembly/Connections")),):
        fa = _flatten(xa, True) if xa is not None else {}
        fb = _flatten(xb, True) if xb is not None else {}
        for k in sorted(set(fa) | set(fb)):
            if fa.get(k) != fb.get(k):
                rows.append(f"  {title} {k}: {short(fa.get(k, '∅'), 60)} → {short(fb.get(k, '∅'), 60)}")
    for attr in ("name", "tags", "theme"):
        if ca.root.get(attr) != cb.root.get(attr):
            rows.append(f"  craft {attr}: {ca.root.get(attr)} → {cb.root.get(attr)}")
    if (ca.root.findtext("Instructions") or "").strip() != (cb.root.findtext("Instructions") or "").strip():
        rows.append("  description differs")
    if not rows and not added and not removed:
        out.append("No differences" + ("" if include_computed else " (ignoring values the game recalculates)") + ".")
    else:
        out.append(f"Changed values ({len(rows)}):")
        out.extend(rows[:limit])
        if len(rows) > limit:
            out.append(f"  … {len(rows) - limit} more")
    return "\n".join(out)
