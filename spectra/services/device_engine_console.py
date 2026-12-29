"""SONIC'S DEVICE COMMANDS ON THE NEW SYSTEM. While the new system holds the
lights (spectra/services/light_system.py) their settings are the other
engine's, so every operation in device_console.OPERATIONS runs the function
of its name here instead. Each asks the engine through the engine port's
reply face, as the Devices page does (device_console.engine_listing /
save_on_engine), and its answer carries `system` "new" and a summary that
says "on the new system". This process's own light settings and categories
are not written, so they are as they were when today's system takes the
lights back.

What the operations keep to:

  * a save the engine refuses, or does not answer, is a stated rejection in
    its words;
  * a light's settings are named as the engine names them. It stores any
    name it is given and uses only the ones it knows, so a wrong name would
    look saved and change nothing: a setting that none of its lights of that
    type holds is refused here, with the names they do hold;
  * the engine matches a category by its exact name only, so a spoken one is
    matched here first, against the engine's own list and by the rule
    today's system uses (device_console.match_category).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from spectra.engine_port import RemoteEngine, light_engine
from spectra.engine_port import messages as port
from spectra.services import light_system
from spectra.services.device_console import (DeviceOpError, _device_name, _guarded_async,
                                             _whole_ms, check_device_type, engine_lights,
                                             engine_listing, engine_refused, match_category,
                                             save_on_engine)

#: The settings every light of the engine has, whatever its type.
EVERY_LIGHT = ("name", "pixel_count", "refresh_rate")


def _engine() -> RemoteEngine:
    """The new system's engine. The ownership record was read once to come
    here and is read again now: a switch back in between gives today's
    engine, whose settings this module must not touch."""
    engine = light_engine()
    if not isinstance(engine, RemoteEngine):
        raise DeviceOpError("the lights just went back to today's system, so nothing "
                            "changed: ask again")
    return engine


# ── the lights ──────────────────────────────────────────────────────────────

def _setting_names(device_type: str, devices: Iterable[dict]) -> list[str]:
    """The settings the engine keeps for a light of this type, as far as its
    own lights show: it has no list of them to ask for. A setting that holds
    a table (a Hue light's bulbs) is left out, since pairing writes those."""
    held = {name for device in devices if device.get("type") == device_type
            for name, value in (device.get("config") or {}).items()
            if not isinstance(value, (dict, list))}
    return sorted(held.union(EVERY_LIGHT))


def _refuse_unknown_settings(device_type: str, config: dict, devices: list[dict]) -> None:
    known = _setting_names(device_type, devices)
    unknown = sorted(set(config).difference(known))
    if unknown:
        raise DeviceOpError(
            f"the new system's {device_type} lights have no setting named "
            f"{', '.join(unknown)}, so nothing was saved", known_settings=known)


@_guarded_async
async def list_devices() -> dict:
    listing = await engine_listing(_engine())
    listing["fields"] = {kind: [{"name": name} for name in _setting_names(kind, listing["devices"])]
                         for kind in listing["types"]}
    return {**listing, "system": light_system.NEW}


@_guarded_async
async def get_device_params(device_type: str) -> dict:
    check_device_type(device_type)
    devices = (await engine_lights(_engine()))["devices"]
    return {"type": device_type, "system": light_system.NEW,
            "fields": [{"name": name} for name in _setting_names(device_type, devices)]}


@_guarded_async
async def create_device(type: str, config: dict) -> dict:  # noqa: A002
    config = port.plain_copy(config or {})
    check_device_type(type)
    _device_name(config.get("name"))
    engine = _engine()
    _refuse_unknown_settings(type, config, (await engine_lights(engine))["devices"])
    return await save_on_engine(engine, port.SaveLight(config, light_type=type))


@_guarded_async
async def update_device(device_id: str, config: dict) -> dict:
    if not isinstance(config, dict) or not config:
        raise DeviceOpError("nothing to change")
    engine = _engine()
    devices = (await engine_lights(engine))["devices"]
    device = next((d for d in devices if d["id"] == device_id), None)
    if device is not None:
        _refuse_unknown_settings(device["type"], config, devices)
    return await save_on_engine(engine, port.SaveLight(port.plain_copy(config), light=device_id))


@_guarded_async
async def rename_device(device_id: str, name: str) -> dict:
    return await save_on_engine(_engine(), port.SaveLight(
        {"name": _device_name(name)}, light=device_id))


@_guarded_async
async def set_device_timing_offset(device_id: str, timing_offset_ms: int) -> dict:
    return await save_on_engine(_engine(), port.SetLightOffset(
        device_id, _whole_ms(timing_offset_ms)))


@_guarded_async
async def set_device_categories(virtual_id: str, categories: list[str]) -> dict:
    return await save_on_engine(_engine(), port.SetGroupCategories(
        virtual_id, port.plain_copy(categories or [])))


# ── the categories ──────────────────────────────────────────────────────────

async def _categories(engine: RemoteEngine) -> dict[str, dict]:
    """The engine's categories by name. Never the port's fallback, which may
    be this process's own (RemoteEngine.get_catalogue)."""
    try:
        return (await engine.own_catalogue()).categories
    except (OSError, port.MessageError) as exc:
        # LinkDown is an OSError.
        raise DeviceOpError(f"the new system's engine did not list its categories: {exc}")


def _spoken(name: str, categories: dict[str, dict]) -> str:
    """The engine's own name for the category a spoken name means."""
    return match_category(name, [(c.get("id") or n, n) for n, c in categories.items()]).name


def _category_saved(what: str, answer: port.SettingsResult, summary: str, **fields: Any) -> dict:
    if not answer.ok:
        raise engine_refused(what, answer)
    return {**(answer.result or {}), **fields, "status": "applied", "system": light_system.NEW,
            "summary": f"{summary} on the new system"}


@_guarded_async
async def list_device_categories() -> dict:
    categories = await _categories(_engine())
    return {"system": light_system.NEW, "categories": [
        {"id": c.get("id"), "name": name, "parent_id": c.get("parent_id"),
         "virtuals": list(c.get("groups") or []), "effects": list(c.get("effects") or []),
         "role": c.get("role")} for name, c in categories.items()]}


@_guarded_async
async def create_device_category(name: str, virtuals: Optional[list[str]] = None,
                                 effects: Optional[list[str]] = None,
                                 parent: Optional[str] = None,
                                 role: Optional[str] = None) -> dict:
    name = (name or "").strip()
    if not name:
        raise DeviceOpError("name the new category")
    engine = _engine()
    if parent:
        parent = _spoken(parent, await _categories(engine))
    wanted = list(dict.fromkeys(virtuals or []))
    answer = await engine.create_category(port.CreateCategory(
        name, groups=wanted, effects=port.plain_copy(effects), parent=parent or None, role=role))
    return _category_saved(
        "create the category", answer,
        f"created category {name!r}" + (f" with {', '.join(wanted)}" if wanted else ""),
        virtuals=wanted)


@_guarded_async
async def rename_device_category(name: str, new_name: str) -> dict:
    new_name = (new_name or "").strip()
    if not new_name:
        raise DeviceOpError("name the category's new name")
    engine = _engine()
    old_name = _spoken(name, await _categories(engine))
    answer = await engine.rename_category(port.RenameCategory(old_name, new_name))
    return _category_saved("rename the category", answer,
                           f"renamed {old_name!r} to {new_name!r}", old_name=old_name)


@_guarded_async
async def delete_device_category(name: str) -> dict:
    engine = _engine()
    categories = await _categories(engine)
    name = _spoken(name, categories)
    held = list(categories[name].get("groups") or [])
    answer = await engine.delete_category(port.DeleteCategory(name))
    return _category_saved("delete the category", answer,
                           f"deleted category {name!r}"
                           + (f" (it held {', '.join(held)})" if held else ""), virtuals=held)
