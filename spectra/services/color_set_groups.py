"""Colour Set Group resolution — day-one bar item §10 ("rotating/synced
pools", docs/SPECTRA_SPEC.md). SPECTRA's read-only colour_sets.py projection
used to drop every kind=="group" field on load (extra="ignore" over an
untyped card) and every consumer filtered to kind=="set" — a Group was
structurally invisible everywhere, confirmed 2026-08-15. This module is the
ONE place a Group id gets turned into the concrete member Set it should
apply; every choke point that can receive an explicit colour-set id
(POST /room-color/apply, the select_color_set trigger action, a
FireSceneAction's color_set_id via scene_sequencer.fire_scene_by_id, the
editor's baseline/preview endpoint) resolves through it before using the
card for anything else. A "set" card passes through unchanged.

Ported from spot-effects services/trigger_engine.py
(_select_color_set_member / _execute_set_color's merge step), per the
fidelity rule: cycle (wrap/bounce)/weighted picking, exclude_current,
Palette Sync, and the group's own override `entries` merged onto the picked
member — all exercised by his 8 real authored groups
(storage/color_sets.json, read live 2026-08-15: 100% mode="cycle",
exclude_current=True, palette_sync=True; 5/8 carry real override entries;
none use weighted mode or the retired mode-lane/scene-group machinery
below) — confirmed against his actual data, not assumed.

Deliberately NOT ported (owner-retired or architecturally inapplicable):
dark/light "mode lane" variants (dark_variant/light_variant — §36 RETIRED,
zero real usage) and the SCENE_GROUP_COLOR_REF/CURRENT_COLOR_GROUP_REF
sentinels (§42 RETIRED, depends on §2 Scene Groups, which doesn't exist in
SPECTRA). Per-trigger advance/direction/pick_mode overrides aren't ported
either: SPECTRA's SelectColorSetAction/FireSceneAction carry only a set_id —
no authoring surface asks for anything else, and no real group needs them.
Every pick here is advance=1, direction=forward, the group's own `mode`.
Groups also never enter the sequencer's own wheel-travel colour-set roll
(color_wheel.wheel_positions / scene_sequencer._default_eligible_sets both
still filter to kind=="set") — that automatic mechanism picks by chromatic
wheel position, which a Group (a pool, not a palette) has none of; a Group
is only ever reached by an explicit author choice. Free-but-same-intent
(D1): Palette Sync's anchor reuses SPECTRA's OWN room-colour state
(color_journey.RoomColorState.active_set_id / wheel_position_deg) instead of
re-deriving a parallel last-applied-id/hue tracker the way legacy's
trigger_engine does (state.last_color_set_id / a private _palette_hue) —
same intent, already-persisted SPECTRA mechanism.

Cursor state (which member a cycling/bouncing group is currently on) is
IN-MEMORY ONLY, per group id, exactly like legacy's _color_cursor* dicts —
it resets on process restart; nothing here persists it.

**Direct-set override broadening (2026-08-19, his explicit ask)**: until
this date, a Set fired by its own id passed through `resolve_for_fire`
unchanged — the override-entries overlay only ever applied when the
enclosing GROUP itself was the resolved fire target. PR #117's own body
named this gap and rejected fixing it as invented behaviour with no
precedent, computed against his real data to change rendered output for
27 of 28 (group, member) override pairs at the time. He has since asked
for exactly that broadening: "[the overrides] need to apply when the
colour set is called. It still needs to use the overrides from its
parent group." `resolve_for_fire` on a "set" card now looks up every
enclosing Group (`group_ids_by_set`'s reverse index) that carries its own
non-empty `entries` and overlays them onto the set's own entries — same
`_overlay` merge, same "group wins per field per virtual" rule the
group-fire path already used for a picked member.

**Multi-group precedence** (his real data: 4 sets sit under both "First
Group" and "Blues"): every enclosing group with override entries is
chained, never just one — picking a single "owning" group would invent a
primary-owner concept PR #117's own tiered list explicitly rejected ("a
many-to-many index, not an invented single-owner tree"), and it would
contradict the "never one wins" precedent §76's likelihood-curve chaining
already established for this exact "Set in >1 Group" shape. Order is
deterministic — ascending by group name (case-insensitive), tie-broken
by id — with each group's overlay applied in that order, so the
alphabetically-LAST enclosing group wins a field/virtual conflict, same
"later layer wins" rule as everywhere else in this module. A group with
empty `entries` (no override authored) contributes nothing and is
dropped before ordering, so today's data (Blues has no entries; its 4
shared members' actual overrides all come from First Group regardless of
order) renders identically under any tie-break policy — the order only
starts to matter the day he authors conflicting override fields on two
groups sharing a member. A Set in no group, or only in groups with no
entries, returns unchanged (identity) — the common case (most of his 58
sets are ungrouped or in override-less groups) must stay a cheap no-op.

This is a LIVE OVERLAY at pick time only, exactly like the group-fire
path — it never rewrites the Set's own stored `entries`.
"""
from __future__ import annotations

