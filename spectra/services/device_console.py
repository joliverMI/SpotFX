"""THE DEVICE DOMAIN — reading, creating and editing devices, their
groupings and their names, plus SPECTRA's own per-device settings.

His two asks, verbatim: "We need a device edit page to edit and create
devices. It should include all the parameters that were tunable in ledfx on
one tab, as well as the groupings and namings", and (the field the page
exists to expose) "maybe each device needs a timing offset (stick with the
convention that negative is that it fires earlier)".

THE PARAMETER SET IS READ OFF THE REAL VALIDATOR, never a hand-kept list:
fx/device_schema.py introspects each vendored driver's own merged
CONFIG_SCHEMA — the exact voluptuous schema Device.update_config validates
against — so the page cannot drift from what the driver will accept. Six
types (wled, hue, e131, ddp, udp, dummy); LedFX's other thirteen are not
vendored here and are not offered, because a config naming one is skipped
by the device registry at host start.

TWO WRITE BRANCHES, MUTUALLY EXCLUSIVE BY CONSTRUCTION — never a second
write path racing the first:

  LIVE   SPECTRA owns the lights and the live stack is up. Every write goes
         through fx.facade (the same in-process transport fx_seam routes to
         when SPECTRA owns), which runs the vendored create/update_config
         and then the vendored save_config into storage/spectra/fx-live —
         so the edit reaches the running device AND the file in one call,
         and the room follows immediately.
  STORED The stack is down (SPECTRA does not own, or has not been handed
         the room). There is no host to reach, and nothing else is writing
         that file, so the edit is validated against the SAME vendored
         schema and written into storage/spectra/fx-live/config.json
         atomically — the file the go-day seeder (scripts/
         seed_spectra_fx_live.py) owns and the next activation reads.

Both branches STATE which one ran (`applied`: "live" | "stored"), so an
edit made while the room is dark is never silently lost and never silently
claimed to have reached a fixture. A device edit is never dropped.

TIMING is a third thing again: `timing_offset_ms` is SPECTRA's own record
(spectra/services/device_settings.py), not a vendored device config key. It
is written and pushed into the render pipeline whether the stack is up or
not — pushing is a dict swap — and takes effect on the next rendered frame
with nothing to restart.

IN USE vs NOT IN USE is a third read, computed at request time and never
stored: spectra/services/device_usage.py stamps `in_use` and `duplicate_of`
onto every entry from the room's own ground truth, so the page's default
view can show only the devices a scene could actually light. See that
module for the rule.

GROUPINGS are the shared category registry (fx/device_model, backed by
storage/device_categories.json), which maps a CATEGORY to VIRTUAL ids. A
device's grouping is therefore its virtuals' membership, edited here in
place. The registry is read fresh on every write (no in-memory cache on
either side of the process split) and written atomically.

CATEGORY CRUD (create/rename/delete a whole category) is a SEPARATE job
from `set_virtual_categories` above — that function only ever edits an
EXISTING category's membership, deliberately, so a typo could never
invent one. 2026-10-09 (the Admiral's ask: "add a device category called
'Single WLED' and put the porch rail and dining table in it" — done by
hand first, through the root process's own `POST /api/device-categories`,
because Sonic had no operation for it): `create_device_category`/
`rename_device_category`/`delete_device_category` close that gap,
resolving an existing category BY NAME (`spectra.services.name_resolve`,
the Force Scene/Force Colour precedent) so Sonic never needs an opaque
id. A category NAME is kept unique case-insensitively — creating or
renaming into a name already in use is refused, never a silent second
category with the same name. `set_virtual_categories` is still the one
function that adds/removes devices (virtuals) to/from a category; these
three only create the container itself.

ON THE NEW SYSTEM every Sonic operation here runs its namesake in
spectra/services/device_engine_console.py instead, because the lights'
settings are then the other engine's: light_system.by_system picks the
side on each call from the ownership record.
"""
from __future__ import annotations

import functools
import json
import logging
import os
import tempfile
import uuid
from typing import Any, Iterable, Optional

from fx import device_model, device_schema
from spectra.engine_port import light_engine
from spectra.engine_port import messages as port
from spectra.models.device_settings import OFFSET_LIMIT_MS, DeviceSettings
from spectra.services import device_settings, device_usage, light_system, name_resolve
from spectra.services.sonic_ops import SonicOperation

logger = logging.getLogger(__name__)


