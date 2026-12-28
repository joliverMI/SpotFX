"""HOUSE LIGHTING's data model — the always-on resting look (the Admiral,
2026-10-04: "I'd like to use spectra as my standard lighting engine, not
just for music ... the lighting modes (standard, evening, dim, etc) are
definable within spectra and can be triggered from Home Assistant").
Plan: /home/javi/fleet-spotfx/data/standard-lighting-plan/report.md §4.

A MODE is what the room looks like when nothing more specific is happening:
which scenes and colour sets it flows through, how bright and how fast each
fixture is, how the Hue bulbs are held, and what music does on top of it.
spectra/services/house.py is the layer that applies one; read its docstring
for precedence and the music hand-in/hand-out.

Two stores, the Light Show's split:

  house_modes.json   HIS LIBRARY. Only an explicit edit writes it.
  house_state.json   RUNTIME — which mode is set, by whom, since when, and
                     the last value Home Assistant sent. Churns on every HA
                     call; can never damage his modes.

HOME ASSISTANT'S WORDS ARE ALIASES, not names. Each mode lists the
`input_select.lighting_mode` value(s) it answers to (Standard ← "Daytime"),
so neither side renames anything. An alias belongs to exactly one mode.

Every model is `extra="ignore"` with every field defaulted, so a file a
later phase writes still loads here.
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1

MusicPolicy = Literal["show", "calm", "ignore"]
#: How a resting mode's colours MOVE (the Admiral, 2026-12-01: "I don't
#: want it to drift because I don't want them to blend. I want them to
#: discretely change"). "drift" is the colour journey exactly as it has
#: always been (a continuous blend through the mode's sets at
#: journey_deg_per_min); "reroll" holds the journey still and instead draws
#: a different card from the mode's own pool every reroll_every_min,
#: landing it as ONE fade of reroll_fade_s.
ColourChange = Literal["drift", "reroll"]
MusicHue = Literal["hold", "join", "room"]
HueLookKind = Literal["hold", "off", "show"]
TargetKind = Literal["fixture", "category", "everything"]

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

#: Hue's own colour-temperature range on his bulbs (CLIP v2 mirek 153..500).
KELVIN_MIN = 2000
KELVIN_MAX = 6500

#: "*" in a Hue look means every Hue area the room drives.
EVERY_AREA = "*"

#: The Hue directive's internal look kind for one bulb a house mode leaves
#: alone (HouseSettings.hue_excluded_lights); its area is "<area>/<bulb>".
#: Never authored on a mode — house.hue_directive adds it.
SKIP_LOOK = "skip"


def _id() -> str:
    return uuid.uuid4().hex[:12]


def now_ms() -> int:
    return int(time.time() * 1000)


class HouseTarget(BaseModel):
    """One fixture (a device id), one category, or everything — the Light
    Show's own target shape, resolved by show_output.resolve_target."""
    model_config = ConfigDict(extra="ignore")
    kind: TargetKind = "everything"
    id: Optional[str] = None

    @model_validator(mode="after")
    def _needs_id(self):
        if self.kind != "everything" and not self.id:
            raise ValueError(f"a {self.kind} target needs an id")
        return self


