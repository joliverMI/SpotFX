"""SPECTRA paths and tunables.

SPECTRA owns storage/spectra/; everything else it reads (colour sets,
librosa profiles) is spot-effects storage, READ-ONLY by the bridge contract.
Module-level paths so executable specs can repoint them at temp dirs.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent

# SPECTRA_STORAGE_DIR: executable specs and rehearsals repoint the standalone
# process (python -m spectra) at a temp dir. Production leaves it unset —
# both worlds must see the same storage/spectra (the ownership record in
# fx/light_ownership.py has its own path constant and is NOT moved by this).
SPECTRA_STORAGE = Path(os.getenv("SPECTRA_STORAGE_DIR")
                       or REPO_ROOT / "storage" / "spectra")
SCENES_FILE = SPECTRA_STORAGE / "scenes.json"
SEQUENCER_FILE = SPECTRA_STORAGE / "sequencer.json"
DRIFT_PROFILES_FILE = SPECTRA_STORAGE / "drift_profiles.json"
GRADIENT2D_FILE = SPECTRA_STORAGE / "gradients2d.json"
ROOM_COLOR_FILE = SPECTRA_STORAGE / "room_color.json"
ROOM_CONTROLS_FILE = SPECTRA_STORAGE / "room_controls.json"
TRIGGERS_FILE = SPECTRA_STORAGE / "triggers.json"
# Provenance for the two trigger worlds — which fired-copy triggers came out
# of a storage/profiles/*.json SongProfile, and from which legacy event id.
# See spectra/services/profile_sync_ledger.py for why this is a sidecar and
# not a field on SpectraTrigger.
PROFILE_SYNC_LEDGER_FILE = SPECTRA_STORAGE / "profile_sync_ledger.json"
FIRE_HISTORY_FILE = SPECTRA_STORAGE / "fire_history.json"
# The Light Show (spectra/services/show_sets.py + show_output.py): his
# authored library and the runtime state are TWO files on purpose, so
# runtime churn (holds, baselines, later arms) can never damage his sets.
LIGHT_SHOW_SETS_FILE = SPECTRA_STORAGE / "light_show_sets.json"
LIGHT_SHOW_STATE_FILE = SPECTRA_STORAGE / "light_show_state.json"
# Show Sequences (spectra/services/show_sequence.py): his library of ordered,
# pre-armed sets and Waits. The RUN lives in light_show_state.json.
LIGHT_SHOW_SEQUENCES_FILE = SPECTRA_STORAGE / "light_show_sequences.json"
# Show Playlists (spectra/services/show_playlists.py): his programs keyed to
# the Spotify playlists he plays. The RUN lives in light_show_state.json.
LIGHT_SHOW_PLAYLISTS_FILE = SPECTRA_STORAGE / "light_show_playlists.json"
#: his dragged High/Low Trigger positions, per song (spectra/services/show_cues.py)
SHOW_CUES_FILE = SPECTRA_STORAGE / "show_cues.json"
# The drop detector's per-song sequences: what was detected (a regenerable
# cache, stamped) plus ONLY his edits to it (spectra/services/
# drop_sequences.py) — never stored as rows in triggers.json, the show_cues
# precedent.
DROP_SEQUENCES_FILE = SPECTRA_STORAGE / "drop_sequences.json"
# THE PER-EDIT LOG (drop-training plan, proposal 3): one appended record per
# drop edit of his, before and after, so the next training pass has HISTORY
# and not just the last-write `at` on each override
# (spectra/services/drop_edit_log.py). Separate from the store for the same
# reason SETTINGS_LOG_FILE is separate from the settings: an append-only
# audit trail must never grow the file every edit rewrites.
DROP_EDIT_LOG_FILE = SPECTRA_STORAGE / "drop_edit_log.json"
# HOUSE LIGHTING (spectra/services/house.py): his authored modes and the
# runtime "which mode, set by whom" record — two files for the same reason
# as the Light Show's pair.
HOUSE_MODES_FILE = SPECTRA_STORAGE / "house_modes.json"
HOUSE_STATE_FILE = SPECTRA_STORAGE / "house_state.json"
#: what the house layer last put on the fixtures (base levels, caps, withheld
#: fixtures, Hue areas held) — re-installed BEFORE the stack comes back up
#: after a restart, so the first frame is already the room's picture
#: (spectra/services/house_restart.py)
HOUSE_RESTART_FILE = SPECTRA_STORAGE / "house_restart.json"
#: HOUSE SEASONS (spectra/services/seasons.py): his dated overlays on those
#: modes. A library only; which season is ON lives in HOUSE_STATE_FILE with
#: the rest of the house's runtime record, so there is no third file.
SEASONS_FILE = SPECTRA_STORAGE / "seasons.json"
SHOW_LOG_FILE = SPECTRA_STORAGE / "show_log.json"
FEEDBACK_FILE = SPECTRA_STORAGE / "feedback.json"
SETTINGS_LOG_FILE = SPECTRA_STORAGE / "settings_log.json"
# Sonic's durable per-call token-usage record (spectra/services/
# sonic_usage.py) — the review page's "how much has Sonic used" figures.
# Real reported usage only, never estimated; see that module's docstring.
SONIC_USAGE_FILE = SPECTRA_STORAGE / "sonic_usage.json"
# Sung labels (lyrics plan step 3): the words a colour set or effect answers
# to when it is sung, and Claude's drafted meanings beside his corrections.
# spectra/services/sung_labels.py. Deliberately NOT a field on the colour-set
# file: SPECTRA never writes storage/color_sets.json (color_sets.py) and this
# holds his edits, so it is ours to keep.
SUNG_LABELS_FILE = SPECTRA_STORAGE / "sung_labels.json"
# One small file per song: Claude's latest reading of its lyrics, and his own
# edits kept apart from it so a re-read or a recapture can never touch them.
# spectra/services/lyric_matches.py.
LYRIC_MATCHES_DIR = SPECTRA_STORAGE / "lyric_matches"
# Word colours and imprints (lyrics plan step 4): which shows they are on for
# (off for every show unless he turns one on) and the three tuning settings.
# spectra/services/lyric_events.py.
LYRIC_EVENTS_FILE = SPECTRA_STORAGE / "lyric_events.json"
# The play of a switched-on show under way, and its play number, so a
# restart mid-song carries on with the same words (lyric_events.py,
# "THE ROLL"). Written only for a show switched on.
LYRIC_PLAYS_FILE = SPECTRA_STORAGE / "lyric_plays.json"
# Sonic's scene/flare change log (spectra/services/scene_console.py) — kept
# separate from SETTINGS_LOG_FILE so the two domains' audit trails never mix,
# matching scene_console.py never importing settings_console.py.
SCENE_AGENT_LOG_FILE = SPECTRA_STORAGE / "scene_agent_log.json"
# Sonic's backup-before-any-edit mechanism (2026-08-15 widening —
# overwrite_scene/restore_scene_backup/undo_last_scene_change):
# SCENE_BACKUPS_FILE is the bounded per-scene ring (last 10 edits);
# SCENE_GENESIS_FILE is the permanent, never-pruned snapshot of each scene
# as it stood before Sonic ever touched it. See scene_console.py's module
# docstring for why both exist and how they're verified, not just written.
SCENE_BACKUPS_FILE = SPECTRA_STORAGE / "scene_backups.json"
SCENE_GENESIS_FILE = SPECTRA_STORAGE / "scene_genesis.json"
# The device-preview strip's favourites + pause state (spectra/services/
# device_preview.py) — same small-store shape as ROOM_CONTROLS_FILE.
DEVICE_PREVIEW_FILE = SPECTRA_STORAGE / "device_preview.json"

# DEVICE_SETTINGS_FILE is SPECTRA's own per-device record store — settings a
# device carries that the vendored LedFX device config has no place for
# (today: timing_offset_ms, the per-device timing equalization). Same
# small-store shape as ROOM_CONTROLS_FILE; see
# spectra/services/device_settings.py.
DEVICE_SETTINGS_FILE = SPECTRA_STORAGE / "device_settings.json"
INTENSITY_SCALE_CACHE_FILE = SPECTRA_STORAGE / "intensity_scale_features.json"
INTENSITY_SCALE_MARKS_FILE = SPECTRA_STORAGE / "intensity_scale_marks.json"
# Per-virtual pre-dark effect snapshot (spectra/services/dark_light.py) — the
# "what was showing before Dark" record the Light transition replays, since
# clearing dark_lock alone restores nothing (see that module's docstring).
DARK_LIGHT_SNAPSHOT_FILE = SPECTRA_STORAGE / "dark_light_snapshot.json"
# The flare scrubbing-preview's LIVE hold (spectra/services/
# flare_preview_hold.py) — the pre-preview per-virtual snapshot a hold
# restores on close/heartbeat-timeout, persisted so a service restart mid-
# hold can land it back too (that module's own docstring has the mechanism).
FLARE_PREVIEW_HOLD_FILE = SPECTRA_STORAGE / "flare_preview_hold.json"
# The phone audio/visual-offset instrument (spectra/services/av_sync_*.py):
# AV_SYNC_MEASUREMENTS_FILE is the ONLY thing it ever persists — a bounded
# list of finished measurement RECORDS (numbers + the confidence statement),
# never audio, never video, never frames (privacy statement in the help
# topic "av-sync-page" and the av_sync_session.py module docstring).
# AV_SYNC_PATTERN_FILE is the flash-pattern driver's pre-pattern per-virtual
# snapshot, persisted for the same reason FLARE_PREVIEW_HOLD_FILE is: a
# restart mid-pattern must land the lights back, not strand them white.
AV_SYNC_MEASUREMENTS_FILE = SPECTRA_STORAGE / "av_sync_measurements.json"
AV_SYNC_PATTERN_FILE = SPECTRA_STORAGE / "av_sync_pattern.json"

# THE ROOM LIGHT-FIELD MAP (spectra/services/light_field.py) — per-emitter
# measured footprints: WHERE each emitter's light lands and how much, never
# where its LEDs are (spectra/models/room_map.py's docstring is the binding
# statement). Numbers only; no frames, no images, ever.
ROOM_MAPS_FILE = SPECTRA_STORAGE / "room_maps.json"
# The room-effects layer's authored effects (spectra/services/room_effects.py)
# — kind + knobs + which devices they drive. The running gains themselves are
# in-memory only; only the authored spec is durable.
ROOM_EFFECTS_FILE = SPECTRA_STORAGE / "room_effects.json"
#: THE ROOM MAP VIEW's hand placements (spectra/services/room_view.py): where
#: he put a fixture the camera could not place, per camera pose. The view's
#: only store — everything else it draws is read from ROOM_MAPS_FILE and
#: COMMISSIONING_FILE and never written back.
ROOM_VIEW_FILE = SPECTRA_STORAGE / "room_view.json"
#: The HOUSE PLAN view (spectra/services/house_plan.py). The map is the
#: house-map tool's own export, only ever replaced whole; the changes are
#: what he edited on that view and the map does not hold yet. Both describe
#: his house, so both stay under storage/ and out of this public repository.
HOUSE_PLAN_MAP_FILE = SPECTRA_STORAGE / "house_plan_map.json"
HOUSE_PLAN_CHANGES_FILE = SPECTRA_STORAGE / "house_plan_changes.json"
#: The commissioning ground-truth test's judged results (the frozen table,
#: bounded) — spectra/services/commissioning.py.
COMMISSIONING_FILE = SPECTRA_STORAGE / "commissioning.json"
#: The UNATTENDED CAPTURE QUEUE's per-item outcomes
#: (spectra/services/capture_queue.py), bounded and rewritten after every
#: item. It holds a SUMMARY per run, never a run's own record: the full map
#: lives in room_maps.json and the full judged table in commissioning.json,
#: and copying either in here would make the one file nobody watches the
#: unbounded one.
CAPTURE_QUEUE_FILE = SPECTRA_STORAGE / "capture_queue.json"

#: THE CAMERA HOST'S OWN PRESENCE RECORD (spectra/services/capture_health.py)
#: — one small row per capture machine, so a client that is NOT connected is
#: a read that names the machine, its build, its declared placement and when
#: it was last here, rather than the same silence as a client that never
#: existed. Bounded by row count (MAX_CLIENTS), written only when something
#: happens (a hello, a lever verdict, a close), and never consulted before a
#: light is driven: it reports, it does not gate.
CAPTURE_HEALTH_FILE = SPECTRA_STORAGE / "capture_health.json"

#: THE CALIBRATION RECORD — one file per calibration, `<id>.json`
#: (spectra/services/calibration_store.py). A DIRECTORY rather than one
#: bounded file because a calibration is a named, long-lived artefact with an
#: APPEND-ONLY lineage: they are created deliberately, one at a time, by a
#: human naming a pose, and each one's history grows for as long as he keeps
#: re-running it. A single-file store would either cap that history (losing
#: the one thing a lineage is for) or grow without bound in a file every read
#: has to parse whole.
#:
#: WHAT IS NOT IN HERE: footprints. A run records WHICH emitter ids it
#: produced; the measurements themselves stay in `ROOM_MAPS_FILE`, which
#: remains the live store, and provenance is resolved as a READ against it
#: (spectra/services/calibration_store.provenance). Copying grids in would
#: make two stores that disagree the moment a room is re-mapped.
CALIBRATIONS_DIR = SPECTRA_STORAGE / "calibrations"

#: THE NIGHT QUEUE — the capture queue he DECLARES IN ADVANCE for the
#: unattended overnight run (spectra/services/night_run.py). Exactly the
#: shape `capture_queue.parse_items` already validates, because a night
#: queue is the same list of button presses; declaring it is a human act
#: with a human's own hours to fix a typo in, which is the whole point of
#: it being declared rather than composed when the event arrives at 1am.
NIGHT_QUEUE_FILE = SPECTRA_STORAGE / "night_queue.json"
#: EVERY NIGHT, INCLUDING THE DECLINED ONES. A start event arriving while
#: SPECTRA does not hold the room is DECLINED by name and recorded here —
#: a normal outcome, not an error — so "did last night run?" is a read and
#: never a silence indistinguishable from the seam being broken.
NIGHT_RUNS_FILE = SPECTRA_STORAGE / "night_runs.json"
#: THE PRE-TAKE SNAPSHOT of the SELF-TAKING NIGHT (spectra/services/
#: night_take.py): the owner state a night found before it took the room,
#: and when. Written BEFORE the take and dropped on the way out, so its mere
#: PRESENCE at a cold start is proof a night was holding his room when this
#: process died — the one thing an in-memory record could never survive to
#: say. Same restart-survival shape (and the same reason) as
#: FLARE_PREVIEW_HOLD_FILE above.
NIGHT_TAKE_FILE = SPECTRA_STORAGE / "night_take.json"
#: THE WINDOW MARKER (spectra/services/night_window.py): River was asked to
#: power the sconce mains and hold his away automations, and has not yet
#: been told to put them back. Written only when a `window_open` was
#: actually SENT, so an unconfigured host writes nothing at all — and its
#: presence at a cold start is the one thing that can say a crashed night
#: left her holding. Same restart-survival shape, and the same reason, as
#: NIGHT_TAKE_FILE immediately above.
NIGHT_WINDOW_FILE = SPECTRA_STORAGE / "night_window.json"
#: THE REDARKEN SNAPSHOT (spectra/services/night_held_dark.py): a night
#: started on a room SPECTRA ALREADY HELD, with the engine live, and this is
#: the proof it put the show on paper for the capture — NEVER a take, NEVER
#: a change of owner (contrast NIGHT_TAKE_FILE, which is exactly that, for a
#: RELEASED room). Written before the engine goes dark, dropped on the way
#: out. Its presence at a cold start says a held room was mid-redarken when
#: this process died — ownership was never touched, so the ordinary cold
#: start's own resume_own_room() brings the show back; this snapshot exists
#: so that night's own record gets stamped rather than left reading
#: "running" forever. Same restart-survival shape as NIGHT_TAKE_FILE.
NIGHT_REDARKEN_FILE = SPECTRA_STORAGE / "night_redarken.json"

# The TESTING IN PROGRESS record (spectra/services/test_session.py): the
# DECLARED source of the room-visibility bar — {actor, reason, since_ms,
# expires_ms}; its other two sources (the live capture run, the auto fold)
# are read live and store nothing. Durable (not in-memory like
# preview_pause's own deadline) precisely so a SPECTRA restart mid-test
# cannot silently drop a live declaration and leave the bar down while his
# room is still being driven. Expiry is enforced at READ; nothing
# background prunes this file.
TEST_SESSION_FILE = SPECTRA_STORAGE / "test_session.json"

# THE KNOWN AUDIO BUFFER's raw series (spectra/services/known_buffer.py) —
# every reading River publishes, appended as JSONL and pruned on write to
# the last LOG_RETENTION_S. This is the DRIFT PICTURE: it exists to make a
# slowly-ramping buffer and its drains visible over days, which a single
# current value never can. JSONL rather than a capped JSON document
# because the common operation is "append one line" at River's 15 s
# period, and rewriting a whole document that often is the write cost the
# trigger store's docstring already warns about one store over.
KNOWN_BUFFER_LOG_FILE = SPECTRA_STORAGE / "known_buffer_log.jsonl"

# S3: SPECTRA's OWN fx config dir for the live device layer (seeded from the
# live LedFX config by scripts/seed_spectra_fx_live.py — never ~/.ledfx).
# The ownership record itself lives in fx/light_ownership.py (shared library:
# both worlds read one implementation).
FX_LIVE_CONFIG_DIR = SPECTRA_STORAGE / "fx-live"

# Music-analysis test bed (spectra/services/testbed_*.py, spectra/api/
# testbed.py) — a read-only comparison surface with ONE write exception
# (the reviewed push-to-real button). Its own directory, own retention
# policy, deliberately independent of production's `storage/audio_shapes/`
# and `settings.audio_wav_max_songs`/`librosa_service.manage_wav_retention()`
# — a pinned WAV lives here, in a copy, so production's LRU eviction (which
# only ever globs AUDIO_SHAPES_DIR) can never touch it. See
# testbed_audio.py's module docstring.
TESTBED_DIR = SPECTRA_STORAGE / "testbed"
TESTBED_AUDIO_DIR = TESTBED_DIR / "audio"
TESTBED_ANALYSIS_DIR = TESTBED_DIR / "analysis"
TESTBED_PINNED_FILE = TESTBED_DIR / "pinned_audio.json"
# Durable, bounded audit trail of every push-to-real promotion — the proof
# that a suggestion only ever reaches storage/spectra/triggers.json through
# a recorded, reviewed press. See testbed_promote.py.
TESTBED_PROMOTIONS_FILE = TESTBED_DIR / "promotions.json"
# TWO STORES, DELIBERATELY. The bounded log above is the HISTORY a human
# reads; this one is the PROVENANCE the scoring exclusion depends on, and
# it is NEVER truncated — a trigger id that ages out of the display log
# must not quietly re-enter the reference set it was excluded from. See
# testbed_promote.py's module docstring.
TESTBED_PROMOTED_IDS_FILE = TESTBED_DIR / "promoted_ids.json"


def handover_armed() -> bool:
    """The safety latch on the handover API: run_handover is refused unless
    the operator exports SPECTRA_HANDOVER_ARMED=1 for the process (see
    docs/SPECTRA_HANDOVER.md). The machinery is complete; ARMING it is the
    owner's word, deliberately outside any config file an agent might edit."""
    return os.getenv("SPECTRA_HANDOVER_ARMED", "") == "1"


