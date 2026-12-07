"""Shared device model (SpotFX-authored, NOT vendored fork code).

The owner's architecture decision names the device model — device categories,
the effect-parameter registry, virtual topology — as SHARED LIBRARY, so both
spot-effects and SPECTRA resolve targets against one truth. This module is
the library form: file-backed, read-only, no engine imports. It carries the
two compiler touches the SceneV2 design moves behind the shared seam
(`services/effect_params` lookups and `morph_compiler.resolve_scope`).

spot-effects keeps its own `services/effect_params` / `device_category_service`
until it is replaced (untouched-until-switchover doctrine); SPECTRA imports
only this module. Reads are mtime-cached; call `refresh()` to force a reload.

Paths are module-level so executable specs can point them at temp files.
"""
from __future__ import annotations

import importlib
import inspect
import json
from pathlib import Path
from typing import Any, Optional

import voluptuous as vol

_REPO_ROOT = Path(__file__).parent.parent
EFFECT_PARAMS_FILE = _REPO_ROOT / "config" / "effect_params.json"
CATEGORIES_FILE = _REPO_ROOT / "storage" / "device_categories.json"

_registry_cache: tuple[int, dict] | None = None
_categories_cache: tuple[int, dict] | None = None
_param_description_cache: dict[str, dict[str, str]] = {}
_schema_default_cache: dict[str, dict[str, Any]] = {}

# Registry effect ids that differ from their fx module name — mirrors
# scripts/backfill_param_defaults.py's own MODULE_ALIAS (kept as a second,
# independent copy on purpose: that script is a one-off maintenance tool,
# this module is imported at request time by both processes).
_EFFECT_MODULE_ALIAS = {"noise": "noise2d"}


def refresh() -> None:
    global _registry_cache, _categories_cache
    _registry_cache = None
    _categories_cache = None
    _param_description_cache.clear()
    _schema_default_cache.clear()


def _load_cached(path: Path, cache: tuple[int, dict] | None) -> tuple[tuple[int, dict], dict]:
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return (0, {}), {}
    if cache is not None and cache[0] == mtime:
        return cache, cache[1]
    data = json.loads(path.read_text(encoding="utf-8"))
    return (mtime, data), data


def registry() -> dict:
    global _registry_cache
    _registry_cache, data = _load_cached(EFFECT_PARAMS_FILE, _registry_cache)
    return data


def _categories_raw() -> dict:
    global _categories_cache
    _categories_cache, data = _load_cached(CATEGORIES_FILE, _categories_cache)
    return data


# ── categories / virtual topology ────────────────────────────────────────────

def list_categories() -> list[dict]:
    return list(_categories_raw().values())


def get_category_by_name(name: str) -> Optional[dict]:
    for cat in list_categories():
        if cat.get("name") == name:
            return cat
    return None


def category_subtree(category: str) -> list[dict]:
    """The named category and every descendant, parent-first; [] if unknown."""
    root = get_category_by_name(category)
    if not root:
        return []
    cats = list_categories()
    out: list[dict] = []
    seen: set[str] = set()  # guards against parent_id cycles

    def _walk(c: dict) -> None:
        if c["id"] in seen:
            return
        seen.add(c["id"])
        out.append(c)
        for child in cats:
            if child.get("parent_id") == c["id"]:
                _walk(child)

    _walk(root)
    return out


def get_virtuals_for_category(category: str) -> list[str]:
    """Virtuals of the named category AND every descendant (dedup'd,
    parent-first) — a category target covers its whole subtree."""
    out: list[str] = []
    seen: set[str] = set()
    for cat in category_subtree(category):
        for v in cat.get("virtuals", []):
            if v not in seen:
                seen.add(v)
                out.append(v)
    return out


def get_effects_for_category(category: str) -> list[str]:
    """The subtree's union of curated effect lists (dedup'd, parent-first)."""
    out: list[str] = []
    seen: set[str] = set()
    for cat in category_subtree(category):
        for e in cat.get("effects", []):
            if e not in seen:
                seen.add(e)
                out.append(e)
    return out


# The one category whose subtree is Matrix-shaped (a real rows x cols
# panel, e.g. crystal-mapper) — every other category (Strips/Singles/Hue
# style) is a plain pixel strip. Mirrors the binary fx.effects.twod.Twod
# itself splits effect classes on (see effect_dimension() below), so the
# two compose into "does the engine even support this effect here".
_MATRIX_DIMENSION_ROOT = "Matrix"


def category_dimension(category: str) -> str:
    """'2d' for the Matrix category and its descendants, '1d' for every
    other category — walks parent_id up from `category`. An unknown name
    or a cycle defaults to '1d' (the common case) rather than raising."""
    cat = get_category_by_name(category)
    if cat is None:
        return "1d"
    by_id = {c["id"]: c for c in list_categories()}
    seen: set[str] = set()
    while cat is not None:
        if cat.get("name") == _MATRIX_DIMENSION_ROOT:
            return "2d"
        cid = cat.get("id")
        if cid is None or cid in seen:
            break
        seen.add(cid)
        pid = cat.get("parent_id")
        cat = by_id.get(pid) if pid else None
    return "1d"


