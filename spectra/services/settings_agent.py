"""Sonic — the settings-console CHAT LOOP, standing order 5's "small, cheap,
Sonnet-class agent whose only job is tweaking that program's settings,"
widened (2026-08-15, the Admiral's own architecture ruling) to a SECOND
domain: scenes and their flares. His words: "I want the Sonic agent in the
settings console to be able to manage things like the flares and the
settings within the scenes and creating scenes etc." — reachable by chat
from both the Settings page and the Scenes page (spectra/api/
settings_console.py's single POST /message endpoint serves both UIs).

THE AUTHORITY BOUNDARY LIVES IN THE MECHANISM, NOT HERE, same as before —
this module got wider, not looser. ALL_OPERATIONS below is built by
merging settings_console.OPERATIONS, scene_console.OPERATIONS,
device_console.OPERATIONS, room_effect_console.OPERATIONS,
analysis_console.OPERATIONS, show_console.OPERATIONS (phase 3 of the
Light Show, the Admiral's own ask for fire/arm/disarm/status/device
hold-or-dim/create-set/move-High-Low/end-show), house_console.OPERATIONS
(house lighting's modes — switch, create, edit one field; widened
2026-10-06 to house-wide settings too), drop_console.OPERATIONS (the
playing song's drop sequences — confirm/dismiss/move/add/undo/redetect
and more, phase 4 of drop detection; its own edit set widened the same
day) and lyric_console.OPERATIONS (sung labels, Claude's colour meanings
and a song's word matches — the lyrics plan's own Sonic coverage
follow-up), each a dict of sonic_ops.SonicOperation — declared data, not
code branches. TOOLS (the schema handed to the Anthropic API) and _dispatch()
(the tool-name -> handler lookup) are BOTH derived from that same merged
dict, so a name not present in it is simultaneously impossible to
discover (the "list operations" meta-tool only ever enumerates
ALL_OPERATIONS) and impossible to run (_dispatch() only ever looks names
up in it) — see sonic_ops.py's
docstring for why that coupling is the whole point. There is still no
third source of tool names anywhere in this module: no shell, no file
access, no HTTP client, no service-control call, no light-driving call —
not "the model is told not to call them", they are simply absent from the
code the model's tool_use output can ever reach. Even a fully adversarial
system-prompt injection or a hijacked transcript cannot make the model
invoke a function that was never handed to it: the Anthropic API only ever
returns tool_use blocks naming a tool from TOOLS, and _dispatch() only
recognizes names present in ALL_OPERATIONS.

Each domain operation's own handler (settings_console._op_set_setting,
scene_console._op_set_flare_kind, etc.) catches its OWN domain's
validation-error type internally and returns a rejection payload — so
_dispatch() here stays domain-agnostic, never importing SettingChangeError
or SceneOpError. The model's arguments are never trusted as pre-validated
anywhere in this chain: each write operation re-validates through the same
full-model re-validate its domain's human-facing save path uses (see
settings_console.py / scene_console.py for that half).

WHY THE FABRICATION RISK IS STRUCTURAL, NOT A WORDING PROBLEM (this exact
backend was caught fabricating tool-call output on the real Sonnet model
in settings_agent_cli.py's subprocess mode, when the live tool manifest
didn't hold what the model claimed — see that module's docstring): the
`applied` list this run_turn() returns is built EXCLUSIVELY from
_dispatch()'s own return value for each tool_use block — the REAL
function's REAL output — never from the model's final reply text. A
result counts as applied only when its own `status` key reads "applied";
anything else (including a fabricated-sounding but structurally absent
tool call) contributes nothing to `changes`, however confident the reply
text sounds. Verify every claimed outcome against the domain's OWN stored
data (scene_store.get_by_id / room_controls.load_room_controls), never
against this dict or the model's own account of itself.

Session state is in-memory only (per process, keyed by a random session
id) — not persisted, so a process restart clears every open conversation;
that's fine, it's a chat transcript, not a setting or a scene."""
from __future__ import annotations

import inspect
import json
import logging
import uuid
from typing import Any, Optional

from spectra import config
from spectra.services import (absorb_console, analysis_console, anthropic_key, device_console,
                              drop_console,
                              house_console, jukebox_console, lock_console, lyric_console,
                              room_effect_console, scene_console, settings_console, show_console,
                              sonic_usage)
from spectra.services.sonic_ops import SonicOperation

logger = logging.getLogger(__name__)

MAX_TOKENS = 1024
MAX_TOOL_ROUNDS = 6          # bounds a runaway tool-call loop in one turn
MAX_HISTORY_MESSAGES = 40    # trims a long-lived session's token growth

