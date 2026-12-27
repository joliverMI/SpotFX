"""Proof for scripts/check_fx_imports.py: the list of files under spectra/
allowed to import fx directly, which may only shrink.

Intent: "Add a check listing the files allowed to import fx directly; the
list may only shrink ... the new check fails when a direct import is
added" (docs/agents/engine-port.md). One test runs the check on this
branch's real tree; that is the enforcement, so it fires on every pytest
run. The others drive real git in throwaway repositories, each built with
a default branch that already carries the list, so every rule is seen
failing on the defect it exists for.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from scripts import check_fx_imports as gate

# Real import lines from spectra/, as they appear there.
MODULE_IMPORT = "from fx import light_ownership\n"
FUNCTION_IMPORT = ("def push_offsets(offsets):\n"
                   "    from fx import device_timing\n"
                   "    return device_timing.apply_offsets(offsets)\n")
NO_FX = "from spectra.services import fx_seam\n"


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.invalid",
               GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.invalid")
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout


def _write(repo: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _repo(tmp_path: Path, files: dict[str, str], allowed: list[str]) -> Path:
    """A repository whose default branch has `files` and the list, with a
    work branch checked out on top of it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _write(repo, {**files, gate.ALLOWLIST: "".join(f"{a}\n" for a in allowed)})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "work")
    return repo


def _commit(repo: Path, files: dict[str, str], allowed: list[str] | None = None) -> None:
    if allowed is not None:
        files = {**files, gate.ALLOWLIST: "".join(f"{a}\n" for a in allowed)}
    _write(repo, files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")


def test_this_branch_imports_fx_only_from_listed_files_and_the_list_did_not_grow():
    report = gate.run()
    assert report.ok, report.render()


def test_every_form_of_direct_import_is_seen_and_nothing_else_is():
    source = (MODULE_IMPORT + FUNCTION_IMPORT
              + "import fx.device_model as device_model\n"
              + "import importlib\n"
              + "mod = importlib.import_module('fx.pulse_modulation')\n"
              + "fx = __import__('fx')\n"
              + NO_FX
              + "import fxtools\n"
              + "from .fx import x\n")
    assert gate.fx_import_lines(source) == [1, 3, 5, 7, 8]


def test_a_new_direct_import_outside_the_list_fails(tmp_path):
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT,
                            "spectra/services/device_settings.py": NO_FX},
                 ["spectra/services/fx_seam.py"])
    assert gate.run(repo, "master").ok
    _commit(repo, {"spectra/services/device_settings.py": NO_FX + FUNCTION_IMPORT})
    report = gate.run(repo, "master")
    assert report.problems == [
        f"spectra/services/device_settings.py imports fx directly (line 3) and is "
        f"not on {gate.ALLOWLIST}; reach the engine through spectra/engine_port "
        f"instead (docs/agents/engine-port.md)"]


def test_adding_a_file_to_the_list_fails_even_when_it_imports_fx(tmp_path):
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT},
                 ["spectra/services/fx_seam.py"])
    _commit(repo, {"spectra/services/device_settings.py": FUNCTION_IMPORT},
            ["spectra/services/device_settings.py", "spectra/services/fx_seam.py"])
    report = gate.run(repo, "master")
    assert report.problems == [
        f"spectra/services/device_settings.py was added to {gate.ALLOWLIST}, "
        f"which may only shrink (a renamed or split file: "
        f"docs/agents/engine-port.md, \"Renaming or splitting a listed file\")"]


def test_a_listed_file_that_stops_importing_fx_must_come_off(tmp_path):
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT,
                            "spectra/services/release.py": MODULE_IMPORT},
                 ["spectra/services/fx_seam.py", "spectra/services/release.py"])
    _commit(repo, {"spectra/services/release.py": NO_FX})
    assert gate.run(repo, "master").problems == [
        f"spectra/services/release.py no longer imports fx; take it off {gate.ALLOWLIST}"]
    _commit(repo, {}, ["spectra/services/fx_seam.py"])
    assert gate.run(repo, "master").ok


def test_a_base_that_cannot_be_read_fails_rather_than_passes(tmp_path):
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT},
                 ["spectra/services/fx_seam.py"])
    report = gate.run(repo, "origin/no-such-branch")
    assert not report.ok
    assert "could not be read" in report.problems[-1]


def test_a_listed_file_that_no_longer_exists_must_come_off(tmp_path):
    missing = "spectra/services/gone.py"
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT, missing: MODULE_IMPORT},
                 ["spectra/services/fx_seam.py", missing])
    (repo / missing).unlink()
    assert gate.run(repo, "master").problems == [
        f"{missing} no longer exists; take it off {gate.ALLOWLIST}"]


def test_a_listed_file_moved_out_of_spectra_and_still_used_fails(tmp_path):
    """Intent: "the check scans only spectra/, so moving a file out of it
    escapes; close that" (review of the engine port)."""
    repo = _repo(tmp_path, {"spectra/services/fx_seam.py": MODULE_IMPORT},
                 ["spectra/services/fx_seam.py"])
    (repo / "spectra/services/fx_seam.py").unlink()
    _commit(repo, {"services/__init__.py": "",
                   "services/fx_seam.py": "from services import offsets\n",
                   "services/offsets.py": FUNCTION_IMPORT,
                   "spectra/services/release.py": "from services import fx_seam\n"},
            allowed=[])
    assert gate.run(repo, "master").problems == [
        f"services/offsets.py imports fx (line 2) and services/fx_seam.py imports "
        f"it, so spectra/ reaches fx from outside the list; reach the engine "
        f"through spectra/engine_port instead (docs/agents/engine-port.md)"]


@pytest.mark.parametrize("content, error", [
    (b"from fx import (\n", "SyntaxError"),
    (MODULE_IMPORT.encode() + b"# caf\xe9\n", "UnicodeDecodeError"),
])
def test_a_file_that_cannot_be_read_is_reported_by_name(tmp_path, content, error):
    """Intent: "an unreadable file crashes the check" (review of the engine
    port): it fails with the file named instead."""
    listed = "spectra/services/fx_seam.py"
    repo = _repo(tmp_path, {listed: MODULE_IMPORT}, [listed])
    (repo / listed).write_bytes(content)
    [problem] = gate.run(repo, "master").problems
    assert problem.startswith(f"{listed} could not be read, so what it imports is "
                              f"unchecked: {error}")
