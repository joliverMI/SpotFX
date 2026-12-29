"""The pages that change with which system holds the lights, in a real
browser: the goal of "Update the pages for the two systems" asks that, on the
new system with a stand-in engine, each changed control is pressed and its
request checked (the Devices and AV Sync timing saves; the House chip's tap,
hold and double tap), and that today's system keeps switching today's house
lighting. scripts/render_two_systems.py does the pressing and the checking;
it skips, saying why, without a built harness or a Chromium."""
from __future__ import annotations

import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_each_changed_control_sends_its_request_to_the_system_holding_the_lights():
    result = subprocess.run([sys.executable, str(REPO / "scripts" / "render_two_systems.py")],
                            cwd=REPO, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
