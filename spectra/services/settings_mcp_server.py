"""Sonic's MCP TOOL SURFACE for the "cli" (subscription) settings-agent
backend (spectra/services/settings_agent_cli.py) -- a stdio MCP server
exposing EXACTLY the operations declared in settings_agent.ALL_OPERATIONS
(settings_console.OPERATIONS + scene_console.OPERATIONS + the
list_operations meta-tool -- widened 2026-08-15 to cover Sonic's scene/
flare authority alongside the original five settings), dispatching every
one of them to settings_agent._dispatch(), the SAME exhaustive
name -> operation lookup the Anthropic-API backend's tool loop already
uses (settings_agent.py's own docstring: "There is no third source of
tool names"). This file adds no authority of its own -- it is a wire
adapter from MCP's stdio protocol onto that one, already-proven dispatch
function, so a CLI-driven agent and an API-driven agent can never diverge
in what either is allowed to do.

Spawned as a SUBPROCESS by `claude -p` itself (see settings_agent_cli.py's
_mcp_config_json(), which names this module by its `python -m` path in
the inline --mcp-config it builds) -- never imported into the main
FastAPI process. Its only job is to exist as a standalone entry point:

    python -m spectra.services.settings_mcp_server

CWD-INDEPENDENT ON PURPOSE (live production defect, 2026-08-15, found by
firstmate: `claude -p` runs with its cwd set to settings_agent_cli.py's
dedicated clean workdir -- see that module's docstring for why that
directory must stay empty -- and does NOT honour the per-server `cwd`
this module's --mcp-config entry used to declare; the subprocess it spawns
inherits the PARENT `claude` process's cwd instead. `python -m` resolves
imports off the CURRENT WORKING DIRECTORY, not this file's own location,
so `import spectra` silently failed with the server launched from that
clean workdir -- reproduced by hand: `python -m
spectra.services.settings_mcp_server` succeeds from the repo root and
raises `ModuleNotFoundError: No module named 'spectra'` from the clean
workdir. The fix is entirely LOCAL to this file -- the two lines below
insert this file's own resolved repo root into sys.path before importing
spectra, so the module works regardless of the spawning process's cwd,
regardless of whether any --mcp-config field the CLI does or doesn't
honour changes in a future version, and regardless of `-m` vs. a direct
script path. This does NOT touch, weaken, or route around the clean
workdir requirement itself: that directory governs the `claude` PROCESS's
OWN cwd, used only for ITS auto-discovery of a project's
`.claude/settings.json` hooks and `.mcp.json`/`CLAUDE.md` (the actual
hole `_workdir()` guards) -- a completely different mechanism from this
file's own sys.path, which affects nothing outside this one Python
process's own import resolution.

Every tool function below is a thin, HAND-WRITTEN wrapper -- one per
settings_agent.ALL_OPERATIONS entry -- because the `mcp` package's
add_tool() builds its JSON schema by introspecting a real Python function
signature (no programmatic "register from a dict" path), so the dynamic,
data-driven declaration sonic_ops.SonicOperation gives the API backend
can't be replayed here without synthesizing function objects at runtime --
a fragility not worth taking on for a backend that is itself dark, default
OFF, and not yet authorised against his real account (see settings_agent_
cli.py's module docstring). `test_settings_mcp_server_starts_from_a_clean_
cwd` (tests/test_settings_agent_cli.py) asserts this file's registered
tool NAMES equal set(settings_agent.ALL_OPERATIONS) exactly -- forgetting
to add a wrapper here fails that test (and, in production, fails
_verify_tool_manifest()'s live manifest check, refusing the whole turn
rather than silently under-exposing a capability).

Every `key`/`type`/`jump` parameter below is typed as a Literal built from
the real registry (settings_console.SETTINGS_REGISTRY /
scene_console.SCENE_SETTINGS_REGISTRY) or the real pydantic model
(FlareKind) at import time, not re-typed by hand -- the same enum
constraint the Anthropic-API path's JSON schemas declare (also read from
those same registries), kept in sync automatically because both read the
one source rather than each other. The enum is defense-in-depth only:
settings_agent._dispatch() / settings_console.apply_change() /
scene_console's apply_* functions re-validate every key/value server-side
regardless of what any schema advertised, exactly as they do for the API
backend -- see data/spectra-console-subscription-backend/report.md for
the live re-proof (out-of-range, unknown-key, and malformed-type all
rejected through this exact path, with a JSON tool schema that
deliberately omitted the enum, to prove the mechanism -- not client-side
schema policing -- is what refuses)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal, Optional, Union

# Must run before the `spectra.services` import below -- see module
# docstring's "CWD-INDEPENDENT ON PURPOSE" section. This file lives at
# <repo_root>/spectra/services/settings_mcp_server.py, so its own resolved
# path (never the process's cwd) is what locates the repo root.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp.server import MCPServer  # noqa: E402

from spectra.services import (  # noqa: E402
    absorb_console,
    analysis_console,  # noqa: F401 — its operation is wrapped below
    color_meanings,
    device_console,
    drop_console,  # noqa: F401 — its operations are wrapped below
    house_console,
    jukebox_console,
    lock_console,
    lyric_console,
    room_effect_console,
    scene_console,
    settings_agent,
    settings_console,
    show_console,
)
from spectra.models import scene as scene_model  # noqa: E402
from fx import device_schema  # noqa: E402

_KeyEnum = Literal[tuple(sorted(settings_console.SETTINGS_REGISTRY))]
_SceneKeyEnum = Literal[tuple(sorted(scene_console.SCENE_SETTINGS_REGISTRY))]
_FlareTypeEnum = Literal["drift_jump", "momentary", "permanent",
                         "pulse_flash", "pulse_flip", "big_fish",
                         "sauron_surge", "word_shape"]
_JumpEnum = Literal["color_set", "dice"]
# Built from the model's own closed tuple, never re-typed (sonic-ops skill,
# step 6): a fifth class arriving in models/scene.py reaches Sonic for free.
_ResponseClassEnum = Literal[tuple(scene_model.RESPONSE_CLASSES)]
_PreDropKindEnum = Literal[tuple(scene_console._PRE_DROP_KINDS)]
_CopyFieldEnum = Literal[tuple(scene_console.COPYABLE_DEVICE_ENTRY_FIELDS)]
_DeviceTypeEnum = Literal[tuple(device_schema.device_types())]
_RoomEffectKeyEnum = Literal[tuple(list(room_effect_console.KNOBS)
                                   + ["name", "carrier_ids"])]
_ArmTriggerEnum = Literal[tuple(show_console.TRIGGER_CHOICES)]
_TargetKindEnum = Literal[tuple(show_console.TARGET_KIND_CHOICES)]
_DeviceStateEnum = Literal[tuple(show_console.STATE_CHOICES)]
_CueLevelEnum = Literal[tuple(show_console.CUE_LEVEL_CHOICES)]
_ShowUntilEnum = Literal[tuple(show_console.UNTIL_CHOICES)]
_FlaresEnum = Literal[tuple(show_console.FLARES_CHOICES)]
_HouseKeyEnum = Literal[tuple(sorted(house_console.MODE_SETTINGS))]
_HouseTargetEnum = Literal[tuple(house_console.TARGET_KIND_CHOICES)]
_HueLookEnum = Literal[tuple(house_console.HUE_LOOK_CHOICES)]
_PoolEnum = Literal[tuple(house_console.POOL_CHOICES)]
_PoolMixEnum = Literal[tuple(house_console.POOL_MIX_CHOICES)]
_HouseEnergyKeyEnum = Literal[tuple(house_console.ENERGY_KEYS)]
_VoiceStateEnum = Literal[tuple(house_console.VOICE_STATES)]
_DropHandleEnum = Literal["lull", "charge"]
_DropReviewChoiceEnum = Literal["keep", "take"]
_DropPartEnum = Literal[tuple(drop_console.PART_CHOICES)]
_PreDropPlaceEnum = Literal[tuple(drop_console.PRE_DROP_PLACES)]
_PreDropKindEnum = Literal[tuple(drop_console.PRE_DROP_KINDS)]
_LockKeyEnum = Literal[tuple(lock_console.KEYS)]
_AbsorbKeyEnum = Literal[tuple(absorb_console.SETTING_KEYS)]
_JukeboxPresetEnum = Literal[tuple(jukebox_console.PRESETS)]
_JukeboxSimProgramEnum = Literal[tuple(jukebox_console.SIM_PROGRAMS)]
_LyricTargetKindEnum = Literal[tuple(lyric_console.TARGET_KINDS)]
_LyricListEnum = Literal[tuple(lyric_console.LIST_KINDS)]

mcp = MCPServer("settings-console")


async def _call(op_name: str, /, **kwargs: Any) -> dict:
    """`op_name` is POSITIONAL-ONLY (the `/` marker) -- LIVE PRODUCTION
    DEFECT, found 2026-08-15 running the adversarial set against the real
    model on the deployed CLI backend: every wrapper below whose own tool
    happens to have a parameter also called `name` (create_scene,
    get_flare_kind, set_flare_kind, remove_flare_kind, overwrite_scene,
    list_operations) called `_call("op", name=name, ...)` -- and because
    this function's own first parameter used to be a plain keyword-or-
    positional `name: str`, that keyword `name=` collided with it:
    `_call() got multiple values for argument 'name'`, TypeError, on
    every single call to any of those six tools. Caught live because the
    real Sonnet model, given the real broken tool, reported the failure
    HONESTLY instead of fabricating success (see tests/
    test_settings_agent_cli.py::test_settings_mcp_server_actually_invokes_
    every_tool_without_a_python_level_argument_error) -- the offline
    proof (test_settings_mcp_server_starts_from_a_clean_cwd) only ever
    listed tool schemas over MCP, never actually INVOKED a wrapped
    function with real arguments, so this whole class of bug had no
    offline coverage until now. `/` makes this the LAST time a future
    tool's own kwarg name can collide with this dispatcher's own argument
    name, whatever that kwarg is called -- not just a fix for `name`.

    FORWARDED, NOT RUN HERE (Light Show room proof D1, 2026-10-04): this
    is a separate interpreter with no live light stack and its own copies
    of every in-process cache, so a Light Show fire here refused "live
    stack is not up" and an arm here was silently overwritten by the main
    process ("Armed" for something that never existed). When the CLI
    backend launched us it names the main process's dispatch route; every
    call goes there and runs the SAME _dispatch(). Unreachable is a stated
    rejection -- never a local fallback that would quietly do the wrong
    thing in the wrong process. Without the variable (a developer running
    this module by hand, the offline tests) it dispatches in-process."""
    import os
    url = os.getenv(settings_agent.DISPATCH_URL_ENV)
    if not url:
        return await settings_agent._dispatch(op_name, kwargs)
    import httpx
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                url, json={"name": op_name, "args": kwargs},
                headers={"X-Sonic-Dispatch-Token":
                         os.getenv(settings_agent.DISPATCH_TOKEN_ENV, "")})
    except Exception as exc:  # noqa: BLE001
        return {"status": "rejected",
                "reason": (f"{op_name!r} did not run: Disco Lights' main process "
                           f"could not be reached ({type(exc).__name__}: {exc})")}
    if resp.status_code != 200:
        return {"status": "rejected",
                "reason": (f"{op_name!r} did not run: Disco Lights' main process "
                           f"answered HTTP {resp.status_code}")}
    try:
        return resp.json()
    except ValueError:
        return {"status": "rejected",
                "reason": f"{op_name!r}: unreadable answer from Disco Lights"}


@mcp.tool()
async def list_operations(domain: Optional[str] = None, name: Optional[str] = None) -> dict:
    """Discover what Sonic can currently do -- every declared operation
    across every domain (settings, scene, device), or full detail for one named
    operation. Call first if unsure what's available or how to call it."""
    return await _call("list_operations", domain=domain, name=name)


