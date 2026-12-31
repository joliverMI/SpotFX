"""The service's settings, and what it allows at all.

Everything the service may touch is named here, as data: the units it may
restart, the units it may only read, the API writes it will proxy, the
scripts it will run, the files it will show.  A verb that wants something
not on one of these lists is refused by the list, not by a branch
somewhere, so what the crew can reach is readable in one place.

NOTHING in this file is a secret.  The Home Assistant token is read at call
time from `key_file`; the path is configuration, the value never is.
"""
import json
import os

#: The Home Assistant helpers the service reads.  It never writes either.
CREW_ACCESS = "input_boolean.spectra_crew_access"
SLEEPING = "input_boolean.sleeping"

#: The no-switch-on window (local time), order 27's companion: between these
#: hours a take that would turn an off fixture on is refused outright.
NIGHT_START = (22, 30)
NIGHT_END = (8, 30)

DEFAULTS = {
    # Where it listens.  8740 was taken by another project's container
    # (soundscape-web, host network) on install; 8742 is not closed by the
    # wall either, and 8737 is House's.
    "port": 8742,
    "users": ["infinitary", "javi"],
    "owner": "javi",
    # His Home Assistant user id.  A tap from any other user is ignored.
    # Empty means no tap can ever be accepted, so every tap-gated verb is
    # refused until the installer is told his id.
    "owner_user_id": "",
    "notify_service": "mobile_app_javi_s_s25",
    # Home Assistant's address, set in config.json.  Unset, every switch
    # reads as unreadable, which counts as off.
    "ha_url": "",
    "key_file": "~/.config/spectra-service/ha_token",
    # The shared secret Disco Lights' stand-down and come-back routes check,
    # sent as a bearer and read at call time like the token above.
    "switch_token_file": "~/.config/spectra-service/switch_token",

    # The live checkout and the two apps.
    "repo": "/home/javi/SpotFX",
    "branch": "origin/master",
    # SPECTRA's standalone process (spectra/app.py's _standalone) mounts its
    # whole app under /spectra, exactly as spot-effects' reverse proxy does
    # on port 8000 — so the API is at :8010/spectra/api/..., never :8010/api/...
    "spectra_url": "http://127.0.0.1:8010/spectra",
    "spotfx_url": "http://127.0.0.1:8000",

    # Where it keeps its own things.  public_dir is world-readable so the
    # crew can read the logs it is allowed to read without a verb.
    "state_dir": "~/.local/state/spectra-service",
    "public_dir": "/var/tmp/spectra-service",

    # The House testing switch, judged exactly as data/house-testing/gate.py
    # judges it (see gates.py).
    "testing_dir": "/home/infinitary/house-dj/testing",
    # The announcements copy firstmate and the Admiral read.
    "channel_status": "/home/javi/fleet-spotfx/state/parent-replies.status",
    # His own held-deploy list, inside the live checkout's storage.
    "held_deploys": "storage/spectra/held_deploys.json",

    # The music player's compose folder, and the watchdog program whose
    # `--save-diag` keeps the player's state before a recreate destroys it.
    "player_compose_dir": "/home/javi/spotify-stack",
    "player_watchdog": "/home/javi/spotify-stack/watchdog/watchdog.py",
    # Where that program writes that it recreated the player itself.
    "player_watchdog_log": "/var/tmp/spotify-watchdog/watchdog.log",
    "player_watchdog_saves": "~/.local/state/spotify-watchdog/diag",
    # What the player is called where a person picks it as the source.
    "player_source": "Serenity",

    "tap_timeout": 600,
    "restart_wait": 600,
    "script_timeout": 900,
    "command_timeout": 300,
    "health_gap": 10,

    # Global dry-run mode.  True = every live verb reports what it would do
    # and changes nothing, whatever the request asked for.  The tests run
    # the whole service this way.
    "dry_run": False,

    # Emergency mode (report section 4, option A plus C).
    "emergency_unit": "com.getinfinitary.infinitary.work.service",
    "emergency_default_hours": 2.0,
    "emergency_max_hours": 8.0,
    "timezone": "America/New_York",
    # The absolute folders `files` may show.  Named here so an install, and
    # the test suite, can point it somewhere else; FILES_ABSOLUTE below is
    # what the live install uses.
    "files_absolute": None,
}

#: `restart`, and what a deploy may restart.  LedFX is deliberately absent:
#: the separate LedFX program is stopped and retired (report 7.2), so there
#: is no `restart ledfx` verb and a deploy never starts it.
RESTARTABLE = ("spectra", "spotfx", "spotfx-capture-lane", "spotfx-jukebox-guest")

#: The ones among them that drive no light and carry nobody's address but
#: their own, so restarting one is never announced as a change in the room.
DRIVE_NOTHING = ("spotfx-capture-lane", "spotfx-jukebox-guest")

#: The one compose service, and container, `music spotify-recreate` touches.
PLAYER = "spotify"
#: Seconds.  The recreate limit is the watchdog's own.  Its save stops itself
#: after about 30, so 60 only ends one that hangs.
PLAYER_WAIT = 180
PLAYER_SAVE_WAIT = 60
#: Seconds the call leaves between a recreate by the watchdog and its own:
#: the watchdog's own limit is one in this time.
PLAYER_REST = 600

