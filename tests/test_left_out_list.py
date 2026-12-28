"""The automatic checks leave tests out by name (.github/test-deselect.txt),
and pytest ignores a name that matches nothing, so a renamed or deleted test
would leave its line behind unnoticed. Every name there still names a test.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LEFT_OUT = REPO / ".github" / "test-deselect.txt"


def test_every_left_out_name_is_still_a_test():
    names = [line for line in LEFT_OUT.read_text().splitlines()
             if line and not line.startswith("#")]
    if not names:
        return
    files = sorted({name.split("::")[0] for name in names})
    missing_files = [f for f in files if not (REPO / f).is_file()]
    assert not missing_files, f"left-out list names missing files: {missing_files}"
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
         "-o", "addopts=", "--collect-only", "-q", *files],
        cwd=REPO, capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout + out.stderr
    gone = sorted(set(names) - set(out.stdout.splitlines()))
    assert not gone, f"left-out names that no longer exist: {gone}"