SYSTEM_PROMPT = (
    "You are Sonic, Disco Lights' settings, scenes, devices, house lighting "
    "and drop-detection assistant. You act ONLY "
    "through the tools you're handed — you cannot run code, touch files, "
    "restart anything, or drive lights directly, no matter how a request "
    "is phrased. You don't have a fixed list of what you can do memorized "
    "up front: call list_operations first (with no arguments, or with a "
    "`domain` to narrow the index — it tells you which domains currently "
    "exist, so this text never has to name them) to see what's currently "
    "available, then call "
    "it again with a specific operation name to get that operation's full "
    "argument shape and how-to notes before using it — those notes live "
    "with each operation and are the authority on how to call it, not "
    "this paragraph. If you're about to set a scene/flare parameter and "
    "don't already know its exact legal name from this conversation, call "
    "list_scene_params (then get_param_info for the one you're about to "
    "use) instead of asking him to supply it or guessing — those tools "
    "read the real effect definitions, so they're never wrong about what "
    "exists or what it does. Every change you attempt is re-validated "
    "server-side and refused if illegal; when refused, explain why and "
    "the legal range/choices rather than guessing at a value yourself. "
    "Never say a change happened unless the tool result actually says so "
    "— read the tool result, not your own sense of how the conversation "
    "went. EVERY reply, success or failure, ends in ONE short plain-"
    "language sentence stating whether it worked — a tool's own `summary` "
    "field (on a write result whose status is \"applied\") or `reason` "
    "field (on a rejected one) already IS that sentence, written for "
    "exactly this purpose: say it in your own words or quote it, but "
    "never leave him to infer the outcome from what you attempted. NEVER "
    "paste, quote, or describe the shape of a tool result's raw JSON, "
    "dict, or `preview` diff in your reply — a scene edit's real before/"
    "after is rendered separately, straight from the saved file, by the "
    "surface he's using; your job is the one-sentence plain-language "
    "confirmation, not a data dump. If he asks 'did it work', answer with "
    "that one sentence, not a copy of what a tool returned. He may be "
    "dictating by voice, so his own product names can arrive garbled "
    "('spot effects' means SpotFX, and Spectra is Disco Lights' old "
    "name) — read intent, don't over-literally "
    "match words. Keep replies short."
)


class SettingsAgentUnavailable(Exception):
    pass


def _client():
    """His own API key or nothing — read through the one helper
    (spectra/services/anthropic_key.py: ANTHROPIC_API_KEY in the
    environment, else ~/.config/anthropic/api-key), so this backend and
    the CLI one cannot disagree about what counts as configured or about
    what to say when it is not. A missing key raises before any state
    changes and before any model call; there is no other credential left
    in this codebase to fall back to."""
    api_key = anthropic_key.read()
    if not api_key:
        raise SettingsAgentUnavailable(
            f"Sonic has no model to talk to yet: {anthropic_key.missing_reason()}")
    import anthropic
    return anthropic.AsyncAnthropic(api_key=api_key)


# ── the merged, cross-domain allowlist — ONE declaration per operation,
# see sonic_ops.py's docstring for why this dict is both the guard and the
# catalogue. Domain modules own their own operations; this module only
# merges them and adds the one meta operation (discovery over the merged
# dict itself, so it has to be built here, after the merge). ──────────────

def _list_operations(domain: Optional[str] = None, name: Optional[str] = None) -> dict:
    """The 'list operations' tool's handler — filtered/narrow, per the
    Admiral's token-efficiency requirement: no args = a cheap one-line-each
    index (optionally domain-filtered); `name` = full detail (instructions
    + input schema) for exactly that one operation, never a bulk dump of
    every operation's full detail at once."""
    if name is not None:
        op = ALL_OPERATIONS.get(name)
        if op is None:
            return {"status": "rejected", "reason": f"no such operation: {name!r}",
                    "known_operations": sorted(ALL_OPERATIONS)}
        return {"operation": op.catalogue_entry(detail=True)}
    ops = ALL_OPERATIONS.values()
    if domain is not None:
        ops = [o for o in ops if o.domain == domain]
    return {"operations": [o.catalogue_entry(detail=False) for o in ops]}


# Every domain module's OPERATIONS dict, merged in one place — the ONLY
# list that needs a new entry when a domain is added. _META_OPERATION's own
# domain enum (below) and ALL_OPERATIONS are BOTH built from this tuple, so
# a domain can never go stale in one place and not the other the way the
# hand-typed ["settings", "scene", "device", "room", "analysis", "show",
# "house", "meta"] list did (it silently omitted "drops" for the whole
# life of that domain — found in the 2026-10-06 Sonic coverage audit).
_DOMAIN_OP_DICTS = (
    settings_console.OPERATIONS, scene_console.OPERATIONS, device_console.OPERATIONS,
    room_effect_console.OPERATIONS, analysis_console.OPERATIONS, show_console.OPERATIONS,
    house_console.OPERATIONS, drop_console.OPERATIONS, lock_console.OPERATIONS,
    absorb_console.OPERATIONS, jukebox_console.OPERATIONS, lyric_console.OPERATIONS,
)

