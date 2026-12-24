"""Seed SPECTRA's live fx config dir (storage/spectra/fx-live) from a config
file you NAME — the go-day step that gave the S3 device layer its real
device/virtual definitions (docs/SPECTRA_HANDOVER.md, preparation).

THE SOURCE IS NO LONGER DEFAULTED. It used to default to the retired LedFX
install's own `~/.ledfx/config.json`; that program is gone (the Admiral,
2026-12-24: "we don't ever use the old spotfx world or old ledfx, only
spectra") and its config is a pre-SPECTRA snapshot, so re-running this
script against it would overwrite SPECTRA's live device layer with stale
definitions. Pass `--source` explicitly — a backup of
storage/spectra/fx-live/config.json is the ordinary answer today, and the
go-day seeding is history.

Reads the source config READ-ONLY, validates it against the vendored
CORE_CONFIG_SCHEMA, reports device types (flagging any outside the vendored
driver set — those are skipped by the device registry at start with a
warning, not an error), and writes a verbatim copy. It never starts a host —
starting real devices is the handover orchestrator's job, behind the
ownership gate.

ONE EXCEPTION TO "VERBATIM": `global_brightness` is always written as
1.0 (`fx/config.py`'s own schema default — nothing in the live render
code wants it below 1.0), regardless of what the source holds. A source
carrying a lower value has a pre-SPECTRA leftover with no UI or API
anywhere in SPECTRA to change it afterward (pixel-brightness-chain
report, §5/§9) — a seed copying it verbatim silently dims every
fixture, and a FUTURE re-seed carrying this script forward must not be
able to reintroduce that even after `scripts/fix_global_brightness.py`
has corrected it once.

Dry-run by default; --apply writes. Idempotent (a re-run overwrites with the
fresh source state).

Run from repo root:
    .venv/bin/python scripts/seed_spectra_fx_live.py --source <config.json> [--apply]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True,
                        help="the config.json to copy from (no default: see "
                             "this script's docstring)")
    parser.add_argument("--apply", action="store_true",
                        help="write the config (default: dry-run report only)")
    args = parser.parse_args()

    from fx.config import CORE_CONFIG_SCHEMA
    from fx.host import VENDORED_DEVICE_TYPES
    from spectra import config as scfg

    source = Path(args.source).expanduser()
    raw = json.loads(source.read_text())
    validated = CORE_CONFIG_SCHEMA(raw)

    devices = raw.get("devices", [])
    virtuals = raw.get("virtuals", [])
    foreign = sorted({d.get("type") for d in devices} - VENDORED_DEVICE_TYPES)
    print(f"source: {source}")
    print(f"  configuration_version: {raw.get('configuration_version')}")
    print(f"  devices: {len(devices)} "
          f"({sorted({d.get('type') for d in devices})})")
    print(f"  virtuals: {len(virtuals)}")
    if foreign:
        print(f"  WARNING: device types outside the vendored set (skipped at "
              f"host start): {foreign}")
    print(f"  schema: valid ({len(validated)} top-level keys)")

    source_gb = raw.get("global_brightness")
    if source_gb != 1.0:
        print(f"  global_brightness: source has {source_gb!r} — writing "
              f"1.0 (not a verbatim copy, see this script's own docstring)")
        raw["global_brightness"] = 1.0

    dest = scfg.FX_LIVE_CONFIG_DIR / "config.json"
    if not args.apply:
        print(f"dry-run: would write {dest} (pass --apply)")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, indent=2))
    os.replace(tmp, dest)
    print(f"wrote {dest}")


if __name__ == "__main__":
    main()