# His own Anthropic API key, on THIS machine, placed by hand (mode 600) —
# the credential every Claude-calling feature in SPECTRA bills to, since
# the Admiral's 2026-11-17 order moved Sonic, the lyric readings and the
# sung labels off the subscription login and onto his API credits. A FILE,
# not a repo path and not a settings.py field: same posture as
# handover_armed(), a credential belongs outside anything this codebase's
# own agent-facing writes could touch, and a public repo must never carry
# it. Overridable per-process by SPECTRA_ANTHROPIC_API_KEY_FILE — that is
# what the test suite points at a path that does not exist, so no test can
# ever read his real key (tests/conftest.py's autouse fixture).
ANTHROPIC_API_KEY_FILE_DEFAULT = Path.home() / ".config" / "anthropic" / "api-key"


def anthropic_api_key_file() -> Path:
    """Where his API key lives on this machine. Read at CALL time, never
    cached at import, so rotating the key is a file edit with no code path
    that could keep serving the old one from a module global — the same
    posture night_run_token() documents."""
    override = os.getenv("SPECTRA_ANTHROPIC_API_KEY_FILE", "").strip()
    return Path(override).expanduser() if override else ANTHROPIC_API_KEY_FILE_DEFAULT


def settings_agent_api_key() -> str:
    """THE ONE READER of his Anthropic API key — Sonic (spectra/services/
    settings_agent.py and settings_agent_cli.py) and the lyric features
    (spectra/services/claude_text.py) all come through here, so there is a
    single place that decides what counts as configured.

    ANTHROPIC_API_KEY in the environment wins when it is set and non-empty
    (that is the route a service unit's own EnvironmentFile takes, and the
    route every existing test takes); otherwise the key is read fresh off
    anthropic_api_key_file(). Returns "" when neither is available —
    callers turn that into a stated, user-visible refusal via
    spectra/services/anthropic_key.py's `missing_reason()`, never a silent
    fallback to some other credential.

    Never logged, never returned to the web app, never put in an
    exception: spectra/services/anthropic_key.redact() exists for the one
    place a subprocess could echo it back at us."""
    from_env = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if from_env:
        return from_env
    try:
        return anthropic_api_key_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def settings_agent_model() -> str:
    return os.getenv("SPECTRA_SETTINGS_AGENT_MODEL", "claude-sonnet-5")


