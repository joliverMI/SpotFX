"""The check after a restart, over a room that changes while it is watched.

Intent, from the ask: the check after a restart reads every kind of light and
both Hue bridges through the window, and the journal twice.  What each fault
means comes from the runbook it follows: errors are stated and never left
out, no area streams under a Hue Hold, and a restart nobody could watch is
called unwatched.

`Room` answers as WLED's `/json/state` and `/json/info` and a bridge's CLIP v2
resources do, each as a function of the seconds since the restart.
"""
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ops.spectra_service import config as conf
from ops.spectra_service import readback, verbs
from ops.spectra_service.errors import Context
from ops.spectra_service.system import Result, System
from tests.spectra_service_fakes import FakeHA, FakeSystem, build_service, write_json, write_testing

KEY = "test-app-key"
SHELF, DESK = "192.0.2.11", "192.0.2.12"
LEFT, RIGHT = "192.0.2.21", "192.0.2.22"


def rid(what, address):
    """An id as a bridge makes them."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{what}/{address}"))


class Room(FakeSystem):
    def __init__(self, tmp_path):
        super().__init__()
        self.restarted = None
        self.strips = {SHELF: lambda t: True, DESK: lambda t: True}      # on, off, or None for no answer
        self.bulbs = {LEFT: lambda t: True, RIGHT: lambda t: False}
        self.named = {LEFT: "Lamp 21", RIGHT: "Lamp 22"}
        self.streams = {LEFT: lambda t: False, RIGHT: lambda t: False}
        self.pid = lambda t: 4100
        self.log = lambda t: "2026-01-05T10:00:01 host python[4100]: INFO started\n"
        self.liveness = lambda t: (200, {"state": "live", "healthy": True, "virtuals": {}, "devices": {}})
        self.owner, self.controls = "spectra", {"ambient_enabled": False, "ambient_hue_group_ids": []}
        for address in self.strips:
            self.lights[f"http://{address}/json/state"] = self.strip(address, self.state)
            self.lights[f"http://{address}/json/info"] = self.strip(address, self.info)
        for address in self.bulbs:
            for what in ("light", "entertainment", "entertainment_configuration"):
                self.lights[f"https://{address}/clip/v2/resource/{what}"] = self.bridge(address, what)
        self.service = build_service(tmp_path, system=self,
                                     ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "off"}))
        write_json(str(tmp_path / "repo" / readback.LIGHTS), {"devices": [
            {"id": "shelf", "type": "wled", "config": {"name": "Shelf", "ip_address": SHELF}},
            {"id": "desk", "type": "wled", "config": {"name": "Desk", "ip_address": DESK}},
            {"id": "left-area", "type": "hue", "config": {
                "ip_address": LEFT, "username": KEY, "entertainment_id": rid("area", LEFT)}},
            {"id": "right-area", "type": "hue", "config": {
                "ip_address": RIGHT, "username": KEY, "entertainment_id": rid("area", RIGHT)}}]})
        write_testing(self.service)

    @property
    def since(self):
        """Seconds since the restart, or None before it."""
        return None if self.restarted is None else self.clock - self.restarted

    def strip(self, address, shape):
        def answer(_):
            on = True if self.since is None else self.strips[address](self.since)
            return (0, "URLError") if on is None else (200, shape(on))
        return answer

    @staticmethod
    def state(on):
        return {"on": on, "bri": 128, "transition": 7, "seg": []}

    @staticmethod
    def info(on):
        return {"ver": "0.14.4", "live": on, "lm": "DDP", "lip": "192.0.2.2", "leds": {"count": 120, "fps": 40}}

    def bridge(self, address, what):
        def answer(_):
            on = False if self.since is None and address == RIGHT else (
                True if self.since is None else self.bulbs[address](self.since))
            if on is None:
                return 0, "URLError"
            stream = self.streams[address](self.since)
            return 200, {"errors": [], "data": {
                "light": [
                    {"id": rid("light", address), "owner": {"rid": rid("device", address), "rtype": "device"},
                     "metadata": {"name": self.named[address]}, "on": {"on": on},
                     "dimming": {"brightness": 60.0}, "color": {"xy": {"x": 0.45, "y": 0.41}}, "type": "light"},
                    # On the bridge and in no area of Spectra's, so none of her business.
                    {"id": rid("other", address), "owner": {"rid": rid("device-other", address), "rtype": "device"},
                     "metadata": {"name": "Somebody else's"}, "on": {"on": on}, "type": "light"}],
                "entertainment": [
                    {"id": rid("service", address), "owner": {"rid": rid("device", address), "rtype": "device"},
                     "renderer": True, "type": "entertainment"}],
                "entertainment_configuration": [
                    {"id": rid("area", address), "status": "active" if stream else "inactive", "channels": [
                        {"channel_id": 0, "members": [
                            {"service": {"rid": rid("service", address), "rtype": "entertainment"}, "index": 0}]}],
                     "type": "entertainment_configuration"}]}[what]}
        return answer

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        done = super().run(argv, cwd, timeout, stdin)
        if "restart" in argv:
            self.restarted = self.clock
        if "MainPID" in argv:
            return Result(0, f"ActiveState=active\nMainPID={self.pid(self.since)}\n")
        if argv[0] == "journalctl":
            return Result(0, self.log(self.since))
        return done

    def http(self, method, url, body=None, timeout=30, headers=None):
        base = self.service.config["spectra_url"] + "/api"
        shown = {base + "/liveness": lambda: self.liveness(self.since),
                 base + "/ownership": lambda: (200, {"owner": self.owner}),
                 base + "/room-controls": lambda: (200, self.controls)}.get(url)
        return shown() if shown else super().http(method, url, body, timeout, headers)

    def restart(self):
        return verbs.restart(self.service, Context("infinitary", "SPEC-12"), {"target": "spectra"})["health"]

    @property
    def end_line(self):
        with open(self.service.config["channel_status"]) as file:
            return [line for line in file if "END:" in line][-1]


@pytest.fixture
def room(tmp_path):
    return Room(tmp_path)


def test_every_light_and_both_bridges_are_read_through_the_whole_window(room):
    seen = room.restart()
    assert seen["healthy"] is True and seen["why"] == []
    assert set(seen["lights"]["strips"]) == {"shelf", "desk"}
    assert set(seen["lights"]["bulbs"]) == {"Lamp 21", "Lamp 22"}
    assert seen["lights"]["bulbs"]["Lamp 21"]["color"] == {"x": 0.45, "y": 0.41}
    assert seen["lights"]["bridges"] == {"left-area": True, "right-area": True}
    at = [line["after_seconds"] for line in seen["window"]]
    assert at[0] == 0 and at[-1] >= 35, "the slowest measured restart took 35 s"
    assert max(later - earlier for earlier, later in zip(at, at[1:])) <= 5
    assert all(line["lights_read"] == 4 for line in seen["window"])
    assert "health good; read 2 strips, 2 Hue bulbs and 2 bridges" in room.end_line


def test_the_journal_is_read_again_thirty_seconds_later_and_its_errors_are_said(room):
    asked = []

    def log(since):
        asked.append(since)
        return "2026-01-05T10:00:01 host python[4100]: INFO started\n" + (
            "2026-01-05T10:00:21 host python[4100]: ERROR render: the strip went away\n" if since > 20 else "")

    room.log = log
    seen = room.restart()
    assert len(asked) == 2 and asked[1] - asked[0] >= 30
    assert [read["spectra"]["error_lines"] for read in seen["journal"]] == [0, 1]
    assert "the strip went away" in seen["journal"][1]["spectra"]["errors"][0]
    assert "1 error lines in the journal of spectra" in room.end_line


def test_a_strip_the_restart_lost_is_not_good_and_is_named(room):
    room.strips[DESK] = lambda t: None if t > 10 else True
    assert room.restart()["why"] == ["desk answered before the restart and does not now"]
    assert "health NOT good: desk answered before" in room.end_line


def test_a_strip_with_no_power_before_or_after_is_told_but_not_blamed_on_the_restart(room):
    room.lights[f"http://{DESK}/json/state"] = (0, "URLError")
    seen = room.restart()
    assert seen["healthy"] is True
    assert seen["lights"]["not_answering"] == ["desk"]


@pytest.mark.parametrize("break_it,why", [
    (lambda room: room.bulbs.update({RIGHT: lambda t: None}),
     "the Hue bridge of right-area does not answer"),
    (lambda room: room.strips.update({SHELF: lambda t: False}),
     "shelf was on before the restart and is off now"),
    (lambda room: room.bulbs.update({LEFT: lambda t: t < 30}),
     "Lamp 21 was on before the restart and is off now"),
    (lambda room: setattr(room, "pid", lambda t: 4100 if t < 25 else 4177),
     "the spectra service started again by itself"),
    (lambda room: setattr(room, "liveness", lambda t: (503, {
        "state": "live", "healthy": False, "activation_gaps": {"tube": "never came up"}})),
     "tube never came up"),
])
def test_what_is_wrong_at_the_end_of_the_window_is_named(room, break_it, why):
    break_it(room)
    seen = room.restart()
    assert seen["healthy"] is False and why in seen["why"]


def test_two_bulbs_of_one_name_on_two_bridges_are_both_read(room):
    """Each bridge names its own bulbs, and both begin at "Hue color lamp 1"."""
    room.named = {LEFT: "Hue color lamp 1", RIGHT: "Hue color lamp 1"}
    room.bulbs[LEFT] = lambda t: False
    seen = room.restart()
    assert len(seen["lights"]["bulbs"]) == 2
    assert [why for why in seen["why"] if "was on before" in why and "lamp 1" in why]


def test_a_stream_under_a_hue_hold_is_a_fault_and_without_one_is_not(room):
    room.streams[LEFT] = lambda t: True
    assert room.restart()["healthy"] is True
    room.controls = {"ambient_enabled": True, "ambient_hue_group_ids": ["right-area"]}
    assert room.restart()["healthy"] is True, "only the other area is held"
    room.controls = {"ambient_enabled": True, "ambient_hue_group_ids": []}
    assert room.restart()["why"] == ["left-area is streaming under the Hue Hold"]


def test_a_streamed_bulb_is_read_as_on_and_its_colour_is_not_believed(room):
    """A bridge answers a streamed bulb's last colour from before the stream."""
    room.streams[LEFT] = lambda t: True
    seen = room.restart()["lights"]
    assert seen["bulbs"]["Lamp 21"] == {"on": True, "brightness": None, "color": None}
    assert seen["bulbs"]["Lamp 22"]["color"] == {"x": 0.45, "y": 0.41}