@mcp.tool()
async def get_settings() -> dict:
    """Read every settings-console setting's current value, type, unit, and legal range/choices."""
    return await _call("get_settings")


@mcp.tool()
async def set_setting(key: _KeyEnum, value: Any) -> dict:
    """Change ONE declared room-wide setting. The server validates the key
    and value against its declared range/choices server-side and rejects
    anything outside them -- this is the only way this agent can change
    anything."""
    return await _call("set_setting", key=key, value=value)


@mcp.tool()
async def get_force_pins() -> dict:
    """Read whether Force Scene and Force Colour are pinned right now,
    and to what."""
    return await _call("get_force_pins")


@mcp.tool()
async def set_force_scene(enabled: bool, scene: Optional[str] = None) -> dict:
    """Turn Force Scene on (pinned to a named scene, tolerating a dropped
    qualifier like 'V2') or off."""
    return await _call("set_force_scene", enabled=enabled, scene=scene)


@mcp.tool()
async def set_force_color(enabled: bool, target: Optional[str] = None) -> dict:
    """Turn Force Colour on (pinned to a named colour set or group) or off."""
    return await _call("set_force_color", enabled=enabled, target=target)


@mcp.tool()
async def get_music_device_allowlist() -> dict:
    """Read which Spotify Connect device names let the house switch from
    standard lighting to music-reactive lighting."""
    return await _call("get_music_device_allowlist")


@mcp.tool()
async def set_music_device_allowlist(devices: list[str]) -> dict:
    """Replace the WHOLE list of Spotify Connect device names that let the
    house go music-reactive (his usual ones are "Serenity" and "Serenity
    guest"); music on any other device is ignored. Call
    get_music_device_allowlist first if you only need to add or remove one
    name."""
    return await _call("set_music_device_allowlist", devices=devices)


@mcp.tool()
async def list_scenes() -> dict:
    """List every scene's id, name, and labels -- never the full scene."""
    return await _call("list_scenes")


@mcp.tool()
async def get_scene_settings(scene_id: str) -> dict:
    """Read one scene's settable settings with their current values and legal ranges."""
    return await _call("get_scene_settings", scene_id=scene_id)


@mcp.tool()
async def list_flare_kinds(scene_id: str) -> dict:
    """List a scene's named flare kinds (summary only, not full parameter
    detail). Each carries `attached_to`, the response classes whose bands
    reference it -- empty means declared and never fires."""
    return await _call("list_flare_kinds", scene_id=scene_id)


@mcp.tool()
async def get_flare_kind(scene_id: str, name: str) -> dict:
    """Read one named flare kind's full definition on one scene, plus
    `attachments` (every band referencing it: class, Energy window, scale,
    lane) and the scene's own advisory `warnings`."""
    return await _call("get_flare_kind", scene_id=scene_id, name=name)


@mcp.tool()
async def list_scene_params(scene_id: str) -> dict:
    """List the parameter NAMES available on one scene's devices, grouped
    by effect -- cheap, names only, no detail."""
    return await _call("list_scene_params", scene_id=scene_id)


@mcp.tool()
async def get_param_info(effect_type: str, name: str) -> dict:
    """Full detail for ONE named parameter on ONE effect: what it does,
    its type, and its legal range -- read live from the real effect
    definition."""
    return await _call("get_param_info", effect_type=effect_type, name=name)


@mcp.tool()
async def create_scene(name: str, labels: Optional[list[str]] = None) -> dict:
    """Create a new, empty scene shell with a name -- always a fresh id,
    can never overwrite an existing scene."""
    return await _call("create_scene", name=name, labels=labels)


@mcp.tool()
async def set_scene_setting(scene_id: str, key: _SceneKeyEnum, value: Any) -> dict:
    """Change ONE declared setting on ONE existing scene. The server
    re-validates the key and value against that scene's own declared
    range and rejects anything outside them."""
    return await _call("set_scene_setting", scene_id=scene_id, key=key, value=value)