import logging
import random
from typing import Optional

from spectra.services.color_sets import ColorSetCard, ColorSetEntry, SetScope

logger = logging.getLogger(__name__)

# Per-group cycling state — module-level, in-memory only (see module docstring).
_cursor: dict[str, int] = {}
_cursor_dir: dict[str, int] = {}

# ColorSetEntry fields SPECTRA's projection carries (no accent_color/ramp_ms —
# color_sets.py never modeled those; see its own docstring).
_MERGE_FIELDS = ("color_kind", "color_value", "bg_color", "bg_mode",
                 "brightness", "background_brightness")


def _bounce_step(idx: int, d: int, n: int) -> tuple[int, int]:
    nxt = idx + d
    if nxt >= n:
        d, nxt = -1, idx - 1
    elif nxt < 0:
        d, nxt = 1, idx + 1
    return nxt, d


def _hue_distance(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _palette_sync_anchor(members: list) -> Optional[int]:
    """Index of the member representing the room's current palette: the
    room's own last-applied set when it's a member here, else the member
    nearest the room's current wheel position. None = neither anchors
    (fall back to the group's private cursor)."""
    from spectra.services import color_journey, color_sets, color_wheel
    room = color_journey.load_room()
    last_id = room.active_set_id
    if last_id:
        for i, m in enumerate(members):
            if m.color_set_id == last_id:
                return i
    room_deg = room.wheel_position_deg
    if room_deg is None:
        return None
    best: Optional[int] = None
    best_d = 1e9
    for i, m in enumerate(members):
        card = color_sets.get_by_id(m.color_set_id)
        if card is None:
            continue
        pos = color_wheel.wheel_position(card).position_deg
        if pos is None:
            continue
        d = _hue_distance(pos, room_deg)
        if d < best_d:
            best, best_d = i, d
    return best


def _selectable_members(group: ColorSetCard) -> list:
    """Members whose OWN set is currently selectable — not DISABLED (owner
    ask 2026-08-25, models/color_set.py's ColorSetCard.disabled) and
    passing mode_availability (owner ask 2026-08-17, spectra/services/
    mode_availability.py) — filtered before cycling/weighting so a
    disabled or light/dark-only member never lands, regardless of how the
    group itself was reached (explicit apply, trigger action, or a scene's
    color_set_id). Disabled is checked FIRST and independently of room
    mode, matching SceneV2.disabled's "don't use this, period" semantics.
    A member whose set id no longer resolves is kept here (unfiltered) —
    the existing "missing member" handling in resolve_for_fire deals with
    staleness; this filter only ever removes an otherwise-valid member."""
    from spectra.services import color_sets, mode_availability
    from spectra.services.room_controls import load_room_controls
    room_mode = load_room_controls().display_mode
    out = []
    for m in group.members:
        card = color_sets.get_by_id(m.color_set_id)
        if card is None:
            out.append(m)
            continue
        if getattr(card, "disabled", False):
            continue
        if mode_availability.available_in_room_mode(
                card.display_availability, room_mode):
            out.append(m)
    return out


def _pick_member(group: ColorSetCard) -> Optional[str]:
    """Pick one member id, advancing (and returning) the group's cursor.
    Mirrors legacy's _select_color_set_member at SPECTRA's fixed advance=1/
    direction=forward/pick_mode=default (see module docstring). The
    candidate pool is first narrowed to selectable members (see
    _selectable_members) — an empty pool (every member currently disabled
    or mode-gated out) is the same "no usable member" outcome an empty
    group already has, reported LOUDLY by the caller rather than silently
    resolving to something else."""
    members = _selectable_members(group)
    if not members:
        return None
    n = len(members)
    cur = _cursor.get(group.id)

    if group.palette_sync:
        anchor = _palette_sync_anchor(members)
        if anchor is not None and anchor != cur:
            cur = anchor  # re-anchored: the private cycle history no longer applies

    if group.mode == "cycle":
        if cur is None:
            idx = 0
            _cursor_dir[group.id] = 1
        elif group.cycle_behavior == "bounce" and n > 1:
            d = _cursor_dir.get(group.id, 1)
            idx, d = _bounce_step(cur, d, n)
            guard = 0
            while idx == cur and guard < n:   # unreachable at advance=1, n>1; kept for safety
                idx, d = _bounce_step(idx, d, n)
                guard += 1
            _cursor_dir[group.id] = d
        else:  # wrap (or single-member bounce)
            idx = (cur + 1) % n
            if idx == cur and n > 1:
                idx = (idx + 1) % n
    else:  # weighted
        last_idx = cur if group.exclude_current else None
        weights = [0.0 if i == last_idx else m.weight for i, m in enumerate(members)]
        if sum(weights) == 0:
            weights = [m.weight for m in members]
        if sum(weights) == 0:
            weights = [1.0] * n
        idx = random.choices(range(n), weights=weights, k=1)[0]

    _cursor[group.id] = idx
    return members[idx].color_set_id


def _overlay(entries: list[ColorSetEntry], merged: dict[str, ColorSetEntry]) -> None:
    """Resolve each entry's scope to virtual ids and layer its non-None
    fields onto `merged` in place — later entries (and later calls) win
    per field, per virtual. Mirrors legacy's _execute_set_color overlay."""
    from spectra.engine_port import light_engine
    for entry in entries:
        vids = light_engine().resolve_groups(entry.scope.virtual_ids,
                                             entry.scope.categories,
                                             entry.scope.roles)
        for vid in vids:
            tgt = merged.get(vid)
            if tgt is None:
                merged[vid] = tgt = ColorSetEntry()
            for f in _MERGE_FIELDS:
                v = getattr(entry, f)
                if v is not None:
                    setattr(tgt, f, v)


def _entries_from_merge(merged: dict[str, ColorSetEntry]) -> list[ColorSetEntry]:
    return [
        ColorSetEntry(scope=SetScope(virtual_ids=[vid]),
                      **e.model_dump(exclude={"scope"}))
        for vid, e in merged.items()
    ]


def _enclosing_groups_with_overrides(set_id: str) -> list:
    """Every Group card that lists set_id as a member AND carries its own
    override entries, in the deterministic order resolve_for_fire chains
    them (see module docstring's "Multi-group precedence" section) — a
    group with no entries is dropped here since chaining it is a no-op."""
    from spectra.services import color_sets
    ids = set(group_ids_by_set().get(set_id, []))
    if not ids:
        return []
    groups = [c for c in color_sets.list_all() if c.id in ids and c.entries]
    groups.sort(key=lambda g: (g.name.casefold(), g.id))
    return groups


def _resolve_set_fire(card: ColorSetCard) -> ColorSetCard:
    """A Set fired by its own id wears every enclosing Group's own override
    entries too (2026-08-19 broadening — see module docstring). Identity
    passthrough when nothing applies, matching the group-fire path's own
    "no overrides, return unmodified" convention."""
    groups = _enclosing_groups_with_overrides(card.id)
    if not groups:
        return card
    merged: dict[str, ColorSetEntry] = {}
    _overlay(card.entries, merged)
    for group in groups:
        _overlay(group.entries, merged)
    if not merged:
        return card
    return card.model_copy(update={"entries": _entries_from_merge(merged)})


def _resolve_group_fire(card: ColorSetCard) -> Optional[ColorSetCard]:
    """Picks a member (advancing the group's cursor) and returns a synthetic
    card carrying the MEMBER's own id/name — so wheel position / room
    active_set_id / a future Palette Sync anchor check all resolve against
    the real stored member, exactly like legacy's `state.last_color_set_id`
    — with entries = the member's palette overlaid by the group's own
    override entries (group wins per field, per virtual; entries covering
    virtuals the member doesn't apply to still land). None = the group has
    no usable member (empty, or every member id is stale/not-a-set) —
    callers fall back exactly the way an unresolved plain set id already
    does."""
    chosen_id = _pick_member(card)
    if not chosen_id:
        # LOUD, not silent: a group whose members are ALL disabled (or all
        # mode-gated out) is itself unusable — the caller falls back the
        # same way an empty group already does, but the reason is named.
        logger.warning("colour group '%s' has no selectable member "
                       "(empty, or every member disabled/mode-gated) — "
                       "callers fall back to the room's active set",
                       card.name)
        return None
    return resolve_group_member(card, chosen_id)


def resolve_group_member(card: ColorSetCard, member_id: str) -> Optional[ColorSetCard]:
    """The group `card` as a fire wears it once it has picked `member_id`:
    the member's own card overlaid by the group's override entries. The
    picking is _pick_member's; this neither picks nor moves the group's
    cursor, so house_looks can work out every member a fire could land on.
    None when the member is missing or not a set."""
    from spectra.services import color_sets
    member = color_sets.get_by_id(member_id)
    if member is None or member.kind != "set":
        logger.warning("colour group '%s' member %s missing or not a set",
                       card.name, member_id)
        return None
    if not card.entries:
        return member
    merged: dict[str, ColorSetEntry] = {}
    _overlay(member.entries, merged)
    _overlay(card.entries, merged)
    if not merged:
        return member
    return member.model_copy(update={"entries": _entries_from_merge(merged)})


def resolve_for_fire(card: ColorSetCard) -> Optional[ColorSetCard]:
    """A "group" card picks a member and overlays the group's own override
    entries onto it (see _resolve_group_fire). A "set" card overlays every
    enclosing group's override entries onto its own (see _resolve_set_fire,
    2026-08-19 broadening) — a set in no overriding group returns
    unchanged. None only ever comes from the group branch (no usable
    member); a direct set call always resolves to a card."""
    if card.kind == "group":
        return _resolve_group_fire(card)
    return _resolve_set_fire(card)


def resolve_for_fire_mode_gated(card: ColorSetCard, room_mode: str,
                                *, music: bool = True) -> Optional[ColorSetCard]:
    """resolve_for_fire, plus mode-availability (owner ask 2026-08-17): the
    CARD ITSELF (set or group) is checked against room_mode BEFORE any
    group-member substitution — a group marked light/dark-only is skipped
    as a whole, not silently resolved to a member — and the RESOLVED card
    (a member, if it was a group) is checked again, on top of
    _selectable_members already filtering the member pool a group
    picks from. None means "nothing usable/available" — callers already
    treat resolve_for_fire's None as an unresolved reference and fall back
    to the room's active set; this is the same fallback, one more reason
    for it. Automatic choke points only (scene_sequencer.fire_scene_by_id,
    trigger_engine._default_select_color_set) — manual applies call
    resolve_ref/resolve_for_fire directly and are never mode-gated.

    `music=False` says THIS fire is not the music show: the one caller that
    passes it is scene_sequencer.fire_scene_by_id on an origin="house"
    fire. It turns off exactly one gate, the GROUP's "ambient only — not
    for music" flag below (models/color_set.py's ColorSetCard.
    scene_v2_opt_out, the Admiral's ask 2026-11-30) — `disabled` and mode
    availability still apply, because neither has anything to do with
    music. A house mode naming an ambient-only group is the whole point of
    the flag, so it must not be the thing the flag blocks."""
    from spectra.services import mode_availability
    # DISABLED first, and independent of room mode (owner ask 2026-08-25 —
    # models/color_set.py's ColorSetCard.disabled): the stronger statement
    # wins the reason when both apply, mirroring scene_sequencer.
    # fire_scene_by_id's own disabled-before-mode_availability order.
    if getattr(card, "disabled", False):
        logger.info("colour card '%s' is disabled — not chosen", card.name)
        return None
    # AMBIENT ONLY — NOT FOR MUSIC (his ask 2026-11-30), a GROUP-card flag:
    # a named reference to this group from the music show (a stored
    # select_color_set trigger, a music/trigger-driven scene fire) is
    # skipped and falls back exactly as an unusable group already does. A
    # house fire (music=False) and every explicit human action (Force
    # Colour, a manual apply, Preview — none of which come through here)
    # are unaffected. Checked on the card itself only: the flag on a
    # MEMBER set is the pool-level opt-out, which the pools apply
    # themselves, and a member fired by its own id is a reference he
    # authored to that set, not to this group.
    if music and card.kind == "group" and getattr(card, "scene_v2_opt_out", False):
        logger.info("colour group '%s' is ambient only (not for music) — "
                    "not chosen by the show", card.name)
        return None
    if not mode_availability.available_in_room_mode(
            card.display_availability, room_mode):
        return None
    resolved = resolve_for_fire(card)
    if resolved is None:
        return None
    # The resolved member is re-checked too — _selectable_members already
    # filters a group's pool, but a DIRECT set reference reaches here
    # having only been checked as `card` above (same card, so this is a
    # no-op there) and a stale/odd resolution path must not slip past.
    if getattr(resolved, "disabled", False):
        logger.info("colour card '%s' resolved to disabled '%s' — not chosen",
                    card.name, resolved.name)
        return None
    if not mode_availability.available_in_room_mode(
            resolved.display_availability, room_mode):
        return None
    return resolved


def group_ids_by_set() -> dict[str, list[str]]:
    """Reverse index: colour-set id → every Group card id that lists it as a
    member. Used only by the likelihood-curve selector (selection_kernel.
    build_color_set_candidates' group_ids_by_set param) to find which
    groups' curves should multiply onto a set's own score — a different
    concern from resolve_for_fire's pick-a-member resolution above, but the
    same underlying membership data, so both read spectra.services.color_sets
    rather than each keeping a private copy."""
    from spectra.services import color_sets
    out: dict[str, list[str]] = {}
    for card in color_sets.list_all():
        if card.kind != "group":
            continue
        for member in card.members:
            out.setdefault(member.color_set_id, []).append(card.id)
    return out


def resolve_ref(set_id: str) -> ColorSetCard:
    """Look up set_id and resolve it to a concrete 'set' card — raises
    ValueError (unknown id / unusable group) for callers that want a hard
    failure (the explicit manual-apply surfaces). Callers that want a
    graceful fallback to the room's active set instead should call
    resolve_for_fire directly on an already-looked-up card (scene_sequencer
    .fire_scene_by_id's convention: a missing/unusable colour set silently
    wears the room's active set rather than failing a scene fire)."""
    from spectra.services import color_sets
    card = color_sets.get_by_id(set_id)
    if card is None:
        raise ValueError(f"colour set '{set_id}' not found")
    resolved = resolve_for_fire(card)
    if resolved is None:
        raise ValueError(
            f"colour group '{card.name}' has no usable member "
            f"(empty, or every member is disabled / unavailable in the "
            f"room's current display mode)")
    return resolved