def test_an_area_whose_stream_did_not_come_back_is_told(room):
    room.streams[LEFT] = lambda t: t is None or t < 1
    assert room.restart()["lights"]["stopped_streaming"] == ["left-area"]
    assert "left-area streamed before and does not now" in room.end_line


def test_bulbs_that_were_lit_for_twenty_seconds_are_told(room):
    """Seen once on a real restart: one look at the end would have missed it."""
    room.bulbs[RIGHT] = lambda t: 5 <= t < 25
    seen = room.restart()
    assert seen["lights"]["lit_for_a_while"] == ["Lamp 22"]
    assert "1 lights came on for a while and went off again" in room.end_line


def test_a_restart_nobody_could_watch_is_called_unwatched(room):
    room.owner = "released"
    room.liveness = lambda t: (200, {"state": "released", "healthy": True})
    assert room.restart()["unwatched"] is True
    assert "unwatched" in room.end_line


def test_a_light_list_that_cannot_be_read_is_never_a_good_check(room, tmp_path):
    (tmp_path / "repo" / readback.LIGHTS).write_text('{"devices": [')
    seen = room.restart()
    assert seen["healthy"] is False
    assert "the list of lights could not be read" in seen["why"][0]


def test_the_bridge_key_goes_to_the_bridges_and_nowhere_else(room, tmp_path):
    answer = json.dumps(room.restart())
    assert {url.split("/")[2] for url, headers in room.looked if KEY in headers.values()} == {LEFT, RIGHT}
    assert KEY not in answer and LEFT not in answer
    kept = [path for path in tmp_path.rglob("*") if path.is_file() and KEY in path.read_text(errors="replace")]
    assert kept == [tmp_path / "repo" / readback.LIGHTS]


def test_a_look_never_carries_the_key_past_the_bridge():
    """The real `System.look`, against a server on this computer that answers
    with a redirect to itself."""
    asked = []

    class Bridge(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *_):
            pass

    running = HTTPServer(("127.0.0.1", 0), Bridge)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    try:
        status, _ = System().look(f"http://127.0.0.1:{running.server_port}/light", {"hue-application-key": KEY})
    finally:
        running.shutdown()
        running.server_close()
    assert status == 302 and asked == ["/light"]