@mcp.tool()
async def get_scene_entry_params(scene: str, target: str) -> dict:
    """Read one scene device entry's effect parameters, with their current
    stored value (or default) and legal range — e.g. Pulse's settings on a
    scene's Singles entry."""
    return await _call("get_scene_entry_params", scene=scene, target=target)


@mcp.tool()
async def set_scene_entry_param(scene: str, target: str, name: str, value: Any) -> dict:
    """Change ONE effect parameter's value on ONE device entry of ONE
    scene. Replaces a ⚡ binding (dice/intensity/random) with the plain
    value given, rather than refusing."""
    return await _call("set_scene_entry_param", scene=scene, target=target,
                       name=name, value=value)


@mcp.tool()
async def get_pre_drop_looks(scene: str, target: str) -> dict:
    """Read one scene device entry's PRE-DROP looks: what it plays for a
    spike and a vocal intro pre-drop, the looks its effect offers, and the
    scene's window per kind."""
    return await _call("get_pre_drop_looks", scene=scene, target=target)


@mcp.tool()
async def set_pre_drop_look(scene: str, target: str, kind: _PreDropKindEnum,
                            look: str) -> dict:
    """Choose which PRE-DROP look one scene device entry plays for one kind
    of pre-drop: "auto", "same" (vocal intro only) or a look its effect
    declares."""
    return await _call("set_pre_drop_look", scene=scene, target=target,
                       kind=kind, look=look)


@mcp.tool()
async def set_flare_kind(scene_id: str, name: str, type: _FlareTypeEnum,  # noqa: A002
                         jump: Optional[_JumpEnum] = None,
                         params: Optional[dict] = None,
                         gain: Optional[float] = None,
                         hold_ms: Optional[int] = None,
                         enabled: Optional[bool] = None,
                         trigger_offset_ms: Optional[int] = None,
                         min_intensity: Optional[float] = None) -> dict:
    """Create or update one NAMED flare kind on one scene, matched by name.
    enabled=false disables it (never fires automatically); omit to leave
    the current setting alone. trigger_offset_ms is signed ms relative to
    the trigger mark, NEGATIVE = EARLIER; omit to keep the stored value.
    hold_ms is a momentary kind's spike length. min_intensity (0..1) fires
    the kind only ABOVE that intensity (pulse_flip defaults to 0.4).
    pulse_flash / pulse_flip are the Singles' Pulse flash and colour flip.
    big_fish sends one really large fish across the Fish panel behind the
    others (its look is Fish's own big_fish_* settings). sauron_surge
    makes every Sauron eye's flames erupt and burn back (~0.55s).
    word_shape draws a sung word's shape (form, hold, release — the room's
    own Word shape settings); only a Words band fires it.
    On an update, params, gain, jump, hold_ms and min_intensity are
    omit-means-keep too: send only what changes."""
    return await _call("set_flare_kind", scene_id=scene_id, name=name, type=type,
                       jump=jump, params=params, gain=gain, hold_ms=hold_ms,
                       enabled=enabled, trigger_offset_ms=trigger_offset_ms,
                       min_intensity=min_intensity)


@mcp.tool()
async def remove_flare_kind(scene_id: str, name: str) -> dict:
    """Remove one named flare kind from one scene. Refused if still referenced."""
    return await _call("remove_flare_kind", scene_id=scene_id, name=name)


@mcp.tool()
async def attach_flare_kind(scene: str, kind: str,
                            response_class: _ResponseClassEnum,
                            intensity_min: float, intensity_max: float,
                            lane: Optional[str] = None) -> dict:
    """Attach an already-declared flare kind to one response section's
    Energy band (flare/charge/lull/drop/word). "word" is the Words section,
    the only one that fires a word_shape kind -- attaching one there is how
    a Word Shape is switched on for a scene. intensity_min/max are the
    band's own 0..1 window; an exact match joins that band, no overlap
    creates it (and the section when the scene has none), a PARTIAL overlap
    is refused naming the real band. lane pools kinds the engine picks one
    of per fire. The result's `warnings` names a legal-but-inert
    attachment."""
    return await _call("attach_flare_kind", scene=scene, kind=kind,
                       response_class=response_class, intensity_min=intensity_min,
                       intensity_max=intensity_max, lane=lane)


@mcp.tool()
async def detach_flare_kind(scene: str, kind: str,
                            response_class: _ResponseClassEnum) -> dict:
    """Take a flare kind off EVERY band of one response section -- how a
    Word Shape is switched off. Drops a band left with no kinds, and the
    section once it has no bands. The kind stays DECLARED on the scene
    (remove_flare_kind undeclares it). Refused if it is attached to no band
    of that section."""
    return await _call("detach_flare_kind", scene=scene, kind=kind,
                       response_class=response_class)


@mcp.tool()
async def overwrite_scene(scene_id: str, name: Optional[str] = None,
                          labels: Optional[list[str]] = None,
                          settings: Optional[dict] = None,
                          flare_kinds: Optional[list[dict]] = None) -> dict:
    """Wholesale-replace an EXISTING scene's name/labels/settings/
    flare_kinds in one shot -- always backed up (and the backup verified)
    before anything is written; refuses if the backup can't be confirmed."""
    return await _call("overwrite_scene", scene_id=scene_id, name=name, labels=labels,
                       settings=settings, flare_kinds=flare_kinds)


@mcp.tool()
async def copy_scene_device_entry(source: str, destination: str, target: str,
                                  fields: Optional[list[_CopyFieldEnum]] = None,
                                  dry_run: bool = True) -> dict:
    """Copy one device entry (a category's or virtual's initial effect/
    params/color/brightness/drift) from one scene to another. source/
    destination are a scene id or name; target is the category or virtual
    name shown on the Initial Set tab. dry_run defaults true -- it returns
    a before/after diff and saves nothing; call again with dry_run=false
    only once he confirms."""
    return await _call("copy_scene_device_entry", source=source, destination=destination,
                       target=target, fields=fields, dry_run=dry_run)


@mcp.tool()
async def list_scene_backups(scene_id: str) -> dict:
    """List one scene's available restore points: the last 10 edits plus
    the permanent pre-Sonic genesis snapshot."""
    return await _call("list_scene_backups", scene_id=scene_id)


@mcp.tool()
async def get_scene_preview(scene_id: str) -> dict:
    """What actually changed on one scene since its last backup -- read
    from the stored scene and its stored backup, never from memory."""
    return await _call("get_scene_preview", scene_id=scene_id)


@mcp.tool()
async def restore_scene_backup(scene_id: str, backup_id: str) -> dict:
    """Restore one scene to a specific earlier point -- any entry from
    list_scene_backups, or "genesis" for the permanent pre-Sonic snapshot."""
    return await _call("restore_scene_backup", scene_id=scene_id, backup_id=backup_id)


@mcp.tool()
async def undo_last_scene_change() -> dict:
    """Undo the single most recent scene edit Sonic made, across any
    scene -- one action, no scene_id needed."""
    return await _call("undo_last_scene_change")


@mcp.tool()
async def list_devices() -> dict:
    """Every device in the room -- type, full config, the virtuals it
    renders, their groupings, and its timing offset. `source` says whether
    the room is running ('live', edits reach the fixtures now) or not
    ('stored', edits land at the next activation). `system` is 'new' while
    the new lighting system holds the lights: the list is then that
    system's own, and every device tool reads and saves there."""
    return await _call("list_devices")


@mcp.tool()
async def get_device_params(device_type: _DeviceTypeEnum) -> dict:
    """The full tunable parameter list for one device TYPE, read off the
    driver's own schema -- kind, required, default, bounds/choices and the
    driver's own description for each. With `system` 'new', only the names
    of the settings the new system keeps for its lights of that type."""
    return await _call("get_device_params", device_type=device_type)


