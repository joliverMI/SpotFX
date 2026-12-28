"""The copies of a built page as they grow old, and a restore cut short.

Intent, from the review of the copies a deploy makes: git does not see them;
the newest few of each page stay, and never one goes that a live run record
names; a service that stops in the middle of a restore leaves no page
missing.

The checkout and its git are real (`CheckoutSystem`), and a built page says
which source it was built from, so each test reads what a browser would be
served.
"""
import json
import os
import shutil
from pathlib import Path

import pytest

from ops.spectra_service import server, verbs
from ops.spectra_service.errors import Context, Failed
from tests.spectra_service_fakes import CheckoutSystem, build_service, write_testing

FOLDER = {"web": "web", "spectra": "spectra/web"}


@pytest.fixture
def live(tmp_path):
    """The service on a checkout whose two pages were built before it."""
    system = CheckoutSystem(tmp_path / "repo")
    service = build_service(tmp_path, system=system)
    base = service.config["spectra_url"] + "/api"
    system.answer("GET", base + "/ownership", 200, {"owner": "released"})
    system.answer("GET", base + "/liveness", 200, {"state": "dark", "healthy": True})
    system.answer("GET", base + "/rooms/capture-queue", 200, {"running": False})
    write_testing(service)
    for folder in FOLDER.values():
        (system.repo / folder / "dist").mkdir()
        shutil.copy(system.repo / folder / "src/page.txt", system.repo / folder / "dist/index.html")
    return service


def deploy(service, commit):
    service.system.sleep(1)      # a copy's name holds the second it was made in
    return verbs.deploy(service, Context("infinitary", "SPEC-12"), {"commit": commit})


def rollback(service, run):
    service.system.sleep(1)
    return verbs.rollback(service, Context("infinitary", "SPEC-12"), {"run": run})


def web(service):
    """What a browser is given for the web page, or None."""
    try:
        return (service.system.repo / "web/dist/index.html").read_text()
    except FileNotFoundError:
        return None


def test_git_does_not_see_a_copy(live):
    """With the ignore files the repository really carries."""
    system, root = live.system, Path(__file__).parent.parent
    ignored = {f"{folder}/.gitignore": (root / folder / ".gitignore").read_text()
               for folder in FOLDER.values()}
    system.commit({".gitignore": "storage/\ndocs/\n", **ignored})
    system.really("checkout", "-q", "-B", "live", "origin/master")
    done = deploy(live, system.commit({"web/src/page.txt": "web two",
                                       "spectra/web/src/page.txt": "spectra two"}))
    made = [system.repo / FOLDER[row["page"]] / row["copy"] for row in done["pages"]]
    assert len(made) == 2 and all(path.is_dir() for path in made)
    assert system.really("status", "--porcelain").stdout == ""


def web_copies(service):
    return sorted(path.name for path in (service.system.repo / "web").glob("dist.bak-*"))


def other_runs(service, count):
    """Records of runs that built nothing, newer than any so far."""
    for number in range(count):
        service.system.sleep(1)
        service.records.save_run({"id": verbs.new_run_id(service.system.now()), "kind": "api",
                                  "task": "SPEC-12", "path": f"/api/scenes/{number}"})


def test_a_copy_goes_when_it_is_old_and_no_listed_run_names_it(live):
    system = live.system
    runs = [deploy(live, system.commit({"web/src/page.txt": f"web {number}"})) for number in range(7)]
    assert [run["cleared"] for run in runs] == [[]] * 7 and len(web_copies(live)) == 7
    other_runs(live, 50)      # `runs` lists fifty, so none of the seven any more
    by_hand = system.repo / "web/dist.bak-before-the-move"
    by_hand.mkdir()
    last = deploy(live, system.commit({"web/src/page.txt": "web last"}))
    made = [row["copy"] for run in [*runs, last] for row in run["pages"]]
    assert last["cleared"] == [{"page": "web", "copy": name} for name in reversed(made[:3])]
    assert web_copies(live) == [*made[3:], by_hand.name]
    assert rollback(live, runs[0]["run"])["pages"]["web"]["did"] == "rebuilt"
    assert web(live) == "web one"


def one_good_deploy_and_six_that_failed(service):
    """The good one's answer.  A deploy whose build failed leaves a copy
    that no run record names."""
    system = service.system
    first = deploy(service, system.commit({"web/src/page.txt": "web two"}))
    for number in range(6):
        with pytest.raises(Failed, match="nothing was restarted"):
            deploy(service, system.commit({"web/src/page.txt": f"syntax error {number}"}))
    return first


