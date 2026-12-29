"""The engine port's messages: plain, versioned and JSON-shaped.

Every message is a frozen dataclass whose fields hold only JSON values
(None, bool, int, float, str, lists, string-keyed dicts) or the small
parts defined here. Construction checks each field against its annotation
and copies every container, so:

  * no fx object, numpy array, callable or other live object can ride a
    message — the constructor refuses it by type, not by convention;
  * a caller that keeps mutating its own dict or list after sending it
    never changes a message already made (the gain-mask hazard in
    docs/agents/engine-port.md is exactly that kind of sharing).

`to_dict()` gives the wire shape `{"v": PROTOCOL_VERSION, "kind": ...,
<fields>}`; `encode()` turns it into JSON text and `decode()` reads either
back, refusing another protocol version or an unknown kind, and naming
the field when a value is badly shaped. A reader keeps the fields it does
not know (`Part.extra`) and writes them back out unchanged, so adding a
field keeps the version; changing what a field means bumps it. Each shape
is defined once, here, and every message that carries it uses that one
definition.

TIME VALUES. Every time value names its unit in its field name (`_ms`,
`_s`) and is one of three things:

  * a DURATION (`transition_ms`, `glide_ms`, `fade_s`, `attack_s`,
    `hold_s`, `decay_s`, `delay_ms`, `stale_after_s`): not signed, never
    negative;
  * a MOMENT, whose field name also names its clock: `_steady_s` is
    seconds on the engine host's steady clock (`time.monotonic()` on the
    computer running the engine, the clock fx.device_output and the audio
    hub already stamp with); `_wall_s` is wall-clock seconds since the
    epoch;
  * the one OFFSET, `SetLightOffset.timing_offset_ms`, in the OFFSET
    family of docs/SPECTRA_TIMING_CONVENTIONS.md: negative fires that light
    EARLIER. No message carries a LEAD (positive = earlier), so nothing here
    adds a lead to an offset.

PLANNED WRITES. A write carrying `timing` is planned: it lands at
`Timing.at_steady_s`, or `Timing.delay_ms` after the engine receives it.
`Timing.due_steady_s()` is the one place a delay becomes a moment. A
planned write names the song it belongs to, and may name the scene that
must still show and a mark that lands once; the engine checks those against
what NowPlaying last told it, both when the write arrives and again just
before it lands, and lands a write whose moment has already passed at once
(late rather than never). A write with no timing lands as it arrives: the
music program sends each write the moment it makes it, never batched.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import math
import types
import typing
from dataclasses import dataclass
from typing import Any, ClassVar, Optional, Union

PROTOCOL_VERSION = 1

#: Who the ownership record names, as the record spells it.
OWNER_SPECTRA = "spectra"
OWNER_HANDING_OVER = "handing-over"
OWNER_RELEASED = "released"
OWNER_ENGINE = "engine"

#: fx.device_output.STATES and MAX_LEVEL, spelled out because a message
#: module must not import fx; tests/test_engine_port_messages.py holds them
#: equal.
OUTPUT_STATES = ("show", "steady", "freeze", "dark")
STATE_SHOW, STATE_STEADY, STATE_FREEZE, STATE_DARK = OUTPUT_STATES
MAX_LEVEL = 2.0

REFUSAL_CODES = (
    "released",       # the room is released; writes wait for the way back
    "handing-over",   # a handover is in flight
    "not-ready",      # the live stack is still starting or is down
    "out-of-scope",   # the light group lies outside a scoped take
    "ownership",      # the ownership record refused the transition
    "not-armed",      # a take while the handover latch is not armed
    "not-prepared",   # a take whose go-day preparation is missing
    "other-song",     # a planned write naming a song that is not playing
    "scene-gone",     # a planned write whose scene no longer shows
    "repeat-mark",    # a planned write whose mark is waiting or has landed
    "invalid",        # the engine refused the request's content
    "failed",         # the engine tried and the write did not land
    "not-your-turn",  # a base write or offer outside this connection's turn
    "lapsed",         # a renewal of an offer that has ended
)


class MessageError(ValueError):
    """A message that is not well formed: a non-plain value, a wrong type,
    a missing or unknown field, or an out-of-range value."""


class WrongVersion(MessageError):
    """A message from another protocol version."""


class UnknownKind(MessageError):
    """A message kind this version does not define."""


class OwnershipRefused(RuntimeError):
    """The ownership record refused a take or a release, raised by the port's
    direct calls; a reply carries it as the "ownership" refusal."""


# ── field checking ──────────────────────────────────────────────────────────

def _plain(value: Any, where: str) -> Any:
    """A deep copy of `value` made only of JSON types, or MessageError.
    Exact type checks on purpose: numpy's float64 subclasses float and
    bool subclasses int, and neither may pass for the other here."""
    t = type(value)
    if value is None or t is str or t is bool or t is int:
        return value
    if t is float:
        if not math.isfinite(value):
            raise MessageError(f"{where}: {value!r} is not a finite number")
        return value
    if t is list or t is tuple:
        return [_plain(v, f"{where}[{i}]") for i, v in enumerate(value)]
    if t is dict:
        out = {}
        for k, v in value.items():
            if type(k) is not str:
                raise MessageError(f"{where}: key {k!r} is not a string")
            out[k] = _plain(v, f"{where}.{k}")
        return out
    raise MessageError(
        f"{where}: {t.__module__}.{t.__qualname__} is not a plain value")


def plain_copy(value: Any) -> Any:
    """`value` as a message can carry it: str, int and float subclasses and
    numpy numbers and arrays become the plain type, tuples become lists.
    Anything else is left for the message to refuse."""
    if isinstance(value, dict):
        return {plain_copy(k): plain_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain_copy(v) for v in value]
    if type(value).__module__ == "numpy":
        return value.tolist() if hasattr(value, "tolist") else value
    if isinstance(value, str) and type(value) is not str:
        return str.__str__(value)
    for base in (int, float):
        if isinstance(value, base) and type(value) not in (base, bool):
            return base(value)
    return value


def group_writes(writes: typing.Iterable[dict]) -> tuple["GroupWrite", ...]:
    """fx_seam.apply_writes' dicts as GroupWrites. A caller's other keys
    (which entry chose the effect, its colour mode) stay behind."""
    return tuple(GroupWrite(plain_copy(w["virtual_id"]), plain_copy(w["effect_type"]),
                            plain_copy(w["config"])) for w in writes)


def _coerce(tp: Any, value: Any, where: str) -> Any:
    origin = typing.get_origin(tp)
    if origin is Union or origin is types.UnionType:
        if value is None:
            return None
        inner = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(inner) != 1:
            raise TypeError(f"{where}: only Optional[X] unions are supported")
        return _coerce(inner[0], value, where)
    if origin is tuple:
        if type(value) not in (list, tuple):
            raise MessageError(f"{where}: expected a list, got {type(value).__name__}")
        inner = typing.get_args(tp)[0]
        return tuple(_coerce(inner, v, f"{where}[{i}]") for i, v in enumerate(value))
    if origin is dict:
        if type(value) is not dict:
            raise MessageError(f"{where}: expected an object, got {type(value).__name__}")
        _, vt = typing.get_args(tp)
        out = {}
        for k, v in value.items():
            if type(k) is not str:
                raise MessageError(f"{where}: key {k!r} is not a string")
            out[k] = _coerce(vt, v, f"{where}.{k}")
        return out
    if tp is Any:
        return _plain(value, where)
    if isinstance(tp, type) and issubclass(tp, Part):
        if type(value) is tp:
            return value
        if type(value) is dict:
            return tp.from_dict(value)
        raise MessageError(f"{where}: expected {tp.__name__}, got {type(value).__name__}")
    if tp is bool:
        if type(value) is not bool:
            raise MessageError(f"{where}: expected true or false, got {value!r}")
        return value
    if tp is int:
        if type(value) is not int:
            raise MessageError(f"{where}: expected a whole number, got {value!r}")
        return value
    if tp is float:
        if type(value) not in (int, float):
            raise MessageError(f"{where}: expected a number, got {value!r}")
        value = float(value)
        if not math.isfinite(value):
            raise MessageError(f"{where}: {value!r} is not a finite number")
        return value
    if tp is str:
        if type(value) is not str:
            raise MessageError(f"{where}: expected text, got {value!r}")
        return value
    raise TypeError(f"{where}: field type {tp!r} is not a message type")


def _encode(value: Any) -> Any:
    if isinstance(value, Part):
        return value.to_dict()
    if type(value) in (list, tuple):
        return [_encode(v) for v in value]
    if type(value) is dict:
        return {k: _encode(v) for k, v in value.items()}
    return value


_HINTS: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    hints = _HINTS.get(cls)
    if hints is None:
        hints = typing.get_type_hints(cls)
        _HINTS[cls] = hints
    return hints


class Part:
    """A frozen, plain-valued record. Subclasses are frozen dataclasses."""

    def __post_init__(self) -> None:
        hints = _hints(type(self))
        for f in dataclasses.fields(self):
            where = f"{type(self).__name__}.{f.name}"
            object.__setattr__(self, f.name,
                               _coerce(hints[f.name], getattr(self, f.name), where))
        object.__setattr__(self, "_extra", {})
        self._check()

    def _check(self) -> None:
        """Range and consistency rules beyond the field types."""

    @property
    def extra(self) -> dict:
        """Fields this version does not know, kept from the message read."""
        return copy.deepcopy(self._extra)

    def to_dict(self) -> dict:
        out = copy.deepcopy(self._extra)
        out.update({f.name: _encode(getattr(self, f.name))
                    for f in dataclasses.fields(self)})
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "Part":
        if type(data) is not dict:
            raise MessageError(f"{cls.__name__}: expected an object")
        names = {f.name for f in dataclasses.fields(cls)}
        known = {k: v for k, v in data.items() if k in names}
        extra = {k: _plain(v, f"{cls.__name__}.{k}")
                 for k, v in data.items() if k not in names}
        try:
            part = cls(**known)
        except TypeError as exc:
            raise MessageError(f"{cls.__name__}: {exc}") from None
        object.__setattr__(part, "_extra", extra)
        return part


class Message(Part):
    """A request, reply or feed frame: a Part with a registered kind."""

    KIND: ClassVar[str] = ""

    def to_dict(self) -> dict:
        return {"v": PROTOCOL_VERSION, "kind": self.KIND, **super().to_dict()}


KINDS: dict[str, type[Message]] = {}


def _kind(name: str):
    def register(cls: type[Message]) -> type[Message]:
        if name in KINDS:
            raise RuntimeError(f"message kind {name!r} registered twice")
        cls.KIND = name
        KINDS[name] = cls
        return cls
    return register


def encode(msg: Message) -> str:
    return json.dumps(msg.to_dict(), allow_nan=False, separators=(",", ":"))


def decode(data: Union[str, bytes, dict]) -> Message:
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data)
        except ValueError as exc:
            raise MessageError(f"not JSON: {exc}") from None
    if type(data) is not dict:
        raise MessageError("a message is a JSON object")
    version = data.get("v")
    if version != PROTOCOL_VERSION:
        raise WrongVersion(
            f"protocol version {version!r}; this side speaks {PROTOCOL_VERSION}")
    kind = data.get("kind")
    cls = KINDS.get(kind)
    if cls is None:
        raise UnknownKind(f"unknown message kind {kind!r}")
    return cls.from_dict({k: v for k, v in data.items() if k not in ("v", "kind")})


def _require(ok: bool, where: str, why: str) -> None:
    if not ok:
        raise MessageError(f"{where}: {why}")


def _check_lights(names: tuple, where: str) -> None:
    _require(len(names) > 0, where, "name at least one light")


def _check_color(color: Optional[tuple], where: str) -> None:
    if color is not None:
        _require(len(color) == 3, where, "a colour is three numbers, red green blue")


# ── parts ───────────────────────────────────────────────────────────────────

#: Light ids (fx device ids) or light-group ids (fx virtual ids).
Names = tuple[str, ...]

#: Red, green, blue, each 0..255.
Color = tuple[float, ...]


@dataclass(frozen=True)
class Timing(Part):
    """When a planned write lands, and what it belongs to.

    `at_steady_s` (a moment on the engine host's steady clock) or
    `delay_ms` (a duration from when the engine receives the write):
    exactly one. `song` is the song this write was planned for (the Light
    Show names its show); `scene`, when set, must still be showing when the
    write lands; `mark`, when set, lands at most once per engine."""
    song: str
    at_steady_s: Optional[float] = None
    delay_ms: Optional[int] = None
    scene: Optional[str] = None
    mark: Optional[str] = None

    def _check(self) -> None:
        _require((self.at_steady_s is None) != (self.delay_ms is None), "Timing",
                 "set exactly one of at_steady_s and delay_ms")
        if self.delay_ms is not None:
            _require(self.delay_ms >= 0, "Timing.delay_ms", "a delay is not negative")
        _require(self.song != "", "Timing.song", "name the song")

    def due_steady_s(self, received_steady_s: float) -> float:
        """The moment this write is due, on the engine host's steady clock,
        given when the engine received it."""
        if self.at_steady_s is not None:
            return self.at_steady_s
        return received_steady_s + self.delay_ms / 1000.0


@dataclass(frozen=True)
class Refusal(Part):
    code: str
    detail: str = ""

    def _check(self) -> None:
        _require(self.code in REFUSAL_CODES, "Refusal.code",
                 f"{self.code!r} is not one of {', '.join(REFUSAL_CODES)}")


@dataclass(frozen=True)
class GroupWrite(Part):
    """One effect on one light group, with its whole config: the dict
    fx_seam.apply_writes takes, under the port's names."""
    group: str
    effect_type: str
    config: dict[str, Any]


@dataclass(frozen=True)
class HandoverState(Part):
    """A handover in flight. Its private token never leaves the engine."""
    from_owner: str
    to_owner: str
    step: str
    started_wall_s: float


@dataclass(frozen=True)
class Ownership(Part):
    """Who holds the room, as the ownership record says."""
    owner: str
    updated_wall_s: float
    handover: Optional[HandoverState] = None


# ── base writes ─────────────────────────────────────────────────────────────

@_kind("set-effects")
@dataclass(frozen=True)
class SetEffects(Message):
    """Switch or re-set effects on light groups — a scene fire, a drop cut,
    a flare's effect. Each write carries the effect's whole config.
    `transition_ms` blends in; `cut` lands instantly and skips the group's
    stored crossfade; `program` names a thematic transition program for
    type switches; `background_fade_s` overrides how long a background
    colour change takes, for these writes only."""
    writes: tuple[GroupWrite, ...]
    transition_ms: int = 0
    cut: bool = False
    program: Optional[dict[str, Any]] = None
    background_fade_s: Optional[float] = None
    timing: Optional[Timing] = None

    def _check(self) -> None:
        # No writes is allowed: the engine still refuses it on a room that is
        # not ours, which a caller with nothing to change relies on hearing.
        _require(self.transition_ms >= 0, "SetEffects.transition_ms", "not negative")
        if self.background_fade_s is not None:
            _require(self.background_fade_s >= 0, "SetEffects.background_fade_s",
                     "not negative")


@_kind("move-settings")
@dataclass(frozen=True)
class MoveSettings(Message):
    """Glide (`glide_ms` > 0) or jump (`glide_ms` == 0) some settings of the
    effect running on one light group. Only the settings named change. On
    a socket `params` are final: an engine applies them as they arrive, so
    the sender has applied the room's brightness dimmer already, each value
    once (RemoteEngine and the mirror do). The engine in this process is the
    one exception: it takes the authored values and applies the dimmer
    itself as it writes. A jump is a 1 ms tween, landing on the next frame;
    `untweened` with `glide_ms` 0 writes with no tween at all, which is what
    a glide over no time does."""
    group: str
    effect_type: str
    params: dict[str, Any]
    glide_ms: int = 0
    untweened: bool = False
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _require(len(self.params) > 0, "MoveSettings.params", "name at least one setting")
        _require(self.glide_ms >= 0, "MoveSettings.glide_ms", "not negative")


@_kind("tell-values")
@dataclass(frozen=True)
class TellValues(Message):
    """The values an effect is told each tick (energy, the lull and drop
    keys, a word shape's keys). Only the values named change. Lands like a
    jump, and its values are final on a socket as MoveSettings' are; kept
    apart from MoveSettings so a transport may keep only the newest per
    group."""
    group: str
    effect_type: str
    values: dict[str, Any]
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _require(len(self.values) > 0, "TellValues.values", "name at least one value")


@_kind("set-group-config")
@dataclass(frozen=True)
class SetGroupConfig(Message):
    """Merge keys into a light group's own config (not its effect's), such
    as {"dark_lock": true}. Only the keys named change.
    `background_fade_s` is SetEffects' override, for this write only."""
    group: str
    patch: dict[str, Any]
    background_fade_s: Optional[float] = None
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _require(len(self.patch) > 0, "SetGroupConfig.patch", "name at least one key")
        if self.background_fade_s is not None:
            _require(self.background_fade_s >= 0, "SetGroupConfig.background_fade_s",
                     "not negative")


@_kind("set-group-active")
@dataclass(frozen=True)
class SetGroupActive(Message):
    """Turn a light group on or off. `persist` false changes it live but
    stores it off, the transient activation a room effect gives a group
    whose stored config must never bring it up on the next load."""
    group: str
    active: bool
    persist: bool = True


@_kind("create-effect")
@dataclass(frozen=True)
class CreateEffect(Message):
    """Put an effect on a group by creating it, which a group with no
    effect yet needs; SetEffects updates an effect a group already has."""
    group: str
    effect_type: str
    config: dict[str, Any]


@_kind("set-output-state")
@dataclass(frozen=True)
class SetOutputState(Message):
    """Per-light output state: show the effect, hold a steady colour,
    freeze the last frame, or go dark, over `fade_s`."""
    lights: Names
    state: str
    color: Optional[Color] = None
    fade_s: float = 0.0
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _check_lights(self.lights, "SetOutputState.lights")
        _require(self.state in OUTPUT_STATES, "SetOutputState.state",
                 f"{self.state!r} is not one of {', '.join(OUTPUT_STATES)}")
        _require((self.color is not None) == (self.state == "steady"),
                 "SetOutputState.color",
                 "a steady state needs a colour; no other state takes one")
        _check_color(self.color, "SetOutputState.color")
        _require(self.fade_s >= 0, "SetOutputState.fade_s", "not negative")


@_kind("set-level")
@dataclass(frozen=True)
class SetLevel(Message):
    """Per-light output level (1.0 is unchanged) over `fade_s`."""
    lights: Names
    level: float
    fade_s: float = 0.0
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _check_lights(self.lights, "SetLevel.lights")
        _require(self.level >= 0, "SetLevel.level", "not negative")
        _require(self.fade_s >= 0, "SetLevel.fade_s", "not negative")


@_kind("flash")
@dataclass(frozen=True)
class Flash(Message):
    """A flash over the lights' output: rise over `attack_s`, hold for
    `hold_s`, then decay over `decay_s`. `amount` is 0..1 of the colour
    mixed in."""
    lights: Names
    color: Color
    amount: float
    attack_s: float
    hold_s: float
    decay_s: float
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _check_lights(self.lights, "Flash.lights")
        _check_color(self.color, "Flash.color")
        _require(0.0 <= self.amount <= 1.0, "Flash.amount", "between 0 and 1")
        for name in ("attack_s", "hold_s", "decay_s"):
            _require(getattr(self, name) >= 0, f"Flash.{name}", "not negative")


@_kind("clear-output")
@dataclass(frozen=True)
class ClearOutput(Message):
    """Drop per-light output targets: the named lights, or every light.
    `settled_only` drops only targets that no longer change a pixel.
    `withheld` also forgets every light the house withholds; the Light
    Show sends it with a clear of every light when the room is released."""
    lights: Optional[Names] = None
    settled_only: bool = False
    withheld: bool = False

    def _check(self) -> None:
        if self.lights is not None:
            _check_lights(self.lights, "ClearOutput.lights")
            _require(not self.settled_only, "ClearOutput.settled_only",
                     "applies to every light, so name no lights with it")


@_kind("set-suspension")
@dataclass(frozen=True)
class SetSuspension(Message):
    """Suspend (or lift) per-light output targets and pulse changes, for
    every light or only the named `lights` and `groups`. `outputs` and
    `pulses` false leave that half as it is."""
    suspended: bool
    lights: Optional[Names] = None
    groups: Optional[Names] = None
    outputs: bool = True
    pulses: bool = True


@_kind("set-steady-scale")
@dataclass(frozen=True)
class SetSteadyScale(Message):
    """The gain a steady colour is multiplied by, per light. This is a
    whole picture, not a setting: it replaces the last map, and lights not
    named use `default`. For a sender to push whenever the room's dimmer
    or a room effect's gain changes, in place of a callable the render
    threads would call."""
    scales: dict[str, float]
    default: float = 1.0

    def _check(self) -> None:
        _require(self.default >= 0 and all(v >= 0 for v in self.scales.values()),
                 "SetSteadyScale", "a scale is not negative")


@_kind("set-pulse-mod")
@dataclass(frozen=True)
class SetPulseMod(Message):
    """Head one group's Pulse reactivity, floor and ceiling (each 0..1)
    toward these values over `fade_s`."""
    group: str
    reactivity: float
    floor: float
    ceiling: float
    fade_s: float = 0.0

    def _check(self) -> None:
        for name in ("reactivity", "floor", "ceiling"):
            _require(0.0 <= getattr(self, name) <= 1.0, f"SetPulseMod.{name}",
                     "between 0 and 1")
        _require(self.fade_s >= 0, "SetPulseMod.fade_s", "not negative")


@_kind("clear-pulse-mods")
@dataclass(frozen=True)
class ClearPulseMods(Message):
    """Drop pulse changes: the named groups, or all. `settled_only` drops
    only entries that have finished fading back to no change."""
    groups: Optional[Names] = None
    settled_only: bool = False

    def _check(self) -> None:
        if self.groups is not None:
            _require(len(self.groups) > 0, "ClearPulseMods.groups", "name at least one group")
            _require(not self.settled_only, "ClearPulseMods.settled_only",
                     "applies to every group, so name no groups with it")


@_kind("set-background-fade")
@dataclass(frozen=True)
class SetBackgroundFade(Message):
    """How long a background colour change takes by default."""
    default_s: float

    def _check(self) -> None:
        _require(self.default_s >= 0, "SetBackgroundFade.default_s", "not negative")


@_kind("set-gain-masks")
@dataclass(frozen=True)
class SetGainMasks(Message):
    """The whole set of per-pixel brightness multipliers a room effect lays
    over the show: group -> one value per pixel, replacing every mask sent
    before. An empty map takes every mask away. The engine skips a mask
    whose length is not its group's pixel count and counts the skip in
    EngineStatus.gain_masks."""
    masks: dict[str, tuple[float, ...]]

    def _check(self) -> None:
        for group, values in self.masks.items():
            _require(len(values) > 0, f"SetGainMasks.masks[{group!r}]",
                     "hold at least one value")


@_kind("now-playing")
@dataclass(frozen=True)
class NowPlaying(Message):
    """What the music program is showing: the song (or Light Show) and the
    scene. Planned writes are checked against the last one sent; None
    means nothing is playing or showing."""
    song: Optional[str] = None
    scene: Optional[str] = None


@_kind("write-result")
@dataclass(frozen=True)
class WriteResult(Message):
    """The reply to every write. A planned write answers at once with
    `due_steady_s`, the moment it is due on the engine host's steady
    clock; a refusal at that moment is logged and kept in
    EngineStatus.recent_refusals."""
    ok: bool
    refusal: Optional[Refusal] = None
    due_steady_s: Optional[float] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "WriteResult",
                 "a result is ok or carries a refusal, never both")