@mcp.tool()
async def create_device(type: _DeviceTypeEnum, config: dict) -> dict:  # noqa: A002
    """Create a new device (and the virtual that renders onto it). Call
    get_device_params first and supply every required field; the server
    re-validates against the driver's own schema."""
    return await _call("create_device", type=type, config=config)


@mcp.tool()
async def update_device(device_id: str, config: dict) -> dict:
    """Change one or more config values on one existing device. config is a
    PARTIAL patch -- only the keys named change."""
    return await _call("update_device", device_id=device_id, config=config)


@mcp.tool()
async def rename_device(device_id: str, name: str) -> dict:
    """Rename one device (its friendly name). Its id, virtuals and
    groupings are untouched."""
    return await _call("rename_device", device_id=device_id, name=name)


@mcp.tool()
async def set_device_timing_offset(device_id: str, timing_offset_ms: int) -> dict:
    """Set one device's timing offset in milliseconds. NEGATIVE MEANS IT
    FIRES EARLIER, positive later, 0 unchanged. Only differences between
    devices matter -- this can never move the room as a whole."""
    return await _call("set_device_timing_offset", device_id=device_id,
                       timing_offset_ms=timing_offset_ms)


@mcp.tool()
async def set_device_categories(virtual_id: str, categories: list[str]) -> dict:
    """Set exactly which groupings one VIRTUAL belongs to. Pass the complete
    list; anything omitted is removed. Every name must already exist."""
    return await _call("set_device_categories", virtual_id=virtual_id,
                       categories=categories)


@mcp.tool()
async def list_device_categories() -> dict:
    """Every device category -- id, name, parent, its virtuals, its
    curated effect list, and role. Call before creating/renaming/deleting
    one, to match a spoken name against what already exists."""
    return await _call("list_device_categories")


@mcp.tool()
async def create_device_category(name: str, virtuals: Optional[list[str]] = None,
                                  effects: Optional[list[str]] = None,
                                  parent: Optional[str] = None,
                                  role: Optional[str] = None) -> dict:
    """Create a new, empty-by-default device category. name must not
    already be in use. virtuals optionally lists virtual ids to put in it
    right away -- the same thing set_device_categories would do after."""
    return await _call("create_device_category", name=name, virtuals=virtuals,
                       effects=effects, parent=parent, role=role)


@mcp.tool()
async def rename_device_category(name: str, new_name: str) -> dict:
    """Rename an existing device category. name is matched by id, exact
    name, or a close match; new_name must not already be in use."""
    return await _call("rename_device_category", name=name, new_name=new_name)


@mcp.tool()
async def delete_device_category(name: str) -> dict:
    """Delete a device category outright. The virtuals it held are not
    changed anywhere else -- they simply stop belonging to this (now-gone)
    category. A category nested under this one moves to top-level."""
    return await _call("delete_device_category", name=name)


# ── room light-field effects ──────────────────────────────────────────────
# The settable fields of the Room Effects page and nothing else: starting or
# stopping an effect drives his fixtures and holds the room, and running a
# mapping sync needs a phone camera — both excluded by name, see
# spectra/services/room_effect_console.py's docstring.


@mcp.tool()
async def list_rooms() -> dict:
    """Every mapped room -- its fixtures, which of them have a MEASURED light
    footprint, and how much light each one lands. A device in `not_mapped`
    cannot be driven by a room effect until it is mapped, which needs a phone
    camera on the Rooms page."""
    return await _call("list_rooms")


@mcp.tool()
async def list_room_effects() -> dict:
    """Every authored room effect with its knobs' real bounds and units.
    Only 'dim_wave' is built; the other field kinds cannot be created."""
    return await _call("list_room_effects")


@mcp.tool()
async def create_room_effect(room_id: str, name: Optional[str] = None) -> dict:
    """Create a Dim Wave on a room. Always a NEW effect with a fresh id, so
    it can never overwrite an existing one. Does not start it."""
    return await _call("create_room_effect", room_id=room_id, name=name)


@mcp.tool()
async def set_room_effect(effect_id: str, key: _RoomEffectKeyEnum, value: Any) -> dict:
    """Set one field of a room effect: wavelength (axis units, 1.0 = one full
    cycle floor to ceiling), speed (cycles/second, positive travels toward the
    ceiling), depth (how far the trough dips, 0 is an exact no-op), name, or
    carrier_ids (only carriers that room has MAPPED; empty means all of
    them)."""
    return await _call("set_room_effect", effect_id=effect_id, key=key, value=value)


# The Light Show domain (phase 3) — see spectra/services/show_console.py.


@mcp.tool()
async def show_status() -> dict:
    """What the Light Show is doing right now: held fixtures, levels, a
    running room effect, changed settings, running sets, and the full armed
    board (with this song's High/Low, and its next drop/lull/charge, for a
    countdown)."""
    return await _call("show_status")


@mcp.tool()
async def list_show_sets() -> dict:
    """His named Light Show sets, with their step count and kinds. Use this
    to find the exact name/id for fire_show_set/arm_show_set."""
    return await _call("list_show_sets")


@mcp.tool()
async def create_show_set(name: str) -> dict:
    """Create a brand-new, empty Light Show set by name. Always a fresh id
    -- it can never overwrite an existing set."""
    return await _call("create_show_set", name=name)


@mcp.tool()
async def fire_show_set(set_name: str) -> dict:
    """Fire an already-saved Light Show set right now, by id or exact name."""
    return await _call("fire_show_set", set_name=set_name)


@mcp.tool()
async def arm_show_set(set_name: str, on: _ArmTriggerEnum = "scene_change",
                       repeat: bool = False, this_song_only: bool = False,
                       finish_on_mark: bool = True) -> dict:
    """Arm a saved set to fire on the next scene change, on this song's
    High or Low Trigger, or on its next drop, lull or charge. on is
    'scene_change' | 'high' | 'low' | 'drop' | 'lull' | 'charge'."""
    return await _call("arm_show_set", set_name=set_name, on=on, repeat=repeat,
                       this_song_only=this_song_only, finish_on_mark=finish_on_mark)


@mcp.tool()
async def disarm_show(arm: str) -> dict:
    """Disarm one waiting set by its label or arm id -- call show_status
    first if unsure."""
    return await _call("disarm_show", arm=arm)


@mcp.tool()
async def disarm_all_show() -> dict:
    """Disarm every waiting set at once."""
    return await _call("disarm_all_show")


@mcp.tool()
async def hold_device(state: _DeviceStateEnum, target_kind: _TargetKindEnum = "everything",
                      target_name: Optional[str] = None, color: Optional[str] = None,
                      fade_ms: int = 0) -> dict:
    """Hold a fixture, a category, or everything at Steady/Frozen/Dark, or
    return it to Show. color (hex) only matters for 'steady'."""
    return await _call("hold_device", state=state, target_kind=target_kind,
                       target_name=target_name, color=color, fade_ms=fade_ms)


@mcp.tool()
async def dim_device(level: float, target_kind: _TargetKindEnum = "everything",
                     target_name: Optional[str] = None, duration_s: float = 10,
                     fade_in_ms: int = 500, fade_out_ms: int = 1000,
                     until: Literal["time", "scene_change", "released"] = "time") -> dict:
    """Temporarily dim or brighten a fixture, a category, or everything.
    level is a percent; 100 is unchanged."""
    return await _call("dim_device", level=level, target_kind=target_kind,
                       target_name=target_name, duration_s=duration_s,
                       fade_in_ms=fade_in_ms, fade_out_ms=fade_out_ms, until=until)


@mcp.tool()
async def set_pulse_reactivity(reactivity: float, target_kind: _TargetKindEnum = "everything",
                               target_name: Optional[str] = None,
                               until: _ShowUntilEnum = "released", duration_s: float = 30,
                               fade_in_ms: int = 1000, fade_out_ms: int = 1000) -> dict:
    """Turn how strongly Pulse reacts to the music's hits (0 none .. 1 full)
    on a fixture, a category or everything, as a Light Show hold."""
    return await _call("set_pulse_reactivity", reactivity=reactivity,
                       target_kind=target_kind, target_name=target_name, until=until,
                       duration_s=duration_s, fade_in_ms=fade_in_ms,
                       fade_out_ms=fade_out_ms)


