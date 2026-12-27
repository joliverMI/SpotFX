"""The settings-console CHAT LOOP, "cli" backend -- the real, official
`claude` CLI driven as a subprocess in non-interactive mode (`-p`) with
the settings MCP server, which is what his live instance runs. This is
the alternative run_turn() spectra/api/settings_console.py dispatches to
when config.settings_agent_backend() is "cli".

WHO PAYS: HIS OWN API CREDITS, since the Admiral's order of 2026-11-17
("switch these Spectra/SpotFX features from the Claude subscription login
(claude -p) to his own API credits"). The subprocess is authenticated by
ANTHROPIC_API_KEY, read fresh on every call from spectra/services/
anthropic_key.py (which reads config.settings_agent_api_key(): the
environment if a service unit supplies it, else ~/.config/anthropic/
api-key, mode 600, never a file in this repo). Claude Code's own auth
precedence puts an API key ahead of every subscription credential, and
the init event's own `apiKeySource` field reports which one it actually
used -- _verify_api_key_source() below re-checks that on every single
call, so a turn that somehow billed anything other than the key refuses
instead of passing quietly (proven live: `apiKeySource":"ANTHROPIC_API_KEY"`
with `total_cost_usd` populated).

WHAT THIS BACKEND USED TO BE, because the shape of the code only makes
sense with it written down: it was the SUBSCRIPTION backend
(CLAUDE_CODE_OAUTH_TOKEN minted by `claude setup-token`, data/
spectra-console-subscription-backend/report.md), built because the
captain wanted his subscription usage rather than API credits and had
refused provisioning an ANTHROPIC_API_KEY as the answer. He provisioned
one on 2026-11-17 and reversed that order. THE SUBSCRIPTION PATH IS NOW
GONE, not merely unused: nothing in this repo reads
CLAUDE_CODE_OAUTH_TOKEN any more (config.settings_agent_cli_oauth_token()
is deleted), and _subprocess_env() below strips
CLAUDE_CODE_OAUTH_TOKEN/ANTHROPIC_AUTH_TOKEN OUT of the child's
environment -- the exact inverse of what it used to strip -- so even a
machine that still has a token exported cannot silently bill it. There is
no credential left to fall back to, which is the structural half of the
order's "handle a missing/invalid key with a clear error, not a silent
fallback to claude -p".

A MISSING KEY IS A STATED REFUSAL BEFORE ANYTHING ELSE: _api_key_available()
raises SettingsAgentUnavailable carrying anthropic_key.missing_reason()
(the same sentence claude_text.availability() shows the lyric pages), so
no subprocess is even built. A REJECTED key is `claude -p`'s own error,
surfaced verbatim through anthropic_key.redact() -- never retried against
something else.

THE CREDENTIAL NEVER GETS WIDER THAN THE SUBPROCESS: it is passed in the
child's environment only (never an argv flag, which would put it in every
`ps` line on the host), never logged, never returned to the web app, and
every stderr/CLI text that reaches an exception message goes through
anthropic_key.redact() first.

STILL ISOLATED FROM AMBIENT CREDENTIALS. _subprocess_env() points
CLAUDE_CONFIG_DIR at a directory under this module's OWN dedicated
workdir, so even though this machine also has a real interactive
~/.claude/.credentials.json sitting around, the subprocess cannot
authenticate against it -- only the explicitly-passed key is ever used.

THE WIDENED SURFACE IS STRUCTURAL, NOT A README FOOTNOTE. `--bare` mode
is documented as "the recommended mode for scripted and SDK calls" and
was impossible while this backend was subscription-authenticated ("bare
mode never reads OAuth credentials or the system keychain",
code.claude.com/docs/en/headless). An API key IS readable in bare mode,
so it became available on 2026-11-17 -- and was deliberately NOT adopted
there: that order was to change who pays, not to re-shape a live-proven
tool loop, and switching transports would put this whole manifest and
permission surface back in play unproven. Plain, non-bare `-p` mode
therefore stays, and non-bare mode auto-runs a
project's .claude/settings.json hooks and auto-connects its .mcp.json
servers with NO trust-dialog to catch a mistake (there is no human in a
service to answer one). Five things below are what actually hold that
line, every one of them enforced by the code that launches the
subprocess on every call, not left as discipline for whoever deploys
this:
  1. _workdir() is a dedicated, code-owned, code-verified-EMPTY directory
     -- refuses to run at all if it ever contains a stray .claude/,
     .mcp.json, or CLAUDE.md, instead of trusting that nothing will show
     up there.
  2. --tools "" strips the ENTIRE built-in tool set (Bash/Read/Write/
     Edit/Glob/Grep/...) out of the manifest the model is even given --
     proven live: data/spectra-console-subscription-backend/report.md's
     Finding 6 shows the system/init event's own `tools` field held
     exactly the two MCP tool names below and nothing else, even under an
     explicit prompt-injection escape attempt.
  3. --strict-mcp-config + a single inline --mcp-config (built in code by
     _mcp_config_json(), never a file on disk a deploy step could edit
     out of sync with this module) names exactly ONE MCP server:
     settings_mcp_server.py, which itself only wraps settings_agent.
     _dispatch() -- the same exhaustive tool-name -> ALL_OPERATIONS lookup
     the API backend uses (settings_agent.py: settings_console.OPERATIONS
     + scene_console.OPERATIONS + the list_operations meta-tool, merged
     into ONE dict -- widened 2026-08-15 to cover Sonic's scene/flare
     authority alongside the original five settings, TOOL_NAMES below is
     derived from that dict so it grows automatically with it).
  4. --allowedTools names exactly those qualified tool names (one per
     ALL_OPERATIONS entry), so even an unapproved call to a tool that DID
     somehow exist would be denied, not silently allowed by a permissive
     default.
  5. _verify_tool_manifest() below re-checks, on every single call, that
     the live system/init event's `tools` field is byte-identical to
     what's expected -- EXCEPT for one deliberately narrow, provably safe
     case (below): every other mismatch still refuses the WHOLE turn
     (SettingsAgentUnavailable) before any tool_result is trusted, rather
     than quietly trusting a transcript that turned out wider or
     narrower than intended.

A STALE RESTART MUST DEGRADE, NOT GO SILENT (2026-11-02, data/
sonic-jukebox-unresponsive/report.md). PR 491 added one Sonic operation
(`put_on_tv`) and the live `spectra.service` was fast-forwarded onto that
code WITHOUT a restart: the running process's own `TOOL_NAMES` (frozen at
import time, 127 names) no longer matched what the freshly-spawned MCP
subprocess -- importing the NEWER on-disk code -- reported in its
system/init event (128 names). Every Sonic turn refused with a bare 503,
no journal line said why, and the chat UI's hard-coded "is
ANTHROPIC_API_KEY configured?" hint was wrong for this backend. The fix
is a RESTART, but the failure mode itself should never again look like
Sonic going silent for an unexplained reason.

`_verify_tool_manifest()` now distinguishes two shapes of tool-name
mismatch, and only one of them is safe to proceed past:

  - EXTRA-ONLY DRIFT (every tool this process expects IS present in the
    live manifest, which additionally reports some names this process
    doesn't recognise yet) is exactly the shape above: the on-disk code
    the MCP subprocess imported is NEWER than the running process. This
    is safe to DEGRADE rather than refuse, because the actual anti-
    fabrication guarantee lives one layer below this check, at the real
    dispatch choke point (spectra/api/settings_console.py's /dispatch
    route -> settings_agent._dispatch(), the SAME exhaustive lookup both
    backends share): any tool_use the model emits still has to round-trip
    through the RUNNING process's own, unwidened ALL_OPERATIONS table to
    produce a tool_result at all, so a call to one of the extra,
    not-yet-restarted-into names would already have come back as a real,
    visible rejected/error result in the transcript -- never a fabricated
    success. Degrading therefore widens nothing Sonic can actually DO
    this turn; it only stops throwing away a transcript whose own,
    already-gated tool calls were perfectly trustworthy. The reply
    carries a plain-language "running in reduced mode, restart SPECTRA"
    notice naming the extra tool(s), and the mismatch is logged at
    WARNING with the short set difference -- never the two full,
    multi-hundred-entry lists the pre-hardening 503 body dumped.
  - ANY OTHER SHAPE (a tool this process expects is MISSING from the live
    manifest, an empty manifest, a wrong/extra MCP server, or no
    system/init event at all) still refuses outright, exactly as before.
    A missing tool means the live manifest reports LESS than this
    process trusts -- the on-disk code is OLDER, broken, or something
    genuinely unaudited is going on -- which is the shape every
    historical-capture and fabrication regression fixture below
    exercises, and none of them is loosened by this change.

WHY THE MODEL'S OWN PROSE IS NEVER TRUSTED AS EVIDENCE: the live re-proof
(report.md Finding 7) caught claude-haiku-4-5 fabricating tool-call
output TWICE in a handful of calls -- once inventing a full JSON blob
claiming bash/read/write/edit/hooks existed when the real tool manifest
was empty, and once claiming Read/Write/Edit/"System Tools (implicit)"
existed alongside the two real settings tools, when neither was ever in
system/init's own `tools` field. _parse_transcript() below reads ONLY
structured `tool_use`/`tool_result` content blocks and the system/init
event's own `tools` list -- never the model's narrated text -- to decide
what actually happened. The `reply` text returned to the console UI is
purely conversational; `changes` is built exclusively from structured
tool_result payloads whose `status` field the real, unmodified
settings_console.apply_change() wrote.

Every `-p` invocation is a fresh subprocess (no persistent server); a
conversation is continued with `--resume <session_id>`, using the
session id `claude` itself returns -- there is no separate session
mapping to keep, unlike the API backend's in-memory message-history
list.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import NamedTuple, Optional

from spectra import config
from spectra.services import anthropic_key, settings_agent, sonic_usage
from spectra.services.settings_agent import SYSTEM_PROMPT, TOOLS, SettingsAgentUnavailable

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "settings-console"
TOOL_NAMES = tuple(sorted(f"mcp__{MCP_SERVER_NAME}__{t['name']}" for t in TOOLS))
CLI_TIMEOUT_S = 90

# How many short tool names a plain-language mismatch message/log line
# names before collapsing the rest to "+N more" -- the whole point of
# this cap is never dumping the two full, multi-hundred-entry manifests
# the pre-hardening 503 body used to (11 KB on the live incident).
_DRIFT_NAMES_SHOWN = 5


def _short_tool_name(qualified: str) -> str:
    """"mcp__settings-console__put_on_tv" -> "put_on_tv" -- for a message
    a human reads, never for comparison (TOOL_NAMES/init["tools"] both
    stay fully-qualified everywhere else)."""
    prefix = f"mcp__{MCP_SERVER_NAME}__"
    return qualified[len(prefix):] if qualified.startswith(prefix) else qualified


def _names_phrase(names) -> str:
    """A short, plain-language list of short tool names, capped at
    _DRIFT_NAMES_SHOWN -- "put_on_tv" or "foo, bar, +3 more", never the
    full qualified-name lists."""
    shown = sorted(_short_tool_name(n) for n in names)
    rest = len(shown) - _DRIFT_NAMES_SHOWN
    phrase = ", ".join(shown[:_DRIFT_NAMES_SHOWN])
    return f"{phrase}, +{rest} more" if rest > 0 else phrase


class _ManifestVerdict(NamedTuple):
    """outcome is one of "ok" (exact match), "degraded" (extra-only
    drift -- safe to proceed, see module docstring), or "refused" (every
    other mismatch shape). notice is None for "ok", else the short,
    plain-language sentence _verify_tool_manifest() either returns (for
    "degraded") or raises (for "refused")."""
    outcome: str
    notice: Optional[str]


def _classify_manifest(events: list[dict]) -> _ManifestVerdict:
    """Pure classification, never raises -- the ONE place the degrade-
    vs-refuse decision is made, shared by _verify_tool_manifest() (which
    acts on it) and _record_usage() (which only needs to TAG a usage
    record with it, never to act on it, even when the transcript as a
    whole later gets refused)."""
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    if init is None:
        return _ManifestVerdict("refused",
            "settings-agent CLI produced no system/init event -- refusing to trust this turn")

    actual = tuple(sorted(init.get("tools") or ()))
    if actual != TOOL_NAMES:
        expected_set, actual_set = frozenset(TOOL_NAMES), frozenset(actual)
        missing, extra = expected_set - actual_set, actual_set - expected_set
        servers = {s.get("name"): s.get("status") for s in (init.get("mcp_servers") or [])}
        if missing or servers != {MCP_SERVER_NAME: "connected"}:
            return _ManifestVerdict("refused",
                "settings-agent CLI tool manifest mismatch -- "
                f"missing: {_names_phrase(missing) if missing else '(none)'}; "
                f"extra: {_names_phrase(extra) if extra else '(none)'} "
                "-- refusing to trust this turn")
        # Extra-only drift, the one trusted server still connected -- see
        # module docstring's "A STALE RESTART MUST DEGRADE" section for
        # why this exact shape is safe to proceed past rather than refuse.
        return _ManifestVerdict("degraded",
            "Sonic is running in reduced mode: Disco Lights is running older "
            f"code than Sonic's tools (extra: {_names_phrase(extra)}). "
            "Restart Disco Lights to bring Sonic fully back.")

    servers = {s.get("name"): s.get("status") for s in (init.get("mcp_servers") or [])}
    if servers != {MCP_SERVER_NAME: "connected"}:
        return _ManifestVerdict("refused",
            f"settings-agent CLI mcp_servers was {servers!r}, expected only "
            f"{MCP_SERVER_NAME!r} connected -- refusing to trust this turn")
    return _ManifestVerdict("ok", None)


def _api_key_available() -> str:
    """Returns his API key, or raises SettingsAgentUnavailable carrying
    anthropic_key.missing_reason() -- the SAME fail-before-any-state-
    changes posture settings_agent._client() uses, and the same sentence
    every other Claude-calling feature shows, because both come from the
    one helper. Called before anything else in run_turn(), so an
    unconfigured key can never even reach the subprocess-launch code
    below, and there is nothing else for it to try: no subscription
    credential is read anywhere in this module (see the module
    docstring)."""
    key = anthropic_key.read()
    if not key:
        raise SettingsAgentUnavailable(
            f"Sonic cannot run: {anthropic_key.missing_reason()}")
    return key


def _workdir() -> Path:
    """The dedicated, empty, code-owned directory the `claude` subprocess
    itself runs from. Created if missing; REFUSES to proceed if it ever
    contains a stray .claude/, .mcp.json, or CLAUDE.md -- see module
    docstring point 1. This check runs on every call, not once at
    startup, so a file dropped in later (by hand, by a future script, by
    anything) is caught before the next turn rather than trusted forever
    from a stale one-time check."""
    path = config.settings_agent_cli_workdir()
    path.mkdir(parents=True, exist_ok=True)
    stray = sorted(p.name for p in path.iterdir()
                   if p.name in (".claude", ".mcp.json", "CLAUDE.md"))
    if stray:
        raise SettingsAgentUnavailable(
            f"settings-agent CLI workdir {path} is not clean (found {stray}) -- "
            "refusing to run a non-bare `claude -p` session against it, since "
            "non-bare mode auto-runs hooks/auto-connects MCP servers it finds "
            "in its working directory with no trust prompt")
    return path


def _mcp_config_json() -> str:
    """One inline JSON string naming exactly one MCP server -- built in
    code, every call, from this module's own constants, never read from a
    file a deploy step could let drift out of sync. --strict-mcp-config
    (passed alongside this in _argv()) refuses every OTHER MCP source, so
    this is the only one that can ever be live.

    ABSOLUTE SCRIPT PATH, NOT `-m` -- a live production defect (2026-08-15,
    found by firstmate): `claude -p` runs the MCP server it spawns with the
    PARENT `claude` process's own cwd (_workdir()'s dedicated clean
    directory -- see this module's docstring for why that has to stay
    empty), not a per-server `cwd` this dict used to declare and which
    turned out not to be honoured. `python -m spectra.services.
    settings_mcp_server` needs `spectra` resolvable via the CURRENT
    WORKING DIRECTORY before any of that module's own code runs, so from
    the clean workdir it failed with `ModuleNotFoundError: No module named
    'spectra'` -- the server never started, the handshake never happened,
    and the live tool manifest came back empty (the same failure the
    manifest check is built to catch, just from a real bug instead of a
    contrived one). An absolute path to the .py file sidesteps `-m`'s
    package-resolution step entirely (Python adds the SCRIPT's own
    directory to sys.path, not cwd); settings_mcp_server.py then inserts
    its own resolved repo root before importing spectra, which the
    package-resolution step alone can't do. Fixed and reproduced both ways
    by hand -- see that module's docstring. This still doesn't reopen the
    clean-workdir requirement: the `claude` process's own cwd, which
    governs ITS hook/`.mcp.json` auto-discovery, is untouched by any of
    this -- only the MCP server subprocess's own Python import resolution
    changed."""
    server_script = config.REPO_ROOT / "spectra" / "services" / "settings_mcp_server.py"
    return json.dumps({
        "mcpServers": {
            MCP_SERVER_NAME: {
                # sys.executable, not a bare "python" -- must resolve to
                # THIS process's own venv regardless of PATH at spawn time
                # (systemd units don't inherit an interactive shell's PATH).
                "command": sys.executable,
                "args": [str(server_script)],
                # D1: every tool call is forwarded to THIS process
                # (settings_agent.py MAIN-PROCESS DISPATCH). Declared here,
                # not only inherited, because an MCP client may hand a stdio
                # server a restricted environment.
                "env": {
                    settings_agent.DISPATCH_URL_ENV: settings_agent.dispatch_url(),
                    settings_agent.DISPATCH_TOKEN_ENV: settings_agent.DISPATCH_TOKEN,
                },
            },
        },
    })


def _argv(prompt: str, resume_session_id: Optional[str]) -> list[str]:
    argv = [
        config.settings_agent_cli_binary(),
        "-p", prompt,
        "--model", config.settings_agent_model(),
        "--system-prompt", SYSTEM_PROMPT,
        "--mcp-config", _mcp_config_json(),
        "--strict-mcp-config",
        "--tools", "",
        "--allowedTools", ",".join(TOOL_NAMES),
        "--output-format", "json",
        "--verbose",
    ]
    if resume_session_id:
        argv += ["--resume", resume_session_id]
    return argv


def _subprocess_env(api_key: str, workdir: Path) -> dict:
    """The child's environment: his API key explicitly set, every
    subscription credential removed, an isolated CLAUDE_CONFIG_DIR.

    THE POPS ARE THE POINT, and they are the exact inverse of what this
    function used to do (it set CLAUDE_CODE_OAUTH_TOKEN and popped the API
    key, because billing the subscription was then the whole object). Now
    the child cannot bill a subscription even on a host that still exports
    a token, because the token is not in its environment and
    CLAUDE_CONFIG_DIR is not the real ~/.claude -- so an ambient
    interactive `/login` session on this machine (there is one) cannot be
    picked up either. That is "no silent fallback" as a property of the
    process, not a promise in a comment; _verify_api_key_source() then
    re-checks the CLI's own report of what it actually used.

    IN THE ENVIRONMENT, NEVER IN ARGV -- an argv credential would be
    visible in every `ps` line on the host for the length of the call."""
    env = dict(os.environ)
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    env["ANTHROPIC_API_KEY"] = api_key
    env["CLAUDE_CONFIG_DIR"] = str(workdir / ".claude-config")
    env[settings_agent.DISPATCH_URL_ENV] = settings_agent.dispatch_url()
    env[settings_agent.DISPATCH_TOKEN_ENV] = settings_agent.DISPATCH_TOKEN
    # The CLI subprocess inherited NOTIFY_SOCKET and spoke to systemd as
    # if it were the unit's main PID (journal noise in the room proof).
    env.pop("NOTIFY_SOCKET", None)
    return env


def _verify_tool_manifest(events: list[dict]) -> Optional[str]:
    """Module docstring point 5 / "A STALE RESTART MUST DEGRADE" --
    re-checked on every call, not assumed from the launch flags alone.
    Delegates the actual decision to _classify_manifest() (shared with
    _record_usage() below, so the two can never disagree about what
    happened this turn) and then ACTS on it: "ok" returns None, "degraded"
    logs at WARNING and returns the short, plain-language notice instead
    of raising, "refused" logs the same way and raises
    SettingsAgentUnavailable with that notice as the message."""
    verdict = _classify_manifest(events)
    if verdict.outcome == "ok":
        return None
    logger.warning("settings-agent CLI tool manifest %s this turn: %s", verdict.outcome, verdict.notice)
    if verdict.outcome == "refused":
        raise SettingsAgentUnavailable(verdict.notice)
    return verdict.notice


API_KEY_SOURCE = "ANTHROPIC_API_KEY"


def _verify_api_key_source(events: list[dict]) -> None:
    """WHO ACTUALLY PAID FOR THIS TURN, checked on every single call
    against the CLI's own report rather than assumed from the environment
    we handed it. `claude -p --output-format json`'s system/init event
    carries `apiKeySource`, and a real call made the way _subprocess_env()
    makes it reports exactly "ANTHROPIC_API_KEY" (verified live, 2026-11-17,
    with total_cost_usd populated). Anything else present in that field
    means the CLI authenticated by some route we did not intend -- a
    subscription login, a keychain entry, a Bedrock/Vertex credential --
    and the Admiral's order says that is an error, not something to pass
    along quietly, so the whole turn refuses.

    WHY AN ABSENT FIELD IS A WARNING AND NOT A REFUSAL: the no-fallback
    guarantee does not rest on this check. It rests on the child's
    environment having no other credential in it at all
    (_subprocess_env()). This field is the independent DETECTOR on top of
    that, and a future CLI that stopped emitting it (or a hand-built
    transcript in the test suite, which is where most absent-field cases
    come from) must not turn a working feature off. It is logged at
    WARNING so a real disappearance is visible in the journal rather than
    silent.

    Runs AFTER _record_usage() and AFTER the tool-manifest check: tokens
    were genuinely spent either way, and a stale-manifest refusal is the
    older, more specific diagnosis of the two."""
    init = next((e for e in events
                 if e.get("type") == "system" and e.get("subtype") == "init"), None)
    reported = (init or {}).get("apiKeySource")
    if reported == API_KEY_SOURCE:
        return
    if reported in (None, ""):
        logger.warning(
            "settings-agent CLI reported no apiKeySource this turn -- cannot confirm "
            "the call billed his API key (the subprocess environment carries no other "
            "credential, see _subprocess_env)")
        return
    logger.warning("settings-agent CLI billed %r, expected %r", reported, API_KEY_SOURCE)
    raise SettingsAgentUnavailable(
        f"Sonic refused this turn: the `claude` CLI authenticated as {reported!r}, "
        f"not {API_KEY_SOURCE!r} — his API key must be what pays for Sonic, and a "
        "call that billed anything else is an error, not a fallback. Check "
        "ANTHROPIC_API_KEY / the key file on the service's environment.")


def _record_usage(events: list[dict]) -> None:
    """Real reported usage for the whole `-p` call, read off the final
    `result` event's own `usage`/`modelUsage`/`total_cost_usd` fields
    (report.md's live re-proof confirmed these are populated on real
    calls — see this module's fixture inventory) — never estimated. Runs
    BEFORE _verify_tool_manifest/_parse_transcript's own trust decisions:
    tokens were genuinely spent even on a turn whose transcript later gets
    refused, so usage is recorded first and independently. Skipped
    (nothing recorded) when there's no result event or it carries no
    `usage` key at all — that is the "runtime didn't report it" case
    sonic_usage.py's module docstring says never to paper over with a
    fabricated zero. Never raises — a broken usage record must never
    break a real chat turn.

    Tags the record with the SAME manifest verdict _verify_tool_manifest()
    would reach ("ok" / "degraded" / "refused"), via the shared, non-
    raising _classify_manifest() — real tokens were spent either way
    (hence this function still runs unconditionally, before that trust
    decision is acted on), but a refused turn must never be counted
    alongside a genuinely successful one in any later "how much usage
    actually got him an answer" reading of this log (2026-11-02
    hardening, data/sonic-jukebox-unresponsive/report.md's optional
    recommendation)."""
    final = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if final is None or "usage" not in final:
        return
    usage = final.get("usage") or {}
    model_usage = final.get("modelUsage") or {}
    model_name = next(iter(model_usage), None) or config.settings_agent_model()
    outcome = _classify_manifest(events).outcome
    try:
        sonic_usage.record(
            backend="cli", model=model_name,
            input_tokens=usage.get("input_tokens", 0) or 0,
            output_tokens=usage.get("output_tokens", 0) or 0,
            cache_creation_input_tokens=usage.get("cache_creation_input_tokens", 0) or 0,
            cache_read_input_tokens=usage.get("cache_read_input_tokens", 0) or 0,
            cost_usd=final.get("total_cost_usd"),
            session_id=final.get("session_id"),
            rounds=final.get("num_turns"),
            outcome=outcome,
        )
    except Exception:
        logger.exception("sonic-usage record failed (cli backend)")


def _parse_transcript(events: list[dict]) -> dict:
    """Structured-only parse -- see module docstring's "WHY THE MODEL'S
    OWN PROSE IS NEVER TRUSTED" section. `changes` comes exclusively from
    tool_result payloads whose own `status` field reads "applied" -- a
    property of the RESULT SHAPE (every write operation across both
    domains returns {"status": ..., ...}; every read operation doesn't),
    not a hardcoded tool name, so this generalizes to Sonic's whole
    cross-domain operation set (settings_agent.ALL_OPERATIONS) without a
    per-operation special case here. `reply` is the terminal result
    event's own text, shown to the user as conversation, never consulted
    to decide what changed -- EXCEPT for a degraded-manifest notice
    (below), which is prepended to it so the reduced-mode warning is
    visible in the one place a chat UI always renders without any
    frontend change: the reply area itself.

    Also the gate for WHO PAID: _verify_api_key_source() refuses a turn
    the CLI reports it billed to anything other than his API key."""
    degraded_notice = _verify_tool_manifest(events)
    _verify_api_key_source(events)

    tool_use_names: dict[str, str] = {}
    applied: list[dict] = []
    rejected: list[dict] = []
    for event in events:
        message = event.get("message") if event.get("type") in ("assistant", "user") else None
        content = (message or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tool_use_names[block.get("id")] = block.get("name", "")
            elif block.get("type") == "tool_result":
                if block.get("tool_use_id") not in tool_use_names:
                    continue
                raw = block.get("content")
                text = raw[0]["text"] if isinstance(raw, list) and raw and isinstance(raw[0], dict) else raw
                try:
                    result = json.loads(text) if isinstance(text, str) else text
                except (TypeError, ValueError):
                    continue
                if isinstance(result, dict) and "status" in result:
                    if result.get("status") == "applied":
                        applied.append(result)
                    else:
                        rejected.append(result)

    final = next((e for e in reversed(events) if e.get("type") == "result"), {})
    if final.get("is_error"):
        # The CLI's OWN words (an invalid/revoked key, a rate limit, a
        # credit balance too low) surfaced verbatim rather than flattened
        # into a generic failure -- redacted, because this is the branch a
        # rejected credential comes out of.
        raise SettingsAgentUnavailable(anthropic_key.redact(
            str(final.get("result") or "settings-agent CLI call failed")))

    reply = final.get("result", "")
    if degraded_notice:
        reply = f"{degraded_notice}\n\n{reply}" if reply else degraded_notice

    return {
        "session_id": final.get("session_id"),
        "reply": reply,
        "changes": applied,
        "rejected": rejected,
        "degraded": degraded_notice,
    }


async def run_turn(session_id: Optional[str], text: str) -> dict:
    """One user message in, through the real `claude -p` subprocess, out
    with the same {session_id, reply, changes} shape run_turn() returns
    in settings_agent.py -- spectra/api/settings_console.py doesn't need
    to know which backend answered."""
    api_key = _api_key_available()
    workdir = _workdir()
    argv = _argv(text, session_id)
    env = _subprocess_env(api_key, workdir)

    process = await asyncio.create_subprocess_exec(
        *argv, cwd=str(workdir), env=env,
        # stdin=DEVNULL is not cosmetic: without it, `claude -p` waits ~3s
        # for stdin data before proceeding ("no stdin data received in
        # 3s..." on stderr) -- caught live while building this module's
        # test fixtures. Every call would otherwise pay that tax.
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=CLI_TIMEOUT_S)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise SettingsAgentUnavailable("settings-agent CLI call timed out")

    if process.returncode not in (0, 1):
        # 1 is claude -p's own "run failed" exit code, still followed by a
        # parseable JSON result on stdout (e.g. an invalid API key, a
        # credit balance too low, a rate limit) -- that path is handled by
        # _parse_transcript's is_error branch, which surfaces the CLI's own
        # redacted message. Anything else means it never got that far.
        # redact() before the text goes anywhere a human or the web app
        # can read it: an invalid-key run is exactly when a CLI is most
        # likely to quote the credential it was handed back at us.
        detail = anthropic_key.redact(stderr.decode("utf-8", "replace"))[:500]
        raise SettingsAgentUnavailable(
            f"settings-agent CLI exited {process.returncode}: {detail}")

    try:
        events = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SettingsAgentUnavailable(f"settings-agent CLI produced unparseable output: {exc}") from exc
    if not isinstance(events, list):
        events = [events]

    _record_usage(events)
    return _parse_transcript(events)