# ── take and release ────────────────────────────────────────────────────────

@_kind("take")
@dataclass(frozen=True)
class Take(Message):
    """Take the room. `groups` narrows which light groups the take brings
    up (None is the whole room); `quiet` brings them up dark. `to_owner` is
    one of the engine's take_targets(). `switch` is the ownership record's
    counter, needed only while the record names OWNER_ENGINE. `request_id`
    is the asker's own name for this take, kept in the record's history."""
    groups: Optional[Names] = None
    quiet: bool = False
    to_owner: str = OWNER_SPECTRA
    switch: Optional[int] = None
    request_id: Optional[str] = None


@_kind("release")
@dataclass(frozen=True)
class Release(Message):
    """Let the room go: the panic handle."""
    reason: str


@_kind("recover-handover")
@dataclass(frozen=True)
class RecoverHandover(Message):
    """Land a stale, crash-orphaned handover back at its from-owner."""


@_kind("ownership-reply")
@dataclass(frozen=True)
class OwnershipReply(Message):
    """The reply to Take and RecoverHandover. `changed` says whether the
    record moved."""
    ok: bool
    ownership: Ownership
    changed: bool = False
    refusal: Optional[Refusal] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "OwnershipReply",
                 "a reply is ok or carries a refusal, never both")


@_kind("release-reply")
@dataclass(frozen=True)
class ReleaseReply(Message):
    """The reply to Release. `verified` is whether the lights were read
    back as let go; `problems` names what was not."""
    ok: bool
    ownership: Ownership
    from_owner: Optional[str] = None
    verified: bool = False
    problems: tuple[str, ...] = ()
    release_ping: dict[str, Any] = dataclasses.field(default_factory=dict)
    refusal: Optional[Refusal] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "ReleaseReply",
                 "a reply is ok or carries a refusal, never both")


