"""A test that reads his live data skips, with its reason, when this account
may not read that data, as it does when the data is absent; a second account
on his machine failed with permission denied instead (tests/live_files.py)."""
from __future__ import annotations

import os

import pytest

from tests.live_files import why_unreadable

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads every file whatever its mode")


@pytest.fixture
def library(tmp_path):
    folder = tmp_path / "owner" / "audio_shapes"
    folder.mkdir(parents=True)
    for name in ("song.json", "song.npz"):
        (folder / name).write_text("{}")
    yield folder
    # pytest must be able to remove tmp_path again
    for path in (tmp_path / "owner", folder):
        path.chmod(0o700)
    for path in folder.iterdir():
        path.chmod(0o600)


def test_a_readable_library_is_read(library):
    assert why_unreadable(library, "*", what="his shapes library") is None


def test_an_absent_library_skips_as_not_on_this_machine(tmp_path):
    assert (why_unreadable(tmp_path / "nowhere", "*", what="his shapes library")
            == "his shapes library is not on this machine")


def test_a_library_inside_a_folder_this_account_may_not_enter_skips(library):
    library.parent.chmod(0o000)
    assert (why_unreadable(library, "*", what="his shapes library")
            == "this account may not read his shapes library")


def test_a_library_this_account_may_not_list_skips(library):
    library.chmod(0o300)
    assert (why_unreadable(library, "*", what="his shapes library")
            == "this account may not read his shapes library")


def test_a_library_with_a_file_this_account_may_not_read_skips(library):
    (library / "song.npz").chmod(0o000)
    assert (why_unreadable(library, "*", what="his shapes library")
            == "this account may not read 1 of the 2 files of his shapes library")
    assert why_unreadable(library, "*.json", what="his profiles") is None
