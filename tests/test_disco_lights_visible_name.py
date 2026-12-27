"""The web, TV and guest apps, and the Python messages they show, name the
product Disco Lights.

Javi's ask (2026-12-27, docs/SPECTRA_SPEC.md D9): rename Spectra to Disco
Lights for now, because the house avatar will be named Spectra — change
the name a person reads and nothing a program reads.

`scripts/check_disco_lights_name.mjs` builds the three apps with their own
vite configs, in memory, and reads every string the built code carries
plus each HTML shell and install manifest. It fails on any "Spectra" that
is not one of its typed leftovers (an address, a setting, a file or unit
name, a module path, the Spectra service, a one-word program key or a
hidden help search word), and on a page title, Apple title or installed
app name other than the new one.

`scripts/check_disco_lights_name_python.py` does the same for every string
in the product's Python code, with its own typed leftovers.

The built-apps check is skipped (not failed) when the frontend toolchain
isn't installed — the same posture as tests/test_absorb_page.py.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_disco_lights_name.mjs"
PYTHON_SCRIPT = REPO / "scripts" / "check_disco_lights_name_python.py"
VITE = REPO / "spectra" / "web" / "node_modules" / ".bin" / "vite"


@pytest.mark.skipif(
    not VITE.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + vite in spectra/web) not installed",
)
def test_built_apps_name_the_product_disco_lights_wherever_a_person_reads_it():
    result = subprocess.run(
        ["node", str(SCRIPT)], cwd=REPO, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, (
        f"check_disco_lights_name.mjs failed:\n{result.stdout}\n{result.stderr}"
    )


def test_python_messages_name_the_product_disco_lights_wherever_a_person_reads_it():
    """The same ask, for the messages the Python side sends and the pages
    show: API reasons, status lines, the TV probe page."""
    result = subprocess.run(
        [sys.executable, str(PYTHON_SCRIPT)], cwd=REPO,
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, (
        f"check_disco_lights_name_python.py failed:\n{result.stdout}\n{result.stderr}"
    )
