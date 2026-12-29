"""THE LOOK EXPORT: every house scene worked out as a finished look.

House lighting shows a scene through the music program's own fire path
(house.py -> scene_sequencer.fire_scene_by_id(origin="house") ->
scene_compiler.fire_scene). This module works each scene out ahead of
time, the same way, and keeps the result as a LOOK
(spectra.engine_port.messages.Look): the ordered base writes that show
one scene in one colour set at one energy, with no music state. A
program that shows the look sends those writes; nothing else is needed
to show it.

WHICH LOOKS. For every house mode, and for every mode with each season's
overlay laid over it (seasons.build_overlay, the overlay house.
current_mode() applies): every scene in the pool, by every colour card
in the pool, at the mode's own `flow.intensity` (the energy the house
fires at). A GROUP card gives one look per member, each the member
overlaid by the group's own entries (what the group's fire wears once it
has picked that member), plus one look of each member named by its own
id, which is what a flow-clock fire with no colour wears when the room
already wears that member. Picks of weight 0, missing cards and scenes,
and disabled ones are left out, as house.py's own pools leave them out.
build_look() builds one more look on request, for any scene, colour set
and energy outside the pools; those are kept too (the newest
REQUESTED_KEPT) and rebuilt with the rest.

HOW. scene_compiler.fire_scene(dry_run=True) with the house's own
arguments (display_mode=scene_sequencer.HOUSE_DISPLAY_MODE, the energy as
intensity, the colour card resolved as the fire resolves it). A dry run
shares every step with the real fire up to the write seam and returns the
writes the seam would get, so the export records what the fire would
send and sends nothing. Random values (a 🎲 binding, random_sign) are
rolled once, from the look's version, so a look is the same each time it
is built; Look.rolled marks those looks. Nothing here writes a store or
touches a light.

VERSION. A SHA-256 of the scene as stored, the colour cards the look
wears (the card, the member, and every group whose entries overlay a set
named by its own id), the energy, the display mode the house fires at, the
light-group layout the scene and colours resolve against, and CODE_FILES,
the code that builds a look.
Saving a scene changes the version of that scene's looks and no others;
saving a colour set changes the looks that wear it.

KEEPING IT CURRENT. run_supervised() reads the file signatures of the
scene, colour-set, house-mode and season stores every WATCH_EVERY_S
(spot-effects saves colour sets from another process, and scripts write
scenes.json directly, so a save is noticed on the file, not on a call),
and refresh()es when one changed, and every FULL_EVERY_S regardless.
The first look at them comes one WATCH_EVERY_S after the start, clear of
the process coming up. refresh() reads each store once, however many looks
it builds, rebuilds only the looks whose version changed and sends the
engine what changed (KeepLooks), the whole set the first time and
whenever the engine's reply shows its copy differs. The watcher also
refreshes, and sends the whole set, when the engine the looks go to is
another one or has come back from a restart (_engine_life), and every
RESEND_EVERY_S while that engine does not hold the set.

What a look cannot carry, because the fire works it out at fire time or
the engine re-works it every tick: docs/agents/engine-port.md, "House
looks".
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Optional

from spectra import config
from spectra.engine_port import messages as m

logger = logging.getLogger(__name__)

#: How often the watcher reads the stores' file signatures.
WATCH_EVERY_S = 2.0
#: How often the watcher refreshes with no file changed: catches a change
#: to the light-group layout, which lives in the engine's own files.
FULL_EVERY_S = 300.0
#: How often the watcher sends the set again to an engine that did not keep it.
RESEND_EVERY_S = 30.0
#: Looks built on request kept (and rebuilt and sent to the engine), the
#: oldest forgotten first.
REQUESTED_KEPT = 64

#: The code a look is built by, relative to the repository root. A change
#: to any of them changes every look's version.
CODE_FILES = (
    "spectra/services/house_looks.py",
    "spectra/services/scene_compiler.py",
    "spectra/services/binding_resolver.py",
    "spectra/services/color_set_groups.py",
    "spectra/services/color_sets.py",
    "spectra/services/color_wheel.py",
    "spectra/services/scene_store.py",
    "spectra/models/scene.py",
    "spectra/models/binding.py",
    "spectra/models/gradient2d.py",
    "fx/device_model.py",
    "config/effect_params.json",
)


class LookRefused(ValueError):
    """A look that cannot be built; the message names what is wrong.
    `missing` is True when a named scene, colour set or member does not
    exist, False when the ask itself has a shape no look takes."""

    def __init__(self, message: str, missing: bool = False) -> None:
        super().__init__(message)
        self.missing = missing


@dataclass(frozen=True)
class Choice:
    """One look to build: a scene, the colour card named (a set or a
    group), the member a group wears, and the energy."""
    scene: str
    color_set: str
    energy: float
    member: Optional[str] = None

    @property
    def key(self) -> str:
        return m.look_key(self.scene, self.color_set, self.energy, self.member)


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


@lru_cache(maxsize=1)
def code_digest() -> str:
    """SHA-256 over CODE_FILES, each named and read as bytes. A missing
    file counts as empty under its name."""
    h = hashlib.sha256()
    for rel in CODE_FILES:
        path = config.REPO_ROOT / rel
        h.update(rel.encode("utf-8") + b"\0")
        try:
            h.update(path.read_bytes())
        except OSError:
            pass
        h.update(b"\0")
    return h.hexdigest()


class _CountingRandom(random.Random):
    """Counts the draws, so a look knows whether the scene rolled."""

    def __init__(self, seed: int) -> None:
        super().__init__(seed)
        self.draws = 0

    def random(self) -> float:
        self.draws += 1
        return super().random()


# ── what the stores hold, read once per refresh ─────────────────────────────

#: What of a category decides which groups a scene entry resolves to. Every
#: engine's catalogue carries these, so a look keeps its version when the
#: lights move to an engine with the same layout.
_LAYOUT_KEYS = ("id", "name", "parent_id", "role", "virtuals")


def _layout() -> str:
    """A digest of the light groups the scene and colour entries resolve
    against: the categories with their groups, and every group."""
    from spectra.engine_port import light_engine
    engine = light_engine()
    categories = [{key: c.get(key) for key in _LAYOUT_KEYS} for c in engine.categories()]
    return hashlib.sha256(_canonical({
        "categories": sorted(categories, key=lambda c: str(c["id"])),
        "groups": engine.all_groups(),
    })).hexdigest()


@dataclass
class _Snapshot:
    scenes: dict[str, dict]
    cards: dict[str, Any]
    layout: str

    @classmethod
    def read(cls) -> "_Snapshot":
        from spectra.services import color_sets, scene_store
        return cls(scenes=scene_store.raw_scenes(),
                   cards={c.id: c for c in color_sets.list_all()},
                   layout=_layout())

    def colour_inputs(self, choice: Choice) -> Optional[list]:
        """The colour cards `choice` wears, as stored; None when one of
        them is missing."""
        card = self.cards.get(choice.color_set)
        if card is None:
            return None
        if choice.member is not None:
            member = self.cards.get(choice.member)
            if member is None:
                return None
            return [card.model_dump(mode="json"), member.model_dump(mode="json")]
        # A set named by its own id wears every group's entries that list it
        # (color_set_groups._resolve_set_fire).
        groups = sorted((c for c in self.cards.values()
                         if c.kind == "group" and c.entries
                         and any(mm.color_set_id == card.id for mm in c.members)),
                        key=lambda g: (g.name.casefold(), g.id))
        return [card.model_dump(mode="json"), *(g.model_dump(mode="json") for g in groups)]

    def version(self, choice: Choice) -> Optional[str]:
        scene = self.scenes.get(choice.scene)
        colours = self.colour_inputs(choice)
        if scene is None or colours is None:
            return None
        from spectra.services.scene_sequencer import HOUSE_DISPLAY_MODE
        return hashlib.sha256(_canonical({
            "scene": scene, "colours": colours,
            "energy": m.look_energy(choice.energy), "layout": self.layout,
            "display_mode": HOUSE_DISPLAY_MODE, "code": code_digest(),
        })).hexdigest()


# ── the pools ───────────────────────────────────────────────────────────────

def _modes() -> list:
    """Every house mode, and every mode with each season's overlay laid
    over it."""
    from spectra.services import house_store, seasons, seasons_store
    modes = house_store.list_modes()
    out = list(modes)
    for season in seasons_store.list_seasons():
        for mode in modes:
            overlay = season.overlay_for(mode.name)
            if overlay is None or overlay.is_empty:
                continue
            out.append(seasons.build_overlay(mode, overlay))
    return out


def pool_choices(snapshot: Optional[_Snapshot] = None) -> list[Choice]:
    """Every look the house pools can show, each once, in pool order."""
    snap = snapshot or _Snapshot.read()
    out: dict[str, Choice] = {}
    for mode in _modes():
        energy = m.look_energy(mode.flow.intensity)
        scenes = [p.scene_id for p in mode.scenes if p.weight > 0
                  and p.scene_id in snap.scenes
                  and not snap.scenes[p.scene_id].get("disabled", False)]
        colours: list[tuple[str, Optional[str]]] = []
        for pick in mode.color_sets:
            card = snap.cards.get(pick.card_id)
            if pick.weight <= 0 or card is None or card.disabled:
                continue
            if card.kind != "group":
                colours.append((card.id, None))
                continue
            for member in card.members:
                worn = snap.cards.get(member.color_set_id)
                if worn is None or worn.kind != "set" or worn.disabled:
                    continue
                colours.append((card.id, worn.id))
                colours.append((worn.id, None))
        for scene in scenes:
            for color_set, member in colours:
                choice = Choice(scene, color_set, energy, member)
                out.setdefault(choice.key, choice)
    return list(out.values())


# ── building one look ───────────────────────────────────────────────────────

def _find_scene(ref: str, scenes: dict[str, dict]) -> Optional[str]:
    """The id of one of `scenes`, as stored by id: by id, then by exact
    name ignoring case."""
    if ref in scenes:
        return ref
    low = (ref or "").strip().lower()
    return next((scene_id for scene_id, raw in scenes.items()
                 if str(raw.get("name") or "").strip().lower() == low), None)


def _find_card(ref: str, cards: list):
    """One of `cards` by id, then by exact name ignoring case."""
    hit = next((c for c in cards if c.id == ref), None)
    if hit is not None:
        return hit
    low = (ref or "").strip().lower()
    return next((c for c in cards if c.name.strip().lower() == low), None)


async def _build(choice: Choice, version: str, snap: _Snapshot):
    """The look for `choice` from the stores as `snap` read them, through
    the house's own fire path stopped at the write seam."""
    from spectra.services import color_set_groups, color_sets, scene_compiler, scene_store
    from spectra.services.scene_sequencer import HOUSE_DISPLAY_MODE
    card = snap.cards[choice.color_set]
    # Loading the scene and resolving the card look cards up in the store.
    with color_sets.holding(snap.cards.values()):
        scene = scene_store.from_raw(snap.scenes[choice.scene])
        if card.kind == "group":
            worn = color_set_groups.resolve_group_member(card, choice.member)
        else:
            worn = color_set_groups.resolve_for_fire(card)
    if worn is None:
        raise LookRefused(f"colour group {card.name!r}: member {choice.member!r} "
                          "is missing or not a set", missing=True)
    rng = _CountingRandom(int(version[:16], 16))
    result = await scene_compiler.fire_scene(
        scene, intensity=m.look_energy(choice.energy), color_set=worn,
        dry_run=True, rng=rng, display_mode=HOUSE_DISPLAY_MODE)
    return m.Look(
        key=choice.key, version=version, scene=scene.id,
        color_set=card.id, energy=m.look_energy(choice.energy),
        writes=[m.GroupWrite(w["virtual_id"], w["effect_type"], w["config"])
                for w in result["writes"]],
        member=choice.member, scene_name=scene.name, color_set_name=card.name,
        rolled=rng.draws > 0)