# ── light settings (the Devices page) ───────────────────────────────────────

@_kind("get-lights")
@dataclass(frozen=True)
class GetLights(Message):
    """Every light with its config, groups, categories and timing offset."""


@_kind("get-settings")
@dataclass(frozen=True)
class GetSettings(Message):
    """The engine's stored light settings whole: `groups`, a list of {"id",
    "config", "segments": [[light, first, last, reversed, offset?]]}, beside
    its `bridges` and `roles`."""


@_kind("save-light")
@dataclass(frozen=True)
class SaveLight(Message):
    """Add a light (`light_type` set) or change one (`light` set). A change
    merges: only the config keys named change."""
    config: dict[str, Any]
    light: Optional[str] = None
    light_type: Optional[str] = None

    def _check(self) -> None:
        _require((self.light is None) != (self.light_type is None), "SaveLight",
                 "name the light to change, or the type of a new light, not both")


@_kind("set-light-offset")
@dataclass(frozen=True)
class SetLightOffset(Message):
    """One light's timing offset, DeviceSettings.timing_offset_ms: OFFSET
    family, negative fires this light EARLIER than the rest of the room,
    positive later. Only the differences between lights matter."""
    light: str
    timing_offset_ms: int


@_kind("set-group-categories")
@dataclass(frozen=True)
class SetGroupCategories(Message):
    """Exactly which device categories one light group belongs to."""
    group: str
    categories: Names