class ScenePick(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scene_id: str
    weight: float = Field(default=1.0, ge=0.0, le=100.0)


class ColorPick(BaseModel):
    """A colour SET or GROUP card. A group keeps its own rotation and
    overrides; its members join the colour journey's pool."""
    model_config = ConfigDict(extra="ignore")
    card_id: str
    weight: float = Field(default=1.0, ge=0.0, le=100.0)


class FixtureHook(BaseModel):
    """Per-fixture (or per-category) settings while the mode rests.

    level   percent of the picture's own brightness, 100 = unchanged (a
            Level on the per-device output layer, below any Light Show hold).
    motion  the resting speed: a position in the effect's own motion
            parameter range, 0 = its slowest, 1 = its fastest. Applied only
            to effects whose registry tags a motion parameter
            (config/effect_params.json `"motion": true`).
    fps     a frame-rate CAP (only ever lowers a fixture's own rate).
    off     the fixture shows nothing (Dark on the output layer).
    music_level  percent while the MUSIC SHOW has the room (mode.music
            "show"), 100 = unchanged. None = the show runs at the picture's
            own brightness. Both levels are PIXEL brightness and multiply
            with each WLED's own master brightness, which is Home
            Assistant's (2026-10-12) — Spectra never writes it."""
    model_config = ConfigDict(extra="ignore")
    target: HouseTarget = Field(default_factory=HouseTarget)
    level: Optional[float] = Field(default=None, ge=0.0, le=200.0)
    motion: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    fps: Optional[int] = Field(default=None, ge=1, le=60)
    off: bool = False
    music_level: Optional[float] = Field(default=None, ge=0.0, le=200.0)


class HueLook(BaseModel):
    """How one Hue area (a Hue device id, or "*" for every area) is held
    while the mode rests — over the bridge, never streamed.

    hold   a colour temperature (kelvin) OR a colour, at `brightness`
    off    the bulbs are switched off over the bridge
    show   not held: the area follows the room's stream"""
    model_config = ConfigDict(extra="ignore")
    area: str = EVERY_AREA
    look: HueLookKind = "hold"
    kelvin: Optional[int] = Field(default=None, ge=KELVIN_MIN, le=KELVIN_MAX)
    color: Optional[str] = None
    brightness: float = Field(default=100.0, ge=1.0, le=100.0)

    @field_validator("color")
    @classmethod
    def _hex(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        if not _HEX.match(v):
            raise ValueError("colour must look like #ffaa00")
        return v.lower()

    @model_validator(mode="after")
    def _hold_needs_one(self):
        if self.look == "hold" and self.kelvin is None and self.color is None:
            raise ValueError("a held Hue look needs a colour temperature or a colour")
        if self.kelvin is not None and self.color is not None:
            raise ValueError("a Hue look is a colour temperature OR a colour, not both")
        return self

    @property
    def mirek(self) -> Optional[int]:
        return round(1_000_000 / self.kelvin) if self.kelvin else None


class HouseFlow(BaseModel):
    """How the mode moves when no music plays.

    scene_every_min    draw a new scene from the pool this often (0 = keep
                       the first one for as long as the mode lasts)
    journey_deg_per_min  the colour journey's pace through the mode's sets
    intensity          what the mode's scenes are resolved at (their own
                       intensity bindings), music or not

    COLOUR CHANGE — DRIFT OR RE-ROLL (the Admiral, 2026-12-01: "I have 3
    colors for Standard ... there is nothing that will cause them to change
    between them. I don't want it to drift because I don't want them to
    blend. I want them to discretely change (though I do want a brief
    fade/transition of about 3 seconds) ... a separate setting for re-roll
    frequency. Default 3 minutes. Also add a fade time for when it
    rerolls."):

    colour_change      "drift" (the default - today's continuous colour
                       journey through the mode's sets, untouched) or
                       "reroll" (the journey HOLDS; a different card is
                       drawn from the mode's own pool on a clock)
    reroll_every_min   how often a resting mode re-rolls its colours
                       (0 = never; only read while colour_change ==
                       "reroll")
    reroll_fade_s      the single fade that one re-roll lands over - the
                       whole visible change, never a blend

    The two re-roll numbers are stored whatever `colour_change` says, so
    turning re-roll off and on again does not lose what he tuned."""
    model_config = ConfigDict(extra="ignore")
    scene_every_min: float = Field(default=45.0, ge=0.0, le=1440.0)
    journey_deg_per_min: float = Field(default=15.0, ge=0.0, le=360.0)
    intensity: float = Field(default=0.25, ge=0.0, le=1.0)
    colour_change: ColourChange = "drift"
    reroll_every_min: float = Field(default=3.0, ge=0.0, le=1440.0)
    reroll_fade_s: float = Field(default=3.0, ge=0.0, le=600.0)


class HouseTransitions(BaseModel):
    """clock_glide_s   entering this mode because Home Assistant's clock
                       moved (the 18:30 change)
       button_glide_s  entering it on a person's press (UI, Sonic, a button)
       music_debounce_s  how long music must stay stopped before the room
                       glides back (a pause or a track gap never flaps)
       music_return_glide_s  that glide back"""
    model_config = ConfigDict(extra="ignore")
    clock_glide_s: float = Field(default=90.0, ge=0.0, le=600.0)
    button_glide_s: float = Field(default=5.0, ge=0.0, le=600.0)
    music_debounce_s: float = Field(default=60.0, ge=0.0, le=900.0)
    music_return_glide_s: float = Field(default=20.0, ge=0.0, le=600.0)


class HouseMode(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=_id)
    name: str
    #: Home Assistant `lighting_mode` values this mode answers to
    ha_aliases: list[str] = Field(default_factory=list)
    scenes: list[ScenePick] = Field(default_factory=list)
    color_sets: list[ColorPick] = Field(default_factory=list)
    flow: HouseFlow = Field(default_factory=HouseFlow)
    fixtures: list[FixtureHook] = Field(default_factory=list)
    #: empty = the mode leaves Hue to the Hue Hold room setting
    hue: list[HueLook] = Field(default_factory=list)
    #: what music does on top of this mode: the full show, keep the mode's
    #: scene (flares only), or nothing at all
    music: MusicPolicy = "show"
    #: Hue while music plays: stay held at the mode's look, join the show's
    #: stream, or follow the Hue Hold room setting (HA's Bright/Dark)
    music_hue: MusicHue = "hold"
    transitions: HouseTransitions = Field(default_factory=HouseTransitions)
    notes: str = ""
    created_ms: int = Field(default_factory=now_ms)
    updated_ms: int = Field(default_factory=now_ms)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("a mode needs a name")
        return v

    @field_validator("ha_aliases")
    @classmethod
    def _aliases(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for a in v:
            a = (a or "").strip()
            if a and a.lower() not in {x.lower() for x in out}:
                out.append(a)
        return out

    def answers_to(self, ha_value: str) -> bool:
        low = (ha_value or "").strip().lower()
        return bool(low) and any(a.lower() == low for a in self.ha_aliases)


#: Serenity's states (assist_satellite): idle is "put the look back".
VOICE_STATES = ("listening", "processing", "responding")
VOICE_IDLE = "idle"
#: Her voice request handed off to River in place of a spoken line (the
#: Admiral, 2026-12-13) — a fourth state, deliberately NOT in VOICE_STATES:
#: its red is a fixed look house_voice.py paints directly, never one of
#: HouseSettings.voice_looks's entries. Keeping it out of voice_looks (and
#: so out of VOICE_STATES, which HouseSettings._states validates against)
#: is what keeps house_modes.json loadable under a rollback to the code
#: that predates this state — see HouseSettings's own docstring below.
VOICE_HANDED_OFF = "handed_off"

#: A media source Home Assistant reports (the Roku, the Switch, the Blu-ray
#: player — or any other word it sends; the word is kept as given).
MEDIA_ACTIVE_STATES = ("playing", "paused")
#: Reported and recorded (a valid MEDIA_STATES value, never refused) but
#: never ACTIVE — a Roku at its home screen is not "paused" and must not
#: select the mode answering to "TV paused" (fixed 2026-10-17,
#: data/media-pause-diag/report.md: an idle Roku overlaid "TV paused" with
#: `music: ignore` and no mode re-pick could clear it — only `stopped`
#: could, and HA never sends that for an idle Roku).
MEDIA_INACTIVE_STATES = ("idle",)
MEDIA_STATES = MEDIA_ACTIVE_STATES + MEDIA_INACTIVE_STATES + ("stopped",)


#: Home Assistant's three Serenity colours, read off his own automations
#: (serenity_listening / _processing / _responding, 2026-10-05): solid,
#: brightness 100%, on the crystal and both kitchen sconces.
DEFAULT_VOICE_LOOKS = {
    "listening": {"color": "#0000ff", "level": 100.0},
    "processing": {"color": "#26a269", "level": 100.0},
    "responding": {"color": "#613583", "level": 100.0},
}


class VoiceLook(BaseModel):
    model_config = ConfigDict(extra="ignore")
    color: str = "#0000ff"
    #: percent of the pixel's full colour (a WLED's master brightness on top
    #: is Home Assistant's — Spectra never writes it)
    level: float = Field(default=100.0, ge=1.0, le=200.0)

    @field_validator("color")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not _HEX.match(v or ""):
            raise ValueError("colour must look like #ffaa00")
        return v.lower()


#: Phase 3's default resting frame-rate caps (the plan's energy section,
#: data/standard-lighting-plan/report.md §6.3 E1): every calm mode gets
#: these unless one of its own fixture settings says otherwise. Keys are a
#: device CATEGORY or a fixture id; a cap only ever lowers a fixture's own
#: rate (fx/device_rate.py), so his crystal's 30 fps is a ceiling no cap
#: can raise.
DEFAULT_RESTING_FPS = {"Matrix": 20, "Strips": 20, "Singles": 10}


class HouseEnergy(BaseModel):
    """PHASE 3 — what a mode does to save energy and network while it drives
    the room (spectra/services/house_energy.py is the binding statement).

    resting_fps        frame-rate caps while the mode RESTS (and through
                       music in a calm/ignore mode): {category or fixture:
                       fps}. A mode's own fixture setting `fps` wins for the
                       fixtures it names. {} = no default caps.
    park_idle          a virtual none of whose fixtures takes its frames (a
                       dummy, a fixture lent / off / unpowered, a Hue area
                       held over the bridge) renders at 2 frames/s instead
                       of its full rate (fx/device_rate.py PARKING)
    send_on_change     a fixture whose picture is not changing is sent
                       nothing but a keep-alive every `keepalive_s`
                       (fx/device_output.py SEND ON CHANGE)
    keepalive_s        that keep-alive — must stay well inside the shortest
                       WLED realtime timeout in the room (the sconces' 2.5 s)
    audio_pause_after_s  stop listening to the room's audio after this long
                       with no music (0 = never). Listening resumes the
                       moment music plays."""
    model_config = ConfigDict(extra="ignore")
    resting_fps: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_RESTING_FPS))
    park_idle: bool = True
    send_on_change: bool = True
    keepalive_s: float = Field(default=1.0, ge=0.2, le=2.0)
    audio_pause_after_s: float = Field(default=120.0, ge=0.0, le=3600.0)

    @field_validator("resting_fps")
    @classmethod
    def _fps(cls, v: dict) -> dict:
        out: dict[str, int] = {}
        for k, fps in (v or {}).items():
            key = str(k or "").strip()
            if not key:
                continue
            n = int(fps)
            if n < 1 or n > 60:
                raise ValueError(f"resting fps for {key!r} must be 1-60")
            out[key] = n
        return out


class HouseSettings(BaseModel):
    """Phase 2's seam settings — HIS data, in the library file, edited only
    on purpose (PUT /api/house/settings).

    tv_strips        the fixture(s) lent to Hyperion while TV Music is off or
                     a media source is on (his TV backlight)
    voice_fixtures   where Serenity's listening/processing/responding/
                     handed_off colours show (Home Assistant used the
                     crystal and both sconces)
    voice_looks      one colour + level per voice state — listening,
                     processing and responding ONLY. handed_off's red is a
                     fixed look (spectra/services/house_voice.py's
                     HANDED_OFF_COLOR/HANDED_OFF_LEVEL), never a key here:
                     ROLLBACK SAFETY — `_states` below rejects any key
                     outside VOICE_STATES, exactly so a file this code
                     saves still loads under the code that predates
                     handed_off. Adding handed_off here would break that.
    RETIRED 2026-10-12: own_brightness / owned_brightness. A WLED's master
                     brightness is Home Assistant's (or the fixture's own
                     page's) — Spectra never writes it (house_fixtures.py,
                     "BRIGHTNESS IS HOME ASSISTANT'S"). A stored library
                     carrying either key loads without it (extra="ignore")
                     and is saved without it on the next settings write; a
                     PUT naming either is refused by name
                     (house.RETIRED_SETTINGS).

    PHASE 4:
    enabled          THE CUTOVER SWITCH. Off (the default) = house lighting
                     applies NOTHING: Home Assistant's lighting_mode is still
                     recorded and mapped (the status says which mode it would
                     be), but no look, level, Hue hold, brightness or lend
                     reaches a fixture, so a music take runs exactly as it did
                     before house lighting existed. On = a set mode drives the
                     room whenever SPECTRA holds it. Flipped on purpose — the
                     House tab's power button, or PUT /api/house/settings.
    hue_excluded_lights  Hue BULB names (his bridge's own names, any case)
                     a house mode never writes — not held, not switched off,
                     not reported. Empty by default: every bulb in Spectra's
                     entertainment areas is an ordinary house-mode bulb
                     (the Loft Ceiling Uplight and the three Ledge lights
                     included — carving them out as Home Assistant's was a
                     wrong assumption, corrected 2026-10-06). This is the
                     mechanism for a FUTURE bulb he genuinely wants Home
                     Assistant to keep, never a standing exclusion."""
    model_config = ConfigDict(extra="ignore")
    enabled: bool = False
    hue_excluded_lights: list[str] = Field(default_factory=list)
    tv_strips: list[str] = Field(default_factory=lambda: ["tv-backlight"])
    voice_fixtures: list[str] = Field(default_factory=lambda: [
        "crystal", "sconce-kitchen-left", "sconce-kitchen-right"])
    voice_looks: dict[str, VoiceLook] = Field(default_factory=lambda: {
        k: VoiceLook(**v) for k, v in DEFAULT_VOICE_LOOKS.items()})
    #: phase 3: energy and network (HouseEnergy above)
    energy: HouseEnergy = Field(default_factory=HouseEnergy)

    @field_validator("hue_excluded_lights")
    @classmethod
    def _light_names(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for name in v or []:
            name = (name or "").strip()
            if name and name.lower() not in {x.lower() for x in out}:
                out.append(name)
        return out

    @field_validator("voice_looks")
    @classmethod
    def _states(cls, v: dict) -> dict:
        bad = [k for k in v if k not in VOICE_STATES]
        if bad:
            raise ValueError(f"unknown voice state(s) {bad}; "
                             f"known: {list(VOICE_STATES)}")
        out = {k: VoiceLook(**DEFAULT_VOICE_LOOKS[k]) for k in DEFAULT_VOICE_LOOKS}
        out.update(v)
        return out


class HouseLibrary(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schema_version: int = SCHEMA_VERSION
    modes: list[HouseMode] = Field(default_factory=list)
    settings: HouseSettings = Field(default_factory=HouseSettings)


class FixtureOverride(BaseModel):
    """What Home Assistant (or he) asked of ONE fixture, on top of the mode.

    power    "off" = the WLED is switched off and gets no stream; "on" or
             None = the mode decides (streamed, powered on)
    lent_to  a name ("hyperion") = Spectra stops streaming to it and lets
             go of it until it is reclaimed; None = not lent
    color    THE HELD COLOUR (HOUS-413-1): "#rrggbb", lowercase, or None.
             A steady colour inside the mode's own base look, NOT above it
             (data/fixture-color-plan/report.md §4) — so a light show takes
             the room off it and the hand-out brings it back, a mode's own
             `off` wins over it, and it can never light a fixture the mode
             switches off. Only a WLED carries one; a Hue area's colour is
             the mode's Hue look.
    color_mode  the effective-mode stamp the colour was set under
             (`house.held_colour_stamp()`). Spectra drops the colour itself
             the moment that stamp changes (§5) — never relying on Home
             Assistant to send the null. None on a record with no colour."""
    model_config = ConfigDict(extra="ignore")
    power: Optional[Literal["on", "off"]] = None
    lent_to: Optional[str] = None
    color: Optional[str] = None
    color_mode: Optional[str] = None
    source: str = ""
    since_ms: Optional[int] = None


class HouseState(BaseModel):
    """Which mode is set and why. `manual` = a person picked it (the UI,
    Sonic, a dashboard), so it holds until Home Assistant's value next
    CHANGES — HA's 5-minute re-assert of the same value is a no-op."""
    model_config = ConfigDict(extra="ignore")
    schema_version: int = SCHEMA_VERSION
    mode_id: Optional[str] = None
    source: str = ""
    since_ms: Optional[int] = None
    manual: bool = False
    #: the glide the current mode was entered with
    glide_s: float = 0.0
    #: the last lighting_mode value Home Assistant sent, mapped or not
    ha_value: Optional[str] = None
    ha_value_ms: Optional[int] = None
    #: the scene / colour card the mode last drew — re-used after a restart
    #: so a Spectra restart keeps the picture instead of re-rolling it
    scene_id: Optional[str] = None
    color_card_id: Optional[str] = None
    # ── phase 2: what Home Assistant reports (spectra/services/house.py's
    #    MEDIA and house_fixtures.py) — facts, recorded whatever the room's
    #    state, acted on only while a mode drives it ──
    #: switch.tv_music_lighting as last reported; None = never reported
    tv_music: Optional[bool] = None
    tv_music_ms: Optional[int] = None
    # ── THE TV POWER FACT (fm/tv-off-spectra-owns, 2026-12-03 — the
    #    Admiral via River, after the TV strip sat overnight showing
    #    HyperHDR's no-signal pattern while the TV and media centre were
    #    both off) — media_player.lg_webos_tv_oled83c4pua_3 as last
    #    reported to POST /api/house/tv-power, normalised: on. None = never
    #    reported, so nothing changes the day this ships until Home
    #    Assistant posts. While it reads OFF, house_fixtures.lend_reasons()
    #    does not lend the TV strip on the tv_music-off or media-active
    #    grounds (only an explicit per-fixture `lent_to` can still lend it);
    #    while it reads ON, today's rules are unchanged. ──
    tv_power: Optional[bool] = None
    tv_power_ms: Optional[int] = None
    #: the raw Home Assistant state string last reported ("on", "playing",
    #: "off", "unavailable", ...) — kept for diagnosis, whatever it normalises to
    tv_power_raw: Optional[str] = None
    #: the media source on (roku / switch / bluray / ...) and its state;
    #: None or "stopped" = no media centre
    media_source: Optional[str] = None
    media_state: Optional[str] = None
    media_since_ms: Optional[int] = None
    # ── THE MEDIA LIGHTING FLAG (the Admiral, 2026-11-30, routed through
    #    River: "i want a button on my media dashboard that toggles 'media
    #    lighting' ... When it's toggled off, none of these change
    #    automatically") — Home Assistant's input_boolean.media_lighting as
    #    last reported to POST /api/house/media-lighting. It ARMS every
    #    automatic lighting change media makes: the TV / TV paused modes and
    #    the per-mode music policy. See spectra/services/house.py's own
    #    "MEDIA LIGHTING" section for what off means.
    #: None = Home Assistant has never reported it, which reads as ON (so
    #: nothing changes on the day the endpoint ships). Kept across restarts
    #: with the rest of this file.
    media_lighting: Optional[bool] = None
    media_lighting_ms: Optional[int] = None
    #: who last reported it ("ha" for Home Assistant's own POST)
    media_lighting_source: str = ""
    # ── HOUSE SEASONS (spectra/services/seasons.py; the Admiral,
    #    2026-12-01) — which dated OVERLAY is on. Kept here rather than in a
    #    third file so a restart keeps the season exactly as it keeps the
    #    mode. A season only ever changes what a mode LOOKS like; `mode_id`
    #    above is still the mode that is set. ──
    #: the Season.id that is on, or None for "no season"
    season_id: Optional[str] = None
    #: who put it on: "auto" (the date clock), "spectra"/"sonic" (a person),
    #: "ha" (Home Assistant's own POST)
    season_source: str = ""
    season_since_ms: Optional[int] = None
    #: a PERSON's pick holds until the date clock's answer CHANGES, exactly
    #: as a manual MODE pick holds until Home Assistant's value changes.
    #: `season_clock_answer` is the clock's answer AT THE MOMENT of that
    #: pick (a Season.id, or "" for "no season"), which is what "changes" is
    #: measured against.
    season_manual: bool = False
    season_clock_answer: Optional[str] = None
    #: per-fixture overrides (device id -> FixtureOverride)
    fixtures: dict[str, FixtureOverride] = Field(default_factory=dict)
    #: phase 3: fixtures whose MAINS Home Assistant reports OFF (his kitchen
    #: sconces on light.dimmer_kitchen_sconce) -> since when (ms). While a
    #: mode drives the room Spectra neither streams to them nor searches
    #: for them; "mains on" (or a recheck naming them) clears the entry.
    mains_off: dict[str, int] = Field(default_factory=dict)
    #: phase 3: what each WLED's POWER was BEFORE Spectra first switched it
    #: (device -> {"on", "ip", "at_ms"}) — handed back when the room is
    #: released, so a fixture that was off before a take is off after it
    #: (house_fixtures.py HAND-BACK). The first reading wins until it has
    #: been handed back. No brightness (2026-10-12: Spectra never writes
    #: it); a pre-2026-10-12 entry's "bri" is dropped on load.
    pre_take: dict[str, dict] = Field(default_factory=dict)
    #: 2026-10-12 (D2a): the last power Spectra itself switched each WLED
    #: to, and under which EFFECTIVE house mode (device -> {"mode",
    #: "target", "on", "at_ms"}). A write is owed only when the mode or the
    #: target changes, so a restart under the same mode writes nothing and
    #: Home Assistant switching a fixture off stands until the next mode
    #: change. Cleared when the room is released.
    power_applied: dict[str, dict] = Field(default_factory=dict)
    #: The two above, kept where no release reads them while the record names
    #: `engine`: {"switch": N, "pre_take": {...}, "power_applied": {...}}.
    #: Taken up again once the record, at counter N or later, names another owner.
    engine_held: Optional[dict] = None

    @field_validator("pre_take")
    @classmethod
    def _no_brightness(cls, v: dict) -> dict:
        return {did: {k: x for k, x in (entry or {}).items() if k != "bri"}
                for did, entry in (v or {}).items() if isinstance(entry, dict)}
