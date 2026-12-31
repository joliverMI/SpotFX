"""RemoteEngine: EnginePort over another engine's socket.

Disco Lights uses it while its ownership record names `engine`. That engine
gives the lights to one base show at a time (game over music over house),
so this side is the music show's program:

  * while a song plays on one of the house's own players it offers `music`
    under a short lease and renews it, on the one connection it also writes
    on. When the song stops it stops renewing, the offer lapses and the
    house show takes the lights; from the moment it stops renewing it
    sends no write.
  * a second connection watches the turn. Each time the music show's turn
    starts, the whole of what the music program last told the lights goes
    out again (show_state.ShowState), because the engine starts every turn
    from nothing the last holder left.
  * a base write made outside the turn, or while the engine does not
    answer, is not shown: it is kept in that state and answered
    `not-your-turn` or `not-ready`, never dropped. The direct face returns
    as it does for an engine on paper, so the music program keeps its own
    model moving. A flash and a planned write are answered so too, but are
    not kept: the engine keeps a flash only for its moment, and a planned
    write only within the turn it was sent in.
  * a planned write sent in the turn joins that state at its moment. One
    still waiting when this side hears that the turn is over, or that a
    new one has started, is let go, as the engine lets it go.
  * just before the state goes out at a turn start, the room's standing
    settings put what they want into it (`standing`: the display mode's
    dark_lock and Light background, dark_light.turn_start_writes), as
    today's engine has the display mode applied again when music takes
    the room. So a mode chosen before the switch, or before this process
    started, shows from the turn's first frame.
  * the direct face writes the line and returns without waiting for the
    engine's answer, so a burst of music writes leaves in the order and at
    the moment it was made, as it does in this process. An answer that
    refuses is counted, logged and shown in `facts()`. The reply face
    (`set_effects()` and the rest) waits for the answer and returns it.
  * MoveSettings and TellValues leave with the room's brightness dimmer
    already applied, each value once (dimmer.final).
  * a third connection reads the engine's status, light groups and
    catalogue every second or so and serves the reads that cannot await
    from those copies.
  * the looks go on a fourth, opened when there are looks to send, a few
    looks a message. A hundred looks can take the engine longer than a
    read is given: on a connection of their own neither a music write nor
    the status read waits behind them, and a slow answer costs only the
    looks, never the music show's turn.
  * the hold's messages (a preview covering lights with its own pictures)
    go on a fifth, opened when a preview first asks. A draw is answered
    only once its picture left for the lights, up to DRAW_WAIT_S later, so
    neither a music write nor a read waits behind one. While a hold stands
    the engine refuses the music show's writes `not-your-turn`; they are
    kept like any write outside the turn, and go out again when the turn
    starts after the hold.

What stays with Disco Lights: its ownership record (take, release and the
record's reads go to the engine in this process, which is dark while the
record names `engine`), the health read (GetFreshness), which says whether
this process's own stack draws, and today's light settings, which the direct
face writes. The other engine's are read and saved through the reply face
(`get_lights`, `save_light` and the rest), as the Devices page and Sonic's
device commands do while it holds the lights.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import functools
import logging
import time
from typing import Any, AsyncIterator, Callable, Iterable, Optional

from spectra.engine_port import dimmer, link, settings
from spectra.engine_port import messages as m
from spectra.engine_port.link import Link, LinkDown
from spectra.engine_port.show_state import ShowState

logger = logging.getLogger(__name__)

#: The base show this program offers.
SHOW = "music"
#: How long an offer lasts without a renewal: once music stops, the house
#: show has the lights within this long.
LEASE_S = 3.0
RENEW_EVERY_S = 1.0
#: A song that reads stopped for less than this is still playing: a pause
#: counts only after it. A reading that is not known changes nothing.
PAUSE_AFTER_S = 0.5
TICK_S = 0.25
RETRY_S = 1.0
COPIES_EVERY_S = 1.0
CATALOGUE_EVERY_S = 30.0
LOOKS_TIMEOUT_S = 10.0
#: The engine answers a draw once every held light was sent its picture, and
#: refuses it after five seconds. Replies come in order, so every hold
#: message, a renewal too, may wait behind a draw: each is awaited this long.
DRAW_WAIT_S = 5.0
HOLD_TIMEOUT_S = DRAW_WAIT_S + link.REPLY_TIMEOUT_S
#: Looks in one message: each is encoded on the music program's event loop.
LOOKS_A_MESSAGE = 16
REFUSAL_LOG_EVERY_S = 30.0

#: The writes an engine lets through only in the sender's turn. NowPlaying
#: is held to the same rule on this side, so nothing follows a lapsed offer.
BASE_WRITES = (
    m.SetEffects, m.MoveSettings, m.TellValues, m.SetGroupConfig, m.SetGroupActive,
    m.CreateEffect, m.SetOutputState, m.SetLevel, m.Flash, m.ClearOutput,
    m.SetSuspension, m.SetSteadyScale, m.SetPulseMod, m.ClearPulseMods,
    m.SetBackgroundFade, m.SetGainMasks, m.NowPlaying)
_AWAITED = (m.SetEffects, m.MoveSettings, m.TellValues, m.SetGroupConfig)
_IMMEDIATE = (m.SetOutputState, m.SetLevel, m.Flash, m.ClearOutput, m.SetSuspension,
              m.SetSteadyScale, m.SetPulseMod, m.ClearPulseMods, m.SetBackgroundFade)
#: Refusals that mean "not shown, kept": the wish is in the state and goes
#: out when the turn starts.
KEPT_CODES = ("not-your-turn", "not-ready")

NO_TURN = ("not shown: the music show does not have the lights; kept and sent "
           "when its turn starts")
NO_ANSWER = ("not shown: the engine is not answering; kept and sent when the "
             "music show's turn starts")
#: why a flash or a planned write was not shown, by refusal code, and why
#: it is not kept either
NOT_SHOWN = {"not-your-turn": "not shown: the music show does not have the lights",
             "not-ready": "not shown: the engine is not answering"}
FLASH_NOT_KEPT = "a flash is of its moment, so it is not kept"
PLANNED_NOT_KEPT = ("a planned write the engine was not sent is not kept, as the "
                    "engine keeps none past the turn it was sent in")


def _song_plays() -> Optional[bool]:
    """House lighting's own answer to "is music the thing that should have
    the room": a song on a player outside the allowed list, or one Absorb
    plays to a silent house, reads as no song, and the house program's mode
    decides whether music has the lights at all (house_program.py)."""
    from spectra.services import house_program
    return house_program.music_show_wanted()


def _standing_writes(engine: "RemoteEngine") -> list[m.Message]:
    from spectra.services import dark_light
    return dark_light.turn_start_writes(engine)


async def _settings_connect() -> tuple:
    link_settings = settings.load()
    return await link.open_tcp(link_settings.host, link_settings.port)


def _refuse_planned(msg: m.Message) -> None:
    if getattr(msg, "timing", None) is not None:
        raise ValueError("a planned write goes through its reply method")


class RemoteEngine:
    def __init__(self, local: Any, *, connect: Optional[link.Connect] = None,
                 playing: Optional[Callable[[], Optional[bool]]] = None,
                 state: Optional[ShowState] = None,
                 clock: Callable[[], float] = time.monotonic,
                 multiplier: Callable[[], float] = dimmer.room_multiplier,
                 standing: Optional[Callable[["RemoteEngine"],
                                             Iterable[m.Message]]] = None) -> None:
        self._local = local
        self._connect = connect or _settings_connect
        self._playing = playing or _song_plays
        self._standing = standing or _standing_writes
        if state is not None and state.clock is not clock:
            raise ValueError("the show state must read the engine's own clock, "
                             "or its planned writes land at other moments")
        self.state = state if state is not None else ShowState(clock=clock)
        self._clock = clock
        self._multiplier = multiplier
        self._writes = Link(self._connect)
        self._reads = Link(self._connect)
        self._looks = Link(self._connect)
        self._looks_turn: Optional[asyncio.Lock] = None
        self._holds = Link(self._connect)
        self._holds_turn: Optional[asyncio.Lock] = None
        self._task: Optional[asyncio.Task] = None
        self._wake: Optional[asyncio.Event] = None
        # the offer
        self._wanted = False
        self._quiet_since: Optional[float] = None
        self._offered = False
        self._renew_at = 0.0
        self._offer_at = 0.0
        # the turn
        self._turn = False
        self._holder: Optional[str] = None
        self._turn_seen = -1
        self._state_turn: Optional[int] = None
        #: the engine may not hold what the state holds
        self._stale = True
        self._resend_at = 0.0
        # the engine's own words, kept for the reads that cannot await
        self._status: Optional[m.EngineStatus] = None
        self._status_at: Optional[float] = None
        self._catalogue: Optional[m.Catalogue] = None
        self._groups: Optional[dict] = None
        self._groups_at: Optional[float] = None
        # what this side sent that is still moving
        self._glides: dict[tuple[str, str], float] = {}
        self._flashes: dict[str, float] = {}
        self._fade_s: Optional[float] = None
        self.sent = 0
        self.kept = 0
        self.refused = 0
        self.state_sends = 0
        self.connects = 0
        self.last_error: Optional[str] = None
        self.last_refusal: Optional[dict] = None
        self._logged: tuple = (None, float("-inf"))

    # ── running ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Keep the connections up on the running event loop. Called on
        every reach, so it costs nothing once they are."""
        task = self._task
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._wake = asyncio.Event()
        self._task = loop.create_task(self._run(), name="engine-remote")

    def close(self) -> None:
        """Let go of the engine: the offer lapses by itself."""
        task, self._task = self._task, None
        if task is None:
            return
        try:
            task.cancel()
        except RuntimeError:
            # its event loop has closed
            pass
        self._down()

    def _down(self) -> None:
        self._writes.close()
        self._reads.close()
        self._looks.close()
        self._holds.close()
        self._offered = self._turn = False
        self._holder = None
        self._turn_seen = -1
        self._state_turn = None
        self._stale = True
        # What the groups ran is not known once nobody is asked.
        self._groups = self._groups_at = None
        # A "not known" keeps the last answer (_wants_lights), so one kept
        # from before a switch back would offer the show before anything
        # has been heard under the mode now in force.
        self._wanted = False
        self._quiet_since = None

    def _nudge(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _run(self) -> None:
        while True:
            helpers: list[asyncio.Task] = []
            try:
                await self._writes.open()
                await self._reads.open()
                self.connects += 1
                self.last_error = None
                helpers = [asyncio.create_task(self._watch(), name="engine-remote-turn"),
                           asyncio.create_task(self._copy(), name="engine-remote-reads")]
                while self._writes.up and self._reads.up:
                    await self._tick()
                    try:
                        await asyncio.wait_for(self._wake.wait(), TICK_S)
                    except asyncio.TimeoutError:
                        pass
                    self._wake.clear()
                self.last_error = "the engine closed the connection"
            except (OSError, asyncio.TimeoutError, m.MessageError) as exc:
                # LinkDown is an OSError.
                self.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                for helper in helpers:
                    helper.cancel()
                self._down()
            await asyncio.sleep(RETRY_S)

    # ── the offer and the turn ──────────────────────────────────────────────

    def _wants_lights(self, now: float) -> bool:
        playing = self._playing()
        if playing is True:
            self._quiet_since = None
            self._wanted = True
        elif playing is False:
            if self._quiet_since is None:
                self._quiet_since = now
            if now - self._quiet_since >= PAUSE_AFTER_S:
                self._wanted = False
        return self._wanted

    async def _tick(self) -> None:
        now = self._clock()
        if not self._wants_lights(now):
            if self._offered:
                # Not renewed again: the lease runs out and the house show
                # has the lights. Nothing is written from here on.
                self._offered = self._turn = False
                self._stale = True
                logger.info("engine remote: music stopped, the %s offer lapses", SHOW)
            return
        if not self._offered:
            if now < self._offer_at:
                return
            self._offer_at = now + RETRY_S
            reply = await self._writes.request(m.OfferBase(SHOW, LEASE_S))
            self._offered = isinstance(reply, m.BaseTurn) and reply.ok
            self._renew_at = now + RENEW_EVERY_S
            self._hear(reply)
        elif now >= self._renew_at:
            self._renew_at = now + RENEW_EVERY_S
            reply = await self._writes.request(m.RenewBase(SHOW))
            if isinstance(reply, m.BaseTurn) and not reply.ok:
                # The lease ran out before this reached the engine.
                self._offered = self._turn = False
                self._stale = True
                self._offer_at = now
                self._nudge()
                return
            self._hear(reply)
        if self._turn and self._stale and now >= self._resend_at:
            self._send_state(None)

    def _hear(self, turn: m.Message) -> None:
        """Take in where the music show stands, from an answer on the
        writing connection or a line of the feed. The feed's `yours` is
        about the show, whichever connection offers it, so the turn is this
        side's only while its own offer stands too."""
        if not isinstance(turn, m.BaseTurn):
            return
        if turn.refusal is not None:
            self._refusal(turn.KIND, turn.refusal)
        if turn.turn < self._turn_seen:
            return
        self._turn_seen = turn.turn
        self._holder = turn.holder
        yours = turn.yours and self._offered
        if not yours or turn.turn != self._state_turn:
            # The engine lets a turn's planned writes go when it ends, and
            # starts the next from nothing the last holder left.
            self.state.drop_planned()
        if not yours:
            if self._turn:
                self._stale = True
            self._turn = False
            return
        self._turn = True
        if turn.turn != self._state_turn or self._stale:
            self._send_state(turn.turn)

    def _send_state(self, turn: Optional[int]) -> None:
        self._resend_at = self._clock() + RETRY_S
        self._take_standing()
        try:
            for msg in self.state.messages():
                self._writes.post(msg).add_done_callback(
                    functools.partial(self._answered, msg.KIND))
                self.sent += 1
        except LinkDown:
            self._stale = True
            return
        self._stale = False
        if turn is not None:
            self._state_turn = turn
        self.state_sends += 1

    def _take_standing(self) -> None:
        try:
            wanted = list(self._standing(self))
        except Exception:
            # The state still goes out: a turn without the display mode is
            # better than a turn that shows nothing.
            logger.exception("engine remote: the room's standing settings could "
                             "not be read; the state goes out without them")
            return
        for msg in wanted:
            self.state.note(msg, sent=False)

    async def _watch(self) -> None:
        try:
            async for turn in link.feed(self._connect, m.WatchTurn(SHOW)):
                self._hear(turn)
                self._nudge()
        except (OSError, asyncio.TimeoutError, m.MessageError) as exc:
            self.last_error = f"turn watch: {type(exc).__name__}: {exc}"
        # Without the feed a turn handed back would go unseen.
        self._writes.close()
        self._nudge()

    # ── the engine's own words ──────────────────────────────────────────────

    async def _copy(self) -> None:
        catalogue_at = float("-inf")
        try:
            while True:
                now = self._clock()
                status = await self._reads.request(m.GetStatus())
                if isinstance(status, m.EngineStatus):
                    self._status, self._status_at = status, now
                groups = await self._reads.request(m.GetGroups())
                if isinstance(groups, m.Groups) and groups.ok:
                    self._groups, self._groups_at = groups.groups, now
                if now - catalogue_at >= CATALOGUE_EVERY_S:
                    catalogue = await self._reads.request(m.GetCatalogue())
                    if isinstance(catalogue, m.Catalogue):
                        self._catalogue, catalogue_at = catalogue, now
                await asyncio.sleep(COPIES_EVERY_S)
        except (OSError, m.MessageError) as exc:
            self.last_error = f"reads: {type(exc).__name__}: {exc}"
            self._reads.close()
            self._nudge()

    async def _ask(self, msg: m.Message) -> m.Message:
        self.start()
        return await self._reads.request(msg)

    # ── writing ─────────────────────────────────────────────────────────────

    def _refusal(self, kind: str, refusal: m.Refusal) -> None:
        self.refused += 1
        self.last_refusal = {"kind": kind, "code": refusal.code, "detail": refusal.detail}
        if refusal.code in KEPT_CODES:
            return
        # A write nobody waits for still has to be heard of, but not once a
        # write when the engine refuses every one.
        what, now = (kind, refusal.code), self._clock()
        if what != self._logged[0] or now - self._logged[1] >= REFUSAL_LOG_EVERY_S:
            self._logged = (what, now)
            logger.warning("engine remote: the engine refused a write (%s): %s: %s "
                           "(%d refused so far)", kind, refusal.code, refusal.detail,
                           self.refused)

    def _answered(self, kind: str, reply: "asyncio.Future") -> None:
        if reply.cancelled() or reply.exception() is not None:
            self._stale = True
            return
        refusal = getattr(reply.result(), "refusal", None)
        if refusal is None:
            return
        self._refusal(kind, refusal)
        if refusal.code in KEPT_CODES:
            self._stale = True
            if refusal.code == "not-your-turn":
                self._turn = False
            self._nudge()

    def _moving(self, msg: m.Message) -> None:
        """Remember what this write leaves moving, for the reads that ask."""
        now = self._clock()
        if isinstance(msg, m.MoveSettings):
            for key in msg.params:
                if msg.glide_ms > 0:
                    self._glides[(msg.group, key)] = now + msg.glide_ms / 1000.0
                else:
                    self._glides.pop((msg.group, key), None)
        elif isinstance(msg, m.TellValues):
            for key in msg.values:
                self._glides.pop((msg.group, key), None)
        elif isinstance(msg, m.SetEffects):
            for write in msg.writes:
                for held in [k for k in self._glides if k[0] == write.group]:
                    del self._glides[held]
                if msg.transition_ms > 0:
                    for key in write.config:
                        self._glides[(write.group, key)] = now + msg.transition_ms / 1000.0
        elif isinstance(msg, m.Flash):
            for light in msg.lights:
                self._flashes[light] = now + msg.attack_s + msg.hold_s + msg.decay_s

    def _post(self, msg: m.Message) -> Optional["asyncio.Future"]:
        """Send one base write if the music show has the lights; the future
        of its reply, or None when it is not shown. Never waits, so writes
        leave in the order they were made."""
        self.start()
        if isinstance(msg, m.SetBackgroundFade):
            self._fade_s = msg.default_s
        if self._turn and self._writes.up:
            try:
                reply = self._writes.post(msg)
            except LinkDown:
                reply = None
            if reply is not None:
                reply.add_done_callback(functools.partial(self._answered, msg.KIND))
                self.sent += 1
                self.state.note(msg)
                self._moving(msg)
                return reply
        self.state.note(msg, sent=False)
        self._stale = True
        self.kept += 1
        self._nudge()
        return None

    async def _write(self, msg: m.Message) -> m.WriteResult:
        up = self._writes.up
        reply = self._post(dimmer.final(msg, self._multiplier()))
        if reply is None:
            code = "not-your-turn" if up else "not-ready"
            if isinstance(msg, m.Flash):
                detail = f"{NOT_SHOWN[code]}, and {FLASH_NOT_KEPT}"
            elif getattr(msg, "timing", None) is not None:
                detail = f"{NOT_SHOWN[code]}, and {PLANNED_NOT_KEPT}"
            else:
                detail = NO_TURN if up else NO_ANSWER
            return m.WriteResult(ok=False, refusal=m.Refusal(code, detail))
        return await self._settle(reply)

    # the direct face

    async def apply(self, msg: m.Message) -> Any:
        _refuse_planned(msg)
        if isinstance(msg, (m.Release, m.SaveLight)):
            return await self._local.apply(msg)
        if not isinstance(msg, _AWAITED):
            raise TypeError(f"{type(msg).__name__} has no awaited direct call")
        msg = dimmer.final(msg, self._multiplier())
        self._post(msg)
        return (copy.deepcopy(msg.params) if isinstance(msg, m.MoveSettings)
                else copy.deepcopy(msg.values) if isinstance(msg, m.TellValues)
                else None)

    async def _settle(self, reply: "asyncio.Future") -> m.WriteResult:
        try:
            answer = await asyncio.wait_for(reply, link.REPLY_TIMEOUT_S)
        except asyncio.TimeoutError:
            # Replies come in order: one that never comes leaves every later
            # one matched to the wrong write.
            self._writes.close()
            return m.WriteResult(ok=False, refusal=m.Refusal("not-ready", NO_ANSWER))
        except LinkDown:
            return m.WriteResult(ok=False, refusal=m.Refusal("not-ready", NO_ANSWER))
        except m.MessageError as exc:
            return m.WriteResult(ok=False, refusal=m.Refusal(
                "failed", f"the engine's answer could not be read: {exc}"))
        if not isinstance(answer, m.WriteResult):
            return m.WriteResult(ok=False, refusal=m.Refusal(
                "failed", f"the engine answered {answer.KIND}, not write-result"))
        return answer

    def apply_now(self, msg: m.Message) -> Any:
        _refuse_planned(msg)
        if not isinstance(msg, _IMMEDIATE):
            # The record's recovery and the Devices page's own stores.
            return self._local.apply_now(msg)
        self._post(msg)
        return None

    def follow_steady_scale(self, scale: Callable[[str], float]) -> None:
        # The engine in this process keeps the callable for when it holds
        # the lights again; the other engine is sent the same scale as a
        # picture (send_steady_scale).
        self._local.follow_steady_scale(scale)

    def send_steady_scale(self, msg: m.SetSteadyScale) -> None:
        self._post(msg)

    def prepare_take(self, msg: m.Take) -> Any:
        return self._local.prepare_take(msg)

    # the reply face

    async def set_effects(self, msg: m.SetEffects) -> m.WriteResult:
        return await self._write(msg)

    async def move_settings(self, msg: m.MoveSettings) -> m.WriteResult:
        return await self._write(msg)

    async def tell_values(self, msg: m.TellValues) -> m.WriteResult:
        return await self._write(msg)

    async def set_group_config(self, msg: m.SetGroupConfig) -> m.WriteResult:
        return await self._write(msg)

    async def set_group_active(self, msg: m.SetGroupActive) -> m.WriteResult:
        return await self._write(msg)

    async def create_effect(self, msg: m.CreateEffect) -> m.WriteResult:
        return await self._write(msg)

    async def set_output_state(self, msg: m.SetOutputState) -> m.WriteResult:
        return await self._write(msg)

    async def set_level(self, msg: m.SetLevel) -> m.WriteResult:
        return await self._write(msg)

    async def flash(self, msg: m.Flash) -> m.WriteResult:
        return await self._write(msg)

    async def clear_output(self, msg: m.ClearOutput) -> m.WriteResult:
        return await self._write(msg)

    async def set_suspension(self, msg: m.SetSuspension) -> m.WriteResult:
        return await self._write(msg)

    async def set_steady_scale(self, msg: m.SetSteadyScale) -> m.WriteResult:
        return await self._write(msg)

    async def set_pulse_mod(self, msg: m.SetPulseMod) -> m.WriteResult:
        return await self._write(msg)

    async def clear_pulse_mods(self, msg: m.ClearPulseMods) -> m.WriteResult:
        return await self._write(msg)

    async def set_background_fade(self, msg: m.SetBackgroundFade) -> m.WriteResult:
        return await self._write(msg)

    async def set_gain_masks(self, msg: m.SetGainMasks) -> m.WriteResult:
        return await self._write(msg)

    async def now_playing(self, msg: m.NowPlaying) -> m.WriteResult:
        return await self._write(msg)

    async def set_frame_caps(self, msg: m.SetFrameCaps) -> m.WriteResult:
        return m.WriteResult(ok=False, refusal=m.Refusal(
            "not-your-turn", "frame caps are the house show's; this program "
                             "offers the music show"))

    # ── base shows, for a caller that runs its own ──────────────────────────

    async def _turn_request(self, msg: m.Message) -> m.BaseTurn:
        self.start()
        try:
            reply = await self._writes.request(msg)
        except LinkDown as exc:
            return m.BaseTurn(ok=False, show=msg.show, yours=False,
                              refusal=m.Refusal("not-ready", str(exc)))
        if not isinstance(reply, m.BaseTurn):
            return m.BaseTurn(ok=False, show=msg.show, yours=False, refusal=m.Refusal(
                "failed", f"the engine answered {reply.KIND}, not base-turn"))
        return reply

    async def offer_base(self, msg: m.OfferBase) -> m.BaseTurn:
        return await self._turn_request(msg)

    async def renew_base(self, msg: m.RenewBase) -> m.BaseTurn:
        return await self._turn_request(msg)

    async def drop_base(self, msg: m.DropBase) -> m.BaseTurn:
        return await self._turn_request(msg)

    # ── take and release: the record is Disco Lights' ───────────────────────

    async def take(self, msg: m.Take) -> m.OwnershipReply:
        return await self._local.take(msg)

    async def release(self, msg: m.Release) -> m.ReleaseReply:
        return await self._local.release(msg)

    async def recover_handover(self, msg: m.RecoverHandover) -> m.OwnershipReply:
        return await self._local.recover_handover(msg)

    def owner(self) -> str:
        return self._local.owner()

    def ownership_record(self) -> dict:
        return self._local.ownership_record()

    def begin_refusal(self, to_owner: str, switch: Optional[int] = None) -> Optional[str]:
        return self._local.begin_refusal(to_owner, switch)

    def take_targets(self) -> tuple[str, ...]:
        return self._local.take_targets()

    # ── light settings and reads, asked of the engine ───────────────────────

    async def _settings(self, msg: m.Message) -> m.SettingsResult:
        try:
            reply = await self._ask(msg)
        except LinkDown as exc:
            return m.SettingsResult(ok=False, refusal=m.Refusal("not-ready", str(exc)))
        if not isinstance(reply, m.SettingsResult):
            refusal = getattr(reply, "refusal", None) or m.Refusal(
                "failed", f"the engine answered {reply.KIND}, not settings-result")
            return m.SettingsResult(ok=False, refusal=refusal)
        return reply

    async def get_lights(self, msg: m.GetLights) -> m.SettingsResult:
        return await self._settings(msg)

    async def get_settings(self, msg: m.GetSettings) -> m.SettingsResult:
        return await self._settings(msg)

    async def save_light(self, msg: m.SaveLight) -> m.SettingsResult:
        return await self._settings(msg)

    async def set_light_offset(self, msg: m.SetLightOffset) -> m.SettingsResult:
        return await self._settings(msg)

    async def set_group_categories(self, msg: m.SetGroupCategories) -> m.SettingsResult:
        return await self._settings(msg)

    async def create_category(self, msg: m.CreateCategory) -> m.SettingsResult:
        return await self._settings(msg)

    async def rename_category(self, msg: m.RenameCategory) -> m.SettingsResult:
        return await self._settings(msg)

    async def delete_category(self, msg: m.DeleteCategory) -> m.SettingsResult:
        return await self._settings(msg)

    async def _read(self, msg: m.Message, reply_cls: type) -> m.Message:
        """A read whose reply has no place for a refusal: LinkDown when the
        engine does not answer it."""
        reply = await self._ask(msg)
        if not isinstance(reply, reply_cls):
            refusal = getattr(reply, "refusal", None)
            raise LinkDown(f"the engine did not answer {msg.KIND}: "
                           f"{refusal.detail if refusal else reply.KIND}")
        return reply

    async def own_catalogue(self) -> m.Catalogue:
        """The engine's catalogue as it is now, or LinkDown: for an answer
        that says whose categories it holds."""
        return await self._read(m.GetCatalogue(), m.Catalogue)

    async def get_catalogue(self, msg: m.GetCatalogue) -> m.Catalogue:
        """The engine's catalogue; when it does not answer, what the
        immediate category reads fall back to: the last one it gave, else
        this process's own."""
        try:
            return await self._read(msg, m.Catalogue)
        except (OSError, m.MessageError):
            # LinkDown is an OSError.
            if self._catalogue is not None:
                return self._catalogue
            return await self._local.get_catalogue(msg)

    async def get_groups(self, msg: m.GetGroups) -> m.Groups:
        try:
            return await self._read(msg, m.Groups)
        except LinkDown as exc:
            return m.Groups(ok=False, refusal=m.Refusal("not-ready", str(exc)))

    async def get_freshness(self, msg: m.GetFreshness) -> m.Freshness:
        """This process's own drawing stack, like the ownership record's
        reads: its health answer says whether this process draws while the
        record names someone else, whatever the other engine is doing."""
        return await self._local.get_freshness(msg)

    async def get_status(self, msg: m.GetStatus) -> m.EngineStatus:
        return await self._read(msg, m.EngineStatus)

    async def _on_looks(self, msg: m.Message, reply_cls: type) -> m.Message:
        """A looks message and its answer, on the looks' own connection:
        opened when first needed, while the engine is connected to."""
        self.start()
        if not self.connected:
            raise LinkDown("the engine's socket is not connected")
        if self._looks_turn is None:
            self._looks_turn = asyncio.Lock()
        # One caller opens the connection; the others find it open.
        async with self._looks_turn:
            if not self._looks.up:
                await self._looks.open()
            reply = await self._looks.request(msg, LOOKS_TIMEOUT_S)
        if not isinstance(reply, reply_cls):
            refusal = getattr(reply, "refusal", None)
            raise LinkDown(f"the engine did not answer {msg.KIND}: "
                           f"{refusal.detail if refusal else reply.KIND}")
        return reply

    async def keep_looks(self, msg: m.KeepLooks) -> m.LooksHeld:
        """The answer to the last part is the answer: it names every look
        the engine then holds."""
        looks = tuple(msg.looks)
        reply: Optional[m.LooksHeld] = None
        try:
            for first in range(0, max(len(looks), 1), LOOKS_A_MESSAGE):
                # `whole` and `drop` say what to forget: once, before the
                # first looks, or a later part would forget an earlier one.
                reply = await self._on_looks(dataclasses.replace(
                    msg, looks=looks[first:first + LOOKS_A_MESSAGE],
                    drop=msg.drop if first == 0 else (),
                    whole=msg.whole and first == 0), m.LooksHeld)
                if not reply.ok:
                    break
        except (OSError, asyncio.TimeoutError, m.MessageError) as exc:
            # LinkDown is an OSError.
            return m.LooksHeld(ok=False, refusal=m.Refusal("not-ready", str(exc)))
        return reply

    async def get_looks(self, msg: m.GetLooks) -> m.Looks:
        return await self._on_looks(msg, m.Looks)

    # ── the hold ────────────────────────────────────────────────────────────

    async def _on_holds(self, msg: m.Message,
                        timeout_s: float = HOLD_TIMEOUT_S) -> m.HoldResult:
        """A hold message and its answer, on the hold's own connection:
        opened when first needed, while the engine is connected to. An
        engine that does not answer is a "not-ready" refusal."""
        self.start()
        try:
            if not self.connected:
                raise LinkDown("the engine's socket is not connected")
            if self._holds_turn is None:
                self._holds_turn = asyncio.Lock()
            # One caller opens the connection; the others find it open.
            async with self._holds_turn:
                if not self._holds.up:
                    await self._holds.open()
                reply = self._holds.post(msg)
            reply = await asyncio.wait_for(reply, timeout_s)
        except asyncio.TimeoutError:
            # Replies come in order: one that never comes leaves every later
            # one matched to the wrong request.
            self._holds.close()
            return m.HoldResult(ok=False, refusal=m.Refusal(
                "not-ready", f"the engine did not answer {msg.KIND} within {timeout_s:g} s"))
        except (OSError, m.MessageError) as exc:
            # LinkDown is an OSError.
            return m.HoldResult(ok=False, refusal=m.Refusal("not-ready", str(exc)))
        if not isinstance(reply, m.HoldResult):
            refusal = getattr(reply, "refusal", None)
            return m.HoldResult(ok=False, refusal=refusal or m.Refusal(
                "failed", f"the engine answered {reply.KIND}, not hold-result"))
        return reply

    def holds_peer(self) -> Optional[tuple]:
        """(host, port) the hold's connection reached, or None. A program
        that draws on a hold this process opened connects there."""
        return self._holds.peer

    async def open_hold(self, msg: m.OpenHold) -> m.HoldResult:
        return await self._on_holds(msg)

    async def renew_hold(self, msg: m.RenewHold) -> m.HoldResult:
        return await self._on_holds(msg)

    async def draw_hold(self, msg: m.DrawHold) -> m.HoldResult:
        return await self._on_holds(msg)

    async def end_hold(self, msg: m.EndHold) -> m.HoldResult:
        return await self._on_holds(msg)

    async def get_hold(self, msg: m.GetHold) -> m.HoldResult:
        return await self._on_holds(msg)

    # ── feeds ───────────────────────────────────────────────────────────────

    def watch_preview(self, msg: m.WatchPreview) -> AsyncIterator[m.PreviewFrame]:
        return link.feed(self._connect, msg)

    def watch_sound(self, msg: m.WatchSound) -> AsyncIterator[m.SoundFrame]:
        return link.feed(self._connect, msg)

    def watch_turn(self, msg: m.WatchTurn) -> AsyncIterator[m.BaseTurn]:
        return link.feed(self._connect, msg)

    # ── the reads that cannot await, from the engine's last words ───────────

    def categories(self) -> list[dict]:
        if self._catalogue is None:
            return self._local.categories()
        return [{"id": c.get("id"), "name": name, "parent_id": c.get("parent_id"),
                 "role": c.get("role"), "virtuals": list(c.get("groups") or [])}
                for name, c in self._catalogue.categories.items()]

    def category_groups(self, category: str) -> list[str]:
        if self._catalogue is None:
            return self._local.category_groups(category)
        return list((self._catalogue.categories.get(category) or {}).get("all_groups") or [])

    def own_category_groups(self, category: str) -> list[str]:
        """The groups this process's own device model lists under a
        category, whatever the engine's catalogue says."""
        return self._local.category_groups(category)

    def all_groups(self) -> list[str]:
        if self._catalogue is None:
            return self._local.all_groups()
        return list(self._catalogue.all_groups)

    def resolve_groups(self, groups: list[str], categories: list[str],
                       roles: list[str]) -> list[str]:
        if self._catalogue is None:
            return self._local.resolve_groups(groups, categories, roles)
        known = list(dict.fromkeys(self._catalogue.all_groups))
        if not groups and not categories and not roles:
            return known
        wanted = list(groups)
        for category in categories:
            wanted += self.category_groups(category)
        for name, c in self._catalogue.categories.items():
            if c.get("role") in roles:
                wanted += list(c.get("groups") or [])
        return [g for g in dict.fromkeys(wanted) if g and g in known]

    async def lights(self) -> dict:
        return await self._local.lights()

    def running_lights(self) -> Optional[dict]:
        return None

    def running_effects(self) -> Optional[dict]:
        if self._groups is None:
            return None
        return {group: ((held or {}).get("effect") or {}).get("type")
                for group, held in self._groups.items()}

    def light_delay_s(self, light: str) -> float:
        if self._status is None:
            return self._local.light_delay_s(light)
        return float(self._status.light_delays_ms.get(light, 0)) / 1000.0

    def background_fade_s(self) -> float:
        if self._fade_s is not None:
            return self._fade_s
        if self._status is None:
            return self._local.background_fade_s()
        return self._status.background_fade_s

    def output_state(self) -> dict:
        return {} if self._status is None else copy.deepcopy(self._status.output)

    def output_suspended(self) -> bool:
        return False if self._status is None else self._status.suspended

    def withheld_lights(self) -> list[str]:
        return [] if self._status is None else list(self._status.withheld)

    def pulse_changes(self) -> dict:
        return {} if self._status is None else copy.deepcopy(self._status.pulse_mods)

    def gain_mask_stats(self) -> dict:
        if self._status is None:
            return {"masked_virtuals": [], "lengths": {},
                    "skipped_length_mismatch": 0, "last_mismatch": None}
        return copy.deepcopy(self._status.gain_masks)

    def light_flashing(self, light: str) -> bool:
        return self._flashes.get(light, float("-inf")) > self._clock()

    # ── what the music program asks about its own writes ────────────────────

    @property
    def connected(self) -> bool:
        return self._writes.up and self._reads.up

    @property
    def has_turn(self) -> bool:
        return self._turn and self._writes.up

    def group_settings(self, group: str) -> Optional[tuple[str, dict]]:
        """(effect type, its settings) the engine last said `group` runs,
        or None when it has not said."""
        effect = ((self._groups or {}).get(group) or {}).get("effect") or {}
        if not effect.get("type"):
            return None
        return str(effect["type"]), copy.deepcopy(effect.get("config") or {})

    def groups_age_s(self) -> Optional[float]:
        """Seconds since the engine last said what its groups run."""
        return None if self._groups_at is None else self._clock() - self._groups_at

    def in_flight(self, group: str) -> frozenset:
        """The settings of `group` a glide or blend this side sent is still
        moving."""
        now = self._clock()
        for key in [k for k, end in self._glides.items() if end <= now]:
            del self._glides[key]
        return frozenset(key for held, key in self._glides if held == group)

    def facts(self) -> dict:
        link_settings = settings.load()
        status = self._status
        return {
            "kind": "remote", "address": link_settings.address,
            "connected": self.connected,
            "show": SHOW, "song_plays": self._wanted, "offered": self._offered,
            "turn": self.has_turn, "holder": self._holder,
            "turn_number": None if self._turn_seen < 0 else self._turn_seen,
            "sent": self.sent, "not_shown": self.kept, "refused": self.refused,
            "state_sends": self.state_sends, "connects": self.connects,
            "last_error": self.last_error, "last_refusal": self.last_refusal,
            "state": self.state.summary(),
            "engine": None if status is None else {
                "live": status.live, "starting": status.starting,
                "audio": copy.deepcopy(status.audio), "song": status.song,
                "scene": status.scene, "planned_writes": status.planned_writes,
                "base": copy.deepcopy(status.base),
                "recent_refusals": list(status.recent_refusals)[-5:],
                "age_s": round(self._clock() - self._status_at, 3)},
        }
