"""HOUSE SEASONS' whole-object-replace contract.

POST /api/house/seasons and the Seasons tab's save both send a COMPLETE
Season, by design (not a partial/PATCH update) — so a UI round-trip can
drop a field silently only if spectra/web/src/house/types.ts ever falls
behind spectra/models/season.py's own fields. This drives
scripts/check_season_types_contract.mjs, which parses the real TypeScript
AST, and compares its answer against each Pydantic model's own
`model_fields` — a declarative-contract check, not a text match.

Skipped (not failed) when spectra/web/node_modules hasn't been installed,
the same posture tests/test_spectra_web_typecheck.py already takes.
"""
from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = REPO / "spectra" / "web"
SCRIPT = REPO / "scripts" / "check_season_types_contract.mjs"


@pytest.mark.skipif(not (WEB_DIR / "node_modules").exists(),
                    reason="spectra/web/node_modules not installed")
def test_every_season_model_field_appears_in_its_ts_interface():
    from spectra.models.season import (DateAnchor, FlowOverlay, ModeOverlay,
                                       Season, SeasonWindow)

    result = subprocess.run(["node", str(SCRIPT)], cwd=WEB_DIR,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    ts_fields = json.loads(result.stdout)

    models = {"Season": Season, "ModeOverlay": ModeOverlay,
              "SeasonWindow": SeasonWindow, "DateAnchor": DateAnchor,
              "FlowOverlay": FlowOverlay}
    for name, model in models.items():
        missing = set(model.model_fields) - set(ts_fields[name])
        assert not missing, (
            f"{name}: spectra/web/src/house/types.ts is missing field(s) "
            f"{sorted(missing)} that spectra/models/season.py's {name} "
            f"carries — a UI round-trip would drop them silently")
