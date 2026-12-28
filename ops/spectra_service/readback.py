"""The check after a restart: every kind of light, both Hue bridges, and the
journal twice.

A reply code says a unit was started, not that the room came back.  So the
lights are looked at before the restart, then every few seconds until the
window is over, and what is true at the end is judged against what was true
before.  Looking only once at the end misses a bulb that was lit for twenty
seconds and a program that came up and fell over again.

IT ASKS THE LIGHTS THEMSELVES, not Spectra: her own `online` flag stays true
for a strip nobody has power on (`GET /api/liveness` in spectra/api/
ownership.py says why).  Every request to a light goes through `System.look`,
which can only read.  A bridge wants its key for that; it is read from
Spectra's own light settings at that moment, sent to that bridge, and put
nowhere else.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from . import gates

LIGHTS = "storage/spectra/fx-live/config.json"
LIGHTS_MOST = 16_000_000     # bytes

#: Seconds.  Six measured restarts of Spectra took 9 to 35.  The journal is
#: read at both ends of the window, which must keep those 30 apart or more.
WINDOW = 45
BETWEEN = 5

BRIDGE = "/clip/v2/resource/"
JOURNAL_LINES = 400
SHOWN_ERRORS = 20
ERROR = re.compile(r"\b(?:ERROR|CRITICAL|FATAL)\b|Traceback \(most recent call last\)|\b\w+(?:Error|Exception):")


# What there is to look at.

class Found:
    """The lights in Spectra's settings: strips by address, bridges by the
    areas on them, and whatever is of a kind this cannot read."""

    def __init__(self, service):
        self.strips, self.bridges, self.unread, self.why = {}, {}, {}, None
        #: bridge name -> {area id: its light ids}, learned on the first good look
        self.areas = {}
        path = os.path.join(service.config["repo"], LIGHTS)
        try:
            devices = json.loads(gates.read_plain(path, LIGHTS_MOST, whole=True)).get("devices") or []
            by_address = {}
            for device in devices:
                name, kind, held = str(device["id"]), device.get("type"), device.get("config") or {}
                if kind == "wled":
                    self.strips[name] = held["ip_address"]
                elif kind == "hue":
                    by_address.setdefault(held["ip_address"], {})[name] = held
                else:
                    self.unread[name] = str(kind)
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.why = f"the list of lights could not be read ({type(error).__name__})"
            return
        for address, areas in by_address.items():
            self.bridges[", ".join(sorted(areas))] = {"address": address, "areas": areas}


# One look.

def look(service, found):
    """What every light says right now."""
    many = max(1, len(found.strips) + len(found.bridges) + 1)
    with ThreadPoolExecutor(max_workers=many) as pool:
        room = pool.submit(liveness, service)
        strips = {name: pool.submit(strip, service, address) for name, address in found.strips.items()}
        bridges = {name: pool.submit(bridge, service, found, name) for name in found.bridges}
        return {"at": service.system.now(), "room": room.result(),
                "strips": {name: answer.result() for name, answer in strips.items()},
                "bridges": {name: answer.result() for name, answer in bridges.items()}}


def liveness(service):
    """Spectra's own report, which she sends with a 503 when it is a bad one."""
    status, body = service.system.http("GET", service.config["spectra_url"] + "/api/liveness", timeout=5)
    return body if status in (200, 503) and isinstance(body, dict) and "state" in body else None


def strip(service, address):
    """`on` and `bri` are only in WLED's state, `live` only in its info."""
    status, state = service.system.look(f"http://{address}/json/state")
    if status != 200 or not isinstance(state, dict):
        return None
    status, info = service.system.look(f"http://{address}/json/info")
    return {"on": bool(state.get("on")) and state.get("bri") != 0, "bri": state.get("bri"),
            "live": bool(info.get("live")) if status == 200 and isinstance(info, dict) else None}