def night_run_token() -> str:
    """The shared secret Home Assistant presents on the night-run start and
    abort pushes (spectra/api/night_run.py).

    READ AT REQUEST TIME, never cached at import: rotating the secret is
    then a systemd `Environment=` edit and a restart, with no code path that
    could keep serving the old one from a module global. Same posture as
    `settings_agent_api_key()` and `handover_armed()` — a credential belongs
    in the environment, not in a file this app's own writes can touch, and
    absolutely not in the repository.

    UNSET MEANS THE SEAM IS SHUT, not open: `spectra/api/night_run.py`
    answers 401 to every push when this is empty, so a deploy that forgot to
    provision it fails closed and says so, rather than accepting anonymous
    starts."""
    return os.getenv("SPECTRA_NIGHT_RUN_TOKEN", "")


def switch_token() -> str:
    """The shared secret the switch between engines presents on stand-down
    and come-back (spectra/api/ownership.py). `night_run_token()`'s rules:
    from the environment only, read at request time, never logged.

    UNSET MEANS BOTH ROUTES ARE SHUT: each answers 401 to every call while
    this is empty. The release route needs no token: it is the panic
    handle."""
    return os.getenv("SPECTRA_SWITCH_TOKEN", "")


def night_self_take() -> bool:
    """THE ARMING LEVER on the SELF-TAKING NIGHT (spectra/services/
    night_take.py) — the Admiral's overrule of the no-room-take boundary,
    behind one env var that is ABSENT by default.

    Absent (the shipped state) means the night trigger behaves exactly as it
    always has: a start arriving while SPECTRA does not hold the room
    declines by name, records the decline, and touches nothing. The whole
    self-taking build lands green and takes NOTHING until this is worded.

    READ AT CALL TIME, never cached at import — `handover_armed()`'s and
    `night_run_token()`'s own posture, and for the same reason: arming is a
    systemd `Environment=` edit and a restart, with no module global that
    could keep serving a stale answer.

    DELIBERATELY NOT `SPECTRA_HANDOVER_ARMED`. That latch guards the
    interactive route, a hand change he presses between two worlds that may
    both be running; this is a different act with its own consent behind it.
    Two levers for one act is how a night silently fails to run for a reason
    nobody thinks to look at."""
    return os.getenv("SPECTRA_NIGHT_SELF_TAKE", "") == "1"


