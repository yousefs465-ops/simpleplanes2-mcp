"""Talk to SP2Link, the designer and telemetry plugin inside the running game.

The plugin writes BepInEx/SP2Link/connection.json next to the game (port and secret token) when the
game starts with the BepInEx launch option, and deletes it when the game quits. Designer changes require a successful
backup and go through the plugin's single-player checks. Standard library only.
"""

from __future__ import annotations

import base64
import time
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import paths

# Short names for the usual starting points of a path.
ROOTS = {
    "aircraft": "Assets.Scripts.Flight.FlightSceneScript::Instance.LocalPlayer.Aircraft",
    "player": "Assets.Scripts.Flight.FlightSceneScript::Instance.LocalPlayer",
    "flight": "Assets.Scripts.Flight.FlightSceneScript::Instance",
    "designer": "Assets.Scripts.Design.Designer::Instance",
    "gamestate": "Assets.Scripts.GameState::Instance",
}

NOT_RUNNING = ("The live link isn't available: the game isn't running with it. Start SimplePlanes 2 from Steam "
               "and wait for the main menu, then try again. If the live link was never set up, run "
               "`simpleplanes2-mcp setup` in a terminal first.")


class LiveError(Exception):
    """A problem worth showing to the user as-is."""


def game_dir() -> Path:
    return paths.game_dir()


def connection_file() -> Path:
    return game_dir() / "BepInEx" / "SP2Link" / "connection.json"