def _request_choice(scene: str, color_set: str, energy: float,
                    member: Optional[str], snap: _Snapshot) -> Choice:
    """The Choice for a look asked for by id or name, found in the stores
    as `snap` read them, or LookRefused naming what is wrong."""
    if type(energy) not in (int, float) or not 0.0 <= energy <= 1.0:
        raise LookRefused(f"energy {energy!r} is not between 0 and 1")
    energy = m.look_energy(energy)
    scene_id = _find_scene(scene, snap.scenes)
    if scene_id is None:
        raise LookRefused(f"unknown scene {scene!r}", missing=True)
    cards = list(snap.cards.values())
    card = _find_card(color_set, cards)
    if card is None:
        raise LookRefused(f"unknown colour set {color_set!r}", missing=True)
    if card.kind != "group":
        if member is not None:
            raise LookRefused(f"colour set {card.name!r} is not a group; "
                              "it has no members")
        return Choice(scene_id, card.id, energy)
    by_id = snap.cards
    members = [by_id[mm.color_set_id] for mm in card.members
               if mm.color_set_id in by_id and by_id[mm.color_set_id].kind == "set"]
    if member is None:
        raise LookRefused(f"colour group {card.name!r} wears one member at a "
                          f"time; name one of: {', '.join(w.name for w in members)}")
    worn = _find_card(member, members)
    if worn is None:
        raise LookRefused(f"unknown member {member!r} of colour group {card.name!r}",
                          missing=True)
    return Choice(scene_id, card.id, energy, worn.id)