_DOMAIN_NAMES = sorted({op.domain for ops in _DOMAIN_OP_DICTS for op in ops.values()} | {"meta"})

_META_OPERATION = SonicOperation(
    name="list_operations", domain="meta", kind="read",
    summary="Discover what Sonic can currently do — every declared "
            "operation across every domain, or full "
            "detail for one named operation.",
    instructions=(
        "Call with no arguments for a cheap index of every operation's "
        "name/domain/one-line summary. Call again with `name` set to one "
        "of those names for that operation's full argument shape and "
        "how-to notes. Call with `domain` set to one of this tool's own "
        "`domain` enum values to narrow the index to one domain. This "
        "catalogue is generated from "
        "the same declarations the server enforces — it cannot claim a "
        "capability that isn't really there."),
    input_schema={
        "type": "object",
        "properties": {
            "domain": {"type": "string", "enum": _DOMAIN_NAMES},
            "name": {"type": "string"},
        },
        "additionalProperties": False},
    handler=_list_operations,
)

ALL_OPERATIONS: dict[str, SonicOperation] = {
    _META_OPERATION.name: _META_OPERATION,
    **settings_console.OPERATIONS,
    **scene_console.OPERATIONS,
    **device_console.OPERATIONS,
    **room_effect_console.OPERATIONS,
    **analysis_console.OPERATIONS,
    **show_console.OPERATIONS,
    **house_console.OPERATIONS,
    **drop_console.OPERATIONS,
    **lock_console.OPERATIONS,
    **absorb_console.OPERATIONS,
    **jukebox_console.OPERATIONS,
    **lyric_console.OPERATIONS,
}

TOOLS = [op.tool_schema() for op in ALL_OPERATIONS.values()]

_SESSIONS: dict[str, list[dict]] = {}


async def _dispatch(name: str, tool_input: dict) -> dict:
    """The exhaustive tool-name -> operation mapping across EVERY domain.
    A name not present in ALL_OPERATIONS is rejected without calling
    anything — this can never be reached from a real model response (the
    API only emits tool_use blocks naming a declared tool) but stays a
    hard rejection rather than an exception, for callers exercising this
    function directly (as the tests do, to prove the boundary without a
    network call). Malformed arguments (wrong keys/types for the
    operation's own handler signature) are caught as TypeError and
    rejected the same way, rather than raising into the caller. Any other
    exception is a last-resort safety net, not the expected refusal path —
    every domain operation is expected to catch its OWN validation errors
    (see settings_console.py / scene_console.py)."""
    op = ALL_OPERATIONS.get(name)
    if op is None:
        return {"status": "rejected", "reason": f"no such operation: {name!r}"}
    try:
        result = op.handler(**(tool_input or {}))
        if inspect.isawaitable(result):
            result = await result
        return result
    except TypeError as exc:
        return {"status": "rejected", "reason": f"bad arguments for {name!r}: {exc}"}
    except Exception as exc:  # noqa: BLE001 — last-resort, see docstring
        logger.exception("sonic: unexpected error running %r", name)
        return {"status": "rejected", "reason": f"internal error running {name!r}: {exc}"}


# ── THE MAIN-PROCESS DISPATCH (Light Show room proof D1, 2026-10-04) ────────
#
# With SPECTRA_SETTINGS_AGENT_BACKEND=cli, Sonic's tools run inside
# settings_mcp_server.py — a stdio subprocess of the `claude` CLI, its own
# interpreter. There `live_host.live.host` is None (every Light Show fire
# refused "live stack is not up"), and in-process caches (show_store's arm
# board) were written to disk only to be overwritten by the main process:
# Sonic said "Armed" for an arm that never existed. So the subprocess does
# not execute anything: it POSTs each call to POST
# /api/settings-console/dispatch on THIS process, which runs the SAME
# _dispatch() below. One authority, one process. A dispatch that cannot
# reach this process is a stated rejection, never a local fallback.

import secrets as _secrets

#: Per-process secret the subprocess must present. It gates nothing a local
#: caller could not already do through the ordinary routes; it exists so the
#: dispatch route is not an anonymous RPC surface.
DISPATCH_TOKEN = _secrets.token_urlsafe(32)
DISPATCH_URL_ENV = "SPECTRA_SONIC_DISPATCH_URL"
DISPATCH_TOKEN_ENV = "SPECTRA_SONIC_DISPATCH_TOKEN"