def category_effect_options(category: str) -> list[str]:
    """This ONE category's own curated effects, plus every registered
    effect (config/effect_params.json) whose own device dimension
    (effect_dimension()) matches this category's (category_dimension())
    and that the curated list doesn't already name.

    The curated per-category `effects` array in storage/device_categories.
    json is a hand-maintained shortlist and has drifted behind the
    registry more than once — found 2026-09-22 (a-scene-cant-select-an-
    effect-its-own-category-doesn't-curate): `eye`, `fireworks1d` and
    `fish` were all registered, working effects that NO category curated
    at all, so a category-target scene entry (the Initial Set tab's
    effect dropdown, sourced from this) could never even OFFER them —
    the Admiral's own Fireworks-strips-into-Fish copy hit this on
    `fireworks1d`/Strips; `eye`/Matrix (Eye V2's own stored entry) has
    the identical gap. Curated names are listed first, in their curated
    order, so this never reorders what was already correct.

    Deliberately per-category, not subtree-unioned like
    get_effects_for_category() — callers that need the subtree union
    (spectra/web/src/scenes/effectOptions.ts's subtreeEffects) already
    walk the subtree themselves and union each category's own list; doing
    it twice here would just add redundant work with no different
    result."""
    cat = get_category_by_name(category)
    curated = list(cat.get("effects", [])) if cat else []
    seen = set(curated)
    out = list(curated)
    want_dim = category_dimension(category)
    for etype in effect_types():
        if etype in seen:
            continue
        if effect_dimension(etype) == want_dim:
            seen.add(etype)
            out.append(etype)
    return out


def get_all_virtual_ids() -> list[str]:
    return [v for cat in list_categories() for v in cat.get("virtuals", [])]


