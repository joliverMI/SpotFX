"""The pages that change with which system holds the lights, in a real
browser: the goal of "Update the pages for the two systems" asks that, on the
new system with a stand-in engine, each changed control is pressed and its
request checked (the Devices and AV Sync timing saves; the House chip's tap,
hold and double tap), and that today's system keeps switching today's house
lighting. scripts/render_two_systems.py does the pressing and the checking.

A machine that cannot run it (no built or a stale harness, no Chromium) is a
skip that says why, and in CI a failure: the review of this check asked
that it never pass without running, and CI builds the harness first.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "render_two_systems.py"


def _skipped_status() -> int:
    sys.path.insert(0, str(SCRIPT.parent))
    import render_two_systems
    return render_two_systems.SKIPPED


def test_each_changed_control_sends_its_request_to_the_system_holding_the_lights():
    result = subprocess.run([sys.executable, str(SCRIPT)],
                            cwd=REPO, capture_output=True, text=True, timeout=300)
    if result.returncode == _skipped_status():
        reason = next((line for line in result.stdout.splitlines()
                       if line.startswith("SKIP:")), "SKIP: no reason printed")
        if os.environ.get("CI"):
            pytest.fail(f"the page check did not run: {reason}")
        pytest.skip(reason)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