# ── THE PRE-TAKE PING (spectra/services/pretake_ping.py) ───────────────────
#
# River's snapshot watch needs to read his fixtures' state BEFORE SPECTRA
# changes any of them, at EVERY take of the room. All three knobs are read
# AT CALL TIME — `night_run_token()`'s own posture: repointing River's
# endpoint or retuning the settle is a systemd `Environment=` edit and a
# restart, never a module global that could keep serving a stale answer.

#: The settle SPECTRA waits after the ping so River's watch can read the
#: room, when `SPECTRA_PRETAKE_SETTLE_MS` is unset. 1.5s: long enough for a
#: local HA automation to fire and read a scene, short enough to be lost in
#: `handover.HUE_RELEASE_GRACE_S` (5s), which every take already spends.
PRETAKE_SETTLE_MS_DEFAULT = 1500

#: A malformed or absurd `SPECTRA_PRETAKE_SETTLE_MS` must not be able to
#: park a take. Zero is legal and means "ping, do not wait".
PRETAKE_SETTLE_MS_MAX = 30_000


def pretake_url() -> str:
    """The FULL URL of River's pre-take endpoint — SPECTRA POSTs to exactly
    this address and never appends a path of its own, so the route stays
    hers to name (`whisper_bridge_url()`'s posture with the STT bridge, one
    step further: there is not even a path convention to conform to).

    UNSET IS THE SHIPPED STATE AND MEANS INERT: `pretake_ping.before_take()`
    sends nothing, waits nothing, and every take is byte-identical to the
    one before this feature existed. It fails SILENT rather than closed on
    purpose — unlike `night_run_token()`, whose absence must refuse a push,
    a missing snapshot watch is River's business and may never be a reason
    SPECTRA cannot take the room.

    DELIBERATELY NO DEFAULT, unlike `whisper_bridge_url()`. Her endpoint is
    on the house network at a DHCP-reachable address (it was confirmed live
    at `http://192.168.40.145:8098/pretake` on 2026-09-06 — recorded here as
    a fact about a deploy, never as a value this code falls back to). Baking
    a host address into this repository is the pinned-by-location defect
    `fx/device_identity.py` exists to end one layer down: the day it moves,
    a default would keep announcing takes into an address that no longer
    means anything, and every ping would report `failed` for a reason nobody
    would look for in the code."""
    return os.getenv("SPECTRA_PRETAKE_URL", "").strip().rstrip("/")