def get_virtuals_for_role(role: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for cat in list_categories():
        if cat.get("role") == role:
            for vid in cat.get("virtuals", []):
                if vid not in seen:
                    seen.add(vid)
                    out.append(vid)
    return out


def resolve_scope(virtual_ids: list[str] = (), categories: list[str] = (),
                  roles: list[str] = ()) -> list[str]:
    """Union of virtual_ids ∪ category-subtree virtuals ∪ role virtuals,
    always intersected with the imported set; empty scope = all imported.
    Mirrors spot-effects' morph_compiler.resolve_scope — never writes to
    virtuals the device model doesn't own."""
    imported = set(get_all_virtual_ids())
    if not virtual_ids and not categories and not roles:
        return list(dict.fromkeys(get_all_virtual_ids()))
    out: list[str] = []
    seen: set[str] = set()

    def _add(vid: str) -> None:
        if vid and vid not in seen and vid in imported:
            seen.add(vid)
            out.append(vid)

    for vid in virtual_ids:
        _add(vid)
    for cat in categories:
        for vid in get_virtuals_for_category(cat):
            _add(vid)
    for role in roles:
        for vid in get_virtuals_for_role(role):
            _add(vid)
    return out


# The vendored effects carrying the charge/lull/drop phase machinery: the
# `phase` ("none"|"charge"|"lull"|"drop") + `phase_progress` (0→1) config
# pair, edge-detected in config_updated and consumed per draw, with the
# shared orphan watchdog (fx/effects/particle_handoff.phase_release_due).
# Matches the original SpotFX program's PHASE_EFFECTS set; deliberately NOT
# part of the effect-parameter registry below — phase keys ride ONLY
# dedicated phase writes, never editor surfaces or band patches.
# THE STRIP PHASE LAYER (2026-10-11, strip phase plan phase 1 — fx/effects/
# strip_phase.py is the binding statement): the 1-D effects that take
# charge/lull/drop from the ONE shared layer (gain, set-colour fill, drop
# shockwave, the lull's fade at the shared dark point, the white guard, the
# flare punch). Membership is unioned into PHASE_EFFECTS, LULL_DARK_EFFECTS
# and DROP_INTENSITY_EFFECTS below, so SpotFX tells a member everything with
# no SpotFX code change; and scene_response._drive_phase holds a member's
# phases back while a house mode owns the look (his call 4). Every
# registered 1-D effect either joins or is named in STRIP_PHASE_EXCEPTIONS
# with its reason (tests/test_strip_phase.py's guard). The Black Hole strip
# joined in plan phase 2 (2026-10-11), the Orbits and Fireworks strips in
# plan phase 3: the layer draws their phases and owns their phase plumbing,
# each effect keeps its own choreography (fx/effects/blackhole1d.py,
# orbits1d.py, fireworks1d.py).
STRIP_PHASE_EFFECTS = frozenset({"melt", "power", "blackhole1d", "orbits1d",
                                 "fireworks1d"})

STRIP_PHASE_EXCEPTIONS = {
    "pulse": "the Singles' one-colour light with its own lull/drop and flash budget",
    "gradient": "the house Singles' breathing colour (House Star/House Fish), not a strip",
    "blender": "a Matrix compositing helper (blends other virtuals), not a strip look",
    # THE HOLIDAY LOOKS (2026-12-06, the Admiral on the holiday effects plan:
    # "we won't use this for music, it should only be on for house modes").
    # Staying out of the strip phase layer is not an oversight to be fixed
    # later — it IS the partition. The layer is what hands an effect
    # charge/lull/drop, the drop shockwave, the lull dark point and the flare
    # punch, so an effect that never joins it structurally cannot react to a
    # song, whatever a scene author does. Neither effect subscribes to audio
    # either, and neither is in morph.supported_effects or the sequencer, so
    # nothing auto-picks them for a show.
    "twinkle": "an ambient holiday look for house modes only - never music-reactive",
    "retro_chase": "an ambient holiday look for house modes only - never music-reactive",
}

PHASE_EFFECTS = frozenset({
    "blackhole", "blackhole1d", "orbits", "orbits1d", "radial",
    "fireworks", "fireworks1d", "squiggles", "dancer", "eye", "fish",
    "pulse", "sauron",
}) | STRIP_PHASE_EFFECTS

# The ONE-COLOUR effects (single-led-power plan, phase 2): each pixel is one
# light wearing one colour. Three things key off this set, and only these:
#   - the engine FEEDS them section intensity and tempo (`energy`, `beat_ms`
#     — spectra/services/pulse_feed.py), keys that, like the phase keys
#     above, are deliberately NOT in the registry below;
#   - the compiler FILLS their colour from the strips' gradient where a
#     colour set has no entry of its own for them, and in rainbow sets
#     (spectra/services/scene_compiler.set_entries_for);
#   - their charge/lull/drop is withheld while a house mode's resting look
#     owns the room, because a lull takes them to TRUE black, which is only
#     right during a music show (scene_response._drive_phase).
ONE_COLOUR_EFFECTS = frozenset({"pulse"})

# ... and who is FED the song's section energy by the pulse feed
# (spectra/services/pulse_feed.py): the one-colour effects take `energy`
# and `beat_ms`; Star (radial, the star improve plan 2026-11-12) takes
# `energy` alone — its star wave paces itself by it.
ENERGY_FED_EFFECTS = ONE_COLOUR_EFFECTS | frozenset({"radial"})
ENERGY_ONLY_EFFECTS = frozenset({"radial"})

# The LULL-DARK effects (2026-10-07, the Admiral: "set a max time for that
# portion to 3 seconds ... Do just these 3 effects for now"): phase effects
# whose lull goes dark at a DARK POINT read through the shared rule in
# fx/effects/lull_dark.py — dark for half the lull, never longer than the
# room's lull_dark_max_s. Membership is what makes SpotFX push the lull's
# own timing (`lull_ramp_s`, `lull_dark_s`) on the lull arm write
# (spectra scene_response._drive_phase); an effect not listed here never
# receives those keys. To opt an effect in, follow lull_dark.py's own
# "HOW A LULL EFFECT OPTS IN". Every STRIP_PHASE_EFFECTS member is one (the
# strip layer reads the same rule) — the Black Hole strip among them since
# plan phase 2, the Orbits and Fireworks strips since phase 3.
# Star (radial) joined 2026-10-13 (the star plan, his "lull b"): its
# bands fall into the core and the panel is black at the dark point, read
# off the same rule (fx/effects/radial.py `_lull_bands`).
LULL_DARK_EFFECTS = frozenset({"blackhole", "squiggles", "pulse", "radial"}) \
    | STRIP_PHASE_EFFECTS

# A FLARE IN THE LULL'S DARK PUNCHES THROUGH (the Admiral's answer 5 on the
# strip phase plan, 2026-10-11, extended past the strips in that plan's
# phase 5: "so a flare in a dark room lights everything together"): the
# lull-dark effects that take SpotFX's `flare_punch` poke — a flare batch
# that wrote to one of these while a lull is armed punches its dark open for
# the length of fx/effects/lull_dark.punch_envelope (spectra
# scene_response._punch_lull). Every strip phase member, plus the crystal's
# Black Hole and Squiggles and the Pulse singles. To join, follow
# lull_dark.py's "HOW A LULL EFFECT TAKES THE PUNCH". Must equal the
# registered effects whose schema carries lull_dark.PUNCH_KEY
# (tests/test_flare_punch_crystal.py holds that).
FLARE_PUNCH_EFFECTS = frozenset({"blackhole", "squiggles", "pulse"}) \
    | STRIP_PHASE_EFFECTS

# THE LULL HAND-OFF HOOK (2026-10-08, fish-lull plan phase 1): phase effects
# whose lull can be TOLD how many pieces to leave on the panel at its
# half-way mark (`lull_keep`), which effect the drop will land on
# (`lull_next`) and the lull's real length (`lull_s`) — all three pushed on
# EVERY lull arm (spectra scene_response._drive_phase). fx/effects/
# lull_handoff.py is the binding statement, including how an effect opts in;
# the drop-scene-variety work supplies the RESOLVER that decides the values
# (scene_response.install_lull_handoff_resolver), never a second hook.
# Orbits joined in phase 3 (the fireworks melds): told `lull_keep` N it holds
# N spaced blobs for a Fireworks drop instead of its one.
LULL_HANDOFF_EFFECTS = frozenset({"fish", "orbits"})

# THE DROP SHOCKWAVE (fx/effects/phase_grammar.py — the transitions-drop
# plan, phase 1, the Admiral: the wave is born on "the perimeter of the eye,
# not the center of the screen ... don't do the shockwave for fireworks"):
# the Matrix effects whose drop gets the shared Shockwave overlay, each
# naming its own eye (`shock_rim()`). Membership is what makes SpotFX push
# the lull's BREATH-HOLD keys (`lull_breath_at_s`, `lull_breath_s` — a short
# true black right before the drop) on every lull arm and the fire's
# intensity on every drop arm (below). NEVER Fireworks — it keeps its own
# drop. Must equal the set of effect classes with DROP_SHOCK = True
# (tests/test_phase_grammar.py holds that).
DROP_SHOCK_EFFECTS = frozenset({"blackhole", "orbits", "sauron", "eye",
                                "fish"})

# ... and who is TOLD whether a drop may paint its shockwave
# (`drop_shock_on`, phase_grammar.SHOCK_ON_KEY — the room's switch, the
# scene's and the top-bar Energy floor; spectra scene_response.
# _drop_shock_keys). The crystal's Shockwave members and, since 2026-10-12
# (the Admiral: "stip shockwave, yes"), every STRIP_PHASE_EFFECTS member,
# whose own drop shockwave (fx/effects/strip_phase.py) obeys the same three
# switches. Skipped, only the shockwave goes — every other part of the
# drop still runs.
# Star (radial, 2026-10-13, the star plan's "drop d 3") is told too: it
# never takes the shared Shockwave overlay (its drop is the bands snapping
# back, fx/effects/radial.py), but told False that snap is withheld and the
# drop is its plain bloom — the same three switches govern it.
DROP_SHOCK_TOLD_EFFECTS = DROP_SHOCK_EFFECTS | STRIP_PHASE_EFFECTS | {"radial"}

# THE BREATH-HOLD (fx/effects/phase_grammar.py): the effects SpotFX tells
# the lull's short true black right before the drop (`lull_breath_at_s`,
# `lull_breath_s`). 2026-10-12, the Admiral: "I want orbits and fish to
# specifically not go dark completely on the crystal or the strips. I do
# want it on pulse effect, though" / "orbits should keep at least one dim
# blob". So: the Shockwave members WITHOUT the Fish (its class opts out,
# Twod.BREATH_HOLD = False), PLUS Pulse (fx/effects/pulse.py — the Singles
# go fully dark for the breath). Orbits stays told but breathes only down
# to its own BREATH_FLOOR (a dim blob, never black). Must equal the
# registered effects whose class takes the breath
# (tests/test_drop_feedback_1012.py holds that).
# Star (radial) joined 2026-10-13 (the star plan): like Pulse it is not a
# Shockwave member and takes the breath in its own draw.
BREATH_HOLD_EFFECTS = (DROP_SHOCK_EFFECTS - {"fish"}) | {"pulse", "radial"}

# THE PRE-DROP (fx/effects/pre_drop.py is the binding statement; predrop plan
# step 5): the effects SpotFX tells a pre-drop on a lull arm that plays one
# (`pre_drop_at_s`, `pre_drop_s`, `pre_drop_kind`, `pre_drop_look`) and whose
# lull — progress ramp, dark point, breath-hold — it measures to the
# pre-drop instead of the drop. An effect joins once its look is built:
# Fireworks' rockets and Pulse's burst/swell (step 6), Orbits' jitter-and-
# grow return and Black Hole's infall ring, idea 1 (step 7 — Orbits was
# approved in step 6 and shipped one PR later so each look stayed
# separately reviewable), Fish's dart to the centre, Star's outline growing
# out of the centre and Sauron's dimmed glare (step 8), and every strip
# phase member (step 9): the shared layer's sparse twinkle at the effect's
# own brightness (fx/effects/strip_phase.py) on Melt, Power and the Black
# Hole and Orbits strips, and the Fireworks strip's two rockets fired on the
# pre-drop — never Squiggles. A member is told every key on
# every lull arm (zeros when its pre-drop does not play), and every other
# effect's arm write is byte-identical to before the engine existed
# (tests/test_pre_drop_arm_identity.py); the engine decides whether a
# pre-drop plays either way, so the drop's colour change fades across one
# that does. A member must also declare its looks (`pre_drop_looks` in
# config/effect_params.json, `pre_drop_looks()` below).
PRE_DROP_EFFECTS: frozenset = frozenset(
    {"fireworks", "pulse", "orbits", "blackhole", "fish", "radial",
     "sauron"}) | STRIP_PHASE_EFFECTS

# ... and its drop-side half: effects told the fire's intensity on every
# drop arm (`drop_intensity`) so the drop's length and speed scale with the
# music (lull_handoff.drop_scale). Every STRIP_PHASE_EFFECTS member too (the
# strip layer sizes its drop shockwave by it), and every DROP_SHOCK_EFFECTS
# member (the Fish's own drop, and every Shockwave member's wave and debris).
DROP_INTENSITY_EFFECTS = (
    frozenset({"fish", "radial"}) | STRIP_PHASE_EFFECTS | DROP_SHOCK_EFFECTS
)  # Star: the told intensity sizes its bands' snap-back (radial.py)

# THE DROP COLOUR RE-SAMPLE (fx/effects/drop_colour_resample.py is the
# binding statement; widened 2026-10-28, the Admiral: "yes, the star
# should change color" on a drop with no pre-drop too): told on every drop
# arm whether a colour change actually landed on it (ResponseEngine.
# on_event's own drop-colour claim), so a member's thrown-back pieces
# re-sample their palette positions exactly when the set moved. Star only
# — no other effect re-samples a palette position this way.
DROP_COLOUR_RESAMPLE_EFFECTS = frozenset({"radial"})

# THE DROP-LED SCENE SWITCH's families (2026-10-08, drop-scene-variety plan
# phase 2 — spectra/services/drop_switch.py is the binding statement). A
# scene can carry a drop-led switch when its Matrix effect is in one of
# these: the CENTRE-BURST family explodes from the centre on its drop (his
# own list: "star, orbits, and black hole explode from the center ...
# include squiggles", plus the fish, whose lull already hands off), and
# FIREWORKS is its own family (its pairs are the phase-3 melds — keepers
# that burst on the drop, swallowed by the Black Hole a second after it,
# imploding into the next scene on the next big bass hit). Every member's
# _adopt_handoff takes any predecessor's particle snapshot.
CENTRE_BURST_EFFECTS = frozenset({"radial", "orbits", "blackhole",
                                  "squiggles", "fish"})
DROP_FIREWORKS_EFFECTS = frozenset({"fireworks"})
DROP_SWITCH_EFFECTS = CENTRE_BURST_EFFECTS | DROP_FIREWORKS_EFFECTS

# The vendored effects carrying the flare-driven payoff burst: the
# `burst_rockets` config key (an instant "explode N payoff rockets NOW"
# count, edge-detected in config_updated, consumed per draw, self-reset to
# 0 after firing — the drop payoff's own spawn shape, see each effect's
# _flare_burst). Like the phase keys above, deliberately NOT part of the
# effect-parameter registry below — burst_rockets rides ONLY the dedicated
# firework_burst flare write (spectra scene_response._firework_burst),
# never editor surfaces or band patches.
FIREWORK_BURST_EFFECTS = frozenset({"fireworks", "fireworks1d"})

# The vendored effects carrying the flare-driven BLOB RUSH: the `blob_rush`
# config key (an instant "spawn this many blobs NOW, evenly spread" count,
# edge-detected in config_updated, consumed per draw, self-reset to 0 after
# firing — see fx/effects/blackhole.py's _blob_rush). Same discipline as
# the two sets above: deliberately NOT part of the effect-parameter
# registry below, so it rides ONLY the dedicated blob_rush flare write
# (spectra scene_response._blob_rush), never an editor surface or a band
# patch. 2D Blackhole only — blackhole1d is a 1px ring view of the same
# field with no hex boundary to arrive from and its own per-strip
# population; his ask named Black Hole's event horizon and its max blob
# counts, and mirroring it there was not asked for.
BLOB_RUSH_EFFECTS = frozenset({"blackhole"})

# The effects carrying the Pulse flare pokes (single-led-power plan, phase
# 3): `flash` (a strength — the light jumps and fades back) and `flip` (a
# count — the colour turns 180° and swings back round the wheel), the same
# edge-detected, self-resetting shape as burst_rockets/blob_rush and, like
# them, deliberately absent from the registry: they ride ONLY the
# pulse_flash / pulse_flip flare writes (spectra scene_response.
# _pulse_flash/_pulse_flip). The size, angle and timing they produce are
# Pulse's own registered settings.
PULSE_FLARE_EFFECTS = frozenset({"pulse"})

# The effects carrying the BIG FISH flare poke (2026-10-08): `big_fish` (the
# fire's intensity — one really large fish swims across the panel behind
# the others, its speed and colour set by that intensity; see
# fx/effects/fish.py's BIG FISH block). Same edge-detected, self-resetting
# shape as the sets above and, like them, absent from the registry: it
# rides ONLY the big_fish flare write (spectra scene_response._big_fish).
# Its brightness, size and crossing times are Fish's own registered
# settings.
BIG_FISH_EFFECTS = frozenset({"fish"})

# The effects carrying the SAURON SURGE flare poke (2026-10-10, the Sauron
# eye plan): `surge` (the fire's intensity — the eye's flames erupt toward
# the crystal's edge, the iris and the ember sky flare, and the fire burns
# back over ~0.55 s; see fx/effects/sauron.py's module docstring). Same
# edge-detected, self-resetting shape as the sets above and, like them,
# absent from the registry: it rides ONLY the sauron_surge flare write
# (spectra scene_response._sauron_surge).
SAURON_SURGE_EFFECTS = frozenset({"sauron"})

# THE WORD SHAPE EFFECTS (Word Shapes plan W0.3, 2026-11-15): the effects
# that know how to draw a sung word's shape and are therefore told
# fx/effects/word_shape_keys.py's six keys on a `word_shape` flare-kind
# fire (spectra scene_response._word_shape, over _flare_states() so a Light
# Show "flares off" target gets none). Same membership-gate shape as the
# sets above, and like them the keys are deliberately absent from the
# effect-parameter registry: they ride ONLY that one write.
#
# ONE NAME PER WAVE-1 ROW. W0.3 built the whole engine contract — the
# class, the kind, the planner's shape branch, the fire path, the told
# write — and wired NO effect to it; wave 1 adds each effect (Black Hole's
# shaped horizon, STAR's shaped radius, Orbits' tethers, Fish's procession,
# Sauron's shaped iris and pupil, Fireworks' shaped burst) one row at a
# time, each behind the Admiral's own tuning gate (docs/ADDING_EFFECTS.md),
# and each adding its own name here and nowhere else. A scene with a Words
# band and a Word Shape kind writes to no fixture but these. To join,
# follow fx/effects/word_shape_keys.py's own "HOW AN EFFECT OPTS IN";
# tests/test_word_shape_contract.py's `WIRED` tuple is the proof that has
# to be edited in the same change.
WORD_SHAPE_EFFECTS: frozenset = frozenset({
    # W1.6 — STAR: the shape joins the radial's own angle divisor and the
    # rotation governor eases the spin to a stop, so the shape stands
    # upright through the hold (fx/effects/radial.py's WORD SHAPES block).
    "radial",
    # W1.5 — SAURON: the iris boundary and the slit lens each blend into
    # the shape's own distance field, so the eye's edge and its pupil
    # become the shape at once (his Q8 C; fx/effects/sauron.py).
    "sauron",
    # W1.2 — FIREWORKS: the shaped payoff burst, one big centred firework
    # per sung word whose sparks arrive ON the word (~70% of them on the
    # outline) and hang there (fx/effects/fireworks.py's WORD SHAPES
    # block). The STRIP (fireworks1d) gets nothing — a shape has nowhere
    # to be drawn on one line.
    "fireworks",
    # W1.3 — ORBITS: few trace the shape together, many become its outline
    # (fx/effects/orbits.py's WORD SHAPES block). The 2-D Matrix effect
    # only: `orbits1d` knows no shapes, and a strip has no outline to draw
    # one on.
    "orbits",
    # W1.1 — Black Hole: the event horizon's radius becomes a radius per
    # angle, the captives ride the swelling ring onto the outline and the
    # black disc follows it (fx/effects/blackhole.py's WORD SHAPES block).
    # `blackhole1d` is deliberately NOT here and never will be: it is a
    # STRIP, and a shape has no meaning on one line of pixels.
    "blackhole",
    # W1.4 — FISH: the fish swim onto the outline nose to tail, circle it
    # for the phrase and peel away, with the water keeping a trace of the
    # loop behind them when there are few (fx/effects/fish.py's WORD SHAPES
    # block). The first effect to declare a minimum form, below.
    "fish",
})

# THE PER-EFFECT MINIMUM FORM (plan section 2.4): an effect whose shape
# cannot credibly assemble inside the Energy-paced form time (the plan gives
# Fish 2.0 s — a procession of fish has to swim into place) declares its own
# floor here, in seconds, keyed by registry name. The planner's timing takes
# the LARGER of the Energy-paced form and this (room_controls.
# word_shape_timing), so the band fires early enough for whatever is
# showing.
#
# THE MINIMUM LIVES HERE, NOT AS A REGISTERED PARAM, on purpose: it is a
# fact SpotFX's planner needs BEFORE it has asked any effect anything (it
# decides the lead), and a Sonic-tellable number would let the room be
# retuned into a shape that cannot assemble. fx/effects/word_shape_keys.py's
# "HOW AN EFFECT OPTS IN" says the same.
WORD_SHAPE_FORM_MIN_S: dict[str, float] = {
    # FISH (plan row W1.4): a procession has to SWIM onto the outline — the
    # fish are steered, never placed, under their own turn clamp and speed
    # ease, so a 0.5-0.9 s Energy-paced form would land the word with the
    # shoal still crossing the pond. 2.0 s is what the measured approach
    # needs (scripts/check_fish_word_shape.py section 4).
    "fish": 2.0,
    # FIREWORKS (plan row W4.3, his room verdict 2026-11-17, REVISED by row
    # W5.6, his second room verdict 2026-11-18). The floor is HOW EARLY THE
    # WRITE ARRIVES, which is all this effect needs: it goes quiet 0.25 s
    # before the shaped burst leaves the centre, and the burst's own flight
    # is 2.0 s (`fx/effects/fireworks.py`'s WORD SHAPES block). So the floor
    # is exactly `WORD_SHAPE_HUSH_S + WORD_SHAPE_FLIGHT_S` = 0.25 + 2.0.
    #
    # W4.3 READ 2.0 (a 1.2 s quiet in front of a 0.8 s flight); his second
    # verdict gave the quiet 80% less time — "I think we can give it 80%
    # less pre-fire darkness time" — and the burst 60% less speed — "Slow
    # the burst by 60% so we can see the blobs moving out to the outline" —
    # so the two halves swapped sizes and the floor went UP by a quarter of
    # a second. There is deliberately no seventh told key for a "quiet":
    # that would reopen the W0.3 told-key contract for one effect, and the
    # form already means exactly this.
    #
    # It has the same consequence Fish's floor has, and it is worth stating
    # rather than discovering: the band fires 2.25 s EARLY, so a COLOUR kind
    # pooled in a Fireworks scene's Words band lands 2.25 s early too.
    "fireworks": 2.25,
}


def word_shape_form_min_s(effect_types=None) -> float:
    """The longest minimum form among `effect_types`, or — with none given
    — among EVERY effect that declares one.

    ASK WITH THE SHOWING SCENE'S OWN EFFECTS WHEREVER YOU CAN (W0.3 review,
    2026-11-16). The global maximum is a LAST RESORT, never the plan-time
    answer: because the form an effect is actually TOLD is the time LEFT to
    the word at the tick that fires it, the lead and the form are the SAME
    number in practice, so a lead inflated to the global maximum does not
    merely fire early — it makes every scene's shape FORM over that
    maximum. Once Fish's wave-1 row declares 2.0 s, asking globally would
    give a Black Hole scene a 2.0 s form in place of the approved
    Energy-paced 0.5-0.9 s. So:
      * PLAN TIME asks with the SHOWING scene's live effect types
        (engine.lyric_shape_timing, over conductor.virtuals). The showing
        scene can change between the plan and the word; that is the same
        "conservative at plan time, exact at fire time" trade the colour
        path already makes, and it errs by at most one scene's difference
        rather than by the whole library's maximum.
      * FIRE TIME asks again with the live effects, so the floor applied to
        the told form is always the real one
        (engine.fire_lyric_shape_event).
      * NO EFFECT TYPES AT ALL — a bare TriggerEngine with no room wired (a
        spec, or the Test Bed on a host with no conductor) — falls back to
        the global maximum, the only safe answer when the room is unknown.
    0.0 with nothing declared — the Energy-paced form stands alone."""
    if not WORD_SHAPE_FORM_MIN_S:
        return 0.0
    if effect_types is None:
        return max(WORD_SHAPE_FORM_MIN_S.values())
    mins = [WORD_SHAPE_FORM_MIN_S[e] for e in effect_types
            if e in WORD_SHAPE_FORM_MIN_S]
    return max(mins) if mins else 0.0


# THE PER-EFFECT HOLD STRETCH (his room verdict, 2026-11-17, row W4.2):
# "star and black hole look pretty good, but could last a little longer" /
# Fireworks "have it hold 50% longer". An effect whose shape reads well but
# too briefly declares its own multiplier here, keyed by registry name.
# `room_controls.word_shape_timing` multiplies the CLAMPED hold by it, so
# the maximum stretches too: today's 0.8-2.0 s hold becomes 1.2-3.0 s on
# these three, and Sauron, Orbits and Fish are untouched.
#
# ONE FACTOR, 1.5: it began as his own Fireworks number ("have it hold 50%
# longer"), applied to all three so there was one number for his eye to
# learn and one constant to retune. Fireworks itself came back OUT on
# 2026-11-18 (row W5.6 — "It also holds too long"); the factor stays what it
# was for the two effects he liked. Not the room's two hold settings, which
# would stretch every wired effect, which he did not ask for.
#
# LIKE THE FORM FLOOR ABOVE, IT LIVES HERE AND IS NOT SONIC-TELLABLE: it is
# a code constant the planner needs before it has asked any effect anything.
# If he later wants to tune it live, the follow-up is a per-effect registry
# param read off `conductor.virtuals[...].param_baseline` (the
# `pulse_effect_ms` pattern) — not this constant.
# W5.6 (his SECOND room verdict, 2026-11-18): FIREWORKS LEFT THIS DICT —
# "It also holds too long and fades too abruptly." STAR and the Black Hole
# keep their 1.5 ("star and black hole look pretty good, but could last a
# little longer" still stands, and he did not revisit them), so Fireworks is
# back on the room's own 0.8-2.0 s hold while those two hold 1.2-3.0 s. The
# 1.5 is no longer "one number for all three" — it is the number he gave for
# the two he liked.
WORD_SHAPE_HOLD_X: dict[str, float] = {
    "radial": 1.5,      # STAR
    "blackhole": 1.5,   # the Black Hole's event horizon
}


def word_shape_hold_x(effect_types=None) -> float:
    """The LARGEST hold stretch among `effect_types` — 1.0 with none of them
    declaring one, and 1.0 with NO TYPES GIVEN AT ALL.

    TWO THINGS TO STATE, because they differ from the form floor above:

      * THE LARGEST among the showing types, for the same reason the form
        takes the longest minimum: a panel showing a stretched effect beside
        an unstretched one holds the shape long enough for the one that
        needs it.
      * NO EFFECT TYPES AT ALL — a bare TriggerEngine with no room wired —
        is 1.0, **not** the global maximum, which is the OPPOSITE of the
        form floor's fallback. The floor's "longest is safest" reasoning is
        about protecting a LANDING: a shape given too little time to
        assemble lands half-formed on the word, so when the room is unknown
        the long form is the safe answer. A hold has no landing to protect
        — it begins once the shape is already complete — so an unknown room
        gets the unstretched hold, and only an effect we can SEE on the
        panel stretches it.

    Plan time asks with the SHOWING scene's types
    (`engine.lyric_shape_timing`), the same "conservative at plan time,
    exact at fire time" split the form floor makes — except that the fire
    path keeps the PLANNER'S hold (only the form is re-made exact,
    `engine.fire_lyric_shape_event`), so a scene change between the plan and
    the word carries the planned scene's stretch. That errs by at most one
    scene's difference, which is the same trade the colour path already
    makes."""
    if effect_types is None:
        return 1.0
    xs = [WORD_SHAPE_HOLD_X[e] for e in effect_types if e in WORD_SHAPE_HOLD_X]
    return max(xs) if xs else 1.0


# ── effect-parameter registry ────────────────────────────────────────────────

def effect_types() -> list[str]:
    return list(registry().get("effects", {}).keys())


def effect_params(effect_type: str) -> dict[str, dict]:
    return registry().get("effects", {}).get(effect_type, {}).get("params", {})


def get_param_meta(effect_type: str, param_name: str) -> Optional[dict]:
    return effect_params(effect_type).get(param_name)


def _effect_class(effect_type: str):
    """The vendored fx effect class carrying `effect_type`'s own
    CONFIG_SCHEMA, or None if the module/class can't be found — same
    module-resolution technique as scripts/backfill_param_defaults.py's
    schema_defaults()."""
    module_name = _EFFECT_MODULE_ALIAS.get(effect_type, effect_type)
    try:
        mod = importlib.import_module(f"fx.effects.{module_name}")
    except ImportError:
        return None
    candidates = [cls for _, cls in inspect.getmembers(mod, inspect.isclass)
                  if cls.__module__ == mod.__name__ and hasattr(cls, "CONFIG_SCHEMA")]
    # The REGISTERED effect (the class naming itself) wins over a mixin
    # defined in the same module: gradient.py defines GradientEffect (no
    # NAME, alphabetically first) beside TemporalGradientEffect — the
    # effect the registry actually builds, whose schema carries the
    # breathing params.
    named = [cls for cls in candidates if "NAME" in cls.__dict__]
    return (named or candidates or [None])[0]


def effect_dimension(effect_type: str) -> Optional[str]:
    """'2d' when the vendored class subclasses fx.effects.twod.Twod (it
    renders into a real rows x cols matrix, a Matrix-shaped panel), '1d'
    otherwise (a plain pixel-strip effect); None if the effect's module/
    class can't be resolved. The same binary category_dimension() names
    against the device category tree — see category_effect_options()'s
    own docstring for why the two are meant to compose."""
    cls = _effect_class(effect_type)
    if cls is None:
        return None
    return "2d" if any(c.__name__ == "Twod" for c in cls.__mro__) else "1d"


def schema_default(effect_type: str, param_name: str) -> Any:
    """The vendored effect's OWN default for `param_name` — read live off
    `cls.schema()` exactly like param_descriptions() reads descriptions —
    i.e. the value an effect genuinely runs at for a param nothing ever
    authored. None when the effect/param can't be resolved or the key
    declares no default. Voluptuous wraps every declared default in a
    `default_factory` callable; it's called here so callers get the value,
    never the factory. Cached per process alongside descriptions (same
    redeploy-bound staleness argument)."""
    cache = _schema_default_cache.get(effect_type)
    if cache is None:
        cache = {}
        cls = _effect_class(effect_type)
        if cls is not None:
            try:
                markers = cls.schema().schema
            except Exception:
                markers = {}
            for key in markers:
                raw = getattr(key, "default", None)
                if raw is None or raw is vol.UNDEFINED:
                    continue
                try:
                    cache[str(key.schema)] = raw() if callable(raw) else raw
                except Exception:
                    continue
        _schema_default_cache[effect_type] = cache
    return cache.get(param_name)


def resting_default(effect_type: str, param_name: str) -> Any:
    """What `param_name` rests at on `effect_type` when NOTHING holds it —
    the effect's own schema default first (ground truth: it's what the
    running instance was built with), the registry's `default` as the
    fallback for a param the vendored schema doesn't declare one for. The
    one resolution shared by the response engine's momentary release
    (spectra/services/scene_response.py — the value a spike on a
    never-authored param returns to, so it can't be stranded for lack of
    a baseline) and the parameter watchdog (spectra/services/
    param_watchdog.py — the value it expects an unheld toggle to read).
    Two readers, one definition, so they can never disagree on "resting".
    None when neither source knows — a caller must then skip, never
    invent."""
    value = schema_default(effect_type, param_name)
    if value is not None:
        return value
    meta = get_param_meta(effect_type, param_name)
    return None if meta is None else meta.get("default")


def param_descriptions(effect_type: str) -> dict[str, str]:
    """{param_name: description}, read LIVE off the vendored effect's own
    CONFIG_SCHEMA (voluptuous `description=` kwarg on each key, merged
    across the class's full MRO by its own `.schema()` classmethod) — the
    literal text the effect's author wrote for what a param does. Never a
    second hand-maintained copy: this is what makes Sonic's parameter
    catalogue (spectra/services/scene_console.py's get_param_info)
    incapable of describing a parameter that no longer behaves that way —
    a vendor update to fx/effects/*.py changes this text for free, with
    nothing else to edit. Cached per process (`refresh()` clears it,
    mirroring the registry's own cache — the vendored .py source doesn't
    change without a redeploy, unlike the file-backed registry)."""
    if effect_type in _param_description_cache:
        return _param_description_cache[effect_type]
    cls = _effect_class(effect_type)
    out: dict[str, str] = {}
    if cls is not None:
        for key in cls.schema().schema:
            desc = getattr(key, "description", None)
            if desc and isinstance(desc, str):
                out[str(key.schema)] = desc
    _param_description_cache[effect_type] = out
    return out


def param_catalogue(effect_type: str) -> dict[str, dict]:
    """One effect's full discovery view, param name -> {label, type, min,
    max, options, default, description}: type/range/default come from the
    shared registry (config/effect_params.json, the same data every write
    path already validates against — see effect_params()); description is
    read live from the vendored schema (param_descriptions(), above).
    Neither half is hand-typed a second time here."""
    descriptions = param_descriptions(effect_type)
    out: dict[str, dict] = {}
    for name, meta in effect_params(effect_type).items():
        entry: dict[str, Any] = {
            "label": meta.get("label", name),
            "type": meta.get("type"),
            "description": descriptions.get(name),
        }
        for field in ("min", "max", "options", "default", "unit"):
            if field in meta:
                entry[field] = meta[field]
        out[name] = entry
    return out


def pre_drop_looks(effect_type: str) -> Optional[dict]:
    """The effect's declared PRE-DROP LOOKS (fx/effects/pre_drop.py, opt-in
    step 3) — {"looks": {name: {"label", "kinds"}}, "auto": {kind: name}} —
    or None when it declares none (every effect, until step 6 builds the
    first looks). What the Phase tab offers per entry and what "auto"
    resolves to (pre_drop.resolve_look)."""
    block = (registry().get("effects", {}).get(effect_type, {})
             .get("pre_drop_looks"))
    if not isinstance(block, dict) or not isinstance(block.get("looks"), dict):
        return None
    return block


def bg_color_blocked(effect_type: str) -> bool:
    """True when the effect opts out of background_color writes
    (`no_background_color` registry flag — e.g. radial renders a source
    virtual's frames; a non-black background washes the panel)."""
    return bool(registry().get("effects", {}).get(effect_type, {})
                .get("no_background_color"))


def accent_param_for(effect_type: str) -> Optional[str]:
    """Raw param name holding the effect's "third / accent color"
    (`sparks_color` on power), or None if the effect has no accent slot.
    Ported from spot-effects' services/morph_aspects.accent_param_for —
    same registry, same `"accent": true` flag (see config/effect_params.json)."""
    for name, meta in effect_params(effect_type).items():
        if meta.get("accent"):
            return name
    return None


def motion_param_for(effect_type: str) -> Optional[str]:
    """Raw param name carrying the effect's own MOTION (how fast it moves
    with no music: fish/orbits `base_speed`, melt/noise `speed`, radial
    `base_rotation`), or None if the effect has none. House lighting's
    per-fixture `motion` hook writes it (spectra/services/house.py) — same
    registry, `"motion": true` on exactly one param per effect
    (config/effect_params.json)."""
    for name, meta in effect_params(effect_type).items():
        if meta.get("motion"):
            return name
    return None


def round_int_params(effect_type: str, config: dict[str, Any]) -> dict[str, Any]:
    """Round integer-typed params so LedFX schema validation never sees a
    float where an int belongs (mirrors the spot-effects client's guard)."""
    params = effect_params(effect_type)
    out = dict(config)
    for name, value in out.items():
        meta = params.get(name)
        if meta and meta.get("type") == "integer" and isinstance(value, float):
            out[name] = int(round(value))
    return out