# ── the kept looks ──────────────────────────────────────────────────────────

@dataclass
class _Export:
    looks: dict[str, m.Look] = field(default_factory=dict)
    requested: "OrderedDict[str, Choice]" = field(default_factory=OrderedDict)
    #: what the engine said it holds after the last KeepLooks; None until
    #: it has been sent the whole set
    engine_versions: Optional[dict[str, str]] = None
    problems: list[str] = field(default_factory=list)
    refreshed_wall_s: Optional[float] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_export = _Export()


def looks() -> list[m.Look]:
    """Every kept look, in key order."""
    return [_export.looks[k] for k in sorted(_export.looks)]


def status() -> dict:
    return {"looks": len(_export.looks), "requested": len(_export.requested),
            "engine_holds": (None if _export.engine_versions is None
                             else len(_export.engine_versions)),
            "problems": list(_export.problems),
            "refreshed_wall_s": _export.refreshed_wall_s}


async def _send(changed: list[m.Look], dropped: list[str]) -> None:
    """Bring the engine's copy up to date: what changed, when the engine's
    last answer matches ours everywhere else; else, or when its answer to
    that differs from ours, the whole set."""
    from spectra.engine_port import light_engine
    engine = light_engine()
    ours = {k: look.version for k, look in _export.looks.items()}
    held = _export.engine_versions
    fresh = {lk.key for lk in changed}
    if held is not None and all(held.get(k) == v for k, v in ours.items()
                                if k not in fresh):
        if not changed and not dropped:
            return
        reply = await engine.keep_looks(m.KeepLooks(looks=changed, drop=dropped))
        if reply.ok and reply.versions == ours:
            _export.engine_versions = dict(reply.versions)
            return
    reply = await engine.keep_looks(m.KeepLooks(looks=looks(), whole=True))
    _export.engine_versions = dict(reply.versions) if reply.ok else None
    if not reply.ok:
        logger.warning("house looks: the engine did not keep them: %s",
                       reply.refusal.detail)
    elif reply.versions != ours:
        _export.engine_versions = None
        logger.warning("house looks: the engine holds %d looks, not the %d sent",
                       len(reply.versions), len(ours))