def pretake_token() -> str:
    """The bearer SPECTRA presents on the pre-take POST, from the
    environment ONLY — never logged, never recorded, never read from a file
    this app's own writes could touch (`night_run_token()`'s rule).

    An empty token does NOT make the ping inert (that is `pretake_url()`'s
    job alone): the POST goes out without an `Authorization` header, River
    answers 401, and the take records a VISIBLE `failed` status and carries
    on. A missed snapshot said out loud beats a take that quietly skipped
    the ping because a secret was not provisioned."""
    return os.getenv("SPECTRA_PRETAKE_TOKEN", "")


def pretake_settle_ms() -> int:
    """How long a take waits between the ping and touching a fixture, so
    River's watch has a window to read the pre-take state.

    CLAMPED to [0, PRETAKE_SETTLE_MS_MAX] and falling back to the default on
    anything unparseable: this value sits on the critical path of every take
    of his room, so a typo in a systemd unit must cost at most 30 seconds
    and never an hour of held-dark room."""
    raw = os.getenv("SPECTRA_PRETAKE_SETTLE_MS", "").strip()
    if not raw:
        return PRETAKE_SETTLE_MS_DEFAULT
    try:
        value = int(float(raw))
    except ValueError:
        return PRETAKE_SETTLE_MS_DEFAULT
    return max(0, min(PRETAKE_SETTLE_MS_MAX, value))


