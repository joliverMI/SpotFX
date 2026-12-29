"""The built pages across a deploy and a rollback, on a real checkout.

Intent, from the ask: before a build the service copies each page folder it
will build, with the time in its name; a rollback restores those copies or,
where there is none, rebuilds the pages at the previous commit and says so;
and a deploy builds each of the four page folders whose source changed, the
TV app and the guest page with their own config files.

Every page on disk says which source it was built from
(`CheckoutSystem.build`), so each test reads what a browser would be served.
"""
import re
import shutil
from pathlib import Path

import pytest

from ops.spectra_service import pages, verbs
from ops.spectra_service.errors import Context, Failed
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import CheckoutSystem, build_service, write_testing

COPY = re.compile(r"dist\.bak-\d{8}-\d{6}")
FOLDER = {"web": "web", "spectra": "spectra/web", "tv": "spectra/web", "guest": "spectra/web"}
WEB = Path(__file__).resolve().parents[1] / "spectra" / "web"


@pytest.fixture
def live(tmp_path):
    """The service on a checkout whose four pages are built from its first commit."""
    system = CheckoutSystem(tmp_path / "repo")
    service = build_service(tmp_path, system=system)
    base = service.config["spectra_url"] + "/api"
    system.answer("GET", base + "/ownership", 200, {"owner": "released"})
    system.answer("GET", base + "/liveness", 200, {"state": "dark", "healthy": True})
    system.answer("GET", base + "/rooms/capture-queue", 200, {"running": False})
    write_testing(service)
    for where, command in system.BUILDS:
        system.build(where, command)
    system.builds.clear()
    return service


def deploy(service, commit):
    service.system.sleep(1)      # a copy's name holds the second it was made in
    return verbs.deploy(service, Context("infinitary", "SPEC-12"), {"commit": commit})


def rollback(service, run, dry=False):
    service.system.sleep(1)
    return verbs.rollback(service, Context("infinitary", "SPEC-12", dry=dry), {"run": run})


def copy_of(service, row):
    """The folder an answer's `pages` row names."""
    return service.system.repo / FOLDER[row["page"]] / row["copy"]


def announced(service):
    with open(service.config["channel_status"]) as file:
        return file.read()


def test_a_deploy_copies_the_page_it_builds_and_only_that_one(live):
    system = live.system
    done = deploy(live, system.commit({"spectra/web/src/page.txt": "spectra two"}))
    assert system.page("spectra/web/dist") == "spectra two"
    [row] = done["pages"]
    assert row["page"] == "spectra" and COPY.fullmatch(row["copy"])
    assert (copy_of(live, row) / "index.html").read_text() == "spectra one"
    assert system.builds == ["spectra/web/dist"]
    assert not list((system.repo / "web").glob("dist.bak-*"))


def test_a_rollback_restores_the_copies_without_a_build(live):
    system = live.system
    built = {page.name: page.dist for page in pages.PAGES}
    done = deploy(live, system.commit({source: "two" for _, source in system.BUILDS.values()}))
    assert {system.page(dist) for dist in built.values()} == {"two"}
    system.builds.clear()
    answer = rollback(live, done["run"])
    assert {name: system.page(dist) for name, dist in built.items()} == {
        "web": "web one", "spectra": "spectra one", "tv": "tv one", "guest": "guest one"}
    assert {name: row["did"] for name, row in answer["pages"].items()} == dict.fromkeys(built, "restored")
    assert system.builds == []
    assert "the spectra page was restored from its copy" in announced(live)
    # Still there: a second rollback of the same run must find it again.
    assert all(copy_of(live, row).is_dir() for row in done["pages"])


def test_a_rollback_with_no_copy_rebuilds_at_the_previous_commit_and_says_so(live):
    system = live.system
    done = deploy(live, system.commit({"spectra/web/src/page.txt": "spectra two"}))
    shutil.rmtree(copy_of(live, done["pages"][0]))
    answer = rollback(live, done["run"])
    assert system.page("spectra/web/dist") == "spectra one"
    assert answer["pages"]["spectra"]["did"] == "rebuilt"
    assert "no copy" in answer["pages"]["spectra"]["why"]
    assert "the spectra page was rebuilt, as there was no copy to restore" in announced(live)