async def refresh() -> dict:
    """Rebuild every look whose version changed, forget those no pool or
    request names any more, and bring the engine's copy up to date.
    Returns what changed."""
    async with _export.lock:
        snap = _Snapshot.read()
        # Reading the stores and working out the pools are the two longest
        # steps that build nothing: the house's own loop runs between them.
        await asyncio.sleep(0)
        wanted: dict[str, Choice] = {c.key: c for c in pool_choices(snap)}
        for key, choice in list(_export.requested.items()):
            wanted.setdefault(key, choice)
        problems: list[str] = []
        changed: list[m.Look] = []
        kept: dict[str, m.Look] = {}
        for key, choice in wanted.items():
            # One look at a time, built or only checked: the house's own
            # loop keeps running.
            await asyncio.sleep(0)
            version = snap.version(choice)
            if version is None:
                problems.append(f"{key}: its scene or colour set is gone")
                continue
            old = _export.looks.get(key)
            if old is not None and old.version == version:
                kept[key] = old
                continue
            try:
                look = await _build(choice, version, snap)
            except (LookRefused, m.MessageError) as exc:
                problems.append(f"{key}: {exc}")
                continue
            kept[key] = look
            changed.append(look)
        dropped = sorted(set(_export.looks) - set(kept))
        for key in dropped:
            _export.requested.pop(key, None)
        _export.looks = kept
        _export.problems = problems
        _export.refreshed_wall_s = time.time()
        await _send(changed, dropped)
        return {"built": [lk.key for lk in changed], "dropped": dropped,
                "problems": problems}