@mcp.tool()
async def set_pulse_brightness(floor: float = 0.0, ceiling: float = 1.0,
                               target_kind: _TargetKindEnum = "everything",
                               target_name: Optional[str] = None,
                               until: _ShowUntilEnum = "released", duration_s: float = 30,
                               fade_in_ms: int = 1000, fade_out_ms: int = 1000) -> dict:
    """Keep Pulse between a brightness floor and ceiling (0..1) on a
    fixture, a category or everything, as a Light Show hold."""
    return await _call("set_pulse_brightness", floor=floor, ceiling=ceiling,
                       target_kind=target_kind, target_name=target_name, until=until,
                       duration_s=duration_s, fade_in_ms=fade_in_ms,
                       fade_out_ms=fade_out_ms)


@mcp.tool()
async def set_flares(flares: _FlaresEnum, target_kind: _TargetKindEnum = "everything",
                     target_name: Optional[str] = None,
                     until: _ShowUntilEnum = "released", duration_s: float = 30) -> dict:
    """Switch flares off (also charge/lull/drop) or back on for a fixture,
    a category or everything."""
    return await _call("set_flares", flares=flares, target_kind=target_kind,
                       target_name=target_name, until=until, duration_s=duration_s)


@mcp.tool()
async def end_effect_hold(hold_id: str) -> dict:
    """End one Pulse hold or flares-off switch by its id."""
    return await _call("end_effect_hold", hold_id=hold_id)


@mcp.tool()
async def move_high_low(level: _CueLevelEnum, seconds_into_song: float) -> dict:
    """Move this song's High or Low Trigger to a specific moment, like
    dragging it on the Light Show page. Needs a song actually playing."""
    return await _call("move_high_low", level=level, seconds_into_song=seconds_into_song)


@mcp.tool()
async def end_show() -> dict:
    """End the Light Show: cancel running sets, stop its room effect,
    release every held fixture, and put back every setting it changed."""
    return await _call("end_show")


@mcp.tool()
async def set_ha_volume_absolute(volume: float,
                                 ease_s: Optional[float] = None) -> dict:
    """Set Home Assistant's snap_volume to an exact level (0-100, any
    whole number), as an ad-hoc Light Show step. Calls
    script.music_volume_set. ease_s: seconds the change takes (default
    1.0, 0 = jump at once)."""
    return await _call("set_ha_volume_absolute", volume=volume, ease_s=ease_s)


@mcp.tool()
async def set_ha_volume_relative(delta: float,
                                 ease_s: Optional[float] = None) -> dict:
    """Nudge Home Assistant's snap_volume up or down by a signed step
    (e.g. +8 or -8), as an ad-hoc Light Show step. ease_s: seconds the
    change takes (default 1.0, 0 = jump at once)."""
    return await _call("set_ha_volume_relative", delta=delta, ease_s=ease_s)


@mcp.tool()
async def activate_ha_scene(scene_name: Optional[str] = None) -> dict:
    """Activate any Home Assistant scene, as an ad-hoc Light Show step.
    scene_name may be a full entity id (e.g. "scene.music_mode") or his
    own words for one, matched against Home Assistant's live scene list.
    Omit it to use scene.music_mode, his first scene."""
    return await _call("activate_ha_scene", scene_name=scene_name)


@mcp.tool()
async def list_show_sequences() -> dict:
    """His Show Sequences (ordered, pre-armed sets and Waits). Use this to
    find the exact name for start_show_sequence."""
    return await _call("list_show_sequences")


@mcp.tool()
async def show_sequence_status() -> dict:
    """The running (or last) Show Sequence: state, current item, what it is
    waiting for, what comes next, and the recent log."""
    return await _call("show_sequence_status")


@mcp.tool()
async def start_show_sequence(sequence_name: str, replace: bool = False) -> dict:
    """Start a Show Sequence by name; refused while another runs unless
    replace=true (which stops it first)."""
    return await _call("start_show_sequence", sequence_name=sequence_name, replace=replace)


@mcp.tool()
async def stop_show_sequence() -> dict:
    """Stop the running Show Sequence."""
    return await _call("stop_show_sequence")


@mcp.tool()
async def pause_show_sequence() -> dict:
    """Pause the running Show Sequence (its arm is disarmed, timers stop)."""
    return await _call("pause_show_sequence")


@mcp.tool()
async def resume_show_sequence() -> dict:
    """Resume a paused Show Sequence at its current item."""
    return await _call("resume_show_sequence")


@mcp.tool()
async def next_show_sequence_step() -> dict:
    """Skip the current item of the running Show Sequence without running it."""
    return await _call("next_show_sequence_step")


@mcp.tool()
async def previous_show_sequence_step() -> dict:
    """Step the running Show Sequence back one item and re-arm it."""
    return await _call("previous_show_sequence_step")


@mcp.tool()
async def fire_show_sequence_step() -> dict:
    """Run the current Set item of the running Show Sequence now and move
    on (on a Wait: end the Wait)."""
    return await _call("fire_show_sequence_step")


# The analysis domain: refreshing the analysed cues — see
# spectra/services/analysis_console.py. Dry run first is enforced by the
# mechanism (the apply needs the dry run's plan_id).


@mcp.tool()
async def refresh_analysed_triggers(uri: Optional[str] = None, dry_run: bool = True,
                                    plan_id: Optional[str] = None) -> dict:
    """Refresh analysed triggers -- re-plan the stored analysed scene changes
    for every song (or one song, by spotify:track: URI) under the current
    settings. ALWAYS call with dry_run=true first, tell him the counts, and
    only after he agrees call again with dry_run=false and the dry run's
    plan_id. Only analysed cues are touched; his own triggers and any cue he
    edited or deleted by hand are left alone."""
    return await _call("refresh_analysed_triggers", uri=uri, dry_run=dry_run,
                       plan_id=plan_id)


# Drop sequences (spectra/services/drop_console.py): the playing song's
# charge -> lull -> drop sequences, named by number in song order.


@mcp.tool()
async def list_drop_sequences(uri: Optional[str] = None) -> dict:
    """List the drop sequences (charge -> lull -> drop) on the playing song (or
    one song by spotify:track: URI), numbered in song order, with their state
    and times. Call first, then name a sequence by its number."""
    return await _call("list_drop_sequences", uri=uri)


@mcp.tool()
async def confirm_drop_sequence(sequence: Union[int, Literal["all"]],
                                uri: Optional[str] = None) -> dict:
    """Confirm a drop sequence by its number, or every confident one on the
    song with sequence="all"."""
    return await _call("confirm_drop_sequence", sequence=sequence, uri=uri)


@mcp.tool()
async def dismiss_drop_sequence(sequence: int, uri: Optional[str] = None) -> dict:
    """'Not a drop': dismiss a drop sequence by its number (removes one he
    added). It is never offered again within two beats of there."""
    return await _call("dismiss_drop_sequence", sequence=sequence, uri=uri)


@mcp.tool()
async def move_drop_handle(sequence: int, handle: Literal["charge", "lull", "drop"],
                           by_beats: Optional[float] = None,
                           to_seconds: Optional[float] = None,
                           uri: Optional[str] = None) -> dict:
    """Move the charge, lull or drop of a drop sequence by a number of beats
    (negative = earlier) or to a time in seconds -- exactly one of the two."""
    return await _call("move_drop_handle", sequence=sequence, handle=handle,
                       by_beats=by_beats, to_seconds=to_seconds, uri=uri)


