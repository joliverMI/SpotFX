"""Every temporary file or folder a test run makes lands in one folder that
the run removes.

Code under test, check scripts and the programs they start make their own
temporary folders (`tempfile.mkdtemp()`, node's `os.tmpdir()`, a browser's
profile) and many never remove them: a full run used to leave about 1,100
folders, about 330 MiB, at the top of /tmp. Importing this module (conftest
does, before anything else) makes one folder for the run inside pytest's own
base folder, `<system temp>/pytest-of-<user>/`, and points `tempfile` and
the TMPDIR, TEMP and TMP variables at it, so child programs follow. The
folder is removed when the run's interpreter exits, and a run that was
killed before it could remove its own is removed by the next run.

SPOTFX_KEEP_TEST_TMP=1 keeps the folder, as runs kept these files before,
for reading what a failed test left: the run prints where it is, and later
runs leave it alone.

pytest's own `tmp_path` folders stay where pytest always put them:
PYTEST_DEBUG_TEMPROOT pins its base to the system temp folder before the
redirect, and pytest keeps or removes those by its own retention rules.
"""
from __future__ import annotations

import atexit
import getpass
import os
import shutil
import sys
import tempfile
from pathlib import Path

KEEP_VARIABLE = "SPOTFX_KEEP_TEST_TMP"
PREFIX = "spotfx-tmp-"
KEPT_MARK = "KEPT"

SYSTEM = Path(os.environ.get("PYTEST_DEBUG_TEMPROOT")
              or tempfile.gettempdir()).resolve()
os.environ["PYTEST_DEBUG_TEMPROOT"] = str(SYSTEM)


def _pytest_base() -> Path:
    """The folder pytest makes its numbered base folders in, made the way
    pytest makes it (private to this account), so whichever of the two
    makes it first, it is the same folder."""
    try:
        user = getpass.getuser()
    except (ImportError, OSError, KeyError):
        user = "unknown"
    base = SYSTEM / f"pytest-of-{user}"
    try:
        base.mkdir(mode=0o700, exist_ok=True)
    except OSError:
        base = SYSTEM / "pytest-of-unknown"
        base.mkdir(mode=0o700, exist_ok=True)
    return base


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _remove_folders_of_ended_runs(base: Path) -> None:
    """A run's folder is named for its process; one whose process has ended
    was left by a run killed before its exit handler ran."""
    for folder in base.glob(PREFIX + "*"):
        pid = folder.name[len(PREFIX):].split("-", 1)[0]
        if (pid.isdigit() and not _alive(int(pid))
                and not (folder / KEPT_MARK).exists()):
            shutil.rmtree(folder, ignore_errors=True)


def _remove(folder: Path) -> None:
    if os.environ.get(KEEP_VARIABLE) == "1":
        (folder / KEPT_MARK).touch()
        print(f"\n{KEEP_VARIABLE}=1: this run's temporary files are kept in "
              f"{folder}", file=sys.stderr)
        return
    shutil.rmtree(folder, ignore_errors=True)


_base = _pytest_base()
_remove_folders_of_ended_runs(_base)
FOLDER = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-", dir=_base))
for _name in ("TMPDIR", "TEMP", "TMP"):
    os.environ[_name] = str(FOLDER)
# gettempdir() above cached the system folder; set what it returns from now on
tempfile.tempdir = str(FOLDER)
atexit.register(_remove, FOLDER)
