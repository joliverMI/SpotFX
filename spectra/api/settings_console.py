"""The settings-console API — standing order 5. Five endpoints:

  GET  /api/settings-console/registry   every declared setting + its live
                                        value/range — the read-only summary
                                        strip; never a form to submit.
  GET  /api/settings-console/log?limit= recent change-log entries, newest
                                        first — the visible "what changed"
                                        record.
  POST /api/settings-console/undo       revert the most recent not-yet-
                                        undone SETTINGS change. 409 when
                                        there's nothing to undo.
  POST /api/settings-console/scene-undo revert the most recent not-yet-
                                        undone SCENE/flare change (any
                                        scene) — his own ask, "an easy to
                                        undo last agent change button":
                                        this is that button, hitting
                                        scene_console.apply_undo_last_
                                        scene_change() directly, no model
                                        involved. 409 when there's nothing
                                        to undo.
  POST /api/settings-console/message    one chat turn: {session_id?, text}
                                        -> {session_id, reply, changes,
                                        rejected}. `changes`/`rejected` are
                                        built exclusively from structured
                                        tool_result payloads (status ==
                                        "applied" / anything else on a
                                        write op), never from `reply`'s
                                        prose.
                                        Routes to services/settings_agent.py
                                        (default: the Anthropic SDK) or
                                        services/settings_agent_cli.py
                                        (config.settings_agent_backend()
                                        == "cli", a `claude -p` subprocess
                                        with the settings MCP server --
                                        what his live instance runs).
                                        BOTH bill his own API key since
                                        2026-11-17 -- transport is the
                                        only difference -- and either way
                                        a missing or rejected key is a
                                        503 carrying the real reason,
                                        never a silent no-op and never a
                                        fallback to a subscription login.
  POST /api/settings-console/transcribe multipart audio upload (field
                                        "audio") -> {text, vocabulary_honored}.
                                        503 (via TranscriptionUnavailable)
                                        until a real transcriber is wired
                                        into services/transcription.py —
                                        the mic button is real, its
                                        current failure is stated, not
                                        hidden. 502 when a transcriber IS
                                        wired but doesn't confirm it used
                                        the vocabulary hint it was given —
                                        see the hard-fail block below.

The write authority itself is NOT in this file — see services/
settings_console.py's module docstring for why the boundary lives in the
mechanism, not the API layer or the model prompt.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, File, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel

from spectra import config
from spectra.services import (scene_console, settings_agent, settings_agent_cli,
                              settings_console, transcription)
from spectra.services.scene_console import SceneOpError
from spectra.services.settings_agent import SettingsAgentUnavailable
from spectra.services.settings_console import SettingChangeError
from spectra.services.transcription import TranscriptionUnavailable, VocabularyNotHonored

router = APIRouter(prefix="/api/settings-console", tags=["spectra-settings-console"])

LOG_QUERY_MAX = 200


class MessageIn(BaseModel):
    text: str
    session_id: Optional[str] = None


@router.get("/registry")
async def get_registry():
    return settings_console.describe_current()


@router.get("/log")
async def get_log(limit: int = Query(50, ge=1, le=LOG_QUERY_MAX)):
    return settings_console.load_log(limit=limit)


@router.post("/undo")
async def post_undo():
    try:
        return await settings_console.undo_last_change()
    except SettingChangeError as exc:
        raise HTTPException(409, exc.message) from exc


@router.post("/scene-undo")
async def post_scene_undo():
    """The plain, model-free "undo last agent change" button his own
    words asked for — calls scene_console.apply_undo_last_scene_change()
    directly, exactly the way post_undo() above calls settings_console's
    own undo, never through Sonic's chat loop. Undo doesn't need a live
    model: it's a deterministic restore from an already-verified backup."""
    try:
        return await scene_console.apply_undo_last_scene_change()
    except SceneOpError as exc:
        raise HTTPException(409, exc.message) from exc


class DispatchIn(BaseModel):
    name: str
    args: dict[str, Any] = {}


@router.post("/dispatch")
async def post_dispatch(body: DispatchIn,
                        x_sonic_dispatch_token: Optional[str] = Header(None)):
    """Run ONE Sonic operation in THIS process — the CLI backend's MCP
    subprocess forwards every tool call here (settings_agent.py's
    MAIN-PROCESS DISPATCH section). The same exhaustive _dispatch() the API
    backend calls, so no new authority exists here."""
    import hmac
    # Compared as bytes: `hmac.compare_digest` raises on a str holding a
    # character outside ASCII, which would answer 500 instead of 403.
    if not x_sonic_dispatch_token or not hmac.compare_digest(
            x_sonic_dispatch_token.encode(), settings_agent.DISPATCH_TOKEN.encode()):
        raise HTTPException(403, "bad or missing dispatch token")
    return await settings_agent._dispatch(body.name, body.args)


@router.post("/message")
async def post_message(body: MessageIn):
    # config.settings_agent_backend() defaults to "api"; his live instance
    # sets "cli". Both pay with his own API key (the Admiral's 2026-11-17
    # order) -- see that function's docstring for why the default's shape
    # is no longer a safety latch, and settings_agent_cli.py's module
    # docstring for the credential handling itself.
    agent = settings_agent_cli if config.settings_agent_backend() == "cli" else settings_agent
    try:
        return await agent.run_turn(body.session_id, body.text)
    except SettingsAgentUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/transcribe")
async def post_transcribe(audio: UploadFile = File(...)):
    data = await audio.read()
    vocabulary = transcription.vocabulary_hint()
    try:
        result = await transcription.transcribe(
            data, audio.content_type or "application/octet-stream",
            vocabulary=vocabulary)
    except TranscriptionUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except VocabularyNotHonored as exc:
        # The seam's own bridge call already caught this at the source —
        # see below for the independent backstop check on whatever a
        # different transcribe() implementation might return instead.
        raise HTTPException(502, str(exc)) from exc

    # Backstop, deliberately re-checking the SAME invariant transcribe()
    # itself may already enforce (spectra/services/transcription.py's
    # wire-contract docstring) — the vocabulary is the entire reason this
    # seam exists instead of a plain generic transcriber, so ANY
    # implementation that doesn't confirm using it is treated as broken,
    # never as a degraded-but-fine 200. `is not True` (not `is False`) so
    # a forgetful implementation that just omits the field (leaves it
    # None) fails closed too.
    if vocabulary and result.vocabulary_honored is not True:
        raise HTTPException(
            502,
            "transcriber did not confirm using the vocabulary hint — "
            "refusing a silently generic transcription")

    return result.model_dump()