@mcp.tool()
async def add_drop_sequence(drop_seconds: float, lull_seconds: Optional[float] = None,
                            charge_seconds: Optional[float] = None,
                            uri: Optional[str] = None) -> dict:
    """Add a drop sequence of his own at a time in seconds -- a missing
    lull/charge is placed by the detector's own rules."""
    return await _call("add_drop_sequence", drop_seconds=drop_seconds,
                       lull_seconds=lull_seconds, charge_seconds=charge_seconds, uri=uri)


@mcp.tool()
async def set_drop_member(sequence: int, handle: _DropHandleEnum, on: bool,
                          uri: Optional[str] = None) -> dict:
    """Switch a drop sequence's lull or charge off, back on, or add one
    that was never there."""
    return await _call("set_drop_member", sequence=sequence, handle=handle, on=on, uri=uri)


@mcp.tool()
async def revert_drop_sequence(sequence: int, uri: Optional[str] = None) -> dict:
    """'Back to detected' -- forget every edit made to one detected drop
    sequence."""
    return await _call("revert_drop_sequence", sequence=sequence, uri=uri)


@mcp.tool()
async def resolve_drop_review(sequence: int, choice: _DropReviewChoiceEnum,
                              uri: Optional[str] = None) -> dict:
    """Answer a sequence's 'needs review' flag after a re-detection moved
    it: keep his place, or take the analysis's new one."""
    return await _call("resolve_drop_review", sequence=sequence, choice=choice, uri=uri)


@mcp.tool()
async def undo_drop_edit(uri: Optional[str] = None) -> dict:
    """Undo the single most recent drop-sequence edit Sonic itself made on
    this song."""
    return await _call("undo_drop_edit", uri=uri)


@mcp.tool()
async def redetect_drop_sequences(uri: Optional[str] = None) -> dict:
    """Re-run drop detection on this song right now; his edits are never
    touched."""
    return await _call("redetect_drop_sequences", uri=uri)


@mcp.tool()
async def explain_drop_switch(sequence: Optional[int] = None,
                              uri: Optional[str] = None) -> dict:
    """Why a drop sequence did -- or did not -- change the scene this play
    (the drop-led scene switch); omit sequence for every decision so far."""
    return await _call("explain_drop_switch", sequence=sequence, uri=uri)


@mcp.tool()
async def approve_drop_sequence(sequence: int, uri: Optional[str] = None) -> dict:
    """Approve a drop sequence by its number -- the Drops panel's double
    tick: every part that is not off approved."""
    return await _call("approve_drop_sequence", sequence=sequence, uri=uri)


@mcp.tool()
async def set_drop_part(part: _DropPartEnum, on: bool, sequence: Optional[int] = None,
                        your_drop_s: Optional[float] = None, uri: Optional[str] = None,
                        confirm_id: Optional[str] = None) -> dict:
    """Approve or switch off one part of a drop (charge, lull, pre-drop or
    the drop itself); on one of his own drops, switching off asks first
    (never for the pre-drop)."""
    return await _call("set_drop_part", part=part, on=on, sequence=sequence,
                       your_drop_s=your_drop_s, uri=uri, confirm_id=confirm_id)


@mcp.tool()
async def set_pre_drop(sequence: Optional[int] = None, your_drop_s: Optional[float] = None,
                       at_seconds: Optional[float] = None,
                       before_drop_ms: Optional[int] = None,
                       place: Optional[_PreDropPlaceEnum] = None,
                       uri: Optional[str] = None) -> dict:
    """Place, move, switch off/on, or add a drop's pre-drop -- exactly one of
    at_seconds, before_drop_ms or place ('detected', 'rules', 'off', 'on')."""
    return await _call("set_pre_drop", sequence=sequence, your_drop_s=your_drop_s,
                       at_seconds=at_seconds, before_drop_ms=before_drop_ms, place=place,
                       uri=uri)


@mcp.tool()
async def switch_pre_drop(kind: _PreDropKindEnum, sequence: Optional[int] = None,
                          your_drop_s: Optional[float] = None,
                          uri: Optional[str] = None) -> dict:
    """Switch a drop's pre-drop between a spike and a vocal intro."""
    return await _call("switch_pre_drop", kind=kind, sequence=sequence,
                       your_drop_s=your_drop_s, uri=uri)


@mcp.tool()
async def remove_drop_sequence(sequence: Optional[int] = None,
                               your_drop_s: Optional[float] = None,
                               uri: Optional[str] = None,
                               confirm_id: Optional[str] = None) -> dict:
    """Remove a drop completely (the Drops panel's Remove) -- always asks
    first; call again with confirm_id after he says yes."""
    return await _call("remove_drop_sequence", sequence=sequence, your_drop_s=your_drop_s,
                       uri=uri, confirm_id=confirm_id)


@mcp.tool()
async def drop_detection_summary() -> dict:
    """How many songs have drop detection, and how many edits each one
    carries -- library-wide, not one song."""
    return await _call("drop_detection_summary")


# House lighting (spectra/services/house_console.py): the modes.


@mcp.tool()
async def house_status() -> dict:
    """Which house lighting mode is set, by whom, and what it is doing now."""
    return await _call("house_status")


@mcp.tool()
async def list_house_modes() -> dict:
    """His house lighting modes with their scenes, colours, fixture settings,
    Hue looks and music behaviour -- use the exact names from here."""
    return await _call("list_house_modes")


@mcp.tool()
async def set_house_mode(mode: str) -> dict:
    """Switch the house to a mode by name, or 'none' to clear it. Holds until
    Home Assistant's lighting mode next changes."""
    return await _call("set_house_mode", mode=mode)


@mcp.tool()
async def create_house_mode(name: str, ha_aliases: Optional[list[str]] = None) -> dict:
    """Create a brand-new, empty house mode (an existing name is rejected)."""
    return await _call("create_house_mode", name=name, ha_aliases=ha_aliases)


@mcp.tool()
async def set_house_mode_setting(mode: str, key: _HouseKeyEnum, value: Any) -> dict:
    """Change one setting of a house mode (music, music_hue, glides, the
    flow pace, its Home Assistant aliases, its name)."""
    return await _call("set_house_mode_setting", mode=mode, key=key, value=value)


@mcp.tool()
async def set_house_fixture(mode: str, target_kind: _HouseTargetEnum = "everything",
                            target_name: Optional[str] = None,
                            level: Optional[float] = None, motion: Optional[float] = None,
                            fps: Optional[int] = None, off: Optional[bool] = None,
                            music_level: Optional[float] = None,
                            remove: bool = False) -> dict:
    """Set a mode's per-fixture level (%), resting motion (0..1), frame-rate
    cap, off, or music level (% while the music show has the room), for
    everything, a category or one fixture."""
    return await _call("set_house_fixture", mode=mode, target_kind=target_kind,
                       target_name=target_name, level=level, motion=motion,
                       fps=fps, off=off, music_level=music_level, remove=remove)


@mcp.tool()
async def set_house_hue(mode: str, area: str = "*", look: _HueLookEnum = "hold",
                        kelvin: Optional[int] = None, color: Optional[str] = None,
                        brightness: Optional[float] = None) -> dict:
    """Set how a Hue area (or '*') is held in a mode: kelvin OR colour at a
    brightness, off, show, or remove."""
    return await _call("set_house_hue", mode=mode, area=area, look=look,
                       kelvin=kelvin, color=color, brightness=brightness)


@mcp.tool()
async def set_house_mode_pool(mode: str, pool: _PoolEnum, names: list[str],
                              weights: Optional[list[float]] = None) -> dict:
    """Replace a mode's scene pool or colour pool with named scenes / colour
    sets (optionally weighted)."""
    return await _call("set_house_mode_pool", mode=mode, pool=pool, names=names,
                       weights=weights)


@mcp.tool()
async def list_seasons() -> dict:
    """The house seasons, the dates each resolves to, which one is on, which
    modes it changes, and whether the season dates run themselves -- use the
    exact names from here."""
    return await _call("list_seasons")