def _connection() -> dict:
    path = connection_file()
    if not path.is_file():
        raise LiveError(NOT_RUNNING)
    try:
        info = json.loads(path.read_text("utf-8"))
        port, token, pid = int(info["port"]), str(info["token"]), int(info["pid"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LiveError(f"The live link's connection file is unreadable ({exc}). Restart the game.") from exc
    if paths.MAC:  # on Windows os.kill isn't a harmless check, and under Proton the id is Wine's own
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            raise LiveError(NOT_RUNNING + " (The details left behind are from a game that has closed.)") from None
        except PermissionError:
            pass  # the process exists
    return {"port": port, "token": token, "pid": pid, "plugin": info.get("plugin")}


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send this through a proxy


def request(route: str, body: dict | None = None, timeout: float = 15.0) -> dict:
    info = _connection()
    req = urllib.request.Request(
        f"http://127.0.0.1:{info['port']}/{route}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        method="GET" if body is None else "POST",
        headers={"Authorization": f"Bearer {info['token']}", "Content-Type": "application/json"},
    )
    try:
        with _opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read().decode("utf-8")).get("error")
        except (ValueError, AttributeError, OSError):
            message = None
        raise LiveError(message or f"The live link answered with error {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise LiveError(f"Couldn't reach the live link ({reason}). If the game is still starting, wait for the "
                        "main menu and try again.") from None


def expand(path: str) -> str:
    path = path.strip()
    if "::" in path or path.startswith("find:"):
        return path
    m = re.match(r"^([A-Za-z]+)((?:[.\[].*)?)$", path)
    if m and m.group(1).lower() in ROOTS:
        return ROOTS[m.group(1).lower()] + m.group(2)
    return path


def read(paths: list[str], depth: int = 0, limit: int = 50) -> list[dict]:
    """Values for paths, in order: each {'path', 'value'} or {'path', 'error'} (paths as given)."""
    full = [expand(p) for p in paths]
    values = request("read", {"paths": full, "depth": depth, "limit": limit})["values"]
    for given, item in zip(paths, values):
        item["path"] = given
    return values


# --------------------------------------------------------------------------- status

def _screen(state: dict) -> str:
    # In Terrain both singletons can survive a switch back to flight.
    if state.get("designer"):
        if not state.get("flightScene"):
            return "the designer"
        try:
            active = _in_flight_designer_active()
        except LiveError:
            active = None
        if active is True:
            return "the designer"
        if active is not False:
            return "flight scene (designer activity unknown)"
    if state.get("flightScene"):
        return "flying (or on the ground in the flight scene)"
    scene = state.get("activeScene") or "?"
    return {"MainMenu": "the main menu", "Startup": "starting up"}.get(scene, f"scene '{scene}'")


def status() -> dict:
    return request("status", timeout=5.0)


def status_text() -> str:
    s = status()
    st = s.get("state", {})
    age = s.get("secondsSinceLastFrame") or 0
    gs = st.get("gameState") or {}
    lines = [
        f"Live link connected: SP2Link {st.get('plugin')}, Unity {st.get('unity')}.",
        f"Screen: {_screen(st)} (Unity scenes loaded: {', '.join(st.get('loadedScenes') or []) or 'none'}).",
        f"Game window in front: {'yes' if st.get('focused') else 'no'}. "
        f"Keeps running when not in front: {'yes' if st.get('runInBackground') else 'no'}.",
    ]
    if gs.get("IsPaused") is True:
        lines.append("The game is paused.")
    if gs.get("CurrentMapName"):
        lines.append(f"Map: {gs['CurrentMapName']}" + (f", level: {gs['CurrentLevelName']}" if gs.get("CurrentLevelName") else ""))
    if age > 2:
        lines.append(f"The game hasn't drawn a frame for {age:.0f} s: it's probably paused in the background or "
                     "loading, so live reads will wait and may time out.")
    return "\n".join(lines)


def status_line() -> str:
    """One line for game_status; never raises."""
    try:
        st = status().get("state", {})
        return f"Live link: connected (SP2Link {st.get('plugin')}); screen: {_screen(st)}."
    except LiveError as exc:
        text = str(exc)
        return "Live link: not connected" + ("" if text.startswith("The live link isn't available") else f" ({text})")


# --------------------------------------------------------------------------- flight

FLIGHT_FIELDS = {
    "name": "Aircraft.Name",
    "airspeed": "AirSpeed", "ias": "IAS", "tas": "TAS", "gs": "GS",
    "altitude": "Altitude", "agl": "AltitudeAgl",
    "vs": "InstrumentData.VerticalSpeed",
    "heading": "Heading", "pitch": "PitchAngle", "roll": "RollAngle",
    "aoa": "AngleOfAttack", "slip": "AngleOfSlip", "g": "GForce",
    "throttle": "Controls.Throttle", "in_pitch": "Controls.Pitch", "in_roll": "Controls.Roll",
    "in_yaw": "Controls.Yaw", "brake": "Controls.Brake", "flaps": "Controls.Flaps", "trim": "Controls.Trim",
    "vtol": "Controls.Vtol", "gear_down": "Controls.LandingGearDown", "parking_brake": "Controls.ParkingBrake",
    **{f"ag{i}": f"Controls.Activate{i}" for i in range(1, 9)},
    "fuel": "Fuel", "fuel_capacity": "FuelCapacity", "fuel_fraction": "FuelProportion",
    "mass": "CurrentMass", "damage": "Damage", "critical": "CriticallyDamaged",
    "lat": "Latitude", "lon": "Longitude", "rpm": "Rpm1", "weapon": "SelectedWeaponName",
    "target_locked": "TargetLocked",
}


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _fmt(v, digits: int = 1, unit: str = "") -> str:
    n = _num(v)
    if n is None:
        return "?"
    return f"{n:,.{digits}f}{unit}"


def flight() -> dict:
    """Raw flight values by short name, plus 'errors' for any that couldn't be read."""
    keys = list(FLIGHT_FIELDS)
    values = read(["aircraft"] + [f"aircraft.{FLIGHT_FIELDS[k]}" for k in keys])
    head = values[0]
    if "error" in head or head.get("value") is None:
        st = status().get("state", {})
        if not st.get("flightScene"):
            raise LiveError(f"Not flying right now: the game is on {_screen(st)}.")
        raise LiveError("In the flight scene, but you're not in an aircraft (walking, or the craft is still loading).")
    out, errors = {}, {}
    for k, item in zip(keys, values[1:]):
        if "error" in item:
            errors[k] = item["error"]
        elif isinstance(item.get("value"), dict) and "_error" in item["value"]:
            errors[k] = item["value"]["_error"]
        else:
            out[k] = item.get("value")
    out["errors"] = errors
    return out


def flight_text() -> str:
    f = flight()
    kn, kmh, ft = 1.943844, 3.6, 3.28084
    lines = [f"Flying '{f.get('name') or '?'}'. Units as the game reports them (speeds m/s, heights m)."]
    spd = _num(f.get("airspeed"))
    lines.append(f"Airspeed: {_fmt(spd)} m/s"
                 + (f" ({spd * kn:,.0f} kn, {spd * kmh:,.0f} km/h)" if spd is not None else "")
                 + f"; indicated {_fmt(f.get('ias'))}, true {_fmt(f.get('tas'))}, ground {_fmt(f.get('gs'))} m/s")
    alt, agl = _num(f.get("altitude")), _num(f.get("agl"))
    lines.append(f"Altitude: {_fmt(alt, 0)} m" + (f" ({alt * ft:,.0f} ft)" if alt is not None else "")
                 + f"; above ground {_fmt(agl, 0)} m" + (f" ({agl * ft:,.0f} ft)" if agl is not None else "")
                 + f"; vertical speed {_fmt(f.get('vs'))} m/s")
    hdg = _num(f.get("heading"))  # the game uses -180..180; the HUD shows 0..360
    lines.append(f"Heading {_fmt(hdg % 360 if hdg is not None else None, 0, '°')}, pitch {_fmt(f.get('pitch'), 1, '°')}, roll {_fmt(f.get('roll'), 1, '°')}, "
                 f"angle of attack {_fmt(f.get('aoa'), 1, '°')}, slip {_fmt(f.get('slip'), 1, '°')}, {_fmt(f.get('g'), 2)} g")
    thr = _num(f.get("throttle"))
    lines.append(f"Controls: throttle {f'{thr * 100:.0f}%' if thr is not None else '?'}, pitch {_fmt(f.get('in_pitch'), 2)}, "
                 f"roll {_fmt(f.get('in_roll'), 2)}, yaw {_fmt(f.get('in_yaw'), 2)}, brake {_fmt(f.get('brake'), 2)}, "
                 f"flaps {_fmt(f.get('flaps'), 2)}, trim {_fmt(f.get('trim'), 2)}, VTOL {_fmt(f.get('vtol'), 2)}")

    def onoff(v):
        return "?" if not isinstance(v, bool) else ("on" if v else "off")
    gear = f.get("gear_down")
    lines.append(f"Landing gear: {'?' if not isinstance(gear, bool) else ('down' if gear else 'up')}; "
                 f"parking brake: {onoff(f.get('parking_brake'))}")
    lines.append("Activation groups: " + ", ".join(f"{i} {onoff(f.get(f'ag{i}'))}" for i in range(1, 9)))
    frac = _num(f.get("fuel_fraction"))
    lines.append(f"Fuel: {f'{frac * 100:.0f}%' if frac is not None else '?'} "
                 f"({_fmt(f.get('fuel'), 1)} of {_fmt(f.get('fuel_capacity'), 1)} litres"
                 + (f", {_num(f.get('fuel')) / 3.78541:,.1f} of {_num(f.get('fuel_capacity')) / 3.78541:,.1f} US gal)"
                    if _num(f.get('fuel')) is not None and _num(f.get('fuel_capacity')) is not None else ")"))
    mass = _num(f.get("mass"))  # the game keeps mass in units of 100 kg (checked against a craft's LoadedWeight)
    extra = [f"mass {mass * 100:,.0f} kg" if mass is not None else "mass ?", f"damage {_fmt(f.get('damage'), 2)}"]
    if f.get("critical") is True:
        extra.append("critically damaged")
    if _num(f.get("rpm")) is not None:
        extra.append(f"engine 1 {_fmt(f.get('rpm'), 0)} rpm")
    if f.get("weapon"):
        extra.append(f"weapon selected: {f['weapon']}" + (", target locked" if f.get("target_locked") else ""))
    lines.append("Also: " + ", ".join(extra))
    if _num(f.get("lat")) is not None:
        # The game's Latitude and Longitude are map coordinates in metres (GlobalPosition z and x).
        lines.append(f"Map position: x {_fmt(f.get('lon'), 0)} m, z {_fmt(f.get('lat'), 0)} m")
    if f["errors"]:
        lines.append("Couldn't read: " + "; ".join(f"{k} ({v})" for k, v in f["errors"].items()))
    return "\n".join(lines)


# --------------------------------------------------------------------------- designer, screenshots, exploring

def designer_xml() -> tuple[str, int | None]:
    """The designer's craft as the game would autosave it right now, and the selected part's id."""
    r = request("craft-xml", {"source": "designer"})
    sel = r.get("selectedPartId")
    return r["xml"], int(sel) if isinstance(sel, (int, float)) and not isinstance(sel, bool) else None


def screenshot(max_width: int = 1280, quality: int = 75) -> tuple[bytes, dict]:
    r = request("screenshot", {"maxWidth": max_width, "quality": quality}, timeout=20.0)
    data = base64.b64decode(r.pop("data"))
    return data, r


def inspect_text(path: str, methods: bool = False, limit: int = 300) -> str:
    r = request("inspect", {"path": expand(path), "methods": methods, "limit": limit})
    if r.get("type") is None:
        return f"{path} is null right now."
    lines = [f"{path} → {r['summary']} ({r['type']}, base {r.get('baseType')})"]
    for m in r.get("members", []):
        flags = (" static" if m.get("static") else "") + (" private" if m.get("public") is False else "")
        value = m.get("value")
        shown = value["_error"] if isinstance(value, dict) and "_error" in value else json.dumps(value, ensure_ascii=False)
        if len(shown) > 160:
            shown = shown[:160] + "…"
        lines.append(f"  {m['name']}: {m['type']}{flags} = {shown}")
    if r.get("truncated"):
        lines.append(f"  … more members; raise the limit to see them.")
    if methods and r.get("methods"):
        lines.append("Methods (listed only; the live link never calls them):")
        lines.extend(f"  {sig}" for sig in r["methods"])
    return "\n".join(lines)


def read_text(paths: list[str], depth: int = 0, limit: int = 50, max_chars: int = 40000) -> str:
    out = []
    for item in read(paths, depth, limit):
        if "error" in item:
            out.append(f"{item['path']}: ERROR {item['error']}")
        else:
            text = json.dumps(item.get("value"), ensure_ascii=False, indent=1 if depth > 0 else None)
            out.append(f"{item['path']} = {text}")
    text = "\n".join(out)
    return text if len(text) <= max_chars else text[:max_chars] + "\n… (cut; ask for fewer paths or less depth)"


# --------------------------------------------------------------------------- building in the designer
# Each change first saves the designer's current craft to backups/live-designer/, then asks the plugin,
# which uses the designer's own functions and records a designer undo step ("MCP: …"; Ctrl+Z).

LIVE_BACKUPS_KEPT = 100


def _backup_designer(what: str) -> Path:
    from . import craftlib  # noqa: PLC0415
    # A failed snapshot must abort the command before it can replace unsaved work.
    xml, _ = designer_xml()
    folder = craftlib.backup_dir() / "live-designer"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stamp}__{re.sub(r'[^A-Za-z0-9]+', '-', what).strip('-')[:40]}.xml"
    n = 1
    while path.exists():
        path = path.with_name(f"{path.stem}-{n}.xml")
        n += 1
    path.write_bytes(b"\xef\xbb\xbf" + ('<?xml version="1.0" encoding="utf-8"?>\n' + xml).encode("utf-8"))
    for old in sorted(folder.glob("*.xml"))[:-LIVE_BACKUPS_KEPT]:
        old.unlink()
    return path