def bridge(service, found, name):
    """{"bulbs": {light id: {...}}, "streaming": [area]}, or None when the
    bridge did not answer both questions."""
    held = found.bridges[name]

    def ask(what, key):
        status, body = service.system.look(f"https://{held['address']}{BRIDGE}{what}",
                                           {"hue-application-key": key})
        rows = body.get("data") if status == 200 and isinstance(body, dict) else None
        return rows if isinstance(rows, list) else None

    key = next(iter(held["areas"].values())).get("username") or ""
    lights, areas = ask("light", key), ask("entertainment_configuration", key)
    if lights is None or areas is None:
        return None
    ours = {area["id"]: area for area in areas if isinstance(area, dict) and "id" in area}
    wanted = {device: ours.get(config.get("entertainment_id")) for device, config in held["areas"].items()}
    if name not in found.areas:
        members = ask("entertainment", key)
        if members is None:
            return None
        found.areas[name] = bulbs_of(wanted, members, lights)
    mine = {rid for rids in found.areas[name].values() for rid in rids}
    streaming = sorted(device for device, area in wanted.items()
                       if str((area or {}).get("status")).lower() == "active")
    streamed = {rid for device in streaming for rid in found.areas[name].get(device, ())}
    return {"bulbs": {row["id"]: bulb(row, row["id"] in streamed) for row in lights if row.get("id") in mine},
            "streaming": streaming,
            "missing": sorted(device for device, area in wanted.items() if area is None)}


def bulbs_of(wanted, members, lights):
    """{area: its light ids}.  An area lists entertainment services; the bulb
    is the light that belongs to the same Hue device as the service."""
    device_of = {row["id"]: (row.get("owner") or {}).get("rid") for row in members}
    light_of = {(row.get("owner") or {}).get("rid"): row["id"] for row in lights}
    out = {}
    for name, area in wanted.items():
        services = [(member.get("service") or {}).get("rid") for channel in (area or {}).get("channels") or []
                    for member in channel.get("members") or []]
        out[name] = sorted({light_of[device_of[rid]] for rid in services
                            if device_of.get(rid) in light_of})
    return out


def bulb(row, streamed):
    """While an area streams, a bridge still says honestly whether a bulb is
    on, but the colour and brightness it gives are not the streamed ones, so
    those two are left out (docs/agents/spectra-engine-core.md, "Reading real
    Hue bulb state")."""
    return {"name": (row.get("metadata") or {}).get("name") or row["id"],
            "on": bool((row.get("on") or {}).get("on")),
            "brightness": None if streamed else (row.get("dimming") or {}).get("brightness"),
            "color": None if streamed else (row.get("color") or {}).get("xy")}


def bulbs(seen):
    return {rid: row for answer in seen["bridges"].values() for rid, row in (answer or {"bulbs": {}})["bulbs"].items()}


def lit(seen):
    """{light: on or off} for everything that answered in this look.  A bulb
    goes by its id: two bridges may each have a bulb of the same name."""
    return {**{name: answer["on"] for name, answer in seen["strips"].items() if answer},
            **{rid: row["on"] for rid, row in bulbs(seen).items()}}


def called(seen):
    """{light: what an answer calls it}, a shared name with its id's start."""
    rows = bulbs(seen)
    names = [row["name"] for row in rows.values()] + list(seen["strips"])
    return {**{name: name for name in seen["strips"]},
            **{rid: row["name"] if names.count(row["name"]) == 1 else f"{row['name']} ({rid[:8]})"
               for rid, row in rows.items()}}


def streams(seen):
    return sorted(area for answer in seen["bridges"].values() for area in (answer or {}).get("streaming", []))


def silent(seen):
    return ([name for name, answer in seen["strips"].items() if answer is None],
            [name for name, answer in seen["bridges"].items() if answer is None])


# The journal.