#: `logs` may read these, and no others.
READ_UNITS = ("spotfx", "spectra", "spotfx-capture-lane", "spotfx-jukebox-guest",
              "spotify-watchdog")

#: `script` may run these, from the live checkout's `scripts/`.  Each one
#: is dry-run by default in its own right; `--apply` additionally needs his
#: tap and takes a storage snapshot first.
SCRIPTS = ("migrate_singles_to_pulse.py", "seed_house_lighting.py", "seed_seasons.py",
           "backfill_intensity_scale.py", "backfill_trigger_intensity.py",
           "backfill_param_defaults.py", "apply_retuned_drops.py")

#: `api` write allow-list: a POST/PUT/PATCH/DELETE passes only when its path
#: starts with one of these.  Everything that drives light directly is
#: absent on purpose — `take room` is the only door to the room.
API_WRITE_ALLOWED = (
    "/api/scenes", "/api/color-sets", "/api/colour-sets", "/api/house/modes",
    "/api/house/seasons", "/api/room-controls", "/api/settings-console",
    "/api/lyric-events", "/api/sung-labels", "/api/drops", "/api/drop-sequences",
    "/api/intensity-scale",
)

#: Refused on every method, including GET-shaped writes: these change the
#: room or the world, and the room has its own verb.
API_REFUSED = (
    "/api/ownership", "/api/engine/event", "/api/fire", "/api/light-show/run",
    "/api/handover", "/api/night", "/api/tv-launch", "/api/house-audio",
)

#: What `switch_export` reads for the copy step, below the live checkout:
#: (name, file, the top-level keys kept or None for all of it).  The LedFX
#: config keeps only its devices and virtuals; the rest of it is LedFX's
#: own state, integrations included, and is no part of a copy.
EXPORT_SOURCES = (
    ("light_settings", "storage/spectra/fx-live/config.json", ("devices", "virtuals")),
    ("delays", "storage/spectra/device_settings.json", None),
    ("roles", "storage/device_categories.json", None),
    ("house_modes", "storage/spectra/house_modes.json", None),
    ("seasons", "storage/spectra/seasons.json", None),
    # `fx/hue_scope.py`'s allow-list, without which no Hue bulb may be written.
    ("hue_allowed", "storage/spectra/hue_scope.json", ("lights",)),
)
#: Bytes: a source longer than this is named as unreadable, never cut.
EXPORT_MOST = 16_000_000

#: `files` may show these, below the live checkout unless the path is
#: absolute.  Key-like values are hidden in whatever it shows (redact.py).
FILES_ALLOWED = (
    "docs/", "data/", "AGENTS.md", "CLAUDE.md", "README.md", "QUICKSTART.md",
    "deploy/", "ops/", ".claude/skills/",
)

#: The handbook the service shows Infinitary is a PUBLISHED COPY, never the
#: live source: `scripts/publish_spectra_handbook.py` (javi-run, dry-run by
#: default) copies a given source folder here after a secrets scan, so what
#: this service can reach is always something that has already been scanned
#: and is not quietly updated by whatever is happening in the source folder
#: at the moment someone asks `files` for it.
HANDBOOK_DIR = "/home/javi/.local/share/spectra-service/handbook"

#: Absolute files `files` may show as well.  `~/.ledfx/config.json` is a
#: migration source and carries Hue usernames, so it is read through the
#: redactor like everything else.  A row ending in a glob (`*.conf`) grants
#: only the matching names directly in that one folder, never a subfolder —
#: `spotify-stack/` holds `spotify-config/`, with a live, reusable login
#: credential in it, and the loose `.conf` files are the only part of that
#: tree this service is meant to show.
FILES_ABSOLUTE = (
    HANDBOOK_DIR + "/",
    "/home/javi/.ledfx/config.json",
    "/home/javi/spotify-stack/*.conf",
)

#: Never shown, wherever they appear.  The service holds his keys so the
#: crew does not; showing one would undo the whole point.
FILES_CLOSED = (
    ".env", ".ssh", ".git-credentials", ".netrc", "anthropic", "ha.env",
    "ha_token", "switch_token", "credentials", "secrets", "id_rsa", "id_ed25519",
)

#: `emergency run`: refused outright.  Advisory in the same way the
#: PreToolUse hook is advisory (report section 4) — it catches the plain
#: forms; a crewmate that routes around it is not stopped, exactly as DJ is
#: not stopped today.  Said plainly so nobody reads it as a wall.
EMERGENCY_DENIED = (
    ".env", ".ssh", "anthropic/api-key", ".config/spectra", "fx-live/config.json",
    "git push", "git remote", "sudoers", "systemctl --user edit",
    "input_boolean.spectra_crew_access", "rm -rf", "shutdown", "reboot",
    "chmod", "chown", "docker rm", "docker stop",
)


def load_config(path):
    """DEFAULTS with `path`'s JSON on top, and `~` expanded where it matters."""
    with open(path) as file:
        settings = {**DEFAULTS, **json.load(file)}
    for key in ("state_dir", "key_file", "switch_token_file", "repo", "channel_status",
                "testing_dir", "player_watchdog_saves"):
        settings[key] = os.path.expanduser(settings[key])
    return settings