def _in_flight_designer_active() -> bool | None:
    # GameState.IsInDesigner stays false in the in-flight designer.
    flags = read(["flight.Designer.Active"])
    return flags[0].get("value") if flags else None


def _require_designer() -> None:
    state = status().get("state", {})
    if not state.get("designer"):
        raise LiveError("Open the single-player designer before changing the craft.")
    if state.get("flightScene"):
        # The status snapshot can lag a scene switch. Check the live flag on the main thread.
        if _in_flight_designer_active() is not True:
            raise LiveError("Can't confirm the designer is active in the flight scene. No change sent.")


def _change(route: str, body: dict, what: str) -> dict:
    _require_designer()
    _backup_designer(what)
    return request("designer/" + route, body, timeout=30.0)


def _v(v) -> str:
    if not isinstance(v, dict):
        return "?"
    return "(" + ", ".join(f"{float(v.get(k, 0)):.3g}" if abs(float(v.get(k, 0))) < 1e4 else f"{float(v.get(k, 0)):.0f}"
                           for k in ("x", "y", "z")) + ")"


def parts_text(result: dict) -> str:
    lines = [f"Done: {result.get('done')}."]
    for p in result.get("parts", []):
        conn = ", ".join(str(i) for i in p.get("connectedParts", [])) or "nothing"
        lines.append(f"Part {p['id']} {p.get('partType')} \"{p.get('name')}\" at {_v(p.get('position'))}, "
                     f"rotation {_v(p.get('rotation'))}; connected to {conn}")
        for ap in p.get("attachPoints", []):
            state = "free" if ap.get("free") else "in use"
            if ap.get("connectedTo"):
                state += " → " + ", ".join(str(i) for i in ap["connectedTo"])
            kind = " surface" if ap.get("surface") else ""
            lines.append(f"  attach point {ap['id']}{kind} at {_v(ap.get('position'))} facing {_v(ap.get('normal'))}: {state}")
    return "\n".join(lines)