# ── THE WINDOW (spectra/services/night_window.py + sconce_wait.py) ────────
#
# River powers the sconce mains off the `window_open` event; SPECTRA then
# WAITS for those fixtures to answer before it takes a room it would
# otherwise take dark. Read AT CALL TIME, `pretake_settle_ms()`'s own
# posture — retuning it is a systemd `Environment=` edit and a restart.

#: How long the run waits for its WLED fixtures to come up after the
#: window is opened, when `SPECTRA_WINDOW_WAIT_MS` is unset. 45s: a WLED
#: that has just had its mains restored has to boot, associate and take a
#: DHCP lease, which is seconds rather than tens of seconds on his network,
#: and the cost of waiting slightly too long is a later start where the
#: cost of waiting too little is a night measured in the dark.
WINDOW_WAIT_MS_DEFAULT = 45_000

#: A malformed or absurd value must not be able to park a night against the
#: 05:30 planned end. Zero is legal and is the documented OFF SWITCH: the
#: window is still opened and closed, and nothing is waited for or gated on
#: — a night then behaves exactly as it did before this feature existed.
WINDOW_WAIT_MS_MAX = 300_000


def window_wait_ms() -> int:
    """How long to wait for the run's own WLED fixtures to answer after the
    window is opened. Clamped to [0, WINDOW_WAIT_MS_MAX], falling back to
    the default on anything unparseable — this number sits on the critical
    path of every night, so a typo in a unit file must cost at most five
    minutes and never the whole window."""
    raw = os.getenv("SPECTRA_WINDOW_WAIT_MS", "").strip()
    if not raw:
        return WINDOW_WAIT_MS_DEFAULT
    try:
        value = int(float(raw))
    except ValueError:
        return WINDOW_WAIT_MS_DEFAULT
    return max(0, min(WINDOW_WAIT_MS_MAX, value))


def lyric_agent_model() -> str:
    """The model that reads lyrics and drafts colour meanings
    (spectra/services/claude_text.py). The same account, key and backend as
    Sonic; its own env var only so reading a whole library can be pointed at
    a cheaper model without changing Sonic's."""
    return os.getenv("SPECTRA_LYRIC_AGENT_MODEL", "") or settings_agent_model()


def settings_agent_backend() -> str:
    """"api" (default) or "cli" -- which settings_agent* module
    spectra/api/settings_console.py's POST /message dispatches to. BOTH
    bill his own API credits since the Admiral's 2026-11-17 order; the
    choice is now purely about TRANSPORT, not about who pays:

      "api" -- the Anthropic SDK, tools dispatched in-process
               (settings_agent.py).
      "cli" -- the real `claude` CLI in -p mode with the settings MCP
               server (settings_agent_cli.py), authenticated by
               ANTHROPIC_API_KEY in the subprocess environment. This is
               what his live instance runs.

    HISTORY, so the default's shape is not mistaken for a live safety
    latch: this used to default to "api" because the "cli" backend was
    subscription-authenticated (CLAUDE_CODE_OAUTH_TOKEN, data/spectra-
    console-subscription-backend/) and the captain's ruling then was that
    such a backend must never enable itself. That subscription path is
    GONE -- settings_agent_cli.py reads no OAuth token any more and
    strips every subscription credential out of the child environment --
    so the two backends differ only in transport, and neither can run
    without a configured API key (settings_agent_api_key())."""
    return os.getenv("SPECTRA_SETTINGS_AGENT_BACKEND", "api")