def journal(service, units, since):
    """{unit: {"running", "pid", "lines", "errors"}} since the restart began."""
    out = {}
    for unit in units:
        shown = service.system.run(service.system.systemctl + [
            "show", "-p", "ActiveState", "-p", "MainPID", f"{unit}.service"], timeout=30)
        state = dict(line.split("=", 1) for line in shown.out.splitlines() if "=" in line)
        read = service.system.run(service.system.journalctl + [
            "-u", f"{unit}.service", "--since", f"@{int(since)}", "-n", str(JOURNAL_LINES),
            "--no-pager", "--output", "short-iso"], timeout=60)
        lines = read.out.splitlines()
        errors = [line for line in lines if ERROR.search(line)]
        out[unit] = {"state": state.get("ActiveState"), "pid": state.get("MainPID"),
                     "read": read.ok, "lines": len(lines), "error_lines": len(errors),
                     "errors": [service.clean(line)[:300] for line in errors[-SHOWN_ERRORS:]]}
    return out


# The check.

def before(service):
    """The look a restart is judged against.  Take it before anything is
    announced as begun."""
    found = Found(service)
    return found, look(service, found)


def check(service, units=(), was=None, since=None):
    """Look through the window and judge the end of it.

    `was` is `before()`'s answer and `since` when the restart began.  With no
    units nothing was restarted: two looks, `health_gap` apart, and no
    journal.
    """
    found, first = was or (Found(service), None)
    start = service.system.now()
    ends = start + (WINDOW if units else service.config["health_gap"])
    between = BETWEEN if units else service.config["health_gap"]
    looks = [look(service, found)]
    journals = [journal(service, units, since or start)] if units else []
    while service.system.now() < ends or len(looks) < 2:
        service.system.sleep(between)
        looks.append(look(service, found))
    if units:
        journals.append(journal(service, units, since or start))
    return judge(service, units, found, first, looks, journals, start)


def judge(service, units, found, first, looks, journals, start):
    last = looks[-1]
    ownership = service.ownership()
    owner = gates.room_owner(ownership)
    why = room_faults(looks) + ([found.why] if found.why else [])

    dead_strips, dead_bridges = silent(last)
    dead_before = silent(first)[0] if first else dead_strips
    why += [f"{name} answered before the restart and does not now"
            for name in dead_strips if name not in dead_before]
    why += [f"the Hue bridge of {name} does not answer" for name in dead_bridges]
    why += [f"the Hue bridge of {name} has no such area" for answer in last["bridges"].values()
            for name in (answer or {}).get("missing", [])]

    was, now, name_of = lit(first) if first else {}, lit(last), called(last)
    why += [f"{name_of[light]} was on before the restart and is off now"
            for light in now if was.get(light) and not now[light]]
    streaming = streams(last)
    held = hue_hold(service, found)
    why += [f"{area} is streaming under the Hue Hold" for area in streaming if area in held]
    why += unit_faults(journals)

    return {
        "healthy": not why, "why": why, "unwatched": owner != "spectra",
        "first": service.clean(looks[0]["room"]), "second": service.clean(last["room"]),
        "gap_seconds": round(last["at"] - looks[0]["at"], 1), "looks": len(looks),
        "activation_gaps": service.clean((last["room"] or {}).get("activation_gaps") or {}),
        "stale_virtuals": stale(last["room"]),
        "offline_devices": sorted(name for name, value in ((last["room"] or {}).get("devices") or {}).items()
                                  if isinstance(value, dict) and not value.get("online")),
        "lights": {
            "strips": last["strips"],
            "bulbs": {name_of[rid]: {key: row[key] for key in ("on", "brightness", "color")}
                      for rid, row in bulbs(last).items()},
            "bridges": {name: answer is not None for name, answer in last["bridges"].items()},
            "streaming": streaming, "hue_hold": sorted(held),
            "stopped_streaming": [area for area in (streams(first) if first else []) if area not in streaming],
            "not_answering": dead_strips + dead_bridges, "not_read": found.unread,
            "lit_for_a_while": sorted({name_of[light] for seen in looks for light, on in lit(seen).items()
                                       if on and was.get(light) is False and now.get(light) is False}),
            "came_on": sorted(name_of[light] for light in now if now[light] and was.get(light) is False)},
        "window": [glance(seen, start) for seen in looks],
        "journal": journals,
        "devices": devices(service), "ownership": service.clean(ownership)}


