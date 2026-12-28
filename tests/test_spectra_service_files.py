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


# A glob absolute root (`*.conf`) grants only the matching names directly in
# its own folder, never a subfolder — the design's own scoping for
# /home/javi/spotify-stack, which holds a real login credential one level
# down in spotify-config/.

def _stack(tmp_path):
    """A fake stand-in for the spotify-stack folder: invented content only,
    never the real one on this host."""
    stack = tmp_path / "spotify-stack"
    (stack / "spotify-config").mkdir(parents=True)
    (stack / "a.conf").write_text("setting=1\n")
    (stack / "spotify-config" / "prefs").write_text(
        'autologin.saved_credentials="{\\"someuser\\":[1,2,3]}"\n')
    return stack


def test_a_glob_root_shows_the_matching_file(tmp_path):
    stack = _stack(tmp_path)
    service = build_service(tmp_path, files_absolute=[str(stack / "*.conf")])
    shown = files_view.show(service, str(stack / "a.conf"))
    assert "setting=1" in shown["text"]


def test_a_glob_root_never_reaches_a_subfolder_or_a_non_matching_name(tmp_path):
    stack = _stack(tmp_path)
    service = build_service(tmp_path, files_absolute=[str(stack / "*.conf")])
    with pytest.raises(Refused):
        files_view.show(service, str(stack / "spotify-config" / "prefs"))
    listed = [entry["path"] for entry in files_view.listing(service)["files"]]
    assert not any("prefs" in name or "spotify-config" in name for name in listed)
    assert any(name.endswith("a.conf") for name in listed)


def test_a_glob_root_is_invisible_to_find_outside_its_pattern(tmp_path):
    stack = _stack(tmp_path)
    service = build_service(tmp_path, files_absolute=[str(stack / "*.conf")])
    hits = files_view.find(service, "someuser")["hits"]
    assert hits == []


# A JSON file written on one line hides its secret-named values as an
# indented one does.  The redactor's assignment rule sees a secret name only
# where it starts its line, and `json.dumps` with no indent starts no line
# with one; only the name can hide a Hue client key, 32 hex characters that
# pass as a commit, or a password made of plain words.

CLIENT_KEY = "0123456789ABCDEF0123456789ABCDEF"
PASSWORD = "correct-horse-battery-staple"

#: Key-shaped by the opaque-run rule alone, the way a Hue application key is.
KEY = "Zq7" + "kP2w" * 9 + "x"

LAYOUTS = pytest.mark.parametrize(
    "layout", [{}, {"separators": (",", ":")}, {"indent": 4}],
    ids=["one-line", "one-line-no-spaces", "indented"])


def _ledfx_config(tmp_path, **layout):
    """A LedFX config shown from its absolute root, holding a Hue bridge's
    sign-in beside the names a reader needs.  Invented values only."""
    config = {"devices": [{"id": "living-room-bridge", "type": "hue", "config": {
        "name": "Living room bridge", "clientkey": CLIENT_KEY, "ip_address": "192.0.2.10",
        "group_name": "Entertainment area 1", "udp_port": 2100}}]}
    path = tmp_path / ".ledfx" / "config.json"
    path.parent.mkdir()
    path.write_text(json.dumps(config, **layout))
    return build_service(tmp_path, files_absolute=[str(path)]), str(path)


@LAYOUTS
def test_show_hides_a_json_files_secret_values_however_it_is_laid_out(tmp_path, layout):
    service, path = _ledfx_config(tmp_path, **layout)
    text = files_view.show(service, path)["text"]
    assert CLIENT_KEY not in text
    for kept in ("Living room bridge", "Entertainment area 1", "2100", "living-room-bridge"):
        assert kept in text


def test_find_hides_the_secret_values_on_a_one_line_files_only_line(tmp_path):
    service, path = _ledfx_config(tmp_path)
    with open(path) as file:
        line = file.read()
    # The client key sits inside find's 300-character cut, so only the
    # redactor can keep it out of the hit.
    assert "\n" not in line and line.index(CLIENT_KEY) + len(CLIENT_KEY) < 300
    hits = files_view.find(service, "Living room bridge")["hits"]
    assert len(hits) == 1
    assert CLIENT_KEY not in hits[0]["text"] and "Living room bridge" in hits[0]["text"]


