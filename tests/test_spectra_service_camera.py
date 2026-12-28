"""The camera client's update, on a camera computer that runs it one way.

Intent, from the ask: the camera client update copies into the folder its
unit runs from and restarts that unit in the right scope, after one read-only
status in each scope on the camera computer.

`Camera` stands in for ssh and rsync: it understands the commands by what
they ask, keeps which code each folder holds, and gives a restarted unit a
new process that runs the code its folder holds then.
"""
import re
import shlex

import pytest

from ops.spectra_service import config as conf
from ops.spectra_service import verbs
from ops.spectra_service.errors import Context, Failed, Off, Refused
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import FakeHA, FakeSystem, FakeTap, build_service, write_json

HOME = "/home/camera/a checkout"


class Camera(FakeSystem):
    def __init__(self, **running):
        super().__init__()
        self.units = {scope: {"load": "not-found", "pid": 0, "from": None} for scope in ("user", "system")}
        self.folders, self.runs, self.pids, self.did = {}, {}, 800, []
        self.silent, self.broken = set(), set()
        for scope, folder in running.items():
            self.folders[folder] = "old"
            self.units[scope] = {"load": "loaded", "pid": 0, "from": folder}
            self.start(scope)

    def start(self, scope):
        self.pids += 1
        self.units[scope]["pid"] = self.pids
        self.runs[scope] = self.folders[self.units[scope]["from"]]

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        done = super().run(argv, cwd, timeout, stdin)
        if argv[0] == "rsync":
            assert argv[1:5] == ["-a", "-c", "-s", "--delete"]
            if "rsync" in self.broken:
                return Result(23, "", "some files could not be transferred")
            host, folder = argv[-1].split(":", 1)
            assert host == "camera.example" and argv[-2].endswith("/repo/spectra/capture_client/")
            assert folder.endswith("/spectra/capture_client/")
            self.folders[folder[:-len("/spectra/capture_client/")]] = "new"
            self.did.append("sent")
            return Result(0)
        if argv[0] == "ssh":
            return self.shell(argv[-1])
        return done

    def shell(self, words):
        scope = "user" if "--user" in words else "system"
        unit = self.units[scope]
        if " show " in words:
            self.did.append(f"asked {scope}")
            if scope in self.silent:
                return Result(1, "", "Failed to connect to bus")
            if "keeps falling over" in self.broken and "sent" in self.did:
                self.start(scope)
            return Result(0, f"LoadState={unit['load']}\nActiveState={'active' if unit['pid'] else 'inactive'}\n"
                             f"MainPID={unit['pid']}\n")
        if " restart " in words:
            assert scope == "user" or words.startswith("sudo -n "), "only root restarts a system unit"
            if "restart" in self.broken:
                return Result(1, "", "sudo: a password is required")
            self.did.append(f"restarted {scope}")
            if "says yes and does nothing" in self.broken:
                return Result(0)
            self.start(scope)
            if "falls over" in self.broken:
                unit["pid"] = 0
            return Result(0)
        if found := re.fullmatch(r"readlink -e /proc/(\d+)/cwd", words):
            here = [unit["from"] for unit in self.units.values() if unit["pid"] == int(found[1])]
            return Result(0, here[0] + "\n") if here else Result(1)
        if words.startswith("test -f "):
            path = shlex.split(words)[2]
            return Result(0 if path.removesuffix("/spectra/capture_client/__main__.py") in self.folders else 1)
        raise AssertionError(f"nothing here answers {words!r}")


def update(tmp_path, camera, dry=False, tap=None, access="on"):
    service = build_service(tmp_path, system=camera, tap=tap or FakeTap(), kiosk_ssh="camera.example",
                            ha=FakeHA({conf.CREW_ACCESS: access, conf.SLEEPING: "off"}))
    return verbs.kiosk(service, Context("infinitary", "SPEC-12", dry=dry), {"do": "update-client"})


