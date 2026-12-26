"""The Live view's House plan position table (spectra/web/src/live/housePlan.ts).

`scripts/check_house_plan.mjs` states the intent and drives the real module;
this runs it on every full test run. Skipped, not failed, without the frontend
toolchain.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_house_plan.mjs"
ESBUILD = REPO / "spectra" / "web" / "node_modules" / ".bin" / "esbuild"


@pytest.mark.skipif(
    not ESBUILD.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + esbuild in spectra/web) not installed",
)
def test_the_plan_lights_only_what_has_a_place():
    result = subprocess.run(
        ["node", str(SCRIPT)], cwd=REPO, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, f"check_house_plan.mjs failed:\n{result.stdout}\n{result.stderr}"