class DeviceOpError(Exception):
    """A refusal with a reason, in the shape Sonic's dispatcher expects and
    the API turns into a 400. Never raised past the operation handlers."""

    def __init__(self, reason: str, **extra: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.extra = extra

    def as_rejection(self) -> dict:
        return {"status": "rejected", "reason": self.reason, **self.extra}


# ── where the fx config lives, in both branches ─────────────────────────────

def _live_host():
    """The running FxHost, or None. SPECTRA owning the record is not enough
    — the stack has to actually be up."""
    try:
        from fx import light_ownership
        from spectra.services.live_host import live
    except Exception:                                      # pragma: no cover
        return None
    if light_ownership.load().owner != light_ownership.SPECTRA:
        return None
    return getattr(live, "host", None)


def _live_host_for(action: str):
    """`_live_host()`, refusing while the stack is still starting: the
    facade would otherwise start an empty host of its own (fx_seam's "A
    WRITE NEVER STARTS A HOST"), and the stored config is the starting
    stack's to read, not ours to write."""
    host = _live_host()
    if host is not None:
        from spectra.services import fx_seam
        if not fx_seam.facade_host_ready():
            raise DeviceOpError(f"the room's live stack is still starting — "
                                f"{action} again in a few seconds")
    return host


def _config_path():
    from spectra import config as scfg
    return scfg.FX_LIVE_CONFIG_DIR / "config.json"


def _read_stored_config() -> dict:
    path = _config_path()
    if not path.exists():
        return {"devices": [], "virtuals": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise DeviceOpError(f"the fx-live config could not be read: {exc}")
    raw.setdefault("devices", [])
    raw.setdefault("virtuals", [])
    return raw


def stored_settings() -> dict:
    """Today's stored groups as the new engine's get-settings gives its own:
    each virtual's id, config and segments."""
    raw = _read_stored_config()
    return {"bridges": {}, "roles": {}, "groups": [
        {"id": v["id"], "config": dict(v.get("config") or {}),
         "segments": list(v.get("segments") or [])}
        for v in raw["virtuals"] if v.get("id")]}


def _write_stored_config(raw: dict) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── groupings (the shared category registry) ────────────────────────────────

def _categories_raw() -> dict:
    path = device_model.CATEGORIES_FILE
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise DeviceOpError(f"the category registry could not be read: {exc}")


def _write_categories(raw: dict) -> None:
    path = device_model.CATEGORIES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    device_model.refresh()


def category_names() -> list[str]:
    return sorted(c.get("name", "") for c in device_model.list_categories()
                  if c.get("name"))


def categories_for_virtual(virtual_id: str) -> list[str]:
    return sorted(c.get("name", "") for c in device_model.list_categories()
                  if virtual_id in (c.get("virtuals") or []))


def set_virtual_categories(virtual_id: str, names: list[str]) -> dict:
    """Set exactly which categories this virtual belongs to. Every named
    category must already exist — creating categories is a different job
    (the category editor), and inventing one here from a typo would put a
    virtual somewhere nothing ever looks."""
    raw = _categories_raw()
    known = {c.get("name"): cid for cid, c in raw.items()}
    wanted = list(dict.fromkeys(names or []))
    unknown = [n for n in wanted if n not in known]
    if unknown:
        raise DeviceOpError(
            f"unknown categor{'y' if len(unknown) == 1 else 'ies'}: "
            f"{', '.join(sorted(unknown))}",
            known_categories=sorted(n for n in known if n))
    for cid, cat in raw.items():
        virtuals = list(cat.get("virtuals") or [])
        should = cat.get("name") in wanted
        has = virtual_id in virtuals
        if should and not has:
            virtuals.append(virtual_id)
        elif has and not should:
            virtuals = [v for v in virtuals if v != virtual_id]
        else:
            continue
        cat["virtuals"] = virtuals
        raw[cid] = cat
    _write_categories(raw)
    return {"status": "applied", "virtual_id": virtual_id,
            "categories": categories_for_virtual(virtual_id),
            "summary": f"{virtual_id} is now in "
                       f"{', '.join(wanted) if wanted else 'no category'}"}


def match_category(name: str, candidates: list[tuple[str, str]]) -> name_resolve.NameMatch:
    """The one of these (id, name) categories a spoken name means: exact id,
    exact/close name match, or a refusal naming the close candidates --
    never a guess between two plausible ones."""
    match, rejection = name_resolve.resolve_name(name, candidates, noun="category")
    if rejection is not None:
        raise DeviceOpError(rejection["reason"],
                            **{k: v for k, v in rejection.items()
                               if k not in ("status", "reason")})
    return match


def _resolve_category_name(name: str) -> tuple[str, dict]:
    raw = _categories_raw()
    match = match_category(name, [(cid, cat.get("name", "")) for cid, cat in raw.items()])
    return match.id, raw[match.id]


def list_device_categories() -> dict:
    """Every category -- id, name, parent, its virtuals, its curated
    effect list, sort order and role -- the whole picture needed before
    creating, renaming or deleting one (list_devices already shows, per
    device, which categories its virtuals are in; this is the category's
    own side of that same registry)."""
    cats = sorted(device_model.list_categories(),
                  key=lambda c: (c.get("sort_order") or 0, c.get("name") or ""))
    return {"categories": cats}


def create_device_category(name: str, virtuals: Optional[list[str]] = None,
                            effects: Optional[list[str]] = None,
                            parent: Optional[str] = None,
                            role: Optional[str] = None) -> dict:
    """Creates a brand-new, empty-by-default category. A name already in
    use (case-insensitive) is refused rather than minting a confusing
    second category under the same name -- rename or delete the existing
    one first if that's really what's wanted. `virtuals` may be given up
    front (exactly what set_virtual_categories would add afterward); a
    virtual id is not validated against the live device list here, the
    same looseness set_virtual_categories already has."""
    name = (name or "").strip()
    if not name:
        raise DeviceOpError("name the new category")
    raw = _categories_raw()
    existing = {(c.get("name") or "").strip().lower() for c in raw.values()}
    if name.lower() in existing:
        raise DeviceOpError(f"a category named {name!r} already exists")
    parent_id = None
    if parent:
        parent_id, _ = _resolve_category_name(parent)
    cid = str(uuid.uuid4())
    wanted = list(dict.fromkeys(virtuals or []))
    next_sort = max((c.get("sort_order") or 0 for c in raw.values()), default=-1) + 1
    raw[cid] = {"id": cid, "name": name, "parent_id": parent_id,
               "virtuals": wanted, "effects": list(dict.fromkeys(effects or [])),
               "sort_order": next_sort, "role": role}
    _write_categories(raw)
    return {"status": "applied", "id": cid, "name": name, "virtuals": wanted,
            "summary": f"created category {name!r}"
                       + (f" with {', '.join(wanted)}" if wanted else "")}


def rename_device_category(name: str, new_name: str) -> dict:
    """Renames an existing category; its virtuals/effects/parent/role are
    untouched. Refused if another category already carries the new name."""
    cid, cat = _resolve_category_name(name)
    new_name = (new_name or "").strip()
    if not new_name:
        raise DeviceOpError("name the category's new name")
    raw = _categories_raw()
    taken = {(c.get("name") or "").strip().lower()
             for other_cid, c in raw.items() if other_cid != cid}
    if new_name.lower() in taken:
        raise DeviceOpError(f"a category named {new_name!r} already exists")
    old_name = cat.get("name")
    raw[cid]["name"] = new_name
    _write_categories(raw)
    return {"status": "applied", "id": cid, "old_name": old_name, "name": new_name,
            "summary": f"renamed {old_name!r} to {new_name!r}"}


def delete_device_category(name: str) -> dict:
    """Deletes a category outright. Any category parented under it is
    re-parented to top-level (never left pointing at a dead id) -- the
    virtuals it contained are NOT removed from anywhere else; they simply
    stop being members of this one, since it no longer exists."""
    cid, cat = _resolve_category_name(name)
    raw = _categories_raw()
    for other in raw.values():
        if other.get("parent_id") == cid:
            other["parent_id"] = None
    removed = raw.pop(cid)
    _write_categories(raw)
    held = removed.get("virtuals") or []
    return {"status": "applied", "id": cid, "name": removed.get("name"),
            "virtuals": held,
            "summary": f"deleted category {removed.get('name')!r}"
                       + (f" (it held {', '.join(held)})" if held else "")}


# ── reading devices ─────────────────────────────────────────────────────────

def _virtual_ids_for(device_id: str, virtuals: list[dict]) -> list[str]:
    out = []
    for v in virtuals:
        segments = v.get("segments") or []
        if any(seg and seg[0] == device_id for seg in segments):
            out.append(v.get("id"))
    return sorted(x for x in out if x)


def _decorate(entry: dict, settings: dict[str, DeviceSettings]) -> dict:
    record = settings.get(entry["id"]) or DeviceSettings()
    entry = dict(entry)
    entry["name"] = (entry.get("config") or {}).get("name") or entry["id"]
    entry["timing_offset_ms"] = record.timing_offset_ms
    entry["categories"] = {vid: categories_for_virtual(vid)
                           for vid in entry.get("virtuals") or []}
    return entry


async def list_devices() -> dict:
    """Every device, from the LIVE host when the stack is up and from the
    stored fx-live config when it is not — with its type, its full config,
    the virtuals its segments back, their category membership, and its
    SPECTRA timing offset. `source` says which branch answered, so the page
    can say plainly whether it is looking at a running room.

    Each device also carries `in_use` and `duplicate_of`, computed HERE at
    request time from the room's own ground truth (device_usage.py) — the
    page's default view shows only the in-use ones and never re-derives
    topology client-side."""
    settings = device_settings.load_all()
    host = _live_host()
    if host is not None:
        from spectra.services import fx_seam
        if not fx_seam.facade_host_ready():
            host = None           # still starting: answer from the stored config
    if host is not None:
        from fx import facade
        resp = await facade.handle("GET", "/api/devices")
        if resp.status_code == 200:
            devices = resp.json().get("devices") or {}
            entries = [_decorate(d, settings)
                       for d in sorted(devices.values(), key=lambda d: d["id"])]
            return _listing("live", entries)
        logger.warning("device console: live device read failed (%s) — "
                       "falling back to the stored config", resp.status_code)
    raw = _read_stored_config()
    virtuals = raw.get("virtuals") or []
    entries = [
        {"id": d.get("id"), "type": d.get("type"),
         "config": dict(d.get("config") or {}), "online": None, "active": None,
         "virtuals": _virtual_ids_for(d.get("id"), virtuals)}
        for d in raw.get("devices") or [] if d.get("id")
    ]
    entries = [_decorate(e, settings)
               for e in sorted(entries, key=lambda e: e["id"])]
    return _listing("stored", entries)


def _listing(source: str, entries: list[dict]) -> dict:
    annotated = device_usage.annotate(entries)
    return {"source": source, "devices": annotated,
            "usage": device_usage.summary(annotated), **_catalogue()}


def _catalogue() -> dict:
    from fx import device_timing
    return {
        "types": device_schema.device_types(),
        "fields": device_schema.all_fields(),
        "category_names": category_names(),
        "timing": {
            "offset_limit_ms": OFFSET_LIMIT_MS,
            "convention": "Negative fires this device EARLIER than the rest "
                          "of the room, positive later, 0 unchanged. Only "
                          "differences between devices matter.",
            "applied_delay_ms": device_timing.delays_ms(),
        },
    }


# ── the new system's lights ─────────────────────────────────────────────────
#
# While the new system holds the lights (spectra/services/light_system.py),
# their settings are the other engine's, kept in its own settings: the
# Devices page, the AV Sync page's per-light timing and Sonic's device
# operations (device_engine_console.py) read and save them there, through
# the engine port's reply face. This process's stores keep today's system's
# settings untouched for when it takes the lights back. The in-use rule is
# still this process's, because the scenes that decide what is in use are
# kept here.
#
# The engine names some settings differently from today's drivers (a WLED's
# address among them), stores any name it is given, and uses only its own.
# So a wrong name would look saved and change nothing: engine_fields() is
# the one list of its names, `fields` in the listing and Sonic's
# get_device_params are read from it, and save_on_engine refuses the rest.

def _engine_field(name: str, group: str, kind: str, description: str,
                  required: bool = False) -> dict:
    """A device_schema.fields_for entry. The engine sends no default and no
    bounds, so it has none; a value out of range is the engine's refusal."""
    return {"name": name, "group": group, "kind": kind, "required": required,
            "default": None, "description": description}


#: The settings the engine reads for a light of any type.
_ENGINE_EVERY_LIGHT = (
    _engine_field("name", "base", "text", "What the light is called.", required=True),
    _engine_field("pixel_count", "base", "integer", "How many pixels the light has.",
                  required=True),
    _engine_field("refresh_rate", "base", "integer",
                  "How many times a second the light is redrawn. Left empty on a new "
                  "light, the new system uses its usual rate."),
)

#: The settings that say where a light is, for the two types the engine sends
#: to. It reads them when it starts on a light and keeps them until its next
#: start, so a change to one is stored now and used later (_kept_until_start).
_ENGINE_WHERE = {
    "wled": (
        _engine_field("address", "type", "text",
                      "The strip's IP address or hostname. It is not lit without one."),
        _engine_field("hardware_id", "type", "text",
                      "The strip's MAC address. It is not lit without one: nothing is "
                      "sent to an address until the strip with this ID answers there."),
    ),
    "hue": (
        _engine_field("area", "type", "text",
                      "The Hue bridge's own ID for the entertainment area. It is not "
                      "lit without one."),
        _engine_field("bridge", "type", "text",
                      "The new system's name for the Hue bridge the area is on. It is "
                      "not lit without one."),
    ),
}


def engine_fields(device_type: str, devices: Iterable[dict]) -> list[dict]:
    """The settings the engine uses for a light of this type, by name.

    It has no list of them to ask for, so beside the ones above they are
    learnt from its own `devices` of the type. Two kinds of name a light
    may hold are left out: one only today's drivers use, which a light can
    carry from a save made before this list was checked, and one holding a
    list (a Hue area's bulbs), which pairing writes. For a type today's
    drivers do not have, every name any of them uses is left out, so such a
    save is refused rather than answered as applied."""
    fields = {f["name"]: f for f in (*_ENGINE_EVERY_LIGHT, *_ENGINE_WHERE.get(device_type, ()))}
    types = device_schema.device_types()
    todays = {f["name"] for t in ([device_type] if device_type in types else types)
              for f in device_schema.fields_for(t)}
    for device in devices:
        if device.get("type") != device_type:
            continue
        for name, value in (device.get("config") or {}).items():
            if name in fields or name in todays or isinstance(value, list):
                continue
            kind = ("boolean" if isinstance(value, bool) else
                    "integer" if isinstance(value, int) else
                    "number" if isinstance(value, float) else "text")
            fields[name] = _engine_field(
                name, "type", kind, f"A setting the new system keeps for its {device_type} "
                                    f"lights. It sends no description of it.")
    return [fields[name] for name in sorted(fields)]


async def _refuse_unknown_settings(engine, msg: port.SaveLight) -> None:
    """Refuse a save that names a setting the engine does not use for the
    light's type, before anything of it is sent. A light the engine does
    not have is left to the engine to refuse."""
    if set(msg.config) <= {f["name"] for f in _ENGINE_EVERY_LIGHT}:
        return
    devices = (await engine_lights(engine))["devices"]
    device_type = msg.light_type
    if msg.light is not None:
        device_type = next((d.get("type") for d in devices if d["id"] == msg.light), None)
        if device_type is None:
            return
    known = [f["name"] for f in engine_fields(device_type, devices)]
    unknown = sorted(set(msg.config).difference(known))
    if unknown:
        raise DeviceOpError(
            f"the new system's {device_type} lights have no setting named "
            f"{', '.join(unknown)}, so nothing was saved", known_settings=known)


def _kept_until_start(config: dict) -> str:
    """What a save's summary adds when it changed where a light is."""
    where = sorted(f["name"] for fields in _ENGINE_WHERE.values() for f in fields
                   if f["name"] in config)
    if not where:
        return ""
    old = " and ".join(where)
    return (f". If that light is already lit, the old {old} stay{'s' if len(where) == 1 else ''} "
            f"in use until the new system next takes the lights")


def engine_refused(what: str, answer: port.SettingsResult) -> DeviceOpError:
    refusal = answer.refusal
    detail = refusal.detail if refusal is not None else "no reason given"
    return DeviceOpError(f"the new system's engine did not {what}: {detail}")


async def engine_lights(engine) -> dict:
    """The engine's GetLights answer: `source` and its `devices`."""
    answer = await engine.get_lights(port.GetLights())
    if not answer.ok:
        raise engine_refused("list its lights", answer)
    result = dict(answer.result or {})
    result["devices"] = [d for d in result.get("devices") or [] if d.get("id")]
    return result


async def engine_listing(engine) -> dict:
    """list_devices' answer for the new system's lights, from the engine's
    own GetLights entries."""
    result = await engine_lights(engine)
    entries = []
    for device in result["devices"]:
        entry = dict(device)
        entry["name"] = entry.get("name") or (entry.get("config") or {}).get("name") or entry["id"]
        entry["timing_offset_ms"] = int(entry.get("timing_offset_ms") or 0)
        entry["categories"] = dict(entry.get("categories") or {})
        entries.append(entry)
    listing = _listing(str(result.get("source") or "live"),
                       sorted(entries, key=lambda e: e["id"]))
    listing["fields"] = {kind: engine_fields(kind, entries) for kind in listing["types"]}
    try:
        catalogue = await engine.own_catalogue()
        listing["category_names"] = sorted(n for n in catalogue.categories if n)
    except (OSError, port.MessageError):
        # LinkDown is an OSError: the names each light carries still show.
        listing["category_names"] = sorted(
            {n for e in entries for names in e["categories"].values() for n in names})
    try:
        status = await engine.get_status(port.GetStatus())
        listing["timing"]["applied_delay_ms"] = dict(status.light_delays_ms)
    except (OSError, port.MessageError):
        listing["timing"]["applied_delay_ms"] = {}
    return listing


def _offset_words(light: str, value: int) -> str:
    direction = ("earlier than the rest of the room" if value < 0
                 else "later than the rest of the room" if value > 0
                 else "with the rest of the room")
    return f"{light} now fires {abs(value)} ms {direction}" if value else f"{light} now fires {direction}"


async def save_on_engine(engine, msg: port.Message) -> dict:
    """One save of the Devices page or of Sonic's device commands, made in
    the new system's engine. Refused the same way today's stores refuse it,
    so the page shows either the same."""
    if isinstance(msg, port.SaveLight):
        if msg.light is None:
            check_device_type(msg.light_type)
        await _refuse_unknown_settings(engine, msg)
        what = "save the light"
        answer = await engine.save_light(msg)
    elif isinstance(msg, port.SetLightOffset):
        value = _whole_ms(msg.timing_offset_ms)
        if not -OFFSET_LIMIT_MS <= value <= OFFSET_LIMIT_MS:
            raise DeviceOpError(f"timing_offset_ms must be between "
                                f"-{OFFSET_LIMIT_MS} and {OFFSET_LIMIT_MS} ms")
        what = "set the light's timing"
        answer = await engine.set_light_offset(msg)
    elif isinstance(msg, port.SetGroupCategories):
        what = "set the groupings"
        answer = await engine.set_group_categories(msg)
    else:
        raise DeviceOpError(f"{msg.KIND} is not a Devices-page save")
    if not answer.ok:
        raise engine_refused(what, answer)
    out = dict(answer.result or {})
    out.update(status="applied", applied="live", system="new")
    if isinstance(msg, port.SaveLight):
        light = (out.get("light") or {}).get("id") or msg.light
        out["device"] = out.get("light") or {"id": light}
        out["summary"] = (f"created {light} ({msg.light_type}) on the new system"
                          if msg.light is None else
                          f"{light}: {', '.join(sorted(msg.config))} saved on the new system"
                          f"{_kept_until_start(msg.config)}")
    elif isinstance(msg, port.SetLightOffset):
        value = int(out.get("timing_offset_ms", msg.timing_offset_ms))
        out.update(device_id=msg.light, timing_offset_ms=value)
        out["summary"] = f"{_offset_words(msg.light, value)}, on the new system"
    else:
        named = list(msg.categories)
        out.update(virtual_id=msg.group, categories=named)
        out["summary"] = (f"{msg.group} is now in {', '.join(named) if named else 'no category'}"
                          f", on the new system")
    return out


# ── writing devices ─────────────────────────────────────────────────────────

def _validated(device_type: str, config: dict) -> dict:
    try:
        return device_schema.validate_config(device_type, config)
    except KeyError:
        raise DeviceOpError(
            f"unknown device type {device_type!r}",
            known_types=device_schema.device_types())
    except Exception as exc:
        raise DeviceOpError(f"device config rejected by the driver's own "
                            f"schema: {exc}")


def check_device_type(device_type: str) -> None:
    if device_type not in device_schema.device_types():
        raise DeviceOpError(f"unknown device type {device_type!r}",
                            known_types=device_schema.device_types())


async def create_device(device_type: str, config: dict) -> dict:
    """Create a device (and the virtual that renders onto it). Live: the
    vendored Devices.add_new_device, the same call the fork's own create
    endpoint makes. Stored: the same validated entry appended to the
    fx-live config, with the matching span virtual, so the next activation
    brings it up."""
    check_device_type(device_type)
    name = (config or {}).get("name")
    if not name:
        raise DeviceOpError("a device needs a name")
    host = _live_host_for("create it")
    if host is not None:
        from fx import facade
        resp = await facade.handle("POST", "/api/devices",
                                   json={"type": device_type, "config": dict(config)})
        if resp.status_code != 200:
            raise DeviceOpError(_reason(resp))
        device = resp.json().get("device") or {}
        return {"status": "applied", "applied": "live", "device": device,
                "summary": f"created {device.get('id')} ({device_type}) on the "
                           f"running room"}

    validated = _validated(device_type, config)
    raw = _read_stored_config()
    from fx.utils import generate_id
    device_id = generate_id(str(name))
    existing = {d.get("id") for d in raw["devices"]}
    if device_id in existing:
        raise DeviceOpError(f"a device named {name!r} already exists "
                            f"(id {device_id})")
    raw["devices"].append({"id": device_id, "type": device_type,
                           "config": dict(validated)})
    pixel_count = int(validated.get("pixel_count") or 1)
    raw["virtuals"].append({
        "id": device_id, "is_device": device_id, "auto_generated": False,
        "config": {"name": str(name),
                   "icon_name": validated.get("icon_name", "mdi:led-strip"),
                   "mapping": "span", "rows": 1},
        "segments": [[device_id, 0, max(0, pixel_count - 1), False]],
    })
    _write_stored_config(raw)
    return {"status": "applied", "applied": "stored", "device_id": device_id,
            "summary": f"created {device_id} ({device_type}) in the stored "
                       f"fx-live config — it comes up at the next activation, "
                       f"the room is not running right now"}


def _reason(resp) -> str:
    try:
        body = resp.json()
    except Exception:
        return f"the live host refused the write (HTTP {resp.status_code})"
    return ((body.get("payload") or {}).get("reason")
            or body.get("reason") or f"HTTP {resp.status_code}")


async def update_device(device_id: str, config: dict) -> dict:
    """Merge a partial config into one device. Live: the vendored
    update_config (which revalidates, re-segments its virtuals and
    re-activates them) plus the vendored save_config. Stored: the merged
    config revalidated against the same schema and written back."""
    if not isinstance(config, dict) or not config:
        raise DeviceOpError("nothing to change")
    host = _live_host_for("change it")
    if host is not None:
        from fx import facade
        resp = await facade.handle("PUT", f"/api/devices/{device_id}",
                                   json={"config": dict(config)})
        if resp.status_code != 200:
            raise DeviceOpError(_reason(resp))
        return {"status": "applied", "applied": "live",
                "device": resp.json().get("device") or {},
                "summary": f"{device_id}: {', '.join(sorted(config))} updated "
                           f"on the running room"}

    raw = _read_stored_config()
    for entry in raw["devices"]:
        if entry.get("id") == device_id:
            merged = {**(entry.get("config") or {}), **config}
            entry["config"] = dict(_validated(entry.get("type"), merged))
            _write_stored_config(raw)
            return {"status": "applied", "applied": "stored",
                    "device_id": device_id, "config": entry["config"],
                    "summary": f"{device_id}: {', '.join(sorted(config))} "
                               f"written to the stored fx-live config — the "
                               f"room is not running right now, so it lands "
                               f"at the next activation"}
    raise DeviceOpError(f"no device {device_id!r}")


def _device_name(name: str) -> str:
    if not name or not str(name).strip():
        raise DeviceOpError("a device needs a name")
    return str(name)


async def rename_device(device_id: str, name: str) -> dict:
    return await update_device(device_id, {"name": _device_name(name)})


def _whole_ms(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DeviceOpError(f"timing_offset_ms must be a whole number of "
                            f"milliseconds, got {value!r}")


def set_timing_offset_ms(device_id: str, value: int) -> dict:
    """His timing field. Written to SPECTRA's own per-device store and
    pushed into the render pipeline immediately — nothing to restart, and
    it works whether or not the stack is up (an offset with no host is
    simply inert until one exists)."""
    value = _whole_ms(value)
    if not -OFFSET_LIMIT_MS <= value <= OFFSET_LIMIT_MS:
        raise DeviceOpError(f"timing_offset_ms must be between "
                            f"-{OFFSET_LIMIT_MS} and {OFFSET_LIMIT_MS} ms")
    device_settings.set_timing_offset_ms(device_id, value)
    from fx import device_timing
    return {"status": "applied", "device_id": device_id,
            "timing_offset_ms": value,
            "applied_delay_ms": device_timing.delays_ms(),
            "summary": _offset_words(device_id, value)}


# ── Sonic operations (the device domain) ────────────────────────────────────

def _guarded(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DeviceOpError as exc:
            return exc.as_rejection()
    return run


def _guarded_async(fn):
    @functools.wraps(fn)
    async def run(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except DeviceOpError as exc:
            return exc.as_rejection()
    return run


@_guarded_async
async def _op_list_devices() -> dict:
    return await list_devices()


@_guarded
def _op_get_device_params(device_type: str) -> dict:
    try:
        return {"type": device_type, "fields": device_schema.fields_for(device_type)}
    except KeyError:
        raise DeviceOpError(f"unknown device type {device_type!r}",
                            known_types=device_schema.device_types())


# Sonic's changes are the music program's, so they reach the engine through the
# port; the functions above are what the engine does with them.

@_guarded_async
async def _op_create_device(type: str, config: dict) -> dict:  # noqa: A002
    return await light_engine().apply(port.SaveLight(
        port.plain_copy(config or {}), light_type=type))


@_guarded_async
async def _op_update_device(device_id: str, config: dict) -> dict:
    if not isinstance(config, dict) or not config:
        raise DeviceOpError("nothing to change")
    return await light_engine().apply(port.SaveLight(
        port.plain_copy(config), light=device_id))


@_guarded_async
async def _op_rename_device(device_id: str, name: str) -> dict:
    return await light_engine().apply(port.SaveLight(
        {"name": _device_name(name)}, light=device_id))


@_guarded
def _op_set_device_timing_offset(device_id: str, timing_offset_ms: int) -> dict:
    return light_engine().apply_now(port.SetLightOffset(
        device_id, _whole_ms(timing_offset_ms)))


@_guarded
def _op_set_device_categories(virtual_id: str, categories: list[str]) -> dict:
    return light_engine().apply_now(port.SetGroupCategories(
        virtual_id, port.plain_copy(categories or [])))


@_guarded
def _op_list_device_categories() -> dict:
    return list_device_categories()


@_guarded
def _op_create_device_category(name: str, virtuals: Optional[list[str]] = None,
                                effects: Optional[list[str]] = None,
                                parent: Optional[str] = None,
                                role: Optional[str] = None) -> dict:
    return light_engine().apply_now(port.CreateCategory(
        name, groups=port.plain_copy(virtuals), effects=port.plain_copy(effects),
        parent=parent, role=role))


@_guarded
def _op_rename_device_category(name: str, new_name: str) -> dict:
    return light_engine().apply_now(port.RenameCategory(name, new_name))


@_guarded
def _op_delete_device_category(name: str) -> dict:
    return light_engine().apply_now(port.DeleteCategory(name))


OPERATIONS: dict[str, SonicOperation] = {
    "list_devices": SonicOperation(
        name="list_devices", domain="device", kind="read",
        summary="Every device in the room — type, full config, the virtuals "
                "it renders, their groupings, and its timing offset.",
        instructions=(
            "Call this first for anything device-related: it returns each "
            "device's id (what every other device operation takes), its "
            "current config values, the virtual ids its segments back, which "
            "categories those virtuals are in, and the complete parameter "
            "list for every device type. `source` is 'live' when the room is "
            "running (edits reach the fixtures immediately) or 'stored' when "
            "it is not (edits are written to the fx-live config and land at "
            "the next activation) — say which one when reporting back. "
            "`system` is 'new' while the new lighting system holds the "
            "lights: the list is then that system's own, and every device "
            "operation reads and saves there and says so in its summary — "
            "pass that on. If its engine did not answer a save in time, "
            "call list_devices again before trying twice: the save may "
            "have landed."),
        input_schema={"type": "object", "properties": {},
                      "additionalProperties": False},
        handler=_op_list_devices),
    "get_device_params": SonicOperation(
        name="get_device_params", domain="device", kind="read",
        summary="The full tunable parameter list for one device TYPE, read "
                "off the driver's own schema.",
        instructions=(
            "type is one of the six vendored types (wled, hue, e131, ddp, "
            "udp, dummy). Each field comes back with its kind, whether it is "
            "required, its default, its bounds or choices, and the driver's "
            "own description. This is read from the real validator, so a "
            "value it accepts here is a value the device will accept. With "
            "`system` 'new' the fields are the ones the new system uses for "
            "its lights of that type, under its own names (a WLED's address "
            "is address); it sends no defaults or bounds, and refuses a "
            "value it cannot use."),
        input_schema={
            "type": "object",
            "properties": {"device_type": {
                "type": "string", "enum": device_schema.device_types()}},
            "required": ["device_type"], "additionalProperties": False},
        handler=_op_get_device_params),
    "create_device": SonicOperation(
        name="create_device", domain="device", kind="write",
        summary="Create a new device (and the virtual that renders onto it).",
        instructions=(
            "Call get_device_params for the type first and supply at least "
            "every required field — the server re-validates against the "
            "driver's own schema and rejects anything it would not accept. "
            "With the room running this creates the device live; with the "
            "room down it is written to the stored fx-live config and comes "
            "up at the next activation. The result's `applied` field says "
            "which happened — report it, never assume 'live'."),
        input_schema={
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": device_schema.device_types()},
                "config": {"type": "object",
                           "description": "Config values for this device type; "
                                          "'name' is always required."},
            },
            "required": ["type", "config"], "additionalProperties": False},
        handler=_op_create_device),
    "update_device": SonicOperation(
        name="update_device", domain="device", kind="write",
        summary="Change one or more config values on one existing device.",
        instructions=(
            "config is a PARTIAL patch — only the keys you name change; "
            "everything else is left exactly as it was. Keys must be ones "
            "get_device_params lists for that device's type. Same live/"
            "stored behaviour and the same `applied` field as create_device. "
            "On the new system a light that is already lit keeps its old "
            "address, hardware ID, bridge or area in use until that system "
            "next takes the lights; the summary says so — pass that on."),
        input_schema={
            "type": "object",
            "properties": {"device_id": {"type": "string"},
                           "config": {"type": "object"}},
            "required": ["device_id", "config"], "additionalProperties": False},
        handler=_op_update_device),
    "rename_device": SonicOperation(
        name="rename_device", domain="device", kind="write",
        summary="Rename one device (its friendly name, the 'name' config key).",
        instructions=(
            "This changes the device's display name only — its id, its "
            "virtuals and its groupings are untouched."),
        input_schema={
            "type": "object",
            "properties": {"device_id": {"type": "string"},
                           "name": {"type": "string"}},
            "required": ["device_id", "name"], "additionalProperties": False},
        handler=_op_rename_device),
    "set_device_timing_offset": SonicOperation(
        name="set_device_timing_offset", domain="device", kind="write",
        summary="Set one device's timing offset in milliseconds — NEGATIVE "
                "MEANS IT FIRES EARLIER, positive later, 0 unchanged.",
        instructions=(
            "His convention, exactly: negative is that it fires earlier. "
            f"Range -{OFFSET_LIMIT_MS} to {OFFSET_LIMIT_MS} ms. Only "
            "DIFFERENCES between devices matter — shifting every device by "
            "the same amount changes nothing at all, because a fixture can "
            "only be made to wait: 'earlier' for one device is implemented "
            "as delay for the others, and the earliest device is never "
            "delayed. This therefore cannot move the room as a whole against "
            "the music; that is the room's own A/V sync lead, a different "
            "setting with the OPPOSITE sign convention. Takes effect on the "
            "next rendered frame, no restart."),
        input_schema={
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "timing_offset_ms": {
                    "type": "integer", "minimum": -OFFSET_LIMIT_MS,
                    "maximum": OFFSET_LIMIT_MS,
                    "description": "Negative = this device fires EARLIER."},
            },
            "required": ["device_id", "timing_offset_ms"],
            "additionalProperties": False},
        handler=_op_set_device_timing_offset),
    "set_device_categories": SonicOperation(
        name="set_device_categories", domain="device", kind="write",
        summary="Set exactly which groupings (categories) one virtual "
                "belongs to.",
        instructions=(
            "Groupings are per VIRTUAL, not per device — list_devices shows "
            "each device's virtual ids and their current categories. Pass "
            "the complete list you want that virtual to be in; anything "
            "omitted is removed. Every name must already exist — this never "
            "invents a category, because a typo would file a light "
            "somewhere nothing looks."),
        input_schema={
            "type": "object",
            "properties": {"virtual_id": {"type": "string"},
                           "categories": {"type": "array",
                                          "items": {"type": "string"}}},
            "required": ["virtual_id", "categories"],
            "additionalProperties": False},
        handler=_op_set_device_categories),
    "list_device_categories": SonicOperation(
        name="list_device_categories", domain="device", kind="read",
        summary="Every device category — id, name, parent, its virtuals, "
                "its curated effect list, and role.",
        instructions=(
            "Call this before creating, renaming or deleting a category, "
            "so a name can be matched against what already exists. "
            "list_devices already shows each device's own categories; this "
            "is the category-first view, for managing the categories "
            "themselves. With `system` 'new' they are the new system's own, "
            "and `effects` is every effect the category may run."),
        input_schema={"type": "object", "properties": {},
                      "additionalProperties": False},
        handler=_op_list_device_categories),
    "create_device_category": SonicOperation(
        name="create_device_category", domain="device", kind="write",
        summary="Create a new, empty-by-default device category (grouping).",
        instructions=(
            "name must not already be in use (case-insensitive) — this "
            "never overwrites or silently renames an existing category; "
            "report the refusal if one already carries that name. "
            "`virtuals` optionally lists the virtual ids to put in it right "
            "away (the same thing set_device_categories would do "
            "afterward) — list_devices shows each device's virtual id. "
            "`parent` optionally names an existing category this one "
            "nests under. `effects` and `role` are rarely needed — leave "
            "them out unless asked for specifically."),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "virtuals": {"type": "array", "items": {"type": "string"},
                             "description": "Virtual ids to put in the new "
                                            "category immediately."},
                "effects": {"type": "array", "items": {"type": "string"}},
                "parent": {"type": "string",
                           "description": "Name of an existing category to "
                                          "nest this one under."},
                "role": {"type": "string",
                         "description": "Rarely set; 'ambient' is the only "
                                        "value in real use today."},
            },
            "required": ["name"], "additionalProperties": False},
        handler=_op_create_device_category),
    "rename_device_category": SonicOperation(
        name="rename_device_category", domain="device", kind="write",
        summary="Rename an existing device category.",
        instructions=(
            "name is matched by exact id, exact name, or a close match "
            "(a near-tie between two categories is refused rather than "
            "guessed — ask which one). new_name must not already be in "
            "use by another category. Its virtuals, effects, parent and "
            "role are untouched."),
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"},
                           "new_name": {"type": "string"}},
            "required": ["name", "new_name"], "additionalProperties": False},
        handler=_op_rename_device_category),
    "delete_device_category": SonicOperation(
        name="delete_device_category", domain="device", kind="write",
        summary="Delete a device category outright.",
        instructions=(
            "name is matched the same way as rename_device_category. This "
            "removes the category itself — the virtuals it held are not "
            "deleted or changed anywhere else, they simply stop being "
            "members of this (now-gone) category. Any category nested "
            "under this one moves to top-level rather than being left "
            "pointing at a dead parent. There is no undo for this beyond "
            "creating the category again and re-adding its virtuals, so "
            "confirm with him before calling it on a category that still "
            "holds virtuals."),
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"], "additionalProperties": False},
        handler=_op_delete_device_category),
}


def _engine_console():
    from spectra.services import device_engine_console
    return device_engine_console


OPERATIONS = light_system.by_system(OPERATIONS, _engine_console)