@_kind("create-category")
@dataclass(frozen=True)
class CreateCategory(Message):
    name: str
    groups: Optional[Names] = None
    effects: Optional[Names] = None
    parent: Optional[str] = None
    role: Optional[str] = None


@_kind("rename-category")
@dataclass(frozen=True)
class RenameCategory(Message):
    name: str
    new_name: str


@_kind("delete-category")
@dataclass(frozen=True)
class DeleteCategory(Message):
    name: str


@_kind("settings-result")
@dataclass(frozen=True)
class SettingsResult(Message):
    """The reply to every light-settings request: the engine's own answer
    in `result`, or a refusal."""
    ok: bool
    result: Optional[dict[str, Any]] = None
    refusal: Optional[Refusal] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "SettingsResult",
                 "a result is ok or carries a refusal, never both")


# ── reads ───────────────────────────────────────────────────────────────────

@_kind("get-catalogue")
@dataclass(frozen=True)
class GetCatalogue(Message):
    """The engine's catalogue: categories, effects and their settings."""


@_kind("catalogue")
@dataclass(frozen=True)
class Catalogue(Message):
    """`categories` maps a category name to {"id", "parent_id", "role",
    "groups" (its own), "all_groups" (with its sub-categories), "effects"
    (what may run on it)}. `effects` maps an effect type to {"params",
    "pre_drop_looks"}. `effect_sets` names each set of effect types the
    engine treats alike (fx.device_model's *_EFFECTS)."""
    categories: dict[str, Any]
    effects: dict[str, Any]
    effect_sets: dict[str, Names]
    all_groups: Names


