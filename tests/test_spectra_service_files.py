"""`files`, the redactor, the records, and the client, each on its own.

`files` is the verb most likely to leak something by accident, because its
whole job is to hand his documents to another account, so the tests here are
mostly about what it refuses.
"""
import json
import os

import pytest

from ops.spectra_service import files_view, redact
from ops.spectra_service.errors import Context, Refused
from tests.spectra_service_fakes import build_service


def ctx():
    return Context("infinitary", "SPEC-12")


def put(service, name, text):
    path = os.path.join(service.config["repo"], name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    return path


# What files refuses.

@pytest.mark.parametrize("name", [
    "../../etc/passwd",
    "docs/../../.ssh/id_ed25519",
    "/etc/passwd",
    "/home/javi/.ssh/id_ed25519",
    "storage/spectra/scenes.json",          # his data, not a document
    ".env",
])
def test_files_refuses_anything_off_the_list(tmp_path, name):
    service = build_service(tmp_path)
    with pytest.raises(Refused):
        files_view.show(service, name)


def test_a_closed_name_inside_an_allowed_folder_is_still_closed(tmp_path):
    """A new `.env` dropped into `docs/` is refused on the next ask, because
    the walk judges every name it finds rather than a list made once."""
    service = build_service(tmp_path)
    put(service, "docs/.env", "SPECTRA_HA_TOKEN=whatever")
    with pytest.raises(Refused, match="never shown"):
        files_view.show(service, "docs/.env")
    listed = [entry["path"] for entry in files_view.listing(service)["files"]]
    assert not any(".env" in name for name in listed)


def test_an_allowed_document_is_shown_with_keys_hidden(tmp_path):
    service = build_service(tmp_path)
    put(service, "docs/agents/notes.md",
        "the token is eyJhbGciOiJIUzI1NiJ9.aaaaaaaaaaaaaaa.bbbbbbbbbbbbbbb here\n")
    shown = files_view.show(service, "docs/agents/notes.md")
    assert "[hidden]" in shown["text"]
    assert "eyJhbGciOiJIUzI1NiJ9" not in shown["text"]


def test_show_refuses_a_folder_and_find_wants_words(tmp_path):
    service = build_service(tmp_path)
    with pytest.raises(Refused, match="folder"):
        files_view.show(service, "docs")
    with pytest.raises(Refused, match="what to look for"):
        files_view.find(service, "   ")


def test_find_returns_the_lines_that_hold_every_word(tmp_path):
    service = build_service(tmp_path)
    put(service, "docs/agents/notes.md", "the room gate\nthe room\nnothing\n")
    hits = files_view.find(service, "room gate")["hits"]
    assert len(hits) == 1 and hits[0]["line"] == 1


def test_a_very_large_file_is_cut_rather_than_read_whole(tmp_path):
    service = build_service(tmp_path)
    put(service, "docs/agents/big.md", "x" * (files_view.LIMIT + 100))
    shown = files_view.show(service, "docs/agents/big.md")
    assert shown["truncated"] is True and len(shown["text"]) <= files_view.LIMIT


# The redactor.

def test_a_named_secret_loses_its_value_whatever_the_value_looks_like():
    assert redact.scrub("SPECTRA_HA_TOKEN=abc") == "SPECTRA_HA_TOKEN=[hidden]"
    assert redact.scrub({"api_key": "abc"}) == {"api_key": "[hidden]"}


def test_the_services_own_token_is_hidden_even_when_it_looks_ordinary():
    assert "[hidden]" in redact.scrub("answered with plainword", ["plainword"])


def test_ordinary_operational_words_survive():
    line = "deploy 60f7d440 restarted spectra at 2026-12-24T11:00:00+0000 /home/javi/SpotFX"
    assert redact.scrub(line) == line


def test_a_nested_structure_is_scrubbed_all_the_way_down():
    got = redact.scrub({"a": [{"token": "x"}, "ghp_" + "a" * 36]})
    assert got["a"][0]["token"] == "[hidden]" and got["a"][1] == "[hidden]"


# The records.

def test_a_request_line_names_the_task_and_never_a_value(tmp_path):
    service = build_service(tmp_path)
    service.records.log(ctx(), "api", "PUT /api/scenes/1", "done")
    line = open(os.path.join(service.config["public_dir"], "requests.log")).read()
    assert "SPEC-12" in line and "infinitary" in line and "PUT /api/scenes/1" in line


def test_a_steps_line_is_one_json_object_per_step(tmp_path):
    service = build_service(tmp_path)
    context = ctx()
    with service.stepping(context, "restart spectra"):
        pass
    entry = json.loads(open(os.path.join(service.config["public_dir"], "steps.log")).read().strip())
    assert entry["step"] == "restart spectra" and entry["via"] == "spectra service"


def test_a_failed_step_says_so_in_its_own_line(tmp_path):
    service = build_service(tmp_path)
    with pytest.raises(ValueError):
        with service.stepping(ctx(), "restart spectra"):
            raise ValueError("no")
    entry = json.loads(open(os.path.join(service.config["public_dir"], "steps.log")).read().strip())
    assert entry["result"].startswith("failed:")


def test_an_announcement_goes_to_the_channel_copy_in_its_own_shape(tmp_path):
    service = build_service(tmp_path)
    service.records.announce(ctx(), "BEFORE", "restarting spectra")
    line = open(service.config["channel_status"]).read().strip()
    assert line.startswith("BEFORE: [spectra service] SPEC-12 ")


# The client.

def test_the_client_turns_its_options_into_one_request(monkeypatch):
    from ops.spectra_service import client
    sent = {}

    def fake_call(address, payload, timeout=1800):
        sent.update(address=address, payload=payload)
        return {"ok": True, "status": "done"}

    monkeypatch.setattr(client, "call", fake_call)
    code = client.main(["restart", "--task", "SPEC-12", "--target", "spectra", "--dry-run"])
    assert code == 0
    assert sent["payload"] == {"action": "restart", "task": "SPEC-12",
                               "dry_run": True, "target": "spectra"}


def test_the_client_tells_a_no_from_a_breakage_by_its_exit_code(monkeypatch):
    from ops.spectra_service import client
    for status, expected in (("done", 0), ("refused", 1), ("waiting", 1), ("off", 1),
                             ("failed", 2), ("nonsense", 2)):
        monkeypatch.setattr(client, "call", lambda *a, **k: {"status": status})
        assert client.main(["status", "--task", "SPEC-12"]) == expected