async def build_look(scene: str, color_set: str, energy: float,
                     member: Optional[str] = None) -> m.Look:
    """One look on request — any scene, any colour set (and, for a group,
    the member it wears), any energy from 0 to 1, by id or name. Kept with
    the pools' looks and sent to the engine. LookRefused names an unknown
    scene, colour set or member."""
    async with _export.lock:
        snap = _Snapshot.read()
        choice = _request_choice(scene, color_set, energy, member, snap)
        version = snap.version(choice)
        if version is None:
            raise LookRefused(f"{choice.key}: its scene or colour set is gone",
                              missing=True)
        old = _export.looks.get(choice.key)
        look = old if old is not None and old.version == version \
            else await _build(choice, version, snap)
        _export.requested[choice.key] = choice
        _export.requested.move_to_end(choice.key)
        changed = [] if look is old else [look]
        dropped = []
        if len(_export.requested) > REQUESTED_KEPT:
            pooled = {c.key for c in pool_choices(snap)}
            while len(_export.requested) > REQUESTED_KEPT:
                key, _ = _export.requested.popitem(last=False)
                if key not in pooled:
                    _export.looks.pop(key, None)
                    dropped.append(key)
        _export.looks[choice.key] = look
        await _send(changed, dropped)
        return look


# ── the watcher ─────────────────────────────────────────────────────────────

def _watched_files() -> tuple:
    return (config.SCENES_FILE, config.COLOR_SETS_FILE,
            config.HOUSE_MODES_FILE, config.SEASONS_FILE)


def signatures() -> tuple:
    """(path, inode, mtime_ns, size) of each store a look is built from;
    (path, None) for one that does not exist. The inode catches a save by
    rename (scene_store._save_raw) that lands in the same mtime tick."""
    out = []
    for path in _watched_files():
        try:
            st = os.stat(path)
        except OSError:
            out.append((str(path), None))
            continue
        out.append((str(path), st.st_ino, st.st_mtime_ns, st.st_size))
    return tuple(out)


def _engine_life() -> Optional[tuple]:
    """Which engine the looks go to and which of its lives this is, as far
    as this side can tell: its kind, and for an engine on a socket the
    count of times it has been connected to. None while that engine is not
    answering. A change means its copy is not the one last sent."""
    from spectra.engine_port import light_engine
    facts = light_engine().facts()
    if facts.get("connected") is False:
        return None
    return (facts.get("kind"), facts.get("connects"))


@dataclass
class Watcher:
    """The stores' signatures at the last refresh, when it ran, and the
    engine it sent to."""
    seen: Optional[tuple] = None
    last_full: float = float("-inf")
    engine: Optional[tuple] = None

    async def step(self) -> bool:
        """Refresh when a store's file changed since the last refresh, when
        the engine is another one or back from a restart, when
        FULL_EVERY_S has passed, or RESEND_EVERY_S after a refresh the
        engine did not keep; True when it refreshed."""
        now = time.monotonic()
        # Read BEFORE the refresh reads the stores: a save landing
        # mid-refresh changes the signature again, so the next step
        # rebuilds it.
        current = signatures()
        engine = _engine_life()
        another = engine is not None and engine != self.engine
        since = now - self.last_full
        if (current == self.seen and not another and since < FULL_EVERY_S
                and not (_export.engine_versions is None and engine is not None
                         and since >= RESEND_EVERY_S)):
            return False
        if another:
            _export.engine_versions = None
        await refresh()
        self.seen, self.last_full = current, now
        if engine is not None:
            self.engine = engine
        return True


async def run_supervised() -> None:
    """Refresh one WATCH_EVERY_S after the start, then whenever a store's
    file changes, and every FULL_EVERY_S. Reads stores; writes nothing but
    the engine's copy."""
    watcher = Watcher()
    while True:
        await asyncio.sleep(WATCH_EVERY_S)
        try:
            await watcher.step()
        except Exception:                                # noqa: BLE001
            logger.exception("house looks: refresh failed")


def reset() -> None:
    """Tests: forget every kept look, and read the code afresh."""
    global _export
    _export = _Export()
    code_digest.cache_clear()