@_kind("get-groups")
@dataclass(frozen=True)
class GetGroups(Message):
    """Light groups as they run now: config and current effect. `groups`
    narrows the answer; None is every group."""
    groups: Optional[Names] = None


@_kind("groups")
@dataclass(frozen=True)
class Groups(Message):
    """`groups` maps a group id to {"config", "effect": {"type",
    "config"}, ...}, as the engine reports it."""
    ok: bool
    groups: dict[str, Any] = dataclasses.field(default_factory=dict)
    refusal: Optional[Refusal] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "Groups",
                 "a reply is ok or carries a refusal, never both")


@_kind("get-freshness")
@dataclass(frozen=True)
class GetFreshness(Message):
    """Frame freshness per light group; `stale_after_s` None is the
    engine's own threshold."""
    stale_after_s: Optional[float] = None


@_kind("freshness")
@dataclass(frozen=True)
class Freshness(Message):
    """`groups` maps a group id to {"active", "last_flush_age_s" (a
    duration), "fresh", "never_stamped", "reason" when stale}. `stall`
    names the stale active groups, or is None when every active group is
    fresh."""
    live: bool
    fresh: bool
    stale_after_s: float
    groups: dict[str, Any]
    stall: Optional[dict[str, Any]] = None


@_kind("get-status")
@dataclass(frozen=True)
class GetStatus(Message):
    """What the engine is doing now."""