def stale(room):
    return sorted(name for name, value in ((room or {}).get("virtuals") or {}).items()
                  if isinstance(value, dict) and value.get("active") and not value.get("fresh"))


def room_faults(looks):
    """Two looks, not one: a plane that is alive now and wedged in ten
    seconds is not healthy."""
    earlier, room = looks[-2]["room"], looks[-1]["room"]
    if room is None:
        return ["Disco Lights does not answer"]
    out = []
    if room.get("healthy") is not True:
        out.append(f"Disco Lights reports the room {room.get('state')} and not healthy")
    if earlier is None or earlier.get("state") != room.get("state"):
        out.append(f"the room only just became {room.get('state')}")
    out += [f"{name} never came up" for name in sorted(room.get("activation_gaps") or {})]
    return out + [f"{name} is not drawing" for name in stale(room)]


def unit_faults(journals):
    if not journals:
        return []
    out = []
    for unit, now in journals[-1].items():
        if now["state"] != "active":
            out.append(f"the {unit} service is {now['state'] or 'in a state that could not be read'}")
        elif journals[0][unit]["pid"] != now["pid"]:
            out.append(f"the {unit} service started again by itself")
        if not now["read"]:
            out.append(f"the journal of {unit} could not be read")
    return out


def hue_hold(service, found):
    """The Hue areas Spectra holds at one colour, where a stream has no
    business.  Her "hold while the music is paused" setting is not counted:
    whether it holds depends on the music."""
    status, body = service.system.http("GET", service.config["spectra_url"] + "/api/room-controls", timeout=5)
    if status != 200 or not isinstance(body, dict) or body.get("ambient_enabled") is not True:
        return set()
    every = {area for held in found.bridges.values() for area in held["areas"]}
    return every & set(body.get("ambient_hue_group_ids") or every)


def devices(service):
    status, body = service.system.http("GET", service.config["spectra_url"] + "/api/devices")
    return service.clean(body) if status == 200 else None


def glance(seen, start):
    """One line of the window: enough to see when each thing came back."""
    on = lit(seen)
    return {"after_seconds": round(seen["at"] - start, 1),
            "room": (seen["room"] or {}).get("state"), "healthy": (seen["room"] or {}).get("healthy"),
            "lights_on": sum(on.values()), "lights_read": len(on),
            "not_answering": [name for names in silent(seen) for name in names],
            "streaming": streams(seen)}


def count(many, what):
    return f"{many} {what}" + ("" if many == 1 else "s")


def words(answer):
    """What the END line says about it.  Errors are counted out loud, good
    or not: they are never left for somebody to come across."""
    lights = answer["lights"]
    out = ["health good" if answer["healthy"] else "health NOT good: " + "; ".join(answer["why"][:4])
           + (f"; and {len(answer['why']) - 4} more" if len(answer["why"]) > 4 else "")]
    out.append(f"read {count(len(lights['strips']), 'strip')}, {count(len(lights['bulbs']), 'Hue bulb')} and "
               f"{count(len(lights['bridges']), 'bridge')} {answer['looks']} times")
    if answer["unwatched"]:
        out.append("unwatched, as Disco Lights does not hold the room")
    if lights["lit_for_a_while"]:
        out.append(f"{count(len(lights['lit_for_a_while']), 'light')} came on for a while and went off again")
    out += [f"{area} streamed before and does not now" for area in lights["stopped_streaming"]]
    for unit, seen in (answer["journal"] or [{}])[-1].items():
        out.append(f"{count(seen['error_lines'], 'error line')} in the journal of {unit}")
    return "; ".join(out)
