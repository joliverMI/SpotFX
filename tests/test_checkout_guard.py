"""A full test run leaves a checkout's storage/spectra and storage/fx alone,
so that running the suite where live state is kept can never change it
(tests/checkout_guard.py).
"""
from __future__ import annotations

import subprocess
import sys

import pytest

import checkout_guard


def test_a_write_into_the_checkouts_storage_is_refused_and_recorded():
    target = checkout_guard.REPO / "storage" / "spectra" / "guard-probe.json"
    seen = len(checkout_guard.refused)
    with pytest.raises(PermissionError):
        target.write_text("{}")
    attempts = checkout_guard.refused[seen:]
    del checkout_guard.refused[seen:]      # this one is the point of the test
    assert attempts, "a refused write must be recorded for the run to fail on"
    assert not target.exists()


def test_the_app_and_its_subprocesses_store_outside_the_checkout():
    out = subprocess.run(
        [sys.executable, "-c",
         "from config import settings; from spectra import config as c; "
         "print(c.ROOM_CONTROLS_FILE); print(settings.fx_config_dir)"],
        cwd=checkout_guard.REPO, capture_output=True, text=True, check=True)
    for path in out.stdout.split():
        assert not path.startswith(str(checkout_guard.REPO)), path