def _vec(v):
    return None if v is None else [float(x) for x in v]


def part_info(part_ids: list[int]) -> str:
    return parts_text(request("part-info", {"parts": [int(i) for i in part_ids]}))


def add_part(part: str, position=None, rotation=None) -> str:
    body = {"part": part}
    if position is not None:
        body["position"] = _vec(position)
    if rotation is not None:
        body["rotation"] = _vec(rotation)
    return parts_text(_change("add-part", body, f"before add {part}"))


def attach(part: int, attach_point: int, target: int, target_attach_point: int, roll: float = 0.0,
           keep_rotation: bool = False, at=None) -> str:
    body = {"part": part, "attach_point": attach_point, "target": target, "target_attach_point": target_attach_point,
            "roll": roll, "keep_rotation": keep_rotation}
    if at is not None:
        body["at"] = _vec(at)
    return parts_text(_change("attach", body, f"before attach {part} to {target}"))


def connect(part: int, attach_point: int, target: int, target_attach_point: int) -> str:
    body = {"part": part, "attach_point": attach_point, "target": target, "target_attach_point": target_attach_point}
    return parts_text(_change("connect", body, f"before connect {part} to {target}"))


def move(part: int, position=None, rotation=None, with_attached: bool = True) -> str:
    body = {"part": part, "with_attached": with_attached}
    if position is not None:
        body["position"] = _vec(position)
    if rotation is not None:
        body["rotation"] = _vec(rotation)
    return parts_text(_change("move", body, f"before move {part}"))