@pytest.mark.parametrize("scope", ["user", "system"])
def test_the_running_client_gets_the_new_code_and_its_own_unit_is_restarted(tmp_path, scope):
    camera = Camera(**{scope: HOME})
    answer = update(tmp_path, camera)
    assert camera.runs == {scope: "new"}
    assert camera.did[:4] == ["asked user", "asked system", "sent", f"restarted {scope}"]
    assert answer == {"kiosk": "updated", "scope": scope, "folder": f"{HOME}/spectra/capture_client"}


def test_the_unit_that_runs_wins_over_one_that_is_only_installed(tmp_path):
    camera = Camera(system=HOME)
    camera.units["user"] = {"load": "loaded", "pid": 0, "from": "/home/camera/left-over"}
    assert update(tmp_path, camera)["scope"] == "system"


def unclear(camera):
    camera.silent.add("user")


def no_code_there(camera):
    camera.folders.clear()


@pytest.mark.parametrize("camera,spoil,why", [
    (Camera(), None, "runs in no scope"),
    (Camera(user=HOME, system="/home/camera/other"), None, "runs in both scopes"),
    (Camera(system=HOME), unclear, r"how the client runs \(user: Failed to connect to bus\)"),
    (Camera(system=HOME), no_code_there, "holds no client"),
])
def test_nothing_is_sent_when_it_is_not_clear_where_it_runs(tmp_path, camera, spoil, why):
    if spoil:
        spoil(camera)
    tap = FakeTap()
    with pytest.raises(Refused, match=why):
        update(tmp_path, camera, tap=tap)
    assert set(camera.did) <= {"asked user", "asked system"} and tap.asked == []


def test_the_phone_says_where_the_code_goes(tmp_path):
    tap = FakeTap(allow="refuse")
    camera = Camera(system=HOME)
    with pytest.raises(Refused):
        update(tmp_path, camera, tap=tap)
    assert f"{HOME}/spectra/capture_client on the kiosk and restart its system unit" in tap.asked[0][1]
    assert "sent" not in camera.did


def test_a_dry_run_asks_and_changes_nothing(tmp_path):
    camera = Camera(system=HOME)
    assert update(tmp_path, camera, dry=True)["would"] == {
        "send_to": f"{HOME}/spectra/capture_client", "restart": "system"}
    assert camera.did == ["asked user", "asked system"]


def test_the_camera_computer_is_not_even_asked_while_crew_access_is_off(tmp_path):
    camera = Camera(system=HOME)
    with pytest.raises(Off):
        update(tmp_path, camera, access="off")
    assert camera.commands == []


def night_run(tmp_path):
    write_json(str(tmp_path / "repo/storage/spectra/night_runs.json"),
               {"nights": [{"run_id": "a", "state": "running"}]})


def test_the_client_is_not_restarted_under_a_night_run(tmp_path):
    camera, tap = Camera(system=HOME), FakeTap()
    night_run(tmp_path)
    with pytest.raises(Refused, match="night run"):
        update(tmp_path, camera, tap=tap)
    assert camera.did == [] and tap.asked == []


class SlowTap(FakeTap):
    """A phone answered after a night run has begun."""

    def ask(self, context, what, words, timeout=None):
        super().ask(context, what, words, timeout)
        night_run(self.folder)


def test_nor_under_one_that_began_while_the_phone_was_asked(tmp_path):
    camera, tap = Camera(system=HOME), SlowTap()
    tap.folder = tmp_path
    with pytest.raises(Refused, match="night run"):
        update(tmp_path, camera, tap=tap)
    assert len(tap.asked) == 1 and "sent" not in camera.did


@pytest.mark.parametrize("broken,why,runs", [
    ("rsync", "the old client was left running", "old"),
    ("restart", "would not restart and is not running it", "old"),
    ("falls over", "no new client stayed up", "new"),
    ("keeps falling over", "no new client stayed up", "new"),
    ("says yes and does nothing", "no new client stayed up", "old"),
])
def test_a_step_that_fails_is_never_reported_as_an_update(tmp_path, broken, why, runs):
    camera = Camera(system=HOME)
    camera.broken.add(broken)
    with pytest.raises(Failed, match=why):
        update(tmp_path, camera)
    assert camera.runs == {"system": runs}