def test_show_hides_each_secret_members_whole_value_and_keeps_the_rest(tmp_path):
    service = build_service(tmp_path)
    put(service, "data/settings.json",
        '{"name": "crystal", "credentials": {"user": "someuser", "code": "42"}, '
        f'"password": "{PASSWORD}", "pin": 1234, "udp_port": 2100}}\n')
    assert files_view.show(service, "data/settings.json")["text"] == (
        '{"name": "crystal", "credentials": [hidden], '
        '"password": [hidden], "pin": [hidden], "udp_port": 2100}\n')


@pytest.mark.parametrize("name, value", [("password", PASSWORD), ("code", KEY)])
def test_find_hides_a_value_its_300_character_cut_falls_inside(tmp_path, name, value):
    """The part of a key before the cut is too short to be key-shaped."""
    service = build_service(tmp_path)
    head = '{"name": "crystal", "note": "'
    tail = f'", "{name}": "'
    note = ("an ordinary note about the lights " * 10)[:290 - len(head) - len(tail)]
    line = head + note + tail + value + '"}'
    assert line.index(value) == 290
    put(service, "data/settings.json", line + "\n")
    hits = files_view.find(service, "crystal")["hits"]
    assert len(hits) == 1
    assert hits[0]["text"] == line[:289] + "[hidden]}"


# An indented file holds the members of an object or a list below the line
# that names it, where nothing on their own lines says they are secret.

INDENTED = """{
  "name": "crystal",
  "credentials": {
    "user": "someuser",
    "codes": ["plain } words", "more-words"]
  },
  "tokens":
  [
    "plain-words-code"
  ],
  "udp_port": 2100
}
"""


def test_show_hides_every_line_of_an_object_or_list_under_a_secret_name(tmp_path):
    service = build_service(tmp_path)
    put(service, "data/settings.json", INDENTED)
    assert files_view.show(service, "data/settings.json")["text"] == """{
  "name": "crystal",
  "credentials": [hidden]
    [hidden]
    [hidden]
  [hidden],
  "tokens":
  [hidden]
    [hidden]
  [hidden],
  "udp_port": 2100
}
"""


def test_find_hides_a_line_below_a_secret_name_and_numbers_it_as_the_file_does(tmp_path):
    service = build_service(tmp_path)
    put(service, "data/settings.json", INDENTED)
    hits = [files_view.find(service, word)["hits"] for word in ("someuser", "udp_port")]
    path = "data/settings.json"
    assert hits == [[{"path": path, "line": 4, "text": "[hidden]"}],
                    [{"path": path, "line": 11, "text": '"udp_port": 2100'}]]


def test_a_hit_has_the_number_and_text_of_its_own_line(tmp_path):
    """U+2028 may stand inside a JSON string; Python calls it the end of a
    line, an editor and `grep -n` do not, and a hidden string loses it."""
    service = build_service(tmp_path)
    put(service, "data/words.json",
        f'{{\r\n  "words": "one\u2028two",\r\n  "code": "{KEY}\u2028",\r\n  "udp_port": 2100\r\n}}')
    assert files_view.find(service, "udp_port")["hits"] == [
        {"path": "data/words.json", "line": 4, "text": '"udp_port": 2100'}]


@pytest.mark.parametrize("held, layout", [
    ({"user": "someuser", "code": PASSWORD}, {"indent": 2}),
    ({"user": "someuser", "code": PASSWORD}, {}),
    (PASSWORD, {}),
], ids=["indented-object", "one-line-object", "one-line-string"])
def test_show_hides_a_secret_value_its_size_limit_leaves_open(tmp_path, monkeypatch, held, layout):
    service = build_service(tmp_path)
    text = json.dumps({"name": "crystal", "credentials": held}, **layout)
    put(service, "data/settings.json", text)
    monkeypatch.setattr(files_view, "LIMIT", text.index("battery"))
    shown = files_view.show(service, "data/settings.json")
    assert shown["truncated"] is True and "crystal" in shown["text"]
    assert "someuser" not in shown["text"] and "correct-horse" not in shown["text"]


