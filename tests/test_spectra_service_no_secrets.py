"""This is a PUBLIC repository, and the Spectra service is the thing that
holds his keys so the crew does not.  So: nothing key-shaped in `ops/`.

The check walks every text file under `ops/` and the service's own unit and
installer, and refuses a value that `redact.looks_like_key` calls a key.  It
is the same predicate the service uses to hide values from its logs, so a
value this check lets through is also one the logs would print — the two
cannot drift apart.

If this fails on something harmless, the fix is to not write an opaque
32-character literal in this package, not to loosen the predicate.
"""
import os
import re

import pytest

from ops.spectra_service import redact

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHED = ["ops", "deploy/spectra-service.service", "scripts/install_spectra_service.py",
           "docs/agents/spectra-service.md"]
TEXT = re.compile(r"\.(py|md|service|json|txt|cfg|ini|sh|toml)$")
#: A quoted or assigned value, which is where a committed key would sit.
VALUES = re.compile(r"""["']([^"'\n]{16,})["']|=\s*([^\s"'\n]{16,})""")

#: Opaque-looking constants that are PUBLIC and documented, each with the
#: reason it is here.  A new entry needs a reason of the same kind: that the
#: value is published by someone else, not that it is inconvenient.
PUBLIC = {
    # RFC 6455's websocket handshake GUID: in the standard, identical in
    # every websocket client that has ever been written.
    "258EAFA5-E914-47DA-95CA-C5AB0DC85B11",
}

#: A systemd `Environment=NAME=value` line, whose NAME= prefix makes an
#: ordinary path look opaque.
ASSIGNED = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*=(?P<value>.+)\Z")


def suspect(value):
    """True when this literal is key-shaped and is not a published constant."""
    if value in PUBLIC:
        return False
    if not redact.looks_like_key(value):
        return False
    named = ASSIGNED.match(value)
    # `NAME=/some/path` is the path, judged on its own.
    return not named or redact.looks_like_key(named["value"])


def watched_files():
    found = []
    for name in WATCHED:
        path = os.path.join(HERE, name)
        if os.path.isfile(path):
            found.append(path)
            continue
        for folder, folders, names in os.walk(path):
            folders[:] = [f for f in folders if f != "__pycache__"]
            found += [os.path.join(folder, n) for n in names if TEXT.search(n)]
    return sorted(found)


def test_the_check_watches_the_files_it_claims_to():
    files = watched_files()
    assert any(name.endswith("ops/spectra_service/server.py") for name in files)
    assert any(name.endswith("deploy/spectra-service.service") for name in files)


@pytest.mark.parametrize("path", watched_files(), ids=lambda p: os.path.relpath(p, HERE))
def test_no_key_shaped_value_is_committed(path):
    with open(path, encoding="utf-8", errors="replace") as file:
        text = file.read()
    offenders = []
    for number, line in enumerate(text.splitlines(), 1):
        for found in VALUES.finditer(line):
            value = found[1] or found[2]
            if value and suspect(value):
                offenders.append(f"{os.path.relpath(path, HERE)}:{number}: {value[:24]}...")
    assert not offenders, "key-shaped values committed:\n" + "\n".join(offenders)


def test_a_planted_key_would_be_caught(tmp_path, monkeypatch):
    """The check is only worth having if it fails on a real key, so this
    plants one in a file the walk picks up and asserts that it does."""
    planted = tmp_path / "ops" / "spectra_service"
    planted.mkdir(parents=True)
    (planted / "leak.py").write_text('TOKEN = "ghp_' + "z" * 36 + '"\n')
    monkeypatch.setattr("tests.test_spectra_service_no_secrets.HERE", str(tmp_path))
    with pytest.raises(AssertionError, match="key-shaped"):
        test_no_key_shaped_value_is_committed(str(planted / "leak.py"))


def test_the_predicate_itself_still_catches_the_real_shapes():
    """A check whose predicate stopped working would pass silently, so the
    predicate is tested on the shapes that actually matter here."""
    for value in ("eyJhbGciOiJIUzI1NiJ9.aaaaaaaaaaaaaaa.bbbbbbbbbbbbbbb",
                  "ghp_" + "a" * 36,
                  "sk-ant-api03-" + "b" * 40,
                  "A" * 20 + "b" * 20 + "9" * 5):
        assert redact.looks_like_key(value), value
    for value in ("60f7d440", "http://127.0.0.1:8740/v1", "input_boolean.spectra_crew_access",
                  "docs/agents/spectra-service.md", "/home/javi/SpotFX"):
        assert not redact.looks_like_key(value), value


def test_the_unit_file_carries_no_environment_token():
    with open(os.path.join(HERE, "deploy/spectra-service.service")) as file:
        text = file.read()
    for line in text.splitlines():
        if line.startswith("Environment="):
            assert "TOKEN" not in line.upper() and "KEY" not in line.upper(), line


def test_the_starting_config_the_installer_writes_holds_no_secret():
    from scripts.install_spectra_service import STARTING_CONFIG
    import json
    text = json.dumps(STARTING_CONFIG)
    assert not any(redact.looks_like_key(str(value)) for value in STARTING_CONFIG.values())
    assert "ha_token" in text          # it names where the token lives, never the value