@_kind("engine-status")
@dataclass(frozen=True)
class EngineStatus(Message):
    """What the engine is doing now, as plain data. `recent_refusals`
    holds the newest planned writes refused at their moment, each
    {"kind", "code", "detail", "song", "scene", "mark", "due_steady_s"}."""
    ownership: Ownership
    live: bool
    starting: bool
    scope: Optional[Names]
    audio: dict[str, Any]
    output: dict[str, Any]
    withheld: dict[str, str]
    suspended: bool
    suspended_lights: Optional[Names]
    pulse_mods: dict[str, Any]
    light_delays_ms: dict[str, int]
    background_fade_s: float
    gain_masks: dict[str, Any]
    write_seam: dict[str, Any]
    activation: Optional[dict[str, Any]]
    song: Optional[str]
    scene: Optional[str]
    planned_writes: int
    recent_refusals: tuple[dict[str, Any], ...]
    #: Whose turn it is: holder, turn, on_the_lights, offers (seconds each
    #: has left) and the frame caps in force.
    base: Optional[dict[str, Any]] = None


# ── base shows ──────────────────────────────────────────────────────────────
#
# A base show is "game", "music" or "house"; game wins over music and music
# over house. A program offers its show under a lease and renews it, on the
# one connection it also writes on. The engine lets base writes through only
# from the offer whose turn it is.

#: The base shows, highest first.
BASE_SHOWS = ("game", "music", "house")


def _check_show(show: str, where: str) -> None:
    _require(show in BASE_SHOWS, where,
             f"a base show is {', '.join(BASE_SHOWS)}, not {show!r}")


@_kind("offer-base")
@dataclass(frozen=True)
class OfferBase(Message):
    """Offer `show` for `lease_s` seconds from now. Offering again on the
    same connection renews it."""
    show: str
    lease_s: float

    def _check(self) -> None:
        _check_show(self.show, "OfferBase.show")


@_kind("renew-base")
@dataclass(frozen=True)
class RenewBase(Message):
    """Carry this connection's offer on for another lease. Refused once it
    has lapsed."""
    show: str

    def _check(self) -> None:
        _check_show(self.show, "RenewBase.show")


@_kind("drop-base")
@dataclass(frozen=True)
class DropBase(Message):
    """End this connection's offer now. An offer that is simply not renewed
    ends by itself when its lease runs out."""
    show: str

    def _check(self) -> None:
        _check_show(self.show, "DropBase.show")


@_kind("watch-turn")
@dataclass(frozen=True)
class WatchTurn(Message):
    """Turns the connection into a feed of base-turn: where `show` stands,
    then each start and end of its turn."""
    show: str

    def _check(self) -> None:
        _check_show(self.show, "WatchTurn.show")