@LAYOUTS
def test_a_key_under_an_ordinary_name_is_hidden_however_the_file_is_laid_out(tmp_path, layout):
    """A JSON value touches its quotes, commas and brackets, so a rule that
    looks for a key between spaces misses it.  A name holds no value, however
    long it is."""
    service = build_service(tmp_path)
    long_name = "seconds_between_two_checks_of_the_porch_rail"
    put(service, "data/settings.json", json.dumps({
        "note": KEY, "notes": [KEY, "crystal"],
        "said": f"paired with {KEY} on Monday\n{KEY}\nand again",
        "inner": json.dumps({"code": KEY, "port": 2100}), "id": "living-room",
        "where": f"porch \u2014 {KEY}", long_name: 5}, ensure_ascii=False, **layout))
    text = files_view.show(service, "data/settings.json")["text"]
    assert KEY not in text
    for kept in ("note", "crystal", "paired with [hidden] on Monday", "and again", "2100",
                 "living-room", "porch \u2014 [hidden]", long_name):
        assert kept in text
    hits = files_view.find(service, "note")["hits"]
    assert hits and KEY not in str(hits) and "[hidden]" in hits[0]["text"]


# The redactor.

def test_a_named_secret_loses_its_value_whatever_the_value_looks_like():
    assert redact.scrub("SPECTRA_HA_TOKEN=abc") == "SPECTRA_HA_TOKEN=[hidden]"
    assert redact.scrub({"api_key": "abc"}) == {"api_key": "[hidden]"}


def test_a_plural_secret_name_still_hides_its_whole_value():
    """`saved_credentials`, `api_keys`, `passwords` and the like are plural,
    not singular, and the boundary that used to require a non-letter right
    after the bare word missed every one of them."""
    for line in ("saved_credentials=abc", "api_keys=abc", "passwords=abc",
                "client_secrets=abc", "access_tokens=abc"):
        assert redact.scrub(line) == line.split("=")[0] + "=[hidden]", line


def test_a_plural_secret_name_hides_a_json_ish_blob_with_no_spaces():
    """A fake stand-in for a prefs-style line: a dotted, plural-suffixed key
    assigned a quoted, escaped-JSON value with no spaces anywhere in it, so
    neither the per-word fallback nor the opaque-charset check would ever
    have caught it — the whole point is that the key-name match fires first
    and hides the value outright, invented content only."""
    line = 'autologin.saved_credentials="{\\"someuser\\":[1,2,3]}"'
    scrubbed = redact.scrub(line)
    assert scrubbed == "autologin.saved_credentials=[hidden]"
    assert "someuser" not in scrubbed


def test_the_services_own_token_is_hidden_even_when_it_looks_ordinary():
    assert "[hidden]" in redact.scrub("answered with plainword", ["plainword"])


def test_ordinary_operational_words_survive():
    line = "deploy 60f7d440 restarted spectra at 2026-12-24T11:00:00+0000 /home/javi/SpotFX"
    assert redact.scrub(line) == line


def test_a_nested_structure_is_scrubbed_all_the_way_down():
    got = redact.scrub({"a": [{"token": "x"}, "ghp_" + "a" * 36]})
    assert got["a"][0]["token"] == "[hidden]" and got["a"][1] == "[hidden]"


def test_a_hue_sign_in_is_hidden_by_its_names():
    """A Hue client key is 32 hex characters, which pass as a commit, so its
    name is all that can hide it: in a LedFX config shown by `files` and in
    a structure alike."""
    key = "0123456789ABCDEF0123456789ABCDEF"
    line = f'            "clientkey": "{key}",'
    assert key not in redact.scrub(line)
    hidden = redact.scrub({"clientkey": key, "client_key": key,
                           "hue_application_id": "8a3c1b2e-1f4d-4e6a-9b7c-0d2e4f6a8b1c"})
    assert set(hidden.values()) == {"[hidden]"}