def test_a_rollback_takes_back_a_page_a_later_deploy_moved(live):
    """The run rolled back built no page; the deploy after it did."""
    system = live.system
    first = deploy(live, system.commit({"spectra/engine.py": "two = 2\n"}))
    deploy(live, system.commit({"web/src/page.txt": "web two"}))
    assert system.page("web/dist") == "web two"
    answer = rollback(live, first["run"])
    assert system.page("web/dist") == "web one"
    assert answer["pages"]["web"]["did"] == "rebuilt"


def test_a_failed_build_puts_every_page_back_as_it_was_served(live):
    system = live.system
    broken = system.commit({"web/src/page.txt": "web two",
                            "spectra/web/src/page.txt": "syntax error", "spectra/engine.py": "two = 2\n"})
    with pytest.raises(Failed, match="nothing was restarted.*web is served as before; spectra is served"):
        deploy(live, broken)
    assert (system.page("web/dist"), system.page("spectra/web/dist")) == ("web one", "spectra one")
    assert system.really("rev-parse", "HEAD").stdout.strip() == system.first
    assert not system.ran("restart")


def test_a_page_that_cannot_be_copied_is_not_built_over(live, monkeypatch):
    system = live.system
    commit = system.commit({"web/src/page.txt": "web two"})

    def full(source, target, **_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copytree", full)
    with pytest.raises(Failed, match="could not be copied, so it was not built.*No space left"):
        deploy(live, commit)
    assert system.builds == [] and system.page("web/dist") == "web one"


def test_a_page_that_will_not_go_back_is_named_and_the_units_still_restart(live):
    """No copy, and the previous commit does not build: the answer must not
    read as a rollback that worked."""
    system = live.system
    system.commit({"spectra/web/src/page.txt": "syntax error"})
    system.really("checkout", "-q", "-B", "live", "origin/master")
    done = deploy(live, system.commit({"spectra/web/src/page.txt": "spectra two",
                                       "spectra/engine.py": "two = 2\n"}))
    shutil.rmtree(copy_of(live, done["pages"][0]))
    system.commands.clear()
    with pytest.raises(Failed, match="the spectra page is NOT back.*syntax error"):
        rollback(live, done["run"])
    assert system.ran("restart", "spectra")
    assert system.page("spectra/web/dist") == "spectra two"
    assert "the spectra page was NOT put back" in announced(live)


def test_a_deploy_whose_restart_failed_can_be_rolled_back(live):
    system = live.system
    commit = system.commit({"spectra/web/src/page.txt": "spectra two", "spectra/engine.py": "two = 2\n"})
    system.reply(["systemctl", "--user", "restart"], Result(1, "", "the unit would not start"))
    with pytest.raises(Failed, match=r"`rollback r-[0-9a-f-]+`") as failed:
        deploy(live, commit)
    system.reply(["systemctl", "--user", "restart"], Result(0, "", ""))
    rollback(live, re.search(r"rollback (r-[0-9a-f-]+)", str(failed.value)).group(1))
    assert system.page("spectra/web/dist") == "spectra one"
    assert (system.repo / "spectra/engine.py").read_text() == "one = 1\n"


def test_a_dry_run_says_which_pages_and_touches_none(live):
    system = live.system
    commit = system.commit({"spectra/web/src/page.txt": "spectra two"})
    would = verbs.deploy(live, Context("infinitary", "SPEC-12", dry=True), {"commit": commit})["would"]
    assert would["pages"] == ["spectra"]
    assert not list((system.repo / "spectra/web").glob("dist.bak-*"))
    done = deploy(live, commit)
    plan = rollback(live, done["run"], dry=True)["would"]["pages"]
    assert plan == {"spectra": f"restore {done['pages'][0]['copy']}"}
    assert system.page("spectra/web/dist") == "spectra two"


@pytest.mark.parametrize("changed,built", [
    ("web/src/page.txt", ["web/dist"]),
    ("spectra/web/src/page.txt", ["spectra/web/dist"]),
    ("spectra/web/src/tv/page.txt", ["spectra/web/tv-dist"]),
    ("spectra/web/src/guest/page.txt", ["spectra/web/guest-dist"]),
    ("spectra/web/package-lock.json",
     ["spectra/web/dist", "spectra/web/tv-dist", "spectra/web/guest-dist"]),
    ("spectra/web/harness/live.tsx", []),
])
def test_a_deploy_builds_the_pages_whose_source_changed_and_no_other(live, changed, built):
    system = live.system
    done = deploy(live, system.commit({changed: "two"}))
    assert system.builds == built
    assert [f"{FOLDER[row['page']]}/{row['copy'].split('.bak-')[0]}" for row in done["pages"]] == built
    assert done["units"] == []
    for dist in built if changed.endswith("page.txt") else []:
        assert system.page(dist) == "two"


def test_packages_are_installed_once_before_the_first_build_in_a_folder(live):
    system = live.system
    deploy(live, system.commit({"spectra/web/package-lock.json": "{}"}))
    ran = [argv[:3] for argv in system.commands if argv[0] in ("npm", "npx")]
    assert ran == [["npm", "ci"], ["npm", "run", "build"],
                   ["npx", "tsc", "--noEmit"], ["npx", "vite", "build"],
                   ["npx", "tsc", "--noEmit"], ["npx", "vite", "build"]]


def test_a_page_whose_packages_will_not_install_is_not_built(live):
    """Intent: the review of the page builds.  `npm ci` refuses a lock file
    that disagrees with `package.json`, where `npm install` rewrites it."""
    system = live.system
    system.reply(["npm", "ci"], Result(1, "", "npm error `npm ci` can only install packages when your "
                                             "package.json and package-lock.json are in sync."))
    with pytest.raises(Failed, match="nothing was restarted: the web page: npm ci failed.*in sync"):
        deploy(live, system.commit({"web/src/page.txt": "web two"}))
    assert system.builds == [] and system.page("web/dist") == "web one"


@pytest.mark.parametrize("source,page,dist", [
    ("spectra/web/src/tv/page.txt", "tv", "spectra/web/tv-dist"),
    ("spectra/web/src/guest/page.txt", "guest", "spectra/web/guest-dist"),
])
def test_a_page_whose_types_are_wrong_is_never_served(live, source, page, dist):
    """Intent: the review of the page builds.  Vite alone does not check them."""
    system = live.system
    before = system.page(dist)
    with pytest.raises(Failed, match=f"nothing was restarted: the {page} page: .*error TS2322"):
        deploy(live, system.commit({source: "type error"}))
    assert system.builds == [] and system.page(dist) == before


def test_a_page_with_no_build_command_is_reported_and_not_crashed_on(live):
    """Intent: the review of the deploy follow-ups."""
    page = pages.named("web")._replace(commands=())
    row = pages.build(live, page, set())
    assert not row["ok"] and "no build command" in row["why"]


def test_a_build_that_wrote_nothing_is_not_taken_for_a_build(live, monkeypatch):
    """An exit code of 0 is what building with the wrong config file gives."""
    system = live.system
    commit = system.commit({"spectra/web/src/tv/page.txt": "tv two", "spectra/engine.py": "two = 2\n"})
    monkeypatch.setattr(system, "build", lambda where, command: Result(0, "built in 2s", ""))
    with pytest.raises(Failed, match="the tv page: .*wrote nothing in spectra/web/tv-dist"):
        deploy(live, commit)
    assert system.page("spectra/web/tv-dist") == "tv one"
    assert not system.ran("restart")


@pytest.mark.parametrize("name", ["tv", "guest"])
def test_a_file_the_page_borrows_from_outside_its_folder_builds_it_too(name):
    """`pages.PAGES` lists what each small app shares with the main one, and
    an import added there later must not leave the page stale."""
    page = pages.named(name)
    borrowed = set()
    for source in (WEB / "src" / name).rglob("*.ts*"):
        for found in re.findall(r"""(?:from|import)\s*\(?\s*['"](\.[^'"]+)['"]""", source.read_text()):
            target = (source.parent / found).resolve().relative_to(WEB.parents[1])
            borrowed.add(str(target))
    assert borrowed, "no import was read, so this test would prove nothing"
    assert [path for path in sorted(borrowed) if page not in pages.touched([path])] == []