@_kind("base-turn")
@dataclass(frozen=True)
class BaseTurn(Message):
    """Where `show` stands. On the watch-turn feed every line with `yours`
    true starts a turn, so the program sends its whole state. `holder` is the
    show whose turn it is, `turn` rises at each change, and `lease_s` is this
    connection's lease when it has an offer."""
    ok: bool
    show: str
    yours: bool
    holder: Optional[str] = None
    turn: int = 0
    lease_s: Optional[float] = None
    refusal: Optional[Refusal] = None


@_kind("set-frame-caps")
@dataclass(frozen=True)
class SetFrameCaps(Message):
    """The house show's frame-rate ceilings, light id to frames a second,
    replacing the last ones. They are lifted while a game or music show has
    the turn. Empty lifts them."""
    caps: dict[str, float]
    timing: Optional[Timing] = None

    def _check(self) -> None:
        _require(all(fps > 0 for fps in self.caps.values()), "SetFrameCaps.caps",
                 "a frame cap is above 0; leave a light out to lift its cap")


# ── the hold ────────────────────────────────────────────────────────────────
#
# The one hold a preview, a camera run or a night run takes in the other
# engine: a cover over the lights it names, put on where each frame leaves
# for its light, with pictures the holder draws. While it stands the engine
# refuses every other write with "not-your-turn" and a detail that says
# HELD_SAYS; when it ends the show's turn starts again, so the show sends its
# whole state. Nothing of a hold is stored. A new open replaces the hold that
# stands, except that a preview's open is refused "not-your-turn", with the
# same detail, while a camera run or a night run holds the lights.
#
#   open-hold  {holder, lights, seconds?, lease_s?}  -> hold-result
#   renew-hold {hold}                                -> hold-result
#   draw-hold  {hold, pictures: {light: [[r, g, b] for each pixel]}}
#                                                    -> hold-result
#   end-hold   {hold?}                               -> hold-result
#   get-hold   {}                                    -> hold-result
#
# A light is named as the light settings name it: a strip, one bulb of a Hue
# area, or a device's own id. A named light a draw leaves out is black. The
# engine does not scale a held picture by the house levels; the holder does.
# house-lights keeps its own copy of these kinds, fields, limits and
# sentences. tests/test_hold_messages_agree.py fails when the two copies
# disagree, against the snapshot in tests/fixtures/house_lights/.

#: Who may hold the lights.
HOLDERS = ("preview", "camera", "night")
#: A hold's length unless the holder names one, and the longest it may name.
HOLD_DEFAULT_S = 180.0
HOLD_MAX_S = 900.0
#: A hold not renewed within its lease ends.
HOLD_MAX_LEASE_S = 15.0
HOLD_MIN_LEASE_S = 0.5
#: In the detail of every write refused for a hold.
HELD_SAYS = "holds the lights"
#: How the `lapsed` refusal of a renew or draw for a hold that has ended
#: starts; the reason it ended follows.
ENDED_SAYS = "that hold has ended: "
#: How each holder is named in that detail.
HOLDER_NAMES = {"preview": "a preview", "camera": "a camera run", "night": "a night run"}


@_kind("open-hold")
@dataclass(frozen=True)
class OpenHold(Message):
    """Hold `lights` for `seconds` from now, ending sooner when not renewed
    within `lease_s`. Replaces any hold that stands, except a camera run's
    or a night run's when the holder is a preview."""
    holder: str
    lights: Names
    seconds: float = HOLD_DEFAULT_S
    lease_s: float = HOLD_MAX_LEASE_S

    def _check(self) -> None:
        _require(self.holder in HOLDERS, "OpenHold.holder",
                 f"{self.holder!r} is not one of {', '.join(HOLDERS)}")
        _require(len(self.lights) > 0, "OpenHold.lights",
                 "a hold names at least one light")
        _require(0.0 < self.seconds <= HOLD_MAX_S, "OpenHold.seconds",
                 f"a hold lasts up to {HOLD_MAX_S:g} s")
        _require(HOLD_MIN_LEASE_S <= self.lease_s <= HOLD_MAX_LEASE_S, "OpenHold.lease_s",
                 f"{HOLD_MIN_LEASE_S:g} to {HOLD_MAX_LEASE_S:g} s")


@_kind("renew-hold")
@dataclass(frozen=True)
class RenewHold(Message):
    """Carry the hold on for another lease. Refused "lapsed" once it ended."""
    hold: str


@_kind("draw-hold")
@dataclass(frozen=True)
class DrawHold(Message):
    """The held lights' next picture: one [r, g, b] of 0 to 255 for each
    pixel of each light. Answered once every held light was sent it, with
    `sent_steady_s` in the result."""
    hold: str
    pictures: dict[str, Any]

    def _check(self) -> None:
        for name, picture in self.pictures.items():
            _require(isinstance(picture, (list, tuple)) and all(
                isinstance(pixel, (list, tuple)) and len(pixel) == 3
                and all(type(c) in (int, float) and 0 <= c <= 255 for c in pixel)
                for pixel in picture), f"DrawHold.pictures[{name}]",
                "one [r, g, b] of 0 to 255 for each pixel")


@_kind("end-hold")
@dataclass(frozen=True)
class EndHold(Message):
    """End the hold named, or with no name whatever is held."""
    hold: Optional[str] = None


@_kind("get-hold")
@dataclass(frozen=True)
class GetHold(Message):
    """Whether a hold stands, and whose."""