def delete(part: int, with_mirrored: bool = False) -> str:
    return _change("delete", {"part": part, "with_mirrored": with_mirrored}, f"before delete {part}")["done"] + "."


def select(part: int) -> str:
    _require_designer()
    return parts_text(request("designer/select", {"part": part}))


def load_xml(xml: str, what: str) -> dict:
    return _change("load-xml", {"xml": xml}, f"before {what}")


def load_craft(name: str) -> str:
    from . import craftlib  # noqa: PLC0415
    craft = craftlib.open_craft(name)
    xml = craftlib.serialize(craft).decode("utf-8-sig")
    xml = xml.split("?>", 1)[1].lstrip() if xml.startswith("<?xml") else xml
    r = load_xml(xml, f"load {name}")
    return f"Loaded '{r.get('name')}' into the designer ({r.get('partCount')} parts). Ctrl+Z in the designer undoes it."


def edit_parts_live(edits: list[dict]) -> str:
    """edit_parts on the designer's craft right now, then load the result into the designer."""
    from . import craftlib  # noqa: PLC0415
    craft = craftlib.open_craft("live")
    report = craftlib.apply_part_edits(craft, edits)
    xml = craftlib.serialize(craft).decode("utf-8-sig")
    xml = xml.split("?>", 1)[1].lstrip() if xml.startswith("<?xml") else xml
    r = load_xml(xml, "edit parts")
    lines = report[:80] + ([f"… and {len(report) - 80} more"] if len(report) > 80 else [])
    return "\n".join([f"{len(report)} change(s), now in the designer ({r.get('partCount')} parts):", *lines])


def undo() -> str:
    return _change("undo", {}, "before undo")["done"] + "."
