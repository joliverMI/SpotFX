"""The engine port: the one interface the music program uses to reach any
lighting engine, as plain versioned messages (docs/agents/engine-port.md).

  messages     every request, reply and feed frame, and their JSON codec
  port         EnginePort, the typed protocol, and its request table
  in_process   InProcessEngine, the port over today's in-process calls
  remote       RemoteEngine, the port over another engine's socket
  mirror       MirroringEngine, today's engine with a copy of every write
               sent to the other engine
  settings     the other engine's address and the mirror switch

light_engine() is the engine this process reaches its lights through:
RemoteEngine while the ownership record names `engine`, else today's
engine, mirrored when the mirror setting is on.
"""
from __future__ import annotations

from typing import Any, Optional

from spectra.engine_port import messages, settings
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.mirror import MirroringEngine, Sender, copy_of
from spectra.engine_port.port import (FEEDS, REQUESTS, EnginePort, EngineReads, send,
                                      watch)
from spectra.engine_port.remote import RemoteEngine
from spectra.engine_port.show_state import ShowState

__all__ = ["messages", "EnginePort", "EngineReads", "InProcessEngine", "MirroringEngine",
           "RemoteEngine", "REQUESTS", "FEEDS", "apply_writes", "close_links",
           "engine_facts", "engine_holds", "engine_switch", "light_engine", "owner",
           "reset_light_engine", "send", "watch"]

_engine: Optional[InProcessEngine] = None
_remote: Optional[RemoteEngine] = None
_mirror: Optional[MirroringEngine] = None
#: The last reach found the other engine holding the lights.
_let_go = False


def _in_process() -> InProcessEngine:
    global _engine
    if _engine is None:
        _engine = InProcessEngine()
    return _engine


def _remote_port() -> RemoteEngine:
    global _remote
    if _remote is None:
        _remote = RemoteEngine(_in_process(), state=_state())
    return _remote


def _mirror_port() -> MirroringEngine:
    global _mirror
    if _mirror is None:
        _mirror = MirroringEngine(_in_process(), Sender(state=_state()))
    return _mirror


def light_engine() -> EnginePort:
    """The engine this process reaches its lights through. One of each kind
    per process, because an engine holds its planned writes and its
    connections. Asked on every write, so it reads the ownership record and
    the settings only when their files have changed."""
    global _let_go
    local = _in_process()
    if local.engine_holds():
        local.taken = None
        if not _let_go:
            # From here every write goes to the other engine, the orders to
            # let a light go among them, so today's own per-light and Pulse
            # layers would show what they held again when the lights come
            # back. They forget it now: a stand-down holds the last picture
            # before it records the other engine, so this lifts nothing on
            # a light, and the come-back installs what the stores hold
            # (show_output.repush). The listener is off, so the state the
            # other engine starts from keeps the look that was showing.
            _let_go = True
            local.apply_now(messages.ClearOutput())
            local.apply_now(messages.ClearPulseMods())
        if _mirror is not None:
            # Two connections cannot both offer the music show.
            _mirror.sender.close()
        remote = _remote_port()
        remote.start()
        return remote
    _let_go = False
    if _remote is not None:
        _remote.close()
    if settings.load().mirror:
        # The sender keeps the state from the copies it is given.
        local.taken = None
        mirror = _mirror_port()
        mirror.sender.start()
        return mirror
    if _mirror is not None:
        _mirror.sender.close()
    local.taken = _follow
    return local


def engine_holds() -> bool:
    """Whether the ownership record names the other engine, as light_engine()
    reads it, for a caller that only asks: unlike light_engine() this opens
    no connection and lets go of nothing."""
    return engine_switch() is not None


def engine_switch() -> Optional[int]:
    """The record's switch counter while it names the other engine, else
    None (InProcessEngine.engine_switch), read as engine_holds() reads it."""
    global _engine
    if _engine is None:
        _engine = InProcessEngine()
    return _engine.engine_switch()


_show_state: Optional[ShowState] = None


def _state() -> ShowState:
    """One record of what the lights were last told, kept by RemoteEngine,
    by the mirror and, with neither in use, by `_follow`: a switch to the
    other engine starts from the look that is showing, whichever engine
    was last told it."""
    global _show_state
    if _show_state is None:
        _show_state = ShowState()
    return _show_state


def _follow(msg: messages.Message, written: Any = None, *, direct: bool = False) -> None:
    """Today's engine has taken `msg` with no mirror on: keep it in the
    state, as the copy the mirror would have made of it. Opens nothing."""
    copy = copy_of(msg, written, direct=direct)
    if copy is not None:
        _state().note(copy)


def owner() -> str:
    """The owner the ownership record names, read without the reach
    light_engine() makes: a status read must change nothing."""
    return _in_process().owner()


def engine_facts() -> dict:
    """light_engine().facts(), read without the reach: a status read must not
    let go of a light, open a connection or start a mirror's sender."""
    if _in_process().engine_holds():
        return _remote_port().facts()
    if settings.load().mirror:
        return _mirror_port().facts()
    return _in_process().facts()


def close_links() -> None:
    """Let go of the other engine: its connections close, and a music offer
    lapses by itself. The next reach opens them again."""
    if _remote is not None:
        _remote.close()
    if _mirror is not None:
        _mirror.sender.close()


def reset_light_engine() -> None:
    """Tests: forget this process's engines, so the next caller builds its
    own and no planned write, mark, song or connection outlives the test
    that made it."""
    global _engine, _remote, _mirror, _show_state, _let_go
    close_links()
    _engine = _remote = _mirror = _show_state = None
    _let_go = False


async def apply_writes(writes: list[dict], *, transition_ms: int = 0, cut: bool = False,
                       program: Optional[dict] = None,
                       background_fade_s: Optional[float] = None) -> None:
    """fx_seam.apply_writes' call, landing through light_engine(), for the
    callers that hold its write dicts. Raises what that call raises."""
    await light_engine().apply(messages.SetEffects(
        messages.group_writes(writes), transition_ms=int(transition_ms), cut=cut,
        program=messages.plain_copy(program), background_fade_s=background_fade_s))