def test_a_copy_a_listed_run_names_stays_behind_any_number_of_newer_ones(live):
    system = live.system
    first = one_good_deploy_and_six_that_failed(live)
    failed = web_copies(live)[1:]
    last = deploy(live, system.commit({"web/src/page.txt": "web three"}))
    assert [row["copy"] for row in last["cleared"]] == [failed[1], failed[0]]
    system.builds.clear()
    assert rollback(live, first["run"])["pages"]["web"]["did"] == "restored"
    assert web(live) == "web one" and system.builds == []


def test_a_rollback_clears_old_copies_too(live):
    """Intent: the review of the clearing.  A rollback that builds a page
    makes a copy as a deploy does."""
    first = one_good_deploy_and_six_that_failed(live)
    named, oldest, *rest = web_copies(live)
    assert rollback(live, first["run"])["cleared"] == [{"page": "web", "copy": oldest}]
    assert web_copies(live) == [named, *rest] and web(live) == "web one"


@pytest.mark.parametrize("trouble", ["one record is cut short", "the folder does not open"])
def test_no_copy_goes_while_the_run_records_cannot_all_be_read(live, monkeypatch, trouble):
    system = live.system
    first = one_good_deploy_and_six_that_failed(live)
    kept = web_copies(live)
    if trouble == "one record is cut short":
        path = os.path.join(live.records.runs, first["run"] + ".json")
        with open(path) as file:
            text = file.read()
        with open(path, "w") as file:
            file.write(text[:40])
    else:
        listdir = os.listdir

        def shut(path):
            if path == live.records.runs:
                raise PermissionError(13, "Permission denied")
            return listdir(path)

        monkeypatch.setattr(os, "listdir", shut)
    last = deploy(live, system.commit({"web/src/page.txt": "web three"}))
    assert last["cleared"] == []
    assert web_copies(live) == [*kept, last["pages"][0]["copy"]]


class Stopped(BaseException):
    """The service's process ending where it stands: nothing catches it."""


def test_a_deletion_cut_short_leaves_no_half_copy_under_its_name(live, monkeypatch):
    system = live.system
    one_good_deploy_and_six_that_failed(live)

    def stop(path, **_):
        if os.path.isdir(path):
            os.unlink(os.path.join(path, "index.html"))
            raise Stopped

    monkeypatch.setattr(shutil, "rmtree", stop)
    with pytest.raises(Stopped):
        deploy(live, system.commit({"web/src/page.txt": "web three"}))
    left = web_copies(live)
    assert len(left) == 7       # eight were made, and one was on its way out
    assert all((system.repo / "web" / name / "index.html").is_file() for name in left)


@pytest.fixture
def cut_short(live, monkeypatch):
    """A rollback that stopped between its two renames.  The run's id."""
    system = live.system
    done = deploy(live, system.commit({"web/src/page.txt": "web two"}))
    rename = os.rename

    def stop(source, target):
        if str(source).endswith(".coming"):
            raise Stopped
        rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", stop)
        with pytest.raises(Stopped):
            rollback(live, done["run"])
    assert web(live) is None
    return done["run"]


class Idle:
    """In place of the threads `main` leaves running."""

    def __init__(self, **_):
        pass

    def start(self):
        pass


def test_the_service_serves_the_page_again_when_it_starts(live, cut_short, tmp_path, monkeypatch):
    path = tmp_path / "service.json"
    path.write_text(json.dumps({**live.config, "port": 0}))
    monkeypatch.setenv("SPECTRA_SERVICE_CONFIG", str(path))
    monkeypatch.setattr(server, "Service", lambda config: live)
    monkeypatch.setitem(live.config, "port", 0)
    monkeypatch.setattr(server.threading, "Thread", Idle)
    monkeypatch.setattr(server.Server, "serve_forever", lambda self: self.server_close())
    server.main([])
    assert web(live) == "web two"


def test_a_restore_cut_short_and_then_refused_still_serves_a_page(live, cut_short, monkeypatch):
    def full(source, target, **_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copytree", full)
    with pytest.raises(Failed, match="the web page is NOT back.*No space left"):
        rollback(live, cut_short)
    assert web(live) == "web two"


def test_a_deploy_after_a_restore_cut_short_copies_the_page_that_was_served(live, cut_short):
    system = live.system
    done = deploy(live, system.commit({"web/src/page.txt": "web three"}))
    assert (system.repo / "web" / done["pages"][0]["copy"] / "index.html").read_text() == "web two"