def test_a_secret_member_inside_a_json_string_on_one_line_is_hidden():
    """A JSON value can hold JSON of its own, its quotes escaped, and either
    can stop short: the text at a size limit, the inner JSON as an excerpt,
    which hides nothing on the lines below it."""
    line = '{"prefs": "{\\"token\\": \\"plain-words-token-value\\", \\"volume\\": 40}"}'
    assert redact.scrub_text(line) == '{"prefs": "{\\"token\\": [hidden], \\"volume\\": 40}"}'
    assert redact.scrub_text(line[:30]) == '{"prefs": "{\\"token\\": [hidden]'
    assert redact.scrub_text(line[11:]) == '{\\"token\\": [hidden], \\"volume\\": 40}"}'
    excerpt = '{"said": "{\\"auth\\": {\\"user\\": \\"some",\n "udp_port": 2100}'
    assert redact.scrub_text(excerpt) == '{"said": "{\\"auth\\": [hidden]",\n "udp_port": 2100}'
    quoted = json.dumps({"prefs": json.dumps({"token": 'plain "words" value', "volume": 40})})
    assert redact.scrub_text(quoted) == '{"prefs": "{\\"token\\": [hidden], \\"volume\\": 40}"}'


def test_a_secret_name_keeps_a_yes_or_no():
    """`no_hue_session_open: true` is Disco Lights' answer, not a secret."""
    assert redact.scrub({"no_hue_session_open": True, "session": None, "pin": 1234}) == {
        "no_hue_session_open": True, "session": None, "pin": "[hidden]"}


def test_keep_ids_keeps_a_uuid_under_an_id_name_and_nothing_else():
    area = "8a3c1b2e-1f4d-4e6a-9b7c-0d2e4f6a8b1c"
    value = {"entertainment_id": area, "scene_ids": [area], "parent_id": None,
             "hue_application_id": area, "name": area}
    assert redact.scrub(value) == {"entertainment_id": "[hidden]", "scene_ids": ["[hidden]"],
                                   "parent_id": None, "hue_application_id": "[hidden]",
                                   "name": "[hidden]"}
    assert redact.scrub(value, keep_ids=True) == {
        "entertainment_id": area, "scene_ids": [area], "parent_id": None,
        "hue_application_id": "[hidden]", "name": "[hidden]"}
    assert redact.scrub(value, [area], keep_ids=True)["entertainment_id"] == "[hidden]"


def test_a_value_held_under_a_secret_name_is_hidden_wherever_it_turns_up():
    key = "0123456789ABCDEF0123456789ABCDEF"
    value = {"hue": {"clientkey": key}, "note": f"paired with {key}", "short": {"pin": "42"}}
    assert redact.named_secrets(value) == [key]
    assert key not in str(redact.scrub(value, redact.named_secrets(value)))


def test_hidden_paths_name_each_hidden_field():
    scrubbed = redact.scrub({"devices": [{"config": {"username": "x", "name": "crystal"}}]})
    assert redact.hidden_paths(scrubbed) == ["/devices/0/config/username"]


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


def test_the_client_sends_the_switch_counter_as_a_number(monkeypatch):
    """The service refuses a counter that is not a whole number."""
    from ops.spectra_service import client
    sent = {}
    monkeypatch.setattr(client, "call", lambda address, payload, timeout=1800: sent.update(
        payload=payload) or {"status": "done"})
    client.main(["come_back", "--task", "SPEC-12", "--switch", "4", "--other-side-stopped"])
    assert sent["payload"] == {"action": "come_back", "task": "SPEC-12", "switch": 4,
                               "other_side_stopped": True}
    client.main(["stand_down", "--task", "SPEC-12", "--switch", "5"])
    assert sent["payload"] == {"action": "stand_down", "task": "SPEC-12", "switch": 5}


def test_the_client_tells_a_no_from_a_breakage_by_its_exit_code(monkeypatch):
    from ops.spectra_service import client
    for status, expected in (("done", 0), ("refused", 1), ("waiting", 1), ("off", 1),
                             ("failed", 2), ("nonsense", 2)):
        monkeypatch.setattr(client, "call", lambda *a, **k: {"status": status})
        assert client.main(["status", "--task", "SPEC-12"]) == expected
