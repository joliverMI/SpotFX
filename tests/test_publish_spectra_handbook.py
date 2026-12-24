"""`scripts/publish_spectra_handbook.py`: dry-run by default, `--apply` to
write, and a secrets scan that refuses rather than redacts.

Every handbook used here is INVENTED content — never his real one, which
stays out of this repository (AGENTS.md / the Admiral's own decision on
the DJ -> Infinitary handoff).
"""
import os

import pytest

from ops.spectra_service import config as conf
from scripts import publish_spectra_handbook as publish


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)
    return path


def test_the_served_directory_is_on_the_allow_list_and_not_the_live_source():
    """The handbook config points `files` at a published copy
    (`conf.HANDBOOK_DIR`), never at the DJ -> Infinitary source folder
    itself — the whole point of having a publish step."""
    assert conf.HANDBOOK_DIR + "/" in conf.FILES_ABSOLUTE
    assert not any("dj-infinitary-transition" in root for root in conf.FILES_ABSOLUTE)


def test_dry_run_writes_nothing(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "README.md", "# Fake Handbook\nhello\n")
    copy, skip, refuse = publish.plan(str(source), str(dest))
    assert copy == ["README.md"] and skip == [] and refuse == []
    assert not dest.exists()


def test_apply_copies_only_markdown_and_text(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "README.md", "# Fake Handbook\n")
    write(str(source), "notes.txt", "plain text notes\n")
    write(str(source), "image.png", "not really a png\n")
    copy, skip, refuse = publish.plan(str(source), str(dest))
    assert sorted(copy) == ["README.md", "notes.txt"]
    assert skip == [("image.png", "not markdown/text")]
    publish.apply(str(source), str(dest), copy)
    assert (dest / "README.md").exists()
    assert (dest / "notes.txt").exists()
    assert not (dest / "image.png").exists()


def test_a_secret_named_assignment_is_refused_not_copied(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "page.md", "intro\napi_key=totallyFakeOpaqueValue99887766\nmore text\n")
    copy, skip, refuse = publish.plan(str(source), str(dest))
    assert copy == [] and skip == []
    assert refuse and refuse[0][0] == "page.md"
    publish.apply(str(source), str(dest), copy)
    assert not os.path.exists(os.path.join(dest, "page.md"))


def test_a_bearer_or_jwt_shaped_value_is_refused(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "a.md", "Authorization: Bearer ghp_" + "a" * 36 + "\n")
    write(str(source), "b.md",
          "token: eyJhbGciOiJIUzI1NiJ9.aaaaaaaaaaaaaaa.bbbbbbbbbbbbbbb\n")
    copy, skip, refuse = publish.plan(str(source), str(dest))
    refused_names = {rel for rel, _reason in refuse}
    assert refused_names == {"a.md", "b.md"}
    assert copy == []


def test_an_ssh_private_key_header_is_refused(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "key.md", "-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n")
    copy, skip, refuse = publish.plan(str(source), str(dest))
    assert copy == [] and refuse and refuse[0][0] == "key.md"


def test_ordinary_handbook_prose_is_untouched(tmp_path):
    """Plain operational prose — commit hashes, paths, URLs — is exactly
    the kind of thing the scan must NOT flag, or every real page would be
    refused."""
    source, dest = tmp_path / "source", tmp_path / "dest"
    text = ("# Deploy\n"
            "Restart with `systemctl --user restart spectra` after merging "
            "60f7d440 and check http://127.0.0.1:8742/v1.\n")
    write(str(source), "deploy.md", text)
    copy, skip, refuse = publish.plan(str(source), str(dest))
    assert copy == ["deploy.md"] and refuse == []


def test_apply_removes_a_file_that_left_the_source(tmp_path):
    """A second publish run replaces the destination's contents with
    exactly what this run found, so a page removed upstream does not
    linger in the published copy."""
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "old.md", "going away\n")
    copy, _skip, _refuse = publish.plan(str(source), str(dest))
    publish.apply(str(source), str(dest), copy)
    assert (dest / "old.md").exists()

    os.remove(str(source / "old.md"))
    write(str(source), "new.md", "the new page\n")
    copy, _skip, _refuse = publish.plan(str(source), str(dest))
    publish.apply(str(source), str(dest), copy)
    assert not (dest / "old.md").exists()
    assert (dest / "new.md").exists()


def test_main_exits_nonzero_when_something_was_refused(tmp_path, capsys):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "page.md", "password=anotherTotallyFakeOpaque556677\n")
    code = publish.main([str(source), "--dest", str(dest)])
    assert code == 1
    out = capsys.readouterr().out
    assert "REFUSE" in out and "DRY RUN" in out
    assert not dest.exists()


def test_main_apply_actually_writes(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "dest"
    write(str(source), "README.md", "# Fake Handbook\n")
    code = publish.main([str(source), "--dest", str(dest), "--apply"])
    assert code == 0
    assert (dest / "README.md").exists()


def test_no_such_source_is_refused(tmp_path, capsys):
    code = publish.main([str(tmp_path / "nope")])
    assert code == 1
    assert "no such source" in capsys.readouterr().err
