"""The service's two secrets are used only from a file no other account may open.

A follow-up to the review of #637: both token files were opened with a plain
`open()`, so their mode 600 was written in the installer and the service
document and held nowhere.  Both are now read through
`gates.read_plain(private=True)`, which `test_spectra_service_gates.py`
holds to its modes and owner; these tests hold the service to reading both
files through it.  The Home Assistant token is read once, when the service
starts; the switch's shared secret at every call, and its refusal is
`test_spectra_service_switch.py`'s.
"""
import os

import pytest

from ops.spectra_service.core import Service
from ops.spectra_service.records import Records
from tests.spectra_service_fakes import FakeHA, FakeSystem, FakeTap, build_service

SECRET = "correct-horse-battery-staple"


def write_secret(path, mode):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as file:
        file.write(SECRET + "\n")
    os.chmod(path, mode)        # whatever the umask took off at creation
    return str(path)


def started(settings):
    """A Service started on these settings, reading its Home Assistant token
    from `key_file` as the installed service does."""
    return Service(settings, system=FakeSystem(), ha=FakeHA(), tap=FakeTap(),
                   records=Records(settings, secrets_held=[]))


def test_both_secrets_are_used_from_their_own_files_at_mode_600(tmp_path):
    settings = build_service(tmp_path).config
    settings["key_file"] = write_secret(tmp_path / "ha_token", 0o600)
    settings["switch_token_file"] = write_secret(tmp_path / "switch_token", 0o600)
    service = started(settings)
    assert service.token == SECRET
    assert service.switch_token() == (SECRET, None)


def test_a_home_assistant_token_other_accounts_may_open_is_not_used(tmp_path, capsys):
    """Every switch then reads as unreadable, which every gate treats as
    closed, and the journal says which file and why, never what is in it."""
    settings = build_service(tmp_path).config
    settings["key_file"] = write_secret(tmp_path / "ha_token", 0o644)
    assert started(settings).token == ""
    journal = capsys.readouterr().err
    assert settings["key_file"] in journal and "(mode 644); it must be mode 600" in journal
    assert SECRET not in journal


@pytest.mark.parametrize("which", ["key_file", "switch_token_file"])
def test_neither_secret_is_read_through_a_symlink(tmp_path, which):
    """A link in the secret's place could aim the read at a file someone
    else chose, so it is not followed even to a file at mode 600."""
    settings = build_service(tmp_path).config
    real = write_secret(tmp_path / "elsewhere", 0o600)
    os.symlink(real, tmp_path / "linked")
    settings[which] = str(tmp_path / "linked")
    service = started(settings)
    if which == "key_file":
        assert service.token == ""
    else:
        token, why = service.switch_token()
        assert token == "" and why.startswith("it cannot be read (")