def settings_agent_cli_binary() -> str:
    return os.getenv("SPECTRA_SETTINGS_AGENT_CLI_PATH", "claude")


def settings_agent_cli_workdir() -> Path:
    """A dedicated, empty, code-owned working directory for the settings-
    agent CLI subprocess (spectra/services/settings_agent_cli.py) --
    never the repo root or any directory that might carry a stray
    .claude/settings.json, .mcp.json, or CLAUDE.md. This directory's
    cleanliness is the actual safety boundary against `claude -p`
    auto-running a hook or auto-connecting a stray MCP server it happens
    to find -- see settings_agent_cli.py's module docstring.

    STILL THE BOUNDARY AFTER THE 2026-11-17 MOVE TO API CREDITS, and
    deliberately so. Bare mode (which would skip hook/.mcp.json
    auto-discovery altogether) was impossible while this backend was
    subscription-authenticated -- "bare mode never reads OAuth
    credentials or the system keychain" -- and an API key IS readable in
    bare mode, so it is now technically available. It was NOT adopted in
    that change: the order was to change who pays, not to re-shape
    Sonic's live-proven tool loop, and swapping transports would put the
    whole MCP manifest/permission surface back in play unproven. The
    clean-workdir check therefore stays exactly as it was."""
    return SPECTRA_STORAGE / "settings-agent-cli-workdir"


def whisper_bridge_url() -> str:
    """Base URL (scheme://host:port) of the local-Whisper bridge
    spectra/services/transcription.py's transcribe() POSTs to. Verified
    address (2026-08-15): http://127.0.0.1:8090 — the bridge's own compose
    file defaults its STT_BRIDGE_PORT to 8090, so this default mirrors
    theirs rather than inventing a separate number. Still a configured
    value, not a literal buried in transcribe() — override with
    SPECTRA_WHISPER_BRIDGE_URL if the bridge ever moves.

    LOOPBACK ASSUMPTION, written down rather than left silent: 127.0.0.1
    only reaches the bridge because spectra.service runs as a plain
    systemd user unit directly on the same host the bridge publishes 8090
    on — no container boundary between them today. If SPECTRA is ever
    containerised, loopback stops resolving to the bridge and this needs
    the host's real address (or a shared network) — that failure would be
    silent (connection refused, indistinguishable from "bridge not
    started") unless whoever does the containerising reads this."""
    return os.getenv("SPECTRA_WHISPER_BRIDGE_URL") or "http://127.0.0.1:8090"


def kiosk_frame_ancestors() -> list[str]:
    """Origins allowed to embed SPECTRA in an `<iframe>` (the kiosk view,
    `/?kiosk=1` — song-layout-plan, data/ui-layout-plan/report.md's kiosk
    section), expressed as a `Content-Security-Policy: frame-ancestors`
    header value (`app.py`'s middleware). Default: the two Home Assistant
    origins River named for the wall kiosk (a Raspberry Pi 7in touchscreen
    dashboard tab, 2026-10-14) — both PLAIN HTTP, which is the whole
    reason this is a configured list rather than a blanket `*`: an HTTPS
    HA view (the phone app's remote access) refuses to embed a plain-HTTP
    iframe as mixed content, so that path is NOT covered here and isn't
    expected to be — the wall kiosk is unaffected, since it and SPECTRA
    are both plain HTTP on the same LAN. Override with
    SPECTRA_KIOSK_FRAME_ANCESTORS (space- or comma-separated) if River's
    addresses change; an empty override means "nobody may frame this"."""
    raw = os.getenv("SPECTRA_KIOSK_FRAME_ANCESTORS")
    if raw is None:
        return ["http://homeassistant.local:8123", "http://192.168.40.16:8123"]
    return [o for o in raw.replace(",", " ").split() if o]


# Read-only spot-effects storage (S2 formalizes this as the bridge).
COLOR_SETS_FILE = REPO_ROOT / "storage" / "color_sets.json"
PROFILES_DIR = REPO_ROOT / "storage" / "profiles"
AUDIO_SHAPES_DIR = REPO_ROOT / "storage" / "audio_shapes"
TRAINING_PROFILES_FILE = REPO_ROOT / "storage" / "training_profiles.json"
# services/analyzed_trigger_store.py's cache, one file per track_id — the
# Test Bed song list reads this read-only (spectra/services/testbed_marks.py)
# to surface a song that has analyzed triggers but no SPECTRA trigger_store
# row at all.
ANALYZED_TRIGGERS_DIR = REPO_ROOT / "storage" / "analyzed_triggers"

WEB_DIST = Path(__file__).parent / "web" / "dist"