@mcp.tool()
async def set_season(season: str) -> dict:
    """Put the house in a season by name, or 'off' to take it out of one. A
    season changes what the resting modes look like, never which mode is
    set, and his authored modes are never written."""
    return await _call("set_season", season=season)


@mcp.tool()
async def set_season_dates_enabled(on: bool) -> dict:
    """Turn the season dates on or off -- whether seasons come and go by
    their own calendar, or only when someone picks one."""
    return await _call("set_season_dates_enabled", on=on)


@mcp.tool()
async def create_season(name: str, notes: str = "") -> dict:
    """Create a new, empty season by name (an existing name is rejected)."""
    return await _call("create_season", name=name, notes=notes)


@mcp.tool()
async def set_season_pool(season: str, mode: str, pool: _PoolEnum,
                          names: list[str],
                          weights: Optional[list[float]] = None,
                          mix: Optional[_PoolMixEnum] = None) -> dict:
    """Set the scene pool or colour pool a season shows on one mode. mix
    'replace' swaps the mode's own for the length of the season, 'add'
    appends; an empty names list hands the pool back to the mode. Omit mix
    to leave it exactly as it already is -- it is shared with the OTHER
    pool on this same mode, so editing scenes must not silently reset a
    colour-pool mix (or vice versa) that was set in an earlier call."""
    return await _call("set_season_pool", season=season, mode=mode, pool=pool,
                       names=names, weights=weights, mix=mix)


@mcp.tool()
async def set_season_fixture(season: str, mode: str,
                             target_kind: _HouseTargetEnum = "everything",
                             target_name: Optional[str] = None,
                             level: Optional[float] = None,
                             motion: Optional[float] = None,
                             fps: Optional[int] = None,
                             off: Optional[bool] = None,
                             music_level: Optional[float] = None,
                             remove: bool = False) -> dict:
    """Set a season's own per-fixture level (%), resting motion (0..1),
    frame-rate cap, off, or music level on one mode. It wins over the mode's
    setting for that fixture only while the season is on."""
    return await _call("set_season_fixture", season=season, mode=mode,
                       target_kind=target_kind, target_name=target_name,
                       level=level, motion=motion, fps=fps, off=off,
                       music_level=music_level, remove=remove)


@mcp.tool()
async def get_house_settings() -> dict:
    """Read the house-wide seam settings (the cutover switch, excluded Hue
    bulbs, TV/voice fixtures, energy block)."""
    return await _call("get_house_settings")


@mcp.tool()
async def set_house_lighting_enabled(on: bool) -> dict:
    """Turn house lighting on or off -- THE cutover switch."""
    return await _call("set_house_lighting_enabled", on=on)


@mcp.tool()
async def set_house_energy(key: _HouseEnergyKeyEnum, value: Any = None,
                           target: Optional[str] = None) -> dict:
    """Change one house energy/network setting. For key='resting_fps',
    target names a category/fixture and value is its fps cap (null removes
    it); the other four keys ignore target."""
    return await _call("set_house_energy", key=key, value=value, target=target)


@mcp.tool()
async def set_house_voice_look(state: _VoiceStateEnum, color: Optional[str] = None,
                               level: Optional[float] = None) -> dict:
    """Change Serenity's colour and/or level for one voice state. handed_off
    (the solid red when a request is passed to River) is a fixed look, not
    one of these states, and is not editable here."""
    return await _call("set_house_voice_look", state=state, color=color, level=level)


@mcp.tool()
async def list_room_map(pose: Optional[str] = None) -> dict:
    """The Live view's room map: camera poses with anything drawn, or (with
    one pose_id) which pieces are placed and which are still in the tray."""
    return await _call("list_room_map", pose=pose)



# Lock (spectra/services/lock_console.py): the whole-song check, the root
# lock engine's per-song offset watchdog.


@mcp.tool()
async def get_whole_song_check(limit: int = 10, every_check: bool = False) -> dict:
    """The whole-song check's settings and its recent corrections (or every
    check, with why it left a song alone)."""
    return await _call("get_whole_song_check", limit=limit, every_check=every_check)


@mcp.tool()
async def set_whole_song_check_setting(key: _LockKeyEnum,
                                       value: Union[bool, float]) -> dict:
    """Change one whole-song check setting."""
    return await _call("set_whole_song_check_setting", key=key, value=value)



# Absorb (spectra/services/absorb_console.py): Absorb Music — silent capture
# of a linked playlist, run by the SpotFX process. A write that would newly
# let it act on the house or his playlists answers needs_confirmation with a
# confirm_id first; only a second call carrying that id acts.


@mcp.tool()
async def absorb_status(include_playlist: bool = False) -> dict:
    """Is Absorb Music running, what it is doing, what the last windows got,
    and when the schedule opens next."""
    return await _call("absorb_status", include_playlist=include_playlist)


@mcp.tool()
async def absorb_head_report(runs: int = 1) -> dict:
    """How many committed captures landed their head -- the latest window
    that opened, or the last `runs` of them."""
    return await _call("absorb_head_report", runs=runs)


@mcp.tool()
async def start_absorb(confirm_id: Optional[str] = None) -> dict:
    """Start an Absorb window now (the first call asks; pass its confirm_id
    only after he says yes)."""
    return await _call("start_absorb", confirm_id=confirm_id)


@mcp.tool()
async def stop_absorb() -> dict:
    """Stop the Absorb window now and give the house back."""
    return await _call("stop_absorb")


@mcp.tool()
async def absorb_skip_song() -> dict:
    """Skip the song Absorb is playing; it comes back after the next one."""
    return await _call("absorb_skip_song")


@mcp.tool()
async def list_absorb_parked() -> dict:
    """Which songs Absorb is stuck on (parked), with why."""
    return await _call("list_absorb_parked")


@mcp.tool()
async def retry_absorb_song(song: str) -> dict:
    """Un-park one parked song, by its title, so Absorb tries it again."""
    return await _call("retry_absorb_song", song=song)


@mcp.tool()
async def get_absorb_settings() -> dict:
    """Read Absorb's settings."""
    return await _call("get_absorb_settings")


@mcp.tool()
async def set_absorb_setting(key: _AbsorbKeyEnum, value: Union[bool, int],
                             confirm_id: Optional[str] = None) -> dict:
    """Change one Absorb number, whether it keeps going while the house
    sleeps, or whether the hidden player learns the backlog when nothing else
    runs."""
    return await _call("set_absorb_setting", key=key, value=value, confirm_id=confirm_id)


@mcp.tool()
async def set_absorb_force_recapture(on: bool, confirm_id: Optional[str] = None) -> dict:
    """Turn Absorb's force recapture tag on or off (on asks first)."""
    return await _call("set_absorb_force_recapture", on=on, confirm_id=confirm_id)


@mcp.tool()
async def set_absorb_window(windows: Optional[list[dict]] = None,
                            schedule_on: Optional[bool] = None,
                            confirm_id: Optional[str] = None) -> dict:
    """Set Absorb's evening windows ({days, start, end}, house time; the list
    replaces the old one) and/or switch the schedule on or off."""
    return await _call("set_absorb_window", windows=windows, schedule_on=schedule_on,
                       confirm_id=confirm_id)


@mcp.tool()
async def set_absorb_playlist(playlist: str, confirm_id: Optional[str] = None) -> dict:
    """Link the Spotify playlist Absorb captures from, by its exact name."""
    return await _call("set_absorb_playlist", playlist=playlist, confirm_id=confirm_id)


# Jukebox (spectra/services/jukebox_console.py): the host's set list with
# jukebox slots and the show's credits, run by the SpotFX process. EVERY
# change answers needs_confirmation with a confirm_id first; only a second
# call carrying that id acts. Starting and stopping a night always ask.


@mcp.tool()
async def jukebox_status() -> dict:
    """Is a Jukebox night running, what is playing, the line, warnings."""
    return await _call("jukebox_status")


