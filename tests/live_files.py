"""Why a folder of his live data cannot be read here, for the few tests that
read it where it lives.

Such a test skips when the data is not on the machine running it. Where the
data is there but this account may not read it (another person's home
folder, read by a second account), the same test skips with that reason
instead of failing with permission denied.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def why_unreadable(folder: Path, pattern: str, *, what: str) -> Optional[str]:
    """None when this account may read `folder` and every file in it that
    matches `pattern`; otherwise the sentence a test skips with, naming the
    data as `what`."""
    try:
        if not folder.is_dir():
            return f"{what} is not on this machine"
        # Path.glob passes over a folder it may not list, as if empty
        os.listdir(folder)
        files = sorted(folder.glob(pattern))
    except PermissionError:
        return f"this account may not read {what}"
    refused = [path for path in files if not os.access(path, os.R_OK)]
    if refused:
        return (f"this account may not read {len(refused)} of the "
                f"{len(files)} files of {what}")
    return None