@_kind("hold-result")
@dataclass(frozen=True)
class HoldResult(Message):
    """`result` of a hold that stands: {"held": true, "hold", "holder",
    "lights", "ends_in_s", "lapses_in_s", "warnings"}, and after a draw
    "sent_steady_s". With no hold it is {"held": false}; an end adds
    "ended"."""
    ok: bool
    refusal: Optional[Refusal] = None
    result: Optional[dict[str, Any]] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "HoldResult",
                 "a reply is ok or carries a refusal, never both")


# ── house looks ─────────────────────────────────────────────────────────────

#: A look's energy is kept to this many decimals, in its key and its field,
#: so 0.25 sent as 0.25000000001 is still the same look.
LOOK_ENERGY_DECIMALS = 3


def look_energy(energy: float) -> float:
    """`energy` as a look keeps it."""
    return round(float(energy), LOOK_ENERGY_DECIMALS)


def look_key(scene: str, color_set: str, energy: float,
             member: Optional[str] = None) -> str:
    """The one name of a look: the scene, the colour card the house named
    (a set or a group), the set a group wore, and the energy. Ids never
    hold "|", so no two looks share a key."""
    return f"{scene}|{color_set}|{member or ''}|{look_energy(energy):.{LOOK_ENERGY_DECIMALS}f}"


@dataclass(frozen=True)
class Look(Part):
    """One house scene worked out as light settings: the base writes that
    show `scene` in `color_set` at `energy`, in the order the scene fire
    sends them, with no music state. `member` is the set a group card wore
    (None for a set named by its own id). `version` changes whenever the
    scene, the colour cards or the code that built the look changes.
    `rolled` says the scene has random values: these writes hold one roll
    of them, where a fire rolls again each time. A look shows by sending
    its writes as one SetEffects (`set_effects()`). A scene that reaches
    no light group makes a look with no writes, which shows nothing and
    has no SetEffects."""
    key: str
    version: str
    scene: str
    color_set: str
    energy: float
    writes: tuple[GroupWrite, ...]
    member: Optional[str] = None
    scene_name: str = ""
    color_set_name: str = ""
    rolled: bool = False

    def _check(self) -> None:
        _require(0.0 <= self.energy <= 1.0, "Look.energy", "between 0 and 1")
        _require(self.version != "", "Look.version", "name the version")
        _require(self.key == look_key(self.scene, self.color_set, self.energy,
                                      self.member),
                 "Look.key", "the key is look_key(scene, color_set, energy, member)")

    def set_effects(self, transition_ms: int = 0) -> "SetEffects":
        """The SetEffects that shows this look, blending in over
        `transition_ms` (the house glide)."""
        return SetEffects(writes=self.writes, transition_ms=transition_ms)


@_kind("keep-looks")
@dataclass(frozen=True)
class KeepLooks(Message):
    """Bring the engine's copy of the looks up to date. Each look in
    `looks` replaces the one under its key; each key in `drop` is
    forgotten; `whole` says `looks` is every look there is, so the engine
    forgets every key it does not name."""
    looks: tuple[Look, ...] = ()
    drop: Names = ()
    whole: bool = False

    def _check(self) -> None:
        keys = [look.key for look in self.looks]
        _require(len(set(keys)) == len(keys), "KeepLooks.looks", "one look per key")
        _require(not set(keys) & set(self.drop), "KeepLooks.drop",
                 "a key is kept or dropped, not both")
        _require(not (self.whole and self.drop), "KeepLooks.drop",
                 "a whole copy drops what it does not name")


@_kind("looks-held")
@dataclass(frozen=True)
class LooksHeld(Message):
    """The reply to KeepLooks: the version of every look the engine now
    holds, by key."""
    ok: bool
    versions: dict[str, str] = dataclasses.field(default_factory=dict)
    refusal: Optional[Refusal] = None

    def _check(self) -> None:
        _require(self.ok == (self.refusal is None), "LooksHeld",
                 "a reply is ok or carries a refusal, never both")


@_kind("get-looks")
@dataclass(frozen=True)
class GetLooks(Message):
    """The looks the engine holds. `keys` narrows the answer; None is
    every look."""
    keys: Optional[Names] = None


@_kind("looks")
@dataclass(frozen=True)
class Looks(Message):
    """The looks the engine holds, in key order; a key it does not hold is
    left out."""
    looks: tuple[Look, ...] = ()


# ── feeds ───────────────────────────────────────────────────────────────────

@_kind("watch-preview")
@dataclass(frozen=True)
class WatchPreview(Message):
    """Stream the frames the named groups send to their lights."""
    groups: Names

    def _check(self) -> None:
        _require(len(self.groups) > 0, "WatchPreview.groups", "name at least one group")


@_kind("preview-frame")
@dataclass(frozen=True)
class PreviewFrame(Message):
    """One group's frame: base64 of interleaved r,g,b bytes, `pixels`
    long, laid out in `rows` rows, seen at `seen_steady_s`."""
    group: str
    rows: int
    pixels: int
    rgb_b64: str
    seen_steady_s: float


@_kind("watch-sound")
@dataclass(frozen=True)
class WatchSound(Message):
    """Stream the sound reference AV Sync reads: the log energy of each
    block of the room's audio as the engine captured it."""


@_kind("sound-frame")
@dataclass(frozen=True)
class SoundFrame(Message):
    """One captured audio block of `samples` samples: `centre_steady_s` is
    the block's centre on the audio hub's own stamp clock (the engine
    host's steady clock for a live capture); `energy_db` is 10·log10(mean
    square), floored as av_sync_audio_ref floors it."""
    centre_steady_s: float
    energy_db: float
    samples: int