@mcp.tool()
async def get_jukebox_settings() -> dict:
    """The Jukebox's program, preset, phone approval and every credits
    setting with its range."""
    return await _call("get_jukebox_settings")


@mcp.tool()
async def jukebox_price_check(guests: int = 15) -> dict:
    """What things cost under the current settings, for a room of `guests`."""
    return await _call("jukebox_price_check", guests=guests)


@mcp.tool()
async def simulate_jukebox_party(guests: int = 20, program: _JukeboxSimProgramEnum = "saved",
                                 nights: int = 20, seed: int = 1) -> dict:
    """Model party nights under the saved credits settings, beside the
    tuned settings (writes nothing)."""
    return await _call("simulate_jukebox_party", guests=guests, program=program,
                       nights=nights, seed=seed)


@mcp.tool()
async def jukebox_night_report(guests: Optional[int] = None) -> dict:
    """How the latest Jukebox night went, beside the model's nights."""
    return await _call("jukebox_night_report", guests=guests)


@mcp.tool()
async def set_jukebox_setting(key: str, value: Union[bool, int, float, str],
                              confirm_id: Optional[str] = None) -> dict:
    """Change one Jukebox setting (the first call asks; pass its
    confirm_id only after he says yes)."""
    return await _call("set_jukebox_setting", key=key, value=value, confirm_id=confirm_id)


@mcp.tool()
async def apply_jukebox_preset(preset: _JukeboxPresetEnum,
                               confirm_id: Optional[str] = None) -> dict:
    """Apply a party-size preset (the first call asks)."""
    return await _call("apply_jukebox_preset", preset=preset, confirm_id=confirm_id)


@mcp.tool()
async def list_jukebox_shows() -> dict:
    """His saved Jukebox shows and which one is in force."""
    return await _call("list_jukebox_shows")


@mcp.tool()
async def load_jukebox_show(name: str, confirm_id: Optional[str] = None) -> dict:
    """Load a saved show by its exact name (the first call asks)."""
    return await _call("load_jukebox_show", name=name, confirm_id=confirm_id)


@mcp.tool()
async def start_jukebox_night(from_song: int = 1, confirm_id: Optional[str] = None) -> dict:
    """Start a Jukebox night on the linked set playlist (always asks first)."""
    return await _call("start_jukebox_night", from_song=from_song, confirm_id=confirm_id)


@mcp.tool()
async def stop_jukebox_night(pause: bool = False, confirm_id: Optional[str] = None) -> dict:
    """Stop the running Jukebox night (always asks first)."""
    return await _call("stop_jukebox_night", pause=pause, confirm_id=confirm_id)


@mcp.tool()
async def give_jukebox_credits(to: str, amount: int = 2, confirm_id: Optional[str] = None) -> dict:
    """Give credits to everyone at tonight's party, or one guest by name (always asks first)."""
    return await _call("give_jukebox_credits", to=to, amount=amount, confirm_id=confirm_id)


@mcp.tool()
async def put_on_tv(script_entity: Optional[str] = None, confirm_id: Optional[str] = None) -> dict:
    """Open the TV app via Home Assistant — "put it on the TV" (always asks first)."""
    return await _call("put_on_tv", script_entity=script_entity, confirm_id=confirm_id)


@mcp.tool()
async def get_lyric_reading_settings() -> dict:
    """Read whether songs are read automatically."""
    return await _call("get_lyric_reading_settings")


@mcp.tool()
async def set_lyric_reading_settings(auto_read: Optional[bool] = None,
                                     confirm_id: Optional[str] = None) -> dict:
    """Turn reading songs automatically on or off (turning it ON asks first)."""
    return await _call("set_lyric_reading_settings", auto_read=auto_read,
                       confirm_id=confirm_id)


@mcp.tool()
async def list_sung_label_targets(kind: Optional[_LyricTargetKindEnum] = None) -> dict:
    """List every colour set's and effect's name, with how many sung labels each carries."""
    return await _call("list_sung_label_targets", kind=kind)


@mcp.tool()
async def get_sung_labels(kind: _LyricTargetKindEnum, name: str) -> dict:
    """Read one colour set's or effect's sung labels (and, for a colour set, its drafted
    meanings: things, moods, places)."""
    return await _call("get_sung_labels", kind=kind, name=name)


@mcp.tool()
async def edit_sung_label(kind: _LyricTargetKindEnum, name: str, list: _LyricListEnum,
                          op: Literal["add", "remove"], text: str) -> dict:
    """Add or take off one word from a colour set's or effect's sung labels, or from a
    colour set's drafted meanings (things/moods/places)."""
    return await _call("edit_sung_label", kind=kind, name=name, list=list, op=op, text=text)


@mcp.tool(description=(
    "Ask Claude to draft things/moods/places for up to "
    f"{color_meanings.DRAFT_BATCH_SIZE} named colour sets — spends his "
    "Claude allowance, every call, and always asks first."))
async def draft_colour_meanings(names: list[str], confirm_id: Optional[str] = None) -> dict:
    return await _call("draft_colour_meanings", names=names, confirm_id=confirm_id)


@mcp.tool()
async def get_lyric_matches(song: Optional[str] = None) -> dict:
    """Show one song's matched words: Claude's latest reading and his own corrections."""
    return await _call("get_lyric_matches", song=song)


@mcp.tool()
async def add_lyric_match(target_kind: _LyricTargetKindEnum, target_name: str, phrase: str,
                          song: Optional[str] = None, occurrence: int = 1) -> dict:
    """Match a sung word or phrase to a colour set or effect, himself."""
    return await _call("add_lyric_match", target_kind=target_kind, target_name=target_name,
                       phrase=phrase, song=song, occurrence=occurrence)


@mcp.tool()
async def delete_lyric_match(phrase: str, song: Optional[str] = None,
                             label: Optional[str] = None) -> dict:
    """Take a match off a song's timeline — his own, or one of Claude's guesses (which stays
    deleted through every later reading)."""
    return await _call("delete_lyric_match", phrase=phrase, song=song, label=label)


@mcp.tool()
async def restore_lyric_matches(song: Optional[str] = None) -> dict:
    """Bring back every one of Claude's guesses he deleted on a song."""
    return await _call("restore_lyric_matches", song=song)


@mcp.tool()
async def read_song_lyrics(song: Optional[str] = None, confirm_id: Optional[str] = None) -> dict:
    """Ask Claude to read one song's lyrics against the sung-label list, now — spends his
    Claude allowance, every call, and always asks first."""
    return await _call("read_song_lyrics", song=song, confirm_id=confirm_id)


@mcp.tool()
async def get_lyric_event_settings(song: Optional[str] = None) -> dict:
    """Read whether word colours are on for a song, the energy cut-off, minimum gap and
    imprint window, and how many shows have it on."""
    return await _call("get_lyric_event_settings", song=song)


@mcp.tool()
async def set_lyric_event_show(enabled: bool, song: Optional[str] = None,
                               confirm_id: Optional[str] = None) -> dict:
    """Turn word colours on or off for one song's show (turning it ON always asks first)."""
    return await _call("set_lyric_event_show", enabled=enabled, song=song, confirm_id=confirm_id)


@mcp.tool()
async def set_lyric_event_settings(energy_cutoff: Optional[float] = None,
                                   min_gap_s: Optional[float] = None,
                                   imprint_window_s: Optional[float] = None) -> dict:
    """Change the energy cut-off, minimum gap and/or imprint window word colours use —
    shared by every show."""
    return await _call("set_lyric_event_settings", energy_cutoff=energy_cutoff,
                       min_gap_s=min_gap_s, imprint_window_s=imprint_window_s)


@mcp.tool()
async def preview_lyric_events(song: Optional[str] = None) -> dict:
    """Show what each matched word in a song would do — fire, imprint on a nearby event, or
    nothing and why — the same plan the Test Bed's Word actions row shows."""
    return await _call("preview_lyric_events", song=song)


if __name__ == "__main__":
    mcp.run(transport="stdio")
