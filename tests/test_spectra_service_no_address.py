"""The service ships no Home Assistant address (the ask: take the house's
real one out, and have the installer still work, or ask for it)."""
import os
import socket

from ops.spectra_service import config as conf
from ops.spectra_service import ha
from scripts import install_spectra_service as installer


def test_the_installer_asks_for_the_address_and_it_reads_as_off_until_set(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    makedirs = os.makedirs
    # The public folder is the one path outside HOME.
    monkeypatch.setattr(installer.os, "makedirs", lambda path, *a, **k: makedirs(
        path if path.startswith(str(tmp_path)) else tmp_path / "public", *a, **k))
    dialled = []
    monkeypatch.setattr(socket, "create_connection",
                        lambda *a, **k: dialled.append(a))

    assert installer.main(["--apply"]) == 0

    assert "PUT HIS HOME ASSISTANT ADDRESS AND USER ID IN IT" in capsys.readouterr().out
    settings = conf.load_config(tmp_path / ".config/spectra-service/config.json")
    for url in (settings["ha_url"], conf.DEFAULTS["ha_url"]):
        home = ha.HA(url, "a-token")
        assert home.state(conf.CREW_ACCESS) is None
        try:
            home.socket()
        except ha.HAError as error:
            assert str(error) == "Home Assistant has no address set"
        else:
            raise AssertionError("a socket opened with no address")
    # No address must never become this computer's own port 8123.
    assert dialled == []