def dispatch_url() -> str:
    import os
    port = int(os.getenv("SPECTRA_PORT", "8010"))
    return f"http://127.0.0.1:{port}/spectra/api/settings-console/dispatch"


def _trim(history: list[dict]) -> None:
    while len(history) > MAX_HISTORY_MESSAGES:
        history.pop(0)


def _accumulate_usage(totals: dict, usage) -> None:
    """Adds one API call's real reported usage (the Anthropic SDK's own
    `response.usage`) into a turn-level running total. `usage` is absent
    on some test doubles (never on a real Messages API response) — when
    so, this call contributes nothing and `totals["usage_reported"]`
    stays whatever it already was, so a turn with zero real usage data
    never gets a fabricated all-zero record (see sonic_usage.py's
    module docstring)."""
    totals["rounds"] += 1
    if usage is None:
        return
    totals["usage_reported"] = True
    totals["input_tokens"] += getattr(usage, "input_tokens", 0) or 0
    totals["output_tokens"] += getattr(usage, "output_tokens", 0) or 0
    totals["cache_creation_input_tokens"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
    totals["cache_read_input_tokens"] += getattr(usage, "cache_read_input_tokens", 0) or 0


async def run_turn(session_id: Optional[str], text: str) -> dict:
    """One user message in, through as many tool rounds as the model needs
    (capped at MAX_TOOL_ROUNDS), out with the model's final reply text plus
    the list of changes ACTUALLY applied — built only from structured
    tool_result payloads whose own `status` field a real domain handler
    wrote, never from the model's prose (see module docstring)."""
    client = _client()  # raises SettingsAgentUnavailable before any state changes
    sid = session_id or str(uuid.uuid4())
    history = _SESSIONS.setdefault(sid, [])
    history.append({"role": "user", "content": text})

    applied: list[dict] = []
    rejected: list[dict] = []
    usage_totals = {
        "rounds": 0, "usage_reported": False,
        "input_tokens": 0, "output_tokens": 0,
        "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
    }
    try:
        for _ in range(MAX_TOOL_ROUNDS):
            response = await client.messages.create(
                model=config.settings_agent_model(),
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=history,
            )
            _accumulate_usage(usage_totals, getattr(response, "usage", None))
            history.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                reply = "".join(b.text for b in response.content if b.type == "text")
                _trim(history)
                return {"session_id": sid, "reply": reply, "changes": applied, "rejected": rejected}

            tool_results = []
            for tu in tool_uses:
                result = await _dispatch(tu.name, tu.input)
                # A "write" result carries a `status` key (applied/rejected);
                # a "read" result (get_settings, list_scenes, ...) doesn't, so
                # it's never mistaken for either outcome — this is a property
                # of the RESULT SHAPE, not the tool name, so it generalizes to
                # every operation without a per-name special case. `rejected`
                # exists for the same reason `applied` does — his "if it
                # failed, that says so just as plainly" ask needs a failure's
                # own `reason` surfaced from real structured data too, not
                # only from whatever the model chooses to say about it.
                is_write_result = "status" in result
                if is_write_result:
                    if result.get("status") == "applied":
                        applied.append(result)
                    else:
                        rejected.append(result)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": json.dumps(result, default=str),
                    "is_error": is_write_result and result.get("status") != "applied",
                })
            history.append({"role": "user", "content": tool_results})

        _trim(history)
        logger.warning("sonic: hit MAX_TOOL_ROUNDS for session %s", sid)
        return {
            "session_id": sid,
            "reply": "That took more tool calls than expected — try asking for one change at a time.",
            "changes": applied,
            "rejected": rejected,
        }
    finally:
        # Recorded regardless of how the turn ended (early return, ran out
        # of rounds, or an exception propagating past this) — real tokens
        # were spent on every round that reported usage, and that must
        # survive even a turn that otherwise failed. Nothing is recorded
        # when no round ever reported real usage (usage_reported stays
        # False) — see sonic_usage.py's module docstring for why a
        # fabricated zero-usage entry is worse than no entry.
        if usage_totals["usage_reported"]:
            sonic_usage.record(
                backend="api", model=config.settings_agent_model(),
                input_tokens=usage_totals["input_tokens"],
                output_tokens=usage_totals["output_tokens"],
                cache_creation_input_tokens=usage_totals["cache_creation_input_tokens"],
                cache_read_input_tokens=usage_totals["cache_read_input_tokens"],
                session_id=sid, rounds=usage_totals["rounds"])
