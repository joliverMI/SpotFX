"""SPECTRA's live light stack — the device layer + Stage-2 audio ingest hub
wiring that lets SPECTRA actually run the room, ALL behind the ownership
gate. With ownership at spot-effects (the shipped default) nothing here can
run: activate() demands an ActivationGrant, FxHost.start() re-demands it for
any non-dummy device, and the audio device opens only inside activate().
Nothing in main.py or spectra/app.py constructs this at import or startup —
the handover orchestrator (services/handover.py) is the only caller.

What activate() assembles, in order (deactivate() reverses it):
  1. FxHost on SPECTRA's OWN fx config dir (storage/spectra/fx-live — seeded
     from the live LedFX config by scripts/seed_spectra_fx_live.py on go-day;
     never the live LedFX ~/.ledfx). Real driver init happens here: Hue DTLS
     handshakes, DDP senders — which is why the quiesce step must already
     have stopped the old writer.
  2. The frame-freshness tap: a VIRTUAL_UPDATE listener stamping a monotonic
     time per virtual on every displayed frame. VirtualUpdateEvent is fired
     by the real render/write loop (fx/virtuals.py thread_function) after
     assemble+flush, so these stamps ARE per-virtual frame-flush freshness —
     the SPECTRA LIVENESS ENDPOINT CONTRACT's required signal, observed
     in-process from the real path.
  3. The audio ingest hub: one capture stream (fx.audio_ingest.
     LiveDeviceSource — the module's only hardware path, opened with
     allow_device=True here and nowhere else) fanned out to the hub-fed
     melbank (HubMelbankSource installed as host.audio, with the module
     class rebound so AudioReactiveEffect.activate's identity check adopts
     it instead of constructing a hardware-touching source), pumped by one
     asyncio task. Audio is NOT an exclusivity concern (the PipeWire monitor
     is multi-reader — merge-scout §4d) but it is still gated: dark SPECTRA
     must touch no input.

wait_fresh() is the activation verification: the same freshness signal the
liveness endpoint serves, required to go green before the handover commits.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

import requests

from fx import device_output, light_ownership
from fx.audio_ingest import AudioIngestHub, HubMelbankSource, LiveDeviceSource
from fx.events import Event
from fx.host import FxHost

logger = logging.getLogger(__name__)

STALE_AFTER_S = 2.0     # a live render loop flushes every ~16-40 ms; 2 s of
                        # silence on an active virtual is a dead write path
AUDIO_PUMP_SLEEP_S = 0.01
#: the show's own melbank's hub subscription name (audio_listeners() names
#: every OTHER consumer)
MELBANK_SUBSCRIPTION = "spectra-melbank"
DEVICE_VERIFY_TIMEOUT_S = 3.0   # per-device json/info read for the live-flag check
DEVICE_LIVE_DEADLINE_S = 25.0  # shared poll-until-live deadline: a real
                                # take-back's WLEDs start receiving realtime
                                # SLOWLY and in VARYING ORDER (first live
                                # flags observed 6.2-6.4s after activation,
                                # different subsets rise first on different
                                # attempts) — a one-shot snapshot races the
                                # ramp and nondeterministically names
                                # whichever devices hadn't come up YET
DEVICE_POLL_INTERVAL_S = 0.5


def _config_expected_active_ids(config: dict) -> set[str]:
    """Every virtual id the persisted fx-live config declares should be
    running an effect: an "effect" key present and not explicitly paused
    via "active": false. This is the ground truth
    fx.virtuals.Virtuals.create_from_config is SUPPOSED to realize — but a
    per-virtual segment-schema or effect-schema restore failure there is
    only ever a logged warning, never raised, and a device load failure in
    fx.devices.Devices.create_from_config is the same shape. Nothing
    upstream of this module ever compared "what the config wanted" against
    "what actually came up" — exactly how the crystal darkfault's partial
    activation reported success (data/spectra-crystal-darkfault/,
    2026-08-13): the darkened virtual was simply excluded from the OLD
    freshness check (fresh() below), which only ever looks at whatever
    ended up `.active`, not at what was supposed to be."""
    expected: set[str] = set()
    for virtual_cfg in config.get("virtuals") or []:
        vid = virtual_cfg.get("id")
        if not vid or "effect" not in virtual_cfg:
            continue
        if virtual_cfg.get("active") is False:
            continue
        expected.add(vid)
    return expected


def _restrict_to_genuinely_driven(declared: set[str]) -> set[str]:
    """Intersect the config-declared active set with the room's genuinely
    driven virtuals (spectra/services/room_topology.py) — the
    "unfalsifiable gate" fix (report gate, 2026-08-14): fx-live/config.json
    inherits the old LedFX world's dynamic tricks (mask/foreground/
    background layers, gap-dummy placeholders, a full-span "crystal"
    duplicate, contextual rooms SPECTRA's scene engine never addresses), so
    "declared active" alone can refuse forever on layers that were never
    supposed to rise. Falls back to the raw declared set (unchanged
    behaviour) when no ground truth is available — an absent ground truth
    must never make verification vacuously pass on an EMPTY expected set."""
    from spectra.services.room_topology import genuinely_driven_virtual_ids

    driven = genuinely_driven_virtual_ids()
    if not driven:
        return declared
    return declared & driven


def scoped_expected_active(expected: set[str],
                           scope: Optional[set[str]]) -> set[str]:
    """The expected-active set a SCOPED take verifies against
    (spectra/services/take_scope.py) — the config's genuinely driven set
    narrowed to what this take is allowed to bring up. `None` is the whole
    room, unchanged.

    AN EMPTY INTERSECTION RAISES rather than narrowing to nothing. An
    activation with no virtual to bring up sails through the freshness gate
    vacuously and hands back a dark room reported as a good take — the exact
    class `_restrict_to_genuinely_driven` above already refuses to fall
    into, arriving here through a different door."""
    if scope is None:
        return set(expected)
    scoped = set(expected) & set(scope)
    if not scoped:
        raise RuntimeError(
            "live stack: the requested take scope brings up nothing — "
            f"{sorted(scope)} intersects none of this config's "
            f"{len(expected)} genuinely driven virtual(s). Refusing rather "
            "than activating an empty room that would verify vacuously.")
    return scoped


@dataclass(frozen=True)
class EmissionRead:
    """What one fixture said it was doing, one read ago — the shared fact
    behind BOTH the activation gate and the dark-fixture watch.

    `checkable` False is the honest "no opinion" case (not a WLED, or a
    driver with no client yet) and MUST NOT be read as a clean bill of
    health: every consumer reports it as unchecked rather than folding it
    into a healthy count. `reachable` False means the fixture did not
    answer at all, and `error` carries the transport's own words verbatim
    so a caller can quote them rather than paraphrase.

    `on`/`brightness` are None when `read_state` was False or the state
    read did not land — again, unknown, never assumed good.

    This is a FACT, not a verdict: it carries no opinion of its own about
    whether the fixture is dark. The two judgements over it live with their
    callers (probe_device_live below, dark_fixture_watch.judge), so there
    is exactly one rule per question and no third that could drift."""
    device_id: str
    checkable: bool
    reachable: bool = False
    live: Optional[bool] = None
    source_ip: Optional[str] = None
    on: Optional[bool] = None
    brightness: Optional[int] = None
    state_read: bool = False
    error: Optional[str] = None


def _read_wled_blocking(wled, read_state: bool,
                        http_timeout_s: Optional[float] = None):
    """(info, state, error) for one fixture, on a WORKER THREAD — see
    LiveLights.read_emission for why this is off the event loop.

    `fx.utils.WLED`'s reads are `async def` wrappers that never await, so
    driving them with `asyncio.run` here is exactly one (or two) blocking
    HTTP GETs on a throwaway loop, through the UNMODIFIED production
    transport — not a second, parallel WLED client that could drift from
    the one the driver actually uses.

    `http_timeout_s` is the budget EACH request gets, handed to that same
    transport explicitly (`WLED._wled_request(timeout=)`); None keeps the
    transport's own default (0.5 s), which is what the activation gate has
    always run at. A caller that declares a budget must hand it down here
    — an outer bound around this call never decides reachability, because
    the transport's default fires first.

    A `json/state` read that fails after `json/info` answered is NOT
    "unreachable": the fixture demonstrably answered. It comes back as an
    absent state, which every consumer reports as unknown."""
    def fetch(endpoint: str):
        if http_timeout_s is None:
            return asyncio.run(wled.get_info() if endpoint == "json/info"
                               else wled.get_state())
        response = asyncio.run(wled._wled_request(
            requests.get, wled.ip_address, endpoint, timeout=http_timeout_s))
        return response.json()

    try:
        info = fetch("json/info")
    except Exception as exc:
        return None, None, repr(exc)
    if not isinstance(info, dict):
        return None, None, repr(TypeError(
            f"WLED json/info returned {type(info).__name__}, not an object"))
    if not read_state:
        return info, None, None
    try:
        state = fetch("json/state")
    except Exception:
        state = None
    return info, (state if isinstance(state, dict) else None), None


class FrameFreshness:
    """Per-virtual monotonic stamp of the last displayed frame, fed by the
    render loop's own VIRTUAL_UPDATE events — plus, since 2026-12-25, the
    per-virtual ACTIVATION stamp fed by the same loop's VIRTUAL_PAUSE
    events.

    WHY THE ACTIVATION STAMP EXISTS (the 2026-12-25 watchdog kill, and the
    house's own Home Assistant record of it — three trips in one process,
    two of them clearing on the very next 30 s tick, with every render
    thread alive in the core dump). A freshness mark SURVIVES a
    deactivation: nothing per-virtual ever cleared it, so a virtual that
    went down and came back carried its OLD mark and read
    "stamped-and-then-stopped" — fatally stale with no grace — for the
    whole window between `Virtual.activate()` setting `_active` True and
    its first new frame. That window is not short: `activate()` marks the
    virtual active BEFORE `activate_segments()` registers a single device,
    and that call can activate a driver (a WLED that just dropped off the
    network, a Hue area) before the render thread is even started. The
    house's record puts trip 1 six seconds after the porch rail, both
    kitchen sconces and the crystal went unavailable-and-back, and trip 3
    nine seconds after Bedtime switched the sconce dimmer off — both
    exactly the churn that deactivates and re-activates virtuals. A mark
    from a PREVIOUS activation is not evidence about the current one, so
    it is dropped here and the virtual becomes "never stamped (since it
    came up)", which is the case NEVER_STAMPED_GRACE_S exists for."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.marks: dict[str, float] = {}
        #: monotonic time each virtual last BECAME active, as fx itself
        #: reported it. Absent for a virtual that has not changed state
        #: since this stack came up.
        self.activations: dict[str, float] = {}
        self._remove: list[Callable] = []

    def attach(self, host: FxHost) -> None:
        def on_update(event) -> None:
            self.marks[event.virtual_id] = self._clock()

        def on_pause(event) -> None:
            # VirtualPauseEvent(virtual_id, paused=not _active): fx fires it
            # from BOTH activate() and deactivate().
            vid = event.virtual_id
            self.marks.pop(vid, None)
            if getattr(event, "paused", False):
                self.activations.pop(vid, None)     # down: it owes no frame
            else:
                self.activations[vid] = self._clock()

        self._remove = [
            host.events.add_listener(on_update, Event.VIRTUAL_UPDATE),
            host.events.add_listener(on_pause, Event.VIRTUAL_PAUSE),
        ]

    def detach(self) -> None:
        for remove in self._remove:
            if callable(remove):
                remove()
        self._remove = []

    def now(self) -> float:
        """The same monotonic clock `ages()` measures against — read by the
        render-stall diagnosis so its own never-stamped window and the ages
        it reports can never come from two different clocks (a test injects
        one clock and must see it everywhere)."""
        return self._clock()

    def ages(self) -> dict[str, float]:
        now = self._clock()
        return {vid: now - mark for vid, mark in self.marks.items()}


