"""A test run never changes the checkout's stored state.

A checkout that the services run from holds live state in storage/spectra and
storage/fx. Importing this module (conftest does, before anything imports
`config` or `spectra`) does two things:

* points both storage roots at a temporary folder, through the environment
  variables the app already reads, so subprocesses follow;
* refuses any write this process attempts inside the checkout's own two
  folders, and keeps a record of it for conftest to fail on.

A subprocess is not covered by the second. The automatic checks run in a fresh
checkout and require both folders to be absent afterwards, which covers it.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROTECTED = tuple(os.path.realpath(REPO / "storage" / name) + os.sep
                  for name in ("spectra", "fx"))

_TEMP = Path(tempfile.mkdtemp(prefix="spotfx-test-storage-"))
atexit.register(shutil.rmtree, _TEMP, ignore_errors=True)
SPECTRA_TEMP = _TEMP / "spectra"
os.environ["SPECTRA_STORAGE_DIR"] = str(SPECTRA_TEMP)
os.environ["FX_CONFIG_DIR"] = str(_TEMP / "fx")

#: (audit event, path) of every write refused so far
refused: list[tuple[str, str]] = []

_WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_ONE_PATH = {"os.remove", "os.rmdir", "os.mkdir", "os.truncate",
             "os.chmod", "os.utime", "shutil.rmtree"}
_TWO_PATHS = {"os.rename", "os.link", "os.symlink"}


def _refuse_checkout_writes(event: str, args: tuple) -> None:
    if event == "open":
        if not args[2] & _WRITING:
            return
        paths = args[:1]
    elif event in _ONE_PATH:
        paths = args[:1]
    elif event in _TWO_PATHS:
        paths = args[:2]
    else:
        return
    for path in paths:
        if isinstance(path, int):
            continue
        full = os.path.realpath(os.fsdecode(path))
        if not (full + os.sep).startswith(PROTECTED):
            continue
        # `mkdir(exist_ok=True)` on a folder that is already there changes
        # nothing, and refusing it would break a read
        if event == "os.mkdir" and os.path.isdir(full):
            continue
        refused.append((event, full))
        raise PermissionError(
            f"a test may not change the checkout's stored state: {event} {full}")


sys.addaudithook(_refuse_checkout_writes)


def repoint_fixed_paths() -> None:
    """The two stores whose paths the environment does not move."""
    from fx import hue_scope, light_ownership

    light_ownership.OWNERSHIP_FILE = SPECTRA_TEMP / "ownership.json"
    hue_scope.SCOPE_FILE = SPECTRA_TEMP / "hue_scope.json"
