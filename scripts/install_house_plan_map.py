#!/usr/bin/env python3
"""Put a new house-map export where the Live view's House plan reads it.

    python3 scripts/install_house_plan_map.py <export.json>

Run from the live checkout. The check, the backup and the replace are
spectra/services/house_plan.py's `install_map`; no restart is needed. The
export describes the house and never goes into this repository.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from spectra.services import house_plan  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        version = house_plan.install_map(Path(argv[0]))
    except (OSError, house_plan.HousePlanError) as exc:
        print(f"not installed: {exc}", file=sys.stderr)
        return 1
    print(f"installed map_version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