@dataclass(frozen=True)
class StaleVirtual:
    """One ACTIVE virtual the render-plane dead-man is unhappy about, NAMED.

    `age_s` is seconds since its last flushed frame, or None when it has
    never stamped at all since it came up (what used to be scored
    `float("inf")`). `unstamped_for_s` is how long it has been active with
    nothing drawn — counted from the activation fx reported, which is the
    clock NEVER_STAMPED_GRACE_S runs against. `reason` is read off the live
    virtual itself, so
    the trip log says WHICH shape of §5.1 it was instead of needing a core
    dump."""
    virtual_id: str
    age_s: Optional[float]
    never_stamped: bool
    unstamped_for_s: Optional[float]
    reason: str

    def as_json(self) -> dict:
        return {"virtual_id": self.virtual_id,
                "age_s": None if self.age_s is None else round(self.age_s, 3),
                "never_stamped": self.never_stamped,
                "unstamped_for_s": (None if self.unstamped_for_s is None
                                    else round(self.unstamped_for_s, 3)),
                "reason": self.reason}


class LiveLights:
    """The one live stack. A module-level instance (`live`) is shared by the
    handover orchestrator and the liveness endpoint; `active` False means
    SPECTRA is provably dark — no host, no device, no audio."""

    def __init__(self):
        self.host: Optional[FxHost] = None
        self.freshness = FrameFreshness()
        self.hub: Optional[AudioIngestHub] = None
        self.audio_source = None
        self.melbank: Optional[HubMelbankSource] = None
        self._melbank_sub = None
        self._pump_task: Optional[asyncio.Task] = None
        self._prev_audio_cls = None
        self.expected_active_ids: set[str] = set()
        #: Virtual ids the LAST activation brought up black instead of
        #: restoring their stored effect — empty on every ordinary
        #: activation, populated only by a quiet take.
        self.blacked_out: list[str] = []
        #: THE SCOPE THIS STACK CAME UP UNDER (spectra/services/take_scope.py)
        #: — None on every ordinary activation, meaning the whole config.
        #: Read for reporting only; the enforcement is that out-of-scope
        #: virtuals were never activated in the first place.
        self.scope: Optional[set[str]] = None
        #: Virtual ids a SCOPED activation deliberately held back — the
        #: config wanted them active and this take did not.
        self.held_back: list[str] = []
        #: THE STACK IS STILL COMING UP — True from the moment `host` is set
        #: (which already makes `active` read True) until activate() returns
        #: or deactivate() tears a failed start down. A restart's resume takes
        #: ~16 s here with the ownership record saying SPECTRA owns and NO
        #: handover in flight, so without this the Hue Hold gate read the room
        #: as available and landed the stored room toggle on 13 bulbs before
        #: the house mode could say "off" (2026-10-06, every restart).
        #: ambient.room_available() refuses while it is set, exactly as it
        #: refuses mid-handover.
        self.assembling: bool = False
        #: AUDIO PAUSE (house lighting phase 3, spectra/services/
        #: house_energy.py): the capture stream is closed and the pump
        #: stopped while nothing needs the room's audio. The hub, the melbank
        #: and every subscription stay, so resuming is reopening one stream.
        self.audio_paused: bool = False
        self.audio_paused_since: Optional[float] = None
        self.audio_pause_reason: Optional[str] = None
        self.audio_resume_error: Optional[str] = None
        #: THE NEVER-STAMPED CLOCK (2026-12-25): when each ACTIVE virtual
        #: with no freshness stamp at all started owing one — fx's own
        #: reported activation where there is one, else the first moment
        #: this diagnosis saw it. Entries are dropped the moment a virtual
        #: stamps or stops being active, so this never holds anything about
        #: a healthy plane.
        self._unstamped_since: dict[str, float] = {}

    @property
    def active(self) -> bool:
        return self.host is not None

    def scope_device_ids(self) -> Optional[set[str]]:
        """THE FIXTURES A SCOPED TAKE REACHES — every device a segment of an
        in-scope virtual touches — or None for an ordinary, whole-room take
        (and while the stack is down). Anything that drives fixtures OUTSIDE
        the render path (Ambient's bridge-REST hold) must stay inside this
        set: on 2026-10-04 a take scoped to the TV backlight lit seventeen
        Hue bulbs across his house because Ambient read "every Hue device
        the host holds" instead (spectra/services/ambient.py)."""
        if self.scope is None or self.host is None:
            return None
        fn = getattr(self.host, "scope_device_ids", None)
        if fn is not None and getattr(self.host, "scope_virtual_ids",
                                      None) is not None:
            return fn()          # ONE definition: fx/host.py (VENDOR #42)
        out: set[str] = set()
        for vid in self.scope:
            v = self.host.virtuals.get(vid)
            for seg in getattr(v, "_segments", None) or []:
                out.add(str(seg[0]))
        return out

    async def activate(
        self,
        grant: light_ownership.ActivationGrant,
        config_dir: str,
        *,
        open_audio: bool = True,
        audio_source_factory: Optional[Callable[[AudioIngestHub], object]] = None,
        quiet: bool = False,
        scope: Optional[set[str]] = None,
    ) -> None:
        """Bring the stack up under `grant`. Raises OwnershipError before
        touching anything if the grant is stale; on any later failure the
        caller (the orchestrator) runs deactivate() — every step here is
        reversible and deactivate() tolerates partial assembly.

        `quiet` is THE QUIET TAKE (spectra/services/night_take.py): every
        virtual comes up driving BLACK rather than its stored effect, so the
        stack is fully alive — rendering, flushing, freshness-stamped, ready
        for a capture run's own writes through `fx_seam` — while emitting
        nothing. Everything else about the assembly is identical, which is
        why the activation gate that verifies a take-back can verify this
        one unchanged.

        `scope` is THE SCOPED TAKE (spectra/services/take_scope.py): the
        virtual ids this activation may bring up. Everything else loads
        exactly as a stored-inactive virtual does, so ITS BACKING DEVICES
        ARE NEVER ACTIVATED — which is what makes "this take touched only
        these fixtures" a structural fact rather than an intention. The
        expected-active set the activation gate verifies against is
        narrowed to match, or the gate would refuse forever over virtuals
        this take deliberately held back.

        A scope that intersects to NOTHING raises before the host starts:
        an activation with no virtual to bring up would sail through the
        freshness gate vacuously and hand back a dark room reported as a
        good take — the exact class `_restrict_to_genuinely_driven` already
        refuses to fall into. `None` (every ordinary caller) is
        byte-identical to before this parameter existed."""
        light_ownership.require_grant(grant, light_ownership.SPECTRA,
                                      detail="live stack activate")
        if self.active:
            raise RuntimeError("live stack already active")
        device_output.halt(False)     # a stand-down left the output held

        host = FxHost(config_dir, live_grant=grant)
        self.assembling = True    # cleared at the end, or by deactivate()
        self.host = host          # set before start() so a failed start still
        expected = scoped_expected_active(
            _restrict_to_genuinely_driven(
                _config_expected_active_ids(host.config)),
            scope)
        self.scope = set(scope) if scope is not None else None
        self.expected_active_ids = expected
        await host.start(blackout=quiet,   # deactivates through us
                         only_active=(set(scope) if scope is not None
                                      else None))
        #: WHICH VIRTUALS CAME UP BLACK — for the take's own record. A quiet
        #: take that silently blacked nothing out (a config with no stored
        #: effects at all) is a fact worth being able to read afterwards.
        self.blacked_out = list(getattr(host.virtuals, "blacked_out", []))
        #: WHICH VIRTUALS A SCOPED TAKE HELD BACK — empty unless `scope` was
        #: given. Reported, never inferred from an absence.
        self.held_back = list(getattr(host.virtuals, "held_back", []))
        self.freshness.attach(host)
        # His per-device timing equalization: install the stored offsets
        # against the ids this host actually holds, so the anchoring
        # minimum is taken over the REAL room (see
        # spectra/services/device_settings.py). Never fatal — a stack that
        # came up must not be refused over a settings file.
        try:
            from spectra.services import device_settings
            device_settings.push_offsets([d.id for d in host.devices.values()])
        except Exception:
            logger.exception("live stack: per-device timing offsets not applied")
        # The room's background fade length (fx/background_fade.py) — pushed,
        # never pulled; push_background_fade never raises.
        from spectra.services import room_controls
        room_controls.push_background_fade()

        # A device that answered ONCE is re-findable forever after: stamp
        # every hardware id the drivers just learned into the config, so the
        # restart where its address has already changed still has an
        # identity to look it up by (spectra/services/device_relocation.py).
        # Never fatal — a stack that came up must not be refused over a
        # config write.
        try:
            from spectra.services import device_relocation
            device_relocation.learn_from_live(host)
        except Exception:
            logger.exception("live stack: device identities not persisted")

        if open_audio:
            self.hub = AudioIngestHub()
            self._install_hub_melbank(host)
            factory = audio_source_factory or (
                lambda hub: LiveDeviceSource(hub))
            self.audio_source = factory(self.hub)
            self.audio_source.open(allow_device=True)
            self._pump_task = asyncio.create_task(
                self._pump_audio(), name="spectra-audio-pump")
        logger.warning("SPECTRA live stack ACTIVE: %d devices, %d virtuals, "
                       "audio=%s", len(list(host.devices.values())),
                       len(list(host.virtuals.values())),
                       "open" if open_audio else "off")
        self.assembling = False

    async def deactivate(self, *, hold_last_frame: bool = False) -> None:
        """Tear the stack down in reverse — audio first (stop feeding), then
        the host (joins render threads, deactivates devices: the Hue driver
        releases its DTLS session, DDP senders stop). Safe on partial
        assembly; idempotent.

        `hold_last_frame` is for a planned restart while house lighting drives
        the room (spectra/app.py's shutdown, house_restart.py) and for a
        stand-down (stand_down.py): the WLEDs are not told to let go, so they
        keep their last frame for their own realtime timeout instead of
        blinking to their underlying preset (fx/VENDOR.md #45). A release, a
        rollback and every other caller keep the default."""
        if self._pump_task is not None:
            self._pump_task.cancel()
            try:
                await self._pump_task
            except asyncio.CancelledError:
                pass
            self._pump_task = None
        if self.audio_source is not None:
            try:
                self.audio_source.close()
            except Exception:
                logger.exception("live stack: audio source close failed")
            self.audio_source = None
        self._uninstall_hub_melbank()
        self.hub = None
        self.audio_paused = False
        self.audio_paused_since = None
        self.audio_pause_reason = None
        self.audio_resume_error = None
        self.freshness.detach()
        self.freshness.marks.clear()
        self.freshness.activations.clear()
        self._unstamped_since.clear()
        if self.host is not None:
            host, self.host = self.host, None
            if hold_last_frame:
                await host.shutdown(release_realtime=False)
            else:
                await host.shutdown()
        self.expected_active_ids = set()
        self.scope = None
        self.held_back = []
        self.assembling = False
        # Nothing is rendering any more; a stale delay map must not survive
        # into whatever comes up next (a re-activation re-pushes above).
        from fx import device_timing
        device_timing.clear()
        logger.warning("SPECTRA live stack deactivated — dark")

    # ── verification (the same signal the liveness endpoint serves) ─────────

    def active_virtual_ids(self) -> list[str]:
        if self.host is None:
            return []
        return [v.id for v in self.host.virtuals.values() if v.active]

    #: THE "NEVER STAMPED" GRACE (2026-12-25 watchdog kill, report §8 item
    #: 3 — data/spectra-watchdog-1225/report.md). `ages.get(vid,
    #: float("inf"))` gave a virtual that has not stamped SINCE THE STACK
    #: CAME UP zero grace and no name, and `fx.virtuals.Virtual.activate()`
    #: marks `_active` True BEFORE its render thread exists (and before
    #: `activate_segments` has registered a single device), so EVERY
    #: activation opens a window in which a perfectly healthy virtual reads
    #: infinitely stale. "Stamped and then stopped" and "never stamped" are
    #: different faults: the first keeps STALE_AFTER_S exactly, the second
    #: gets this bounded window — measured from the activation fx itself
    #: reported (FrameFreshness.activations), falling back to the first
    #: moment the diagnosis saw the virtual active-and-unstamped when there
    #: is no such event — plus a loud, NAMED log. Measuring from the
    #: activation is what keeps sampling from re-arming it: a virtual that
    #: never draws trips a FIXED time after it came up however often the
    #: predicate is read. Deliberately well inside frame_watchdog.TICK_S so
    #: a plane that never stamps at all is still fatal within the unit's
    #: own WatchdogSec budget — this is a grace window, never a longer
    #: leash (the report's "explicitly not recommended": raising
    #: WatchdogSec or STALE_AFTER_S).
    NEVER_STAMPED_GRACE_S: float = 10.0

    @staticmethod
    def virtual_stall_reason(virtual) -> str:
        """WHY this virtual is not stamping, read off the live object.

        The 2026-12-25 kill needed an 827 MB core dump because the trip log
        named nothing; this is the sentence that replaces it. Every branch
        is one of the shapes `fx/virtuals.py`'s render gate can refuse on
        (`_active_effect` absent, the effect deactivated under it, the
        virtual paused, the thread gone) — a `.active` virtual with no
        rendering effect is a defect in its own right (report §8 item 4),
        and this is what makes it SAYABLE. Never raises: a diagnosis that
        throws is worse than a vague one."""
        try:
            if virtual is None:
                return ("missing from the live host — the stack no longer "
                        "holds this virtual at all")
            effect = getattr(virtual, "active_effect", None)
            thread = getattr(virtual, "_thread", None)
            if effect is None:
                return ("active with no effect instance — the render loop's "
                        "gate never assembles, so no frame and no "
                        "VirtualUpdateEvent is ever fired (fx/virtuals.py "
                        "thread_function)")
            if getattr(effect, "is_active", True) is False:
                return (f"active but holds a DEACTIVATED effect "
                        f"'{getattr(effect, 'type', '?')}' — the render gate "
                        f"refuses it, so nothing is flushed")
            if getattr(virtual, "_paused", False):
                return ("active but PAUSED — the loop renders and then "
                        "withholds the flush and the stamp "
                        "(fx.virtuals.Virtuals.pause_all)")
            if thread is not None and not thread.is_alive():
                return ("active but its render thread is GONE — nothing is "
                        "pacing this virtual any more")
            if thread is None:
                return ("active but no render thread was ever started on it")
            return ("render thread is alive but stopped flushing frames — "
                    "a wedged flush or a device layer that never returns")
        except Exception as exc:                          # noqa: BLE001
            return f"stall reason unreadable ({type(exc).__name__}: {exc})"

    def _stale_virtuals(self, stale_after_s: float,
                        grace_s: float) -> tuple[list[StaleVirtual],
                                                 list[StaleVirtual], int]:
        """(fatally stale, within-grace never-stamped, active count).

        ONE place decides what "stale" means, so the systemd dead-man
        (`fresh()`), the liveness endpoint and the trip log can never drift
        apart — the 2026-12-25 report's §8 item 2."""
        active = self.active_virtual_ids()
        if not active:
            self._unstamped_since.clear()
            return [], [], 0
        ages = self.freshness.ages()
        now = self.freshness.now()
        virtuals = getattr(self.host, "virtuals", None)
        fatal: list[StaleVirtual] = []
        warming: list[StaleVirtual] = []
        for vid in active:
            age = ages.get(vid)
            if age is not None and age <= stale_after_s:
                self._unstamped_since.pop(vid, None)
                continue
            virtual = virtuals.get(vid) if virtuals is not None else None
            reason = self.virtual_stall_reason(virtual)
            if age is not None:
                # STAMPED AND THEN STOPPED: today's limit, unchanged.
                self._unstamped_since.pop(vid, None)
                fatal.append(StaleVirtual(vid, age, False, None, reason))
                continue
            # NEVER STAMPED SINCE IT CAME UP: a bounded window instead of
            # float("inf"). The window runs from the ACTIVATION fx itself
            # reported (freshness.activations, fed by VIRTUAL_PAUSE) when
            # there is one, so a virtual that is genuinely dead still trips
            # a fixed time after it came up however often it is sampled;
            # otherwise from the first moment this diagnosis saw it, which
            # is the best clock available for a virtual that was already
            # active when the stack came up.
            activated_at = self.freshness.activations.get(vid)
            if activated_at is None:
                # No activation stamp: it was already active when this stack
                # came up (or fx fired no event), so the best clock there is
                # is the first moment WE saw it unstamped.
                since = self._unstamped_since.setdefault(vid, now)
            else:
                # fx told us when it came up. Read it STRAIGHT, never through
                # `_unstamped_since` — a setdefault would pin the window to a
                # PREVIOUS activation's time and make the next re-activation
                # fatal on its very first sample, which is the whole fault
                # this grace exists to fix.
                since = activated_at
                self._unstamped_since[vid] = activated_at
            waited = max(0.0, now - since)
            entry = StaleVirtual(vid, None, True, waited, reason)
            # `>=`, so grace_s=0.0 means NO grace at all — master's exact
            # behaviour, which is what the naming tests and any caller that
            # wants the strict predicate ask for.
            (fatal if waited >= grace_s else warming).append(entry)
        # A virtual that stopped being active owes us no stamp.
        for vid in list(self._unstamped_since):
            if vid not in active:
                self._unstamped_since.pop(vid, None)
        return fatal, warming, len(active)

    def render_stall(self, stale_after_s: float = STALE_AFTER_S,
                     grace_s: Optional[float] = None) -> Optional[dict]:
        """THE DEAD-MAN'S OWN VIEW, named — or None when the render plane is
        healthy (which includes a stack that is down, and a stack with no
        active virtuals: nothing claims to be driving lights).

        This is what `frame_watchdog` logs, records and withholds pings
        over, and what `GET /api/liveness` carries as `render_stall`. The
        one shape, from the one computation."""
        if self.host is None:
            return None
        grace = (self.NEVER_STAMPED_GRACE_S if grace_s is None
                 else grace_s)
        fatal, warming, active_count = self._stale_virtuals(stale_after_s,
                                                            grace)
        if not fatal:
            return None
        return {
            "active_count": active_count,
            "stale_after_s": stale_after_s,
            "never_stamped_grace_s": grace,
            "stale": [sv.as_json() for sv in sorted(
                fatal, key=lambda s: s.virtual_id)],
            "warming": [sv.as_json() for sv in sorted(
                warming, key=lambda s: s.virtual_id)],
        }

    def render_warming(self, stale_after_s: float = STALE_AFTER_S,
                       grace_s: Optional[float] = None) -> list[dict]:
        """Active virtuals that have never stamped and are STILL INSIDE the
        grace window — healthy-for-now, and worth seeing, because an
        activation that never finishes shows up here first."""
        if self.host is None:
            return []
        grace = (self.NEVER_STAMPED_GRACE_S if grace_s is None
                 else grace_s)
        _, warming, _ = self._stale_virtuals(stale_after_s, grace)
        return [sv.as_json() for sv in sorted(warming,
                                              key=lambda s: s.virtual_id)]

    @staticmethod
    def describe_stall(stall: Optional[dict]) -> str:
        """One line naming every stale virtual, its age and the active count
        — the sentence the 2026-12-25 CRITICAL log did not have."""
        if not stall:
            return "render plane healthy"
        parts = []
        for entry in stall["stale"]:
            if entry["never_stamped"]:
                # "since the VIRTUAL came up", not since the stack did
                # (HOUS-372-15's wording correction): FrameFreshness now
                # drops a mark on VIRTUAL_PAUSE, so this case is a virtual
                # that has not drawn since ITS OWN re-activation — which on
                # a stack that has been up for hours is a very different
                # claim from the one this line used to make.
                age = (f"never stamped since the virtual came up, unstamped "
                       f"for {entry['unstamped_for_s']}s")
            else:
                age = f"last flush {entry['age_s']}s ago"
            parts.append(f"{entry['virtual_id']} ({age}; {entry['reason']})")
        warming = ", ".join(e["virtual_id"] for e in stall.get("warming", []))
        tail = (f"; still inside the start-up grace: {warming}"
                if warming else "")
        return (f"{stall['active_count']} active virtual(s), "
                f"{len(stall['stale'])} stale: " + "; ".join(parts) + tail)

    def liveness_stall_virtual_ids(self) -> set[str]:
        """THE ONE-DIRECTIONAL RECONCILIATION (report §8 item 2). Every
        virtual id that makes `GET /api/liveness` answer unhealthy for a
        render-plane reason: the active-and-unfresh set the endpoint's own
        `healthy` bit is built from. The invariant it exists to pin is that
        anything the DEAD-MAN treats as fatal is in here — the endpoint may
        be stricter than the dead-man (it also reports `activation_gaps`,
        the config-declared virtuals that never came up, which a restart
        does not reliably fix and which must never restart-loop the
        service), but it may NEVER be laxer."""
        return {vid for vid, row in self.liveness().items()
                if row["active"] and not row["fresh"]}

    def fresh(self, stale_after_s: float = STALE_AFTER_S) -> bool:
        """Every ACTIVE virtual flushed a frame within stale_after_s, with a
        bounded start-up grace for one that has NEVER stamped (see
        NEVER_STAMPED_GRACE_S). Vacuously true with no active virtuals
        (nothing claims to be driving lights). `render_stall()` is the same
        answer with the names attached."""
        return self.render_stall(stale_after_s) is None

    async def wait_fresh(self, timeout_s: float = 10.0,
                         stale_after_s: float = STALE_AFTER_S) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            active = self.active_virtual_ids()
            ages = self.freshness.ages()
            if all(vid in ages and ages[vid] <= stale_after_s
                   for vid in active):
                return True
            await asyncio.sleep(0.05)
        return False

    def activation_gaps(self, stale_after_s: float = STALE_AFTER_S) -> dict[str, str]:
        """Every config-declared virtual (expected_active_ids) that is NOT
        actually up: missing from the live host, not marked active, or not
        flushing fresh frames. Empty means the config's declared set was
        fully realized. This is the check fresh()/wait_fresh() cannot make:
        a virtual absent from active_virtual_ids() is silently EXCLUDED
        from those (vacuously true) — exactly how the crystal darkfault's
        partial activation went unnoticed. A non-empty return is a LOUD
        failure for the caller to raise, never a success.

        THE DELIBERATE DIFFERENCE FROM `fresh()`/`render_stall()`, stated
        (2026-12-25 watchdog kill, report §8 item 2 — the two predicates
        read two different sets and nothing said so):

          * this reads `expected_active_ids` — WHAT THE CONFIG WANTED at
            activation time. A declared virtual that never came up is a gap
            HERE and is NOT a dead-man trip: a restart does not reliably
            raise a light that would not rise, and restart-looping the
            service over one dark fixture is worse than the gap.
          * `fresh()` reads `active_virtual_ids()` — WHAT CLAIMS TO BE
            DRIVING LIGHTS NOW. A virtual that became active after
            activation (a scene or house write landing on a device virtual,
            or fx's own write repair) is in that set and not in this one.

        The difference is one-directional ON PURPOSE and the invariant is
        pinned by `liveness_stall_virtual_ids()`: the endpoint may be
        STRICTER than the systemd dead-man, never laxer. Anything the
        dead-man would kill the process over also makes `GET /api/liveness`
        answer 503, and the endpoint now carries the dead-man's own named
        view as `render_stall`."""
        if self.host is None:
            return {vid: "live stack not active"
                   for vid in self.expected_active_ids}
        ages = self.freshness.ages()
        gaps: dict[str, str] = {}
        for vid in self.expected_active_ids:
            virtual = self.host.virtuals.get(vid)
            if virtual is None:
                gaps[vid] = ("missing from the live host — device, segment, "
                             "or effect restore failed silently at config load")
                continue
            if not virtual.active:
                # Say WHY, from what fx itself recorded at config load
                # (fx/virtuals.py's restore audit, VENDOR.md #29), rather
                # than guessing "restore failed" — the load-order eviction
                # this reason used to misdescribe is a restore that
                # SUCCEEDED and was undone afterwards by a virtual further
                # down the config.
                recorded = getattr(
                    self.host.virtuals, "restore_failures", {}
                ).get(vid)
                if recorded:
                    gaps[vid] = f"not active — {recorded}"
                elif virtual.active_effect is None:
                    gaps[vid] = "not active — no effect instance on the virtual"
                else:
                    gaps[vid] = (
                        f"not active — holds effect "
                        f"'{virtual.active_effect.type}' but runs no render "
                        f"thread, so writes to it land on nothing"
                    )
                continue
            age = ages.get(vid)
            if age is None or age > stale_after_s:
                gaps[vid] = f"not flushing frames (last_flush_age_s={age})"
        return gaps

    def describe_gaps(self, gaps: Optional[dict[str, str]] = None,
                      device_gaps: Optional[dict[str, str]] = None) -> str:
        """Named, human-readable detail for a failed verification — every
        light that could not rise, not just a bare bool. Built for the
        fresh-handover 'nameless refusal' fix (the resume path already
        named gaps via activation_gaps()/CRITICAL logging + the liveness
        endpoint; verify_active() had none of that — this is the shared
        formatter both paths can use). Defaults to the live instance's own
        current activation_gaps() when not given explicitly."""
        gaps = self.activation_gaps() if gaps is None else gaps
        device_gaps = device_gaps or {}
        parts = []
        if gaps:
            named = "; ".join(f"{vid}: {reason}"
                              for vid, reason in sorted(gaps.items()))
            parts.append(f"{len(gaps)} virtual(s) never came up ({named})")
        if device_gaps:
            named = "; ".join(f"{did}: {reason}"
                              for did, reason in sorted(device_gaps.items()))
            parts.append(f"{len(device_gaps)} device(s) unconfirmed ({named})")
        if not parts:
            parts.append("one or more active virtuals stopped flushing frames")
        return "; ".join(parts)

    async def wait_fully_active(self, timeout_s: float = 10.0,
                                stale_after_s: float = STALE_AFTER_S) -> dict[str, str]:
        """Poll until every config-declared virtual is active and fresh AND
        every already-active virtual stays fresh, or the timeout elapses.
        Returns the FINAL gap set — empty means fully realized, matching
        wait_fresh()'s bool contract but naming exactly what's still dark
        instead of silently excluding it."""
        deadline = time.monotonic() + timeout_s
        while True:
            gaps = self.activation_gaps(stale_after_s)
            if not gaps and self.fresh(stale_after_s):
                return {}
            if time.monotonic() >= deadline:
                if not gaps:
                    gaps = {"*": "one or more active virtuals stopped "
                                 "flushing frames"}
                return gaps
            await asyncio.sleep(0.05)

    def hue_stream_refusals(self) -> dict[str, str]:
        """Hue areas whose entertainment session is NOT started because the
        area holds a bulb off fx/hue_scope's allow-list (or one the bridge
        would not identify) — `{device_id: the sentence}`. Starting a
        session switches on every bulb in the area, so such an area is not
        streamed at all (fx/devices/hue.py, SpotFX deviation #52). A pure
        read of each device's own flag; empty when nothing is refused or
        the stack is down."""
        if self.host is None:
            return {}
        out: dict[str, str] = {}
        devices = self.host.devices
        for did in list(devices):            # the real registry has no .items()
            reason = getattr(devices.get(did), "scope_refusal", None)
            if isinstance(reason, str) and reason:
                out[str(did)] = reason
        return out

    def streaming_device_ids(self,
                             stale_after_s: float = STALE_AFTER_S) -> set[str]:
        """Every real (non-gap) device SPECTRA is PUSHING FRAMES AT RIGHT
        NOW — the devices backing a virtual that is `active` and whose last
        displayed frame is fresher than `stale_after_s`.

        Deliberately NOT expected_device_ids(): that set answers "what the
        config declared", and a device behind a virtual that never came up
        is activation_gaps()' business, already named there. This one is
        the precise precondition for the claim "we are writing light into
        this fixture" — which is the only claim that makes a dark fixture a
        FAULT rather than merely an off light. A virtual whose device layer
        went quiet stops appearing here on its own, so the two detections
        can never both name the same silence."""
        if self.host is None:
            return set()
        ages = self.freshness.ages()
        device_ids: set[str] = set()
        for virtual in self.host.virtuals.values():
            if not virtual.active:
                continue
            age = ages.get(virtual.id)
            if age is None or age > stale_after_s:
                continue
            for seg in getattr(virtual, "_segments", None) or []:
                device_id = seg[0]
                if device_id.startswith("gap-"):
                    continue
                device = self.host.devices.get(device_id)
                if device is None or not device.is_active():
                    # An inactive device is not being written to at all —
                    # update_pixels() refuses and says so.
                    continue
                if device_output.is_withheld(device_id):
                    # WITHHELD (house lighting: lent to Hyperion, or
                    # switched off) — no frame leaves for it, so a dark
                    # reading there is the point, not a fault.
                    continue
                device_ids.add(device_id)
        return device_ids

    def expected_device_ids(self) -> set[str]:
        """Every real (non-gap) device id backing an expected-active virtual
        — the set device_gaps() verifies and the activation report counts
        (spectra/services/activation_report.py). Empty when the stack is
        down."""
        if self.host is None:
            return set()
        device_ids: set[str] = set()
        for vid in self.expected_active_ids:
            virtual = self.host.virtuals.get(vid)
            if virtual is None:
                continue
            for seg in getattr(virtual, "_segments", None) or []:
                device_id = seg[0]
                if not device_id.startswith("gap-"):
                    device_ids.add(device_id)
        return device_ids

    async def read_emission(self, device_id: str,
                            timeout_s: float = DEVICE_VERIFY_TIMEOUT_S,
                            *, read_state: bool = True,
                            http_timeout_s: Optional[float] = None,
                            ) -> "EmissionRead":
        """ONE read of what one fixture is ACTUALLY DOING — the single
        definition of that fact for every caller in this codebase. Two
        different questions are asked of it and they are deliberately
        different judgements over the SAME read, never two reads:

          * probe_device_live() below — the ACTIVATION gate's question, "is
            our stream reaching it": unreachable, or live=false, is a gap.
          * spectra/services/dark_fixture_watch.py — the running room's
            question, "is the fixture we are streaming to actually emitting
            light": unreachable, live=false, on=false, or bri=0 is a fault.
            A fixture answering `live: true` while `on: false` is dark and
            was invisible to every surface until that module existed (his
            2026-08-15 report: tv-backlight `on=false` while SPECTRA
            streamed to it at ~54 fps, and nothing said so).

        WLED splits the two facts across two endpoints — `live` (and `lip`)
        live under `json/info` only, `on`/`bri` under `json/state` only
        (fx/VENDOR.md #8, verified against real devices) — so a fixture that
        answers is asked both. `read_state=False` asks only `json/info`:
        the activation gate does not need the second fact and must not add
        HTTP load to a fixture during its own come-up ramp, which is a
        poll-until-live loop on a device class whose failure mode is being
        overwhelmed.

        `http_timeout_s` is the per-REQUEST budget handed to the transport
        (see _read_wled_blocking); `timeout_s` only bounds the whole read
        from outside and never decides reachability by itself. The default
        None keeps the transport's own 0.5 s, so probe_device_live's timing
        is byte-identical to before this read was shared.

        OFF THE EVENT LOOP, on purpose. `fx.utils.WLED`'s methods are
        `async def` wrappers around BLOCKING `requests` calls — they never
        await, so awaiting one parks the whole SPECTRA event loop for the
        request's own timeout, and a dead fixture costs that timeout on
        every read. This process's loop drives the bridge poll, the trigger
        tick and every WS broadcast; a sweep over a room of unreachable
        fixtures would stall all three (the same lesson AGENTS.md records
        for trigger_store's ~126 ms writes, one layer down). See
        fx/devices/wled.py::read_info's own docstring for the same
        reasoning about the identity probe."""
        device = self.host.devices.get(device_id) if self.host else None
        if device is None or getattr(device, "wled", None) is None:
            # Nothing to ask: no host, no such device, or a driver that
            # never got far enough to hold a client. No opinion is not the
            # same as a clean bill of health — see EmissionRead.checkable.
            return EmissionRead(device_id=device_id, checkable=False)
        loop = asyncio.get_running_loop()
        try:
            info, state, error = await asyncio.wait_for(
                loop.run_in_executor(
                    None, _read_wled_blocking, device.wled, read_state,
                    http_timeout_s),
                timeout_s)
        except Exception as exc:                      # incl. TimeoutError
            return EmissionRead(device_id=device_id, checkable=True,
                                reachable=False, error=repr(exc))
        if error is not None:
            return EmissionRead(device_id=device_id, checkable=True,
                                reachable=False, error=error)
        state = state or {}
        brightness = state.get("bri")
        return EmissionRead(
            device_id=device_id, checkable=True, reachable=True,
            live=bool(info.get("live")),
            source_ip=info.get("lip") or None,
            on=state.get("on") if "on" in state else None,
            brightness=int(brightness) if isinstance(brightness, (int, float))
            else None,
            state_read=bool(state),
        )

    async def probe_device_live(self, device_id: str,
                                timeout_s: float = DEVICE_VERIFY_TIMEOUT_S,
                                ) -> Optional[str]:
        """The reason this device cannot be confirmed RECEIVING our stream,
        or None when it can (or when there is nothing to confirm: a non-WLED
        device, or a WLED whose driver never got far enough to have a
        client). The single definition of "confirmed live" device_gaps()
        polls and the activation report's recheck re-asks later — never two.

        Judgement UNCHANGED since it was written: unreachable, or
        `live=false`. A fixture that takes our stream and shows nothing (off
        at its own firmware, brightness zero) is NOT an activation gap — it
        came up exactly as asked — it is a running-room fault, and naming it
        is spectra/services/dark_fixture_watch.py's job on its own cadence.
        Only the READ is now shared (read_emission above)."""
        if self.host is None:
            return None
        device = self.host.devices.get(device_id)
        if device is None:
            return None  # devices.create_from_config already warned
        if getattr(device, "type", None) != "wled" \
                or getattr(device, "wled", None) is None:
            return None  # not a WLED device, or not yet initialized
        read = await self.read_emission(device_id, timeout_s,
                                        read_state=False)
        if not read.checkable:
            return None
        if not read.reachable:
            return f"could not confirm live state: {read.error}"
        if not read.live:
            return ("device reports live=false — not "
                    "receiving realtime data")
        return None

    async def probe_devices(self, device_ids, timeout_s: float = DEVICE_VERIFY_TIMEOUT_S,
                            ) -> dict[str, str]:
        """One pass over `device_ids` with probe_device_live(): every device
        that could NOT be confirmed, by reason. No polling — device_gaps()
        is the poll-until-deadline wrapper."""
        results = await asyncio.gather(
            *(self.probe_device_live(d, timeout_s) for d in device_ids))
        return {device_id: reason
                for device_id, reason in zip(device_ids, results)
                if reason is not None}

    async def device_gaps(self, timeout_s: float = DEVICE_VERIFY_TIMEOUT_S,
                          deadline_s: float = DEVICE_LIVE_DEADLINE_S,
                          poll_interval_s: float = DEVICE_POLL_INTERVAL_S,
                          ) -> dict[str, str]:
        """Device-level verification one layer deeper than our own frame
        stamps (report gate e3, folded in as first-class alongside the
        reconciler by owner order): frame freshness only proves OUR render
        loop pushed a frame, not that the physical device received it. For
        every real (non-dummy, non-gap) device backing an expected-active
        virtual, if it's WLED, read its OWN json/info and require
        live=true (WLED reports the realtime "live" flag only under
        json/info — json/state carries on/bri/seg but never "live").

        A real take-back's WLEDs rise SLOWLY and in VARYING ORDER (measured
        live: first live flags 6.2-6.4s after activation, different subsets
        first on different attempts, some past a 3s snapshot's window
        entirely) — so this POLLS each still-dark device on its own
        `timeout_s`-bounded read until it reports live=true or the shared
        `deadline_s` elapses, mirroring wait_fully_active()'s poll-until-
        deadline shape. Only a device STILL dark at the deadline becomes a
        gap. A device that never answers (unreachable) keeps being retried
        like any other unconfirmed device and, if still unreachable at the
        deadline, is named with the same could-not-confirm reason it always
        had — verified, never assumed. The per-device read itself is
        probe_device_live()."""
        if self.host is None:
            return {}
        # A WITHHELD device (house lighting: lent to Hyperion, or switched
        # off) is deliberately sent nothing, so `live=false` there is the
        # point — never an activation gap.
        device_ids = {d for d in self.expected_device_ids()
                      if not device_output.is_withheld(d)}
        if not device_ids:
            return {}

        pending = sorted(device_ids)
        gaps: dict[str, str] = {}
        deadline = time.monotonic() + deadline_s
        while True:
            gaps = await self.probe_devices(pending, timeout_s)
            pending = sorted(gaps)
            if not pending or time.monotonic() >= deadline:
                return gaps
            await asyncio.sleep(poll_interval_s)

    def liveness(self, stale_after_s: float = STALE_AFTER_S) -> dict:
        """Per-virtual frame-flush freshness for the liveness endpoint."""
        if self.host is None:
            return {}
        ages = self.freshness.ages()
        out = {}
        for virtual in self.host.virtuals.values():
            age = ages.get(virtual.id)
            active = bool(virtual.active)
            fresh = age is not None and age <= stale_after_s
            row = {
                "active": active,
                "last_flush_age_s": round(age, 3) if age is not None else None,
                "fresh": fresh,
                # Additive (2026-12-25): "never stamped since the virtual
                # came up" and "stamped and then stopped" are DIFFERENT faults
                # and the endpoint used to show one number for both. `fresh`
                # itself is unchanged and deliberately keeps NO grace — the
                # endpoint may be stricter than the systemd dead-man, never
                # laxer (see liveness_stall_virtual_ids).
                "never_stamped": age is None,
            }
            if active and not fresh:
                row["reason"] = self.virtual_stall_reason(virtual)
            out[virtual.id] = row
        return out

    # ── audio pause (house lighting phase 3) ────────────────────────────────

    def audio_listeners(self) -> list[str]:
        """Every hub consumer other than the show's own melbank — someone
        (an A/V-sync measurement) listening to the room right now."""
        if self.hub is None:
            return []
        try:
            names = list(self.hub.stats().get("consumers", {}))
        except Exception:                                # noqa: BLE001
            return []
        return [n for n in names if n != MELBANK_SUBSCRIPTION]

    async def pause_audio(self, reason: str) -> bool:
        """Close the capture stream and stop the pump. The hub, the melbank
        and its subscription stay. Returns True when it paused now. The
        effects keep whatever their audio filters held — after minutes of
        silence that is the silence state, so the picture does not change
        (spectra/services/house_energy.py says why that is the gate)."""
        if self.audio_source is None or self.audio_paused:
            return False
        if self._pump_task is not None:
            self._pump_task.cancel()
            try:
                await self._pump_task
            except asyncio.CancelledError:
                pass
            except Exception:                            # noqa: BLE001
                logger.exception("live stack: audio pump ended badly")
            self._pump_task = None
        try:
            self.audio_source.close()
        except Exception:
            logger.exception("live stack: audio source close failed (pausing)")
        self.audio_paused = True
        self.audio_paused_since = time.monotonic()
        self.audio_pause_reason = reason
        self.audio_resume_error = None
        logger.warning("SPECTRA audio PAUSED — %s", reason)
        return True

    async def resume_audio(self, reason: str) -> bool:
        """Reopen the capture stream and restart the pump. Anything still
        queued from before the pause is dropped (stale audio must never be
        analysed as now). Returns True when listening again; a device that
        will not reopen is logged, recorded in `audio_resume_error`, and the
        stack stays paused so the next call retries."""
        if not self.audio_paused or self.audio_source is None:
            return False
        try:
            self.audio_source.open(allow_device=True)
        except Exception as exc:                         # noqa: BLE001
            self.audio_resume_error = f"{type(exc).__name__}: {exc}"
            logger.error("SPECTRA audio could NOT resume (%s) — %s; retrying",
                         reason, self.audio_resume_error)
            return False
        if self._melbank_sub is not None:
            self._melbank_sub.drain()
        self._pump_task = asyncio.create_task(
            self._pump_audio(), name="spectra-audio-pump")
        paused_for = (time.monotonic() - self.audio_paused_since
                      if self.audio_paused_since is not None else None)
        self.audio_paused = False
        self.audio_paused_since = None
        self.audio_pause_reason = None
        self.audio_resume_error = None
        logger.warning("SPECTRA audio RESUMED — %s%s", reason,
                       f" (paused {paused_for:.0f}s)" if paused_for is not None else "")
        return True

    def audio_status(self) -> dict:
        if self.audio_source is None:
            return {"state": "off", "listeners": []}
        out = {"state": "paused" if self.audio_paused else "listening",
               "listeners": self.audio_listeners()}
        if self.audio_paused:
            out["reason"] = self.audio_pause_reason
            if self.audio_paused_since is not None:
                out["paused_for_s"] = round(time.monotonic() - self.audio_paused_since, 1)
            if self.audio_resume_error:
                out["resume_error"] = self.audio_resume_error
        return out

    # ── audio internals ─────────────────────────────────────────────────────

    def _install_hub_melbank(self, host: FxHost) -> None:
        """Install the hub-fed melbank as the host's audio source AND rebind
        the module class AudioReactiveEffect.activate identity-checks
        (fx/effects/audio.py:1572), so effect activation adopts the hub
        source instead of constructing the hardware-enumerating one — the
        same mechanism headless.silence_audio() uses."""
        from fx.effects import audio as fx_audio
        self._prev_audio_cls = fx_audio.AudioAnalysisSource
        fx_audio.AudioAnalysisSource = HubMelbankSource
        self.melbank = HubMelbankSource(host)
        self._melbank_sub = self.hub.subscribe(MELBANK_SUBSCRIPTION)
        host.audio = self.melbank

    def _uninstall_hub_melbank(self) -> None:
        if self._prev_audio_cls is not None:
            from fx.effects import audio as fx_audio
            fx_audio.AudioAnalysisSource = self._prev_audio_cls
            self._prev_audio_cls = None
        if self._melbank_sub is not None and self.hub is not None:
            self.hub.unsubscribe(self._melbank_sub)
        self._melbank_sub = None
        self.melbank = None

    async def _pump_audio(self) -> None:
        """Drain the melbank's hub subscription on the loop — the single
        ingest() caller the HubMelbankSource contract requires."""
        while True:
            for _ts, block in self._melbank_sub.drain():
                self.melbank.ingest(block)
            await asyncio.sleep(AUDIO_PUMP_SLEEP_S)


#: Module-level alias of LiveLights.NEVER_STAMPED_GRACE_S (the class
#: carries the one definition and the reasoning), so callers can import
#: it beside STALE_AFTER_S.
NEVER_STAMPED_GRACE_S = LiveLights.NEVER_STAMPED_GRACE_S

live = LiveLights()