# THE TV APP SHELL (data/tv-display-plan/plan.html PR 1.1) — its own small
# build (spectra/web/vite.tv.config.ts -> tv-dist), served at /spectra/tv/,
# never through the main SPA's bundle.
TV_DIST = Path(__file__).parent / "web" / "tv-dist"

# THE TV PROBE (data/tv-display-plan/plan.html PR 0.1): per-screen-id
# measurement results (browser/GPU info, the drawn-fps ladder, ping
# round-trips, the screensaver visibility log) — see
# spectra/services/tv_probe.py. Bounded, newest-last-seen kept.
TV_PROBE_FILE = SPECTRA_STORAGE / "tv_probe_results.json"

# "ONE TAP" (data/tv-display-plan/plan.html PR 1.6): the auto-open-at-
# night-start setting and the configured HA script entity — see
# spectra/services/tv_launch.py.
TV_LAUNCH_FILE = SPECTRA_STORAGE / "tv_launch.json"

# THE SYNCED VIDEO RECORDER (data/spectra-video-recorder-plan/report.md,
# wave 1): one directory per recording under RECORDINGS_DIR, each holding
# its own `manifest.json`, the read-only stereo tap of the house audio,
# the raw videos he uploaded and whatever a job produced from them. Media
# — never a repo file: `storage/spectra/` is gitignored in full
# (`.gitignore`), which is exactly why the recorder's files live here and
# nowhere else. RECORDER_SETTINGS_FILE holds the disk budget, the
# retention days and the two job thresholds — see
# spectra/services/recordings_store.py.
RECORDINGS_DIR = SPECTRA_STORAGE / "recordings"
RECORDER_SETTINGS_FILE = SPECTRA_STORAGE / "recorder.json"

# The other engine's address and the mirror switch
# (spectra/engine_port/settings.py). No file means the default address and
# the mirror off.
ENGINE_LINK_FILE = SPECTRA_STORAGE / "engine_link.json"


#: THE SHORT-EXPOSURE COMMISSIONING REGIME's one tunable — the fraction of
#: one camera frame interval a commissioning-grade run may command as its
#: integration time. `spectra/services/short_exposure.py` is the binding
#: statement for what it means and, more importantly, for what it is NOT:
#: the frame-interval bound it scales is derived from physics and the
#: device's own reported frame rate, this fraction is ANCHORED ON TWO
#: MEASURED POINTS from his kiosk Brio and is not derived from them.
#:
#: It is here rather than in `short_exposure.py` for one reason: the day a
#: live camera measures more points, the honest way to move it is a systemd
#: `Environment=` edit and a restart while the evidence is gathered, and a
#: code edit once it is settled. It is NEVER a knob to turn until a run
#: passes — a run that passes because the bar moved has measured nothing.
SHORT_EXPOSURE_FRACTION_DEFAULT = 0.25


def short_exposure_fraction() -> float:
    """The configured fraction, or the default on anything unparseable.

    READ AT CALL TIME, the posture every other lever in this file takes.
    Bounds are applied by `short_exposure.fraction()` — the one place that
    knows what a legal fraction is — so this only has to answer "what did
    the environment say"."""
    raw = os.getenv("SPECTRA_SHORT_EXPOSURE_FRACTION", "").strip()
    if not raw:
        return SHORT_EXPOSURE_FRACTION_DEFAULT
    try:
        return float(raw)
    except ValueError:
        return SHORT_EXPOSURE_FRACTION_DEFAULT


# ── THE OUTBOUND HOME ASSISTANT CLIENT (spectra/services/ha_client.py) ────
#
# Every other HA seam in this codebase is HA pushing IN (house.py's own
# "THE HA SEAM" — a mode, a fixture state, the mains). This is the first
# one that calls OUT: the Light Show's HA actions (volume absolute/
# relative, activate scene — spectra/services/show_actions.py's "ha"
# group), 2026-10-11.

def ha_url() -> str:
    """Base URL of Home Assistant's REST API — SPECTRA POSTs to
    `{ha_url()}/api/services/<domain>/<service>`.

    UNSET IS THE SHIPPED STATE AND MEANS INERT, `pretake_url()`'s own
    posture one module over: `ha_client.call_service()` sends nothing,
    opens no socket, and every HA action reports "Home Assistant is not
    configured" rather than failing silently or raising. DELIBERATELY NO
    DEFAULT, for the same reason `pretake_url()` has none — a committed
    host address is the pinned-by-location defect `fx/device_identity.py`
    exists to end one layer down, and River's real Home Assistant address
    is hers to move. Live use needs this AND `ha_token()` provisioned by
    River, outside this repository — never committed, never logged."""
    return os.getenv("SPECTRA_HA_URL", "").strip().rstrip("/")


def ha_token() -> str:
    """The bearer SPECTRA presents on every outbound Home Assistant call,
    from the environment ONLY — `pretake_token()`'s exact rule: never
    logged, never recorded, never read from a file this app's own writes
    could touch.

    An empty token does NOT make a call inert (that is `ha_url()`'s job
    alone): the POST goes out with no Authorization header, Home Assistant
    answers 401, and the step records a VISIBLE failure — a missing secret
    said out loud beats a call that quietly skipped because nothing was
    provisioned."""
    return os.getenv("SPECTRA_HA_TOKEN", "")
