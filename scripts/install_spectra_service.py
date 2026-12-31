#!/usr/bin/env python3
"""Install (or update) the Spectra service from this checkout.  Owner action.

    python3 scripts/install_spectra_service.py                 # say what it would do
    python3 scripts/install_spectra_service.py --apply         # copy the files
    python3 scripts/install_spectra_service.py --apply --enable-commands

DRY RUN IS THE DEFAULT.  Without `--apply` nothing is written and the script
only prints what would change.

It copies `ops/spectra_service/` to `~/.local/libexec/spectra-service/` and
`deploy/spectra-service.service` to `~/.config/systemd/user/`, writes a
starting `~/.config/spectra-service/config.json` if there is none, and makes
the state and public folders.

IT NEVER STARTS OR RELOADS ANYTHING.  `daemon-reload`, `enable` and `start`
are printed for the owner to run, because starting a service that can
restart SPECTRA is his action, not a script's.  It also never creates the
Home Assistant helper `input_boolean.spectra_crew_access`, never writes a
token, and never changes a permission outside the folders it makes: the
service is installed with crew access OFF and stays that way until he turns
the switch on in Home Assistant.

The installed config carries NO SECRET.  `key_file` names where his Home
Assistant token lives, and `switch_token_file` where the shared secret for
Disco Lights' stand-down and come-back lives; each value is read at call
time and never copied here.
"""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = "ops/spectra_service"
UNIT = "deploy/spectra-service.service"
LIBEXEC = "~/.local/libexec/spectra-service"
UNIT_HOME = "~/.config/systemd/user"
CONFIG_HOME = "~/.config/spectra-service"

STARTING_CONFIG = {
    "port": 8742,
    "users": ["infinitary", "javi"],
    "owner": "javi",
    "owner_user_id": "PUT HIS HOME ASSISTANT USER ID HERE",
    "notify_service": "mobile_app_javi_s_s25",
    "ha_url": "PUT HIS HOME ASSISTANT ADDRESS HERE",
    "key_file": "~/.config/spectra-service/ha_token",
    "switch_token_file": "~/.config/spectra-service/switch_token",
    "repo": "/home/javi/SpotFX",
    "branch": "origin/master",
    "dry_run": False,
}


def say(words):
    print(words, flush=True)


def copy_tree(source, target, apply):
    """Copy the package, leaving nothing of an older version behind."""
    if not apply:
        count = sum(len(names) for _, _, names in os.walk(source))
        say(f"would copy {count} files: {source} -> {target}")
        return
    if os.path.isdir(target):
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    say(f"copied {source} -> {target}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the files (default: say only)")
    parser.add_argument("--enable-commands", action="store_true",
                        help="also print the systemctl commands to run by hand")
    args = parser.parse_args(argv)
    apply = args.apply

    libexec = os.path.expanduser(LIBEXEC)
    units = os.path.expanduser(UNIT_HOME)
    config_home = os.path.expanduser(CONFIG_HOME)
    config_path = os.path.join(config_home, "config.json")

    source = os.path.join(HERE, CODE)
    if not os.path.isdir(source):
        say(f"{source} is not here; run this from the checkout")
        return 2

    for folder, mode in ((os.path.dirname(libexec), 0o755), (units, 0o755),
                         (config_home, 0o700),
                         (os.path.expanduser("~/.local/state/spectra-service"), 0o700),
                         ("/var/tmp/spectra-service", 0o755)):
        if apply:
            os.makedirs(folder, mode=mode, exist_ok=True)
            say(f"folder {folder}")
        else:
            say(f"would make {folder}")

    # The package lives under an `ops` folder so `-m ops.spectra_service.server`
    # finds it from the unit's working directory.
    copy_tree(source, os.path.join(libexec, "ops", "spectra_service"), apply)
    init = os.path.join(libexec, "ops", "__init__.py")
    if apply:
        with open(init, "w") as file:
            file.write('"""Installed copy of the Spectra service; see the SpotFX repository."""\n')
    else:
        say(f"would write {init}")

    unit_target = os.path.join(units, "spectra-service.service")
    if apply:
        shutil.copy2(os.path.join(HERE, UNIT), unit_target)
        say(f"copied {UNIT} -> {unit_target}")
    else:
        say(f"would copy {UNIT} -> {unit_target}")

    version = os.path.join(libexec, "ops", "spectra_service", "version")
    head = os.popen("git -C %s rev-parse HEAD" % HERE).read().strip() if apply else ""
    if apply:
        with open(version, "w") as file:
            file.write(head + "\n")
        say(f"version {head[:12]}")

    if os.path.exists(config_path):
        say(f"{config_path} is already there; left as it is")
    elif apply:
        with os.fdopen(os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump(STARTING_CONFIG, file, indent=2, sort_keys=True)
        say(f"wrote {config_path} — PUT HIS HOME ASSISTANT ADDRESS AND USER ID IN IT before starting")
    else:
        say(f"would write {config_path} (a starting config, no secret in it)")

    say("")
    say("NOT DONE BY THIS SCRIPT, on purpose:")
    say("  * the Home Assistant token file (~/.config/spectra-service/ha_token, mode 600)")
    say("  * before the first switch (a deploy needs neither): the switch's shared secret file")
    say("    (~/.config/spectra-service/switch_token, mode 600), and the same value as")
    say("    SPECTRA_SWITCH_TOKEN for spectra.service through a drop-in EnvironmentFile, never the")
    say("    checked-in unit; while either is missing, stand-down and come-back refuse")
    say("  * mode 600 on both token files, owned by the account the service runs as: the service")
    say("    uses neither otherwise, and says why (the switch's secret in its refusal, the Home")
    say("    Assistant token in its journal at start)")
    say("  * the helper input_boolean.spectra_crew_access — House creates it; leave it OFF")
    say("  * ha_url in the config (Home Assistant's address; without it every switch is unreadable)")
    say("  * owner_user_id in the config (his Home Assistant user id; without it no tap is accepted)")
    say("  * starting the service")
    if args.enable_commands or not apply:
        say("")
        say("To start it, he runs, by hand:")
        say("  systemctl --user daemon-reload")
        say("  systemctl --user enable --now spectra-service")
        say("  systemctl --user status spectra-service")
    if not apply:
        say("")
        say("Nothing was written.  Add --apply to install.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
