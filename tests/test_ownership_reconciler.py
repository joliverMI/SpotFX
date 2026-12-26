"""The second-writer warning — offline proof (report gate e3, two-writers
incident 2026-08-13; REPAIRED by HOUS-372-18, the Admiral's own words:
*"Repair it: it warns, and never changes a light"*).

Covers `spectra/services/ownership_reconciler.py`: while SPECTRA owns, no
WLED of hers may report realtime data arriving from an address that is not
this host's. House's own six asks are each a test below —

  * another address warns                → `test_a_foreign_address_ripens_into_a_warning`
  * Spectra's own address does not       → `test_this_hosts_own_address_is_never_a_second_writer`
  * a lent strip does not                → `test_a_lent_tv_strip_is_skipped`
  * the same strip NOT lent does         → `test_the_same_strip_not_lent_is_named`
  * a warning clears                     → `test_a_warning_clears_when_the_address_stops_showing`
  * nothing is written to any light      → `test_no_write_ever_reaches_a_light`

plus the endpoint it reads (`json/info`, never `json/state`), the
three-reads-a-pass rule, the 60 s ripening, the voice borrow, and the
REMOVED escalation.

WHAT THIS FILE NO LONGER CLAIMS, and why: an earlier version of this
docstring said the WLED probe "catches ANY rogue process painting a strip".
That was wrong. It is an ADDRESS check: a second program on SPECTRA's OWN
computer sends from this same host, so the fixture reports this host in
`lip` and the read is indistinguishable from SPECTRA's own stream — the
2026-08-13 incident's own second writer (a separate LedFX on this machine)
would NOT have been caught by it. What it catches is a writer on ANOTHER
machine. `test_a_second_program_on_this_host_is_still_missed` pins that
honestly rather than leaving the overclaim in prose.
"""
from __future__ import annotations

import asyncio
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import light_ownership as lo

_ORIGINAL_OWNERSHIP_FILE = lo.OWNERSHIP_FILE


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _restore_ownership_file():
    yield
    lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


def _own_file(tmp_path) -> None:
    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"


def _spectra_owns(tmp_path) -> None:
    _own_file(tmp_path)
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))


# ── fakes ──────────────────────────────────────────────────────────────────

class FakeWLED:
    """Answers `get_info()` with a script of bodies — one per read — so the
    three-reads-a-pass rule can be proven. `get_state()` is present and
    RAISES: the repaired check must never touch `json/state`, where WLED
    reports neither `live` nor `lip` (`fx/VENDOR.md` #8)."""

    def __init__(self, *infos, raises: bool = False):
        self.infos = list(infos)
        self.raises = raises
        self.reads = 0
        self.writes: list = []

    async def get_info(self):
        self.reads += 1
        if self.raises:
            raise ConnectionError("unreachable")
        if not self.infos:
            return {}
        index = min(self.reads - 1, len(self.infos) - 1)
        return self.infos[index]

    async def get_state(self):
        raise AssertionError(
            "the repaired check must read json/info, never json/state")

    async def release_realtime(self):
        self.writes.append({"live": False})


class FakeDevice:
    def __init__(self, device_id, wled, name=None, address=None):
        self.id = device_id
        self.wled = wled
        self._config = {"name": name or device_id, "ip_address": address}


class FakeHost:
    def __init__(self, devices):
        self.devices = {d.id: d for d in devices}


class FakeLive:
    def __init__(self, host):
        self.host = host


@pytest.fixture
def room(monkeypatch):
    """A room whose devices and lend map the test sets, with this host's own
    address pinned so "foreign" is decidable offline."""
    import fx.utils as fx_utils
    import spectra.services.live_host as live_host_module
    from spectra.services import ownership_reconciler as recon

    monkeypatch.setattr(fx_utils, "get_local_ip", lambda: "10.0.0.5")
    # No real sleeping between the three reads: the rule under test is "any
    # read showing it counts", not the wall time between them.
    monkeypatch.setattr(recon, "READ_SPACING_S", 0.0)

    class Room:
        def __init__(self):
            self.recon = recon

        def lights(self, *devices):
            monkeypatch.setattr(live_host_module, "live",
                                FakeLive(FakeHost(list(devices))))

        def lend(self, mapping):
            monkeypatch.setattr(recon, "lent_fixtures", lambda: dict(mapping))

        def ripen(self, device_id, *, passes=None):
            """Age a standing suspicion past the 60 s / 3-pass bar without
            waiting for it, the way the dark-light watch's own tests do."""
            suspect = recon._suspects[device_id]
            suspect.first_bad_wall = (suspect.last_bad_wall
                                      - recon.WARN_AFTER_S - 1)
            suspect.passes = (recon.MIN_BAD_PASSES if passes is None
                              else passes)

    return Room()


LIVE_FOREIGN = {"live": True, "lip": "192.168.1.50"}
LIVE_OURS = {"live": True, "lip": "10.0.0.5"}
IDLE = {"live": False, "lip": ""}


# ── 1. the pass: who is named, who is not ──────────────────────────────────

def test_the_read_uses_json_info_not_json_state(tmp_path, room):
    """The whole defect HOUS-372-18 repairs: `live`/`lip` live under
    `json/info` ONLY. `FakeWLED.get_state` raises, so a regression to the
    old endpoint fails here rather than going quietly dormant again."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled, address="10.0.0.9"))

    result = _run(room.recon.check())

    assert wled.reads == room.recon.READS_PER_PASS
    assert result.violated is True


def test_this_hosts_own_address_is_never_a_second_writer(tmp_path, room):
    """House's ask #2: Spectra's own address does not warn."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_OURS)),
                FakeDevice("loopback", FakeWLED({"live": True,
                                                 "lip": "127.0.0.1"})),
                FakeDevice("idle", FakeWLED(IDLE)))

    result = _run(room.recon.check())

    assert result.violated is False
    assert result.findings == []
    assert result.checked == 3


def test_a_foreign_address_is_found_and_named_with_it(tmp_path, room):
    """House's ask #1, at the pass level: another address is a finding, and
    the sentence says which address."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_OURS)),
                FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN),
                           name="TV Backlight", address="10.0.0.9"))

    result = _run(room.recon.check())

    assert result.violated is True
    assert [f.device_id for f in result.findings] == ["tv-backlight"]
    finding = result.findings[0]
    assert finding.lip == "192.168.1.50"
    assert "192.168.1.50" in finding.why
    assert "TV Backlight" in finding.why
    assert "crystal" not in result.reasons[0]


def test_one_read_of_three_showing_a_foreign_address_counts(tmp_path, room):
    """DJ's decision on House's first open point: `lip` follows whichever
    packet came last, so a pass counts a foreign address if ANY of its
    reads shows one — here the middle read, with SPECTRA's own address
    either side of it."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_OURS, LIVE_FOREIGN, LIVE_OURS)
    room.lights(FakeDevice("crystal", wled))

    result = _run(room.recon.check())

    assert wled.reads == 3
    assert result.violated is True
    assert result.findings[0].saw == 1
    assert result.findings[0].of_reads == 3


def test_a_single_read_would_have_missed_it(tmp_path, room):
    """The same fixture, read ONCE, shows this host and looks clean — which
    is exactly why the pass takes three."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal",
                           FakeWLED(LIVE_OURS, LIVE_FOREIGN, LIVE_OURS)))

    import spectra.services.ownership_reconciler as recon
    recon.READS_PER_PASS = 1
    try:
        result = _run(recon.check())
    finally:
        recon.READS_PER_PASS = 3
    assert result.violated is False


def test_the_address_we_reach_a_fixture_from_is_never_foreign(tmp_path,
                                                              room,
                                                              monkeypatch):
    """This host has more than one way out (a tailscale interface beside the
    LAN), and `get_local_ip()` answers only for the default route. The
    address SPECTRA actually SENDS FROM to that fixture is hers too — a
    fixture reached over another interface must not read as a stranger and
    raise a CRITICAL over a working room."""
    from spectra.services import ownership_reconciler as recon

    monkeypatch.setattr(recon, "_source_address_for",
                        lambda address: "10.9.9.9")
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal",
                           FakeWLED({"live": True, "lip": "10.9.9.9"})))

    result = _run(recon.check())
    assert result.violated is False, (
        "the interface SPECTRA reaches this fixture on is not a second "
        "writer")


def test_an_unroutable_fixture_address_does_not_break_the_pass(monkeypatch):
    """`_source_address_for` answers None rather than raising for an address
    that cannot be resolved or routed — the pass goes on with the default
    route's answer alone."""
    from spectra.services import ownership_reconciler as recon

    assert recon._source_address_for(None) is None
    assert recon._source_address_for(
        "no-such-fixture.invalid:8080") is None
    own = recon._own_addresses("10.0.0.5", ["no-such-fixture.invalid"])
    assert "10.0.0.5" in own and "127.0.0.1" in own


def test_an_unreachable_light_is_unchecked_never_accused(tmp_path, room):
    """A light that cannot be reached cannot be painting anything. It is
    also asked only ONCE a pass: a silent fixture costs a full timeout
    every time, and asking it twice more proves nothing."""
    _spectra_owns(tmp_path)
    silent = FakeWLED(raises=True)
    room.lights(FakeDevice("sconce", silent),
                FakeDevice("crystal", FakeWLED(LIVE_OURS)))

    result = _run(room.recon.check())

    assert result.violated is False
    assert result.unchecked == ["sconce"]
    assert silent.reads == 1


def test_a_whole_pass_that_cannot_be_taken_reports_no_violation(tmp_path,
                                                                room,
                                                                monkeypatch):
    """This module PROVES a violation; it never assumes one from a read it
    could not take."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_FOREIGN)))

    from spectra.services import wled_offloop

    async def boom(*args, **kwargs):
        raise TimeoutError("the pool never answered")

    monkeypatch.setattr(wled_offloop, "run", boom)

    result = _run(room.recon.check())
    assert result.violated is False
    assert result.unchecked == ["crystal"]


def test_check_is_vacuous_when_spectra_does_not_own(tmp_path, monkeypatch):
    from spectra.services import ownership_reconciler as recon

    _own_file(tmp_path)  # default record: released — nobody drives the room

    async def boom():
        raise AssertionError("must not probe devices when spectra doesn't own")

    monkeypatch.setattr(recon, "_foreign_wled_sources", boom)

    result = _run(recon.check())
    assert result.violated is False
    assert result.reasons == []


# ── 2. the lend: what it refuses to accuse ─────────────────────────────────

def test_a_lent_tv_strip_is_skipped(tmp_path, room):
    """House's ask #3. HyperHDR painting a strip the room has LENT it is
    the arrangement working, not a second writer."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("tv-backlight", wled))
    room.lend({"tv-backlight": "lent — TV Music is off — Hyperion drives "
                               "the strip"})

    result = _run(room.recon.check())

    assert result.violated is False
    assert "tv-backlight" in result.skipped
    assert wled.reads == 0, "a lent strip is not even read"


def test_the_same_strip_not_lent_is_named(tmp_path, room):
    """House's ask #4, the other half of the pair above: the SAME fixture,
    the SAME foreign address, no lend — HyperHDR drawing over SPECTRA's own
    stream is the two-writers shape and is named."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN)))
    room.lend({})

    result = _run(room.recon.check())

    assert result.violated is True
    assert [f.device_id for f in result.findings] == ["tv-backlight"]


def test_a_voice_borrowed_strip_is_skipped(tmp_path, room, monkeypatch):
    """The voice overlay borrows a lent TV strip back for the wake colour
    and hands it straight back — the hand-back is in flight by
    construction, so the strip is not ours to claim about."""
    _spectra_owns(tmp_path)
    from spectra.services import house_voice

    monkeypatch.setattr(house_voice, "borrowed_device",
                        lambda: "tv-backlight")
    # No lend reason at all — only the borrow — so this proves the borrow
    # alone is enough, not that the lend happened to cover it.
    import spectra.services.house_fixtures as house_fixtures
    monkeypatch.setattr(house_fixtures, "lend_reasons", lambda: {})
    room.lights(FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN)))

    result = _run(room.recon.check())

    assert result.violated is False
    assert "tv-backlight" in result.skipped
    assert "voice" in result.skipped["tv-backlight"]


def test_an_unreadable_house_seam_lends_nothing_and_never_writes(monkeypatch):
    """`lent_fixtures()` never raises: a house seam that cannot be read
    means no lend is known, which only makes the check stricter — and a
    stricter check WARNS, it does not write."""
    from spectra.services import ownership_reconciler as recon
    import spectra.services.house_fixtures as house_fixtures
    import spectra.services.house_voice as house_voice

    def boom(*args, **kwargs):
        raise RuntimeError("the house store is not readable here")

    monkeypatch.setattr(house_fixtures, "lend_reasons", boom)
    monkeypatch.setattr(house_voice, "borrowed_device", boom)

    assert recon.lent_fixtures() == {}


# ── 3. ripening and clearing ───────────────────────────────────────────────

def test_a_foreign_address_ripens_into_a_warning(tmp_path, room, caplog):
    """House's ask #1 end to end: after about 60 s of repeated findings the
    warning is NAMED — on the status surface and in the log."""
    _spectra_owns(tmp_path)
    caplog.set_level("CRITICAL",
                     logger="spectra.services.ownership_reconciler")
    room.lights(FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN),
                           name="TV Backlight", address="10.0.0.9"))

    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 0, (
        "one pass is not 60 seconds — a single noisy read never warns")
    assert room.recon.status()["watching"][0]["device_id"] == "tv-backlight"

    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 1
    named = status["warnings"][0]
    assert named["lip"] == "192.168.1.50"
    assert "TV Backlight" in named["why"]
    assert "SECOND WRITER" in caplog.text
    assert "second_writers" in caplog.text
    assert room.recon.liveness_summary()["warning_count"] == 1
    assert "TV Backlight" in room.recon.summary()


def test_three_passes_are_needed_as_well_as_the_minute(tmp_path, room):
    """60 s AND three passes — the dark-light watch's own pair, so one
    long-ago read plus one now cannot name a light."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_FOREIGN)))

    _run(room.recon._tick())
    room.ripen("crystal", passes=1)
    _run(room.recon._tick())          # two passes, a minute apart

    assert room.recon.status()["warning_count"] == 0
    _run(room.recon._tick())          # the third
    assert room.recon.status()["warning_count"] == 1


def test_a_warning_clears_when_the_address_stops_showing(tmp_path, room,
                                                         caplog):
    """House's ask #5. The clear is a line too — HyperHDR's tail after a
    lend ends is exactly this shape."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("tv-backlight", wled, name="TV Backlight"))

    _run(room.recon._tick())
    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    wled.infos = [LIVE_OURS]
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["watching"] == []
    assert status["warnings_total"] == 1, "the count it happened stands"
    assert "second writer GONE" in caplog.text
    assert status["recent"][-1]["event"] == "cleared"


def test_a_light_that_went_unread_does_not_clear_a_named_warning(tmp_path,
                                                                 room):
    """An unknown reading is neither evidence of a second writer nor of its
    absence — the suspicion stands untouched, clock and all (the dark-light
    watch's own rule)."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled))

    _run(room.recon._tick())
    room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    wled.raises = True
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1
    assert room.recon.status()["last_pass"]["unchecked"] == ["crystal"]


def test_a_lend_arriving_drops_the_claim_with_a_line(tmp_path, room):
    """Lending the strip out mid-warning is not "the second writer left" —
    it is "this is no longer ours to claim", and the clear line says so."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN)))

    _run(room.recon._tick())
    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    room.lend({"tv-backlight": "lent — the roku is playing"})
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert "lent" in status["recent"][-1]["how"]


def test_releasing_the_room_stands_the_check_down(tmp_path, room):
    """SPECTRA letting go of the room is not a second-writer warning: the
    claim is dropped and the surface says it is standing down."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_FOREIGN)))

    _run(room.recon._tick())
    room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    lo._save(lo.OwnershipRecord(owner="released"))
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["last_pass"]["gate"] == "SPECTRA does not own the room"
    assert "standing down" in status["summary"]
    assert "stood down" in status["recent"][-1]["how"]


def test_the_live_stack_being_down_stands_the_check_down(tmp_path, room,
                                                         monkeypatch):
    """No stack means SPECTRA is streaming to nothing and has no standing to
    comment on his fixtures — a gated pass is not evidence a second writer
    left, so the claim is DROPPED, not cleared as gone."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_FOREIGN)))

    _run(room.recon._tick())
    room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    import spectra.services.live_host as live_host_module
    monkeypatch.setattr(live_host_module, "live", FakeLive(None))
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["last_pass"]["gate"] == "the live stack is down"


# ── 4. it never changes a light ────────────────────────────────────────────

def test_the_escalation_path_is_gone(monkeypatch):
    """House's ask #4 and the Admiral's own words: `never changes a light`.
    Releasing the room changes every light in it, so the knob that did it
    is REMOVED, not defaulted off. Set the old environment variable and
    there is nothing left for it to arm."""
    monkeypatch.setenv("SPECTRA_RECONCILER_ESCALATE", "1")
    from spectra.services import ownership_reconciler as recon

    for gone in ("_escalate", "_escalation_enabled", "ESCALATE_AFTER_TICKS",
                 "_violation_streak"):
        assert not hasattr(recon, gone), (
            f"{gone} is back — this module may never change a light")
    source = (Path(__file__).resolve().parent.parent
              / "spectra/services/ownership_reconciler.py").read_text()
    # Past the module docstring, which NAMES both as removed on purpose.
    code = source.split('"""', 2)[2]
    assert "release_room" not in code
    assert "SPECTRA_RECONCILER_ESCALATE" not in code
    assert "getenv" not in code, (
        "no environment knob may arm anything in this module again")


def test_no_write_ever_reaches_a_light(tmp_path, room):
    """House's ask #6, at the fake: a sustained finding, ticked past its
    warning and on — and the fixture's write log stays empty, the ownership
    record stays exactly as it was, and `SPECTRA_RECONCILER_ESCALATE=1` in
    the environment changes neither."""
    import os
    os.environ["SPECTRA_RECONCILER_ESCALATE"] = "1"
    try:
        _spectra_owns(tmp_path)
        before = lo.load()
        wled = FakeWLED(LIVE_FOREIGN)
        room.lights(FakeDevice("crystal", wled))

        _run(room.recon._tick())
        room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
        for _ in range(6):
            _run(room.recon._tick())

        assert room.recon.status()["warning_count"] == 1
        assert wled.writes == [], "the reconciler wrote to a light"
        after = lo.load()
        assert after.owner == before.owner == lo.SPECTRA
        assert after.updated_at == before.updated_at
    finally:
        os.environ.pop("SPECTRA_RECONCILER_ESCALATE", None)


def test_no_http_write_reaches_a_real_socket(tmp_path, monkeypatch):
    """The same claim against a REAL WLED-shaped HTTP endpoint and the real
    vendored transport: every request the pass makes is a GET of
    `json/info`, and the light records no POST at all."""
    from fx.utils import WLED
    import fx.utils as fx_utils
    import spectra.services.live_host as live_host_module
    from spectra.services import ownership_reconciler as recon

    requests_seen: list = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            requests_seen.append(("GET", self.path))
            self._send({"live": True, "lip": "192.168.1.50"})

        def do_POST(self):
            requests_seen.append(("POST", self.path))
            self._send({})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    address = "127.0.0.1:%d" % server.server_address[1]
    try:
        monkeypatch.setattr(fx_utils, "get_local_ip", lambda: "10.0.0.5")
        monkeypatch.setattr(recon, "READ_SPACING_S", 0.0)
        monkeypatch.setattr(recon, "lent_fixtures", dict)
        _spectra_owns(tmp_path)
        device = FakeDevice("crystal", WLED(address), address=address)
        monkeypatch.setattr(live_host_module, "live",
                            FakeLive(FakeHost([device])))

        result = _run(recon.check())
    finally:
        server.shutdown()
        server.server_close()

    assert result.violated is True
    assert requests_seen, "the pass never reached the light at all"
    assert all(method == "GET" for method, _ in requests_seen), (
        f"something other than a read reached the light: {requests_seen}")
    assert {path for _, path in requests_seen} == {"/json/info"}


def test_the_warning_is_never_part_of_healthy():
    """It must never be able to restart SPECTRA: the systemd dead-man and
    the fleet checker read `healthy`, and a restart cannot evict another
    machine's writer while it certainly WOULD re-activate his room."""
    source = (Path(__file__).resolve().parent.parent
              / "spectra/api/ownership.py").read_text()
    body = source[source.index("def get_liveness"):]
    healthy_lines = [line for line in body.splitlines()
                     if "healthy" in line and "second_writer" in line]
    assert healthy_lines == []
    assert '"second_writers": ownership_reconciler.liveness_summary()' in body


def _name_a_warning(device_id="tv-backlight", name="TV Backlight"):
    """Put a NAMED warning into the module's state directly — the exact
    shape `_mark` leaves behind once a finding has ripened, without waiting
    out the 60 s for it."""
    from spectra.services import ownership_reconciler as recon

    now = 1_000_000.0
    recon._suspects[device_id] = recon.Suspicion(
        device_id=device_id, name=name, address="10.0.0.9",
        lip="192.168.1.50", why="%s is painted from 192.168.1.50" % name,
        reason="live=true lip=192.168.1.50 on 3 of 3 read(s) of json/info",
        first_bad_wall=now - 90, last_bad_wall=now, passes=3,
        warned_wall=now - 30)
    assert recon.status()["warning_count"] == 1
    return recon


def _healthy_stack():
    """A render plane the dead-man and the liveness endpoint both call
    healthy: one active virtual, stamped a moment ago."""
    import time as _time
    from spectra.services.live_host import LiveLights

    class _Thread:
        @staticmethod
        def is_alive():
            return True

    class _Effect:
        type = "melt"
        is_active = True
        pixels = None

    class _Virtual:
        def __init__(self, vid):
            self.id = vid
            self._active = True
            self._paused = False
            self._active_effect = _Effect()
            self._thread = _Thread()

        @property
        def active(self):
            return self._active

        @property
        def active_effect(self):
            return self._active_effect

    class _Registry(dict):
        restore_failures: dict = {}

    virtual = _Virtual("crystal-mapper")
    stack = LiveLights()
    stack.host = type("FakeHost", (), {
        "virtuals": _Registry({virtual.id: virtual}),
        "devices": _Registry(),
    })()
    stack.freshness.marks = {virtual.id: _time.monotonic()}
    stack.expected_active_ids = {virtual.id}
    return stack


def _liveness(stack, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from spectra.app import create_app
    from spectra.services import live_host
    import spectra.api.ownership as ownership_api

    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    monkeypatch.setattr(live_host, "live", stack)
    monkeypatch.setattr(ownership_api, "live", stack)
    return TestClient(create_app()).get("/api/liveness")


def test_a_named_warning_leaves_healthy_true_on_the_liveness_endpoint(
        tmp_path, monkeypatch):
    """THE PROPERTY THAT KEEPS IT FROM RESTARTING SPECTRA, proven through
    the real endpoint rather than by reading the source: a NAMED
    second-writer warning rides on the payload and `healthy` stays true
    (200, not 503). The systemd dead-man and the fleet's external checker
    read that bit, and SPECTRA re-activating is a visible, un-undoable
    event in his room — while a restart could not evict another machine's
    writer anyway."""
    recon = _name_a_warning()
    stack = _healthy_stack()
    assert stack.fresh() is True and stack.render_stall() is None

    response = _liveness(stack, tmp_path, monkeypatch)
    body = response.json()

    assert body["healthy"] is True and response.status_code == 200
    assert body["second_writers"]["warning_count"] == 1
    assert body["second_writers"]["warnings"][0]["lip"] == "192.168.1.50"
    # And the dead-man's OWN view is untouched by the warning: the one
    # predicate it withholds pings over still reads a healthy plane.
    assert body["render_stall"] is None
    assert recon.status()["warning_count"] == 1, "the warning still stands"


def test_the_warning_changes_nothing_else_on_the_payload(tmp_path,
                                                         monkeypatch):
    """The same room, read twice — once quiet, once with a warning named.
    Every field the dead-man or the fleet checker reads is identical; only
    `second_writers` differs."""
    stack = _healthy_stack()
    quiet = _liveness(stack, tmp_path, monkeypatch).json()

    _name_a_warning()
    stack = _healthy_stack()
    warned = _liveness(stack, tmp_path, monkeypatch).json()

    watched = ("healthy", "state", "owner", "render_stall", "activation_gaps",
               "contract")
    for key in watched:
        assert quiet.get(key) == warned.get(key), key
    assert quiet["second_writers"]["warning_count"] == 0
    assert warned["second_writers"]["warning_count"] == 1


def test_a_named_warning_leaves_the_ownership_payload_readable(tmp_path,
                                                               monkeypatch):
    """The room bar polls `GET /api/ownership` every 4 s — the warning must
    arrive there as an ordinary 200 beside `dark_fixtures`, not as an
    error."""
    _name_a_warning()
    from fastapi.testclient import TestClient

    from spectra.app import create_app
    from spectra.services import live_host
    import spectra.api.ownership as ownership_api

    stack = _healthy_stack()
    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    monkeypatch.setattr(live_host, "live", stack)
    monkeypatch.setattr(ownership_api, "live", stack)

    response = TestClient(create_app()).get("/api/ownership")
    body = response.json()

    assert response.status_code == 200
    assert body["second_writers"]["warning_count"] == 1
    assert "dark_fixtures" in body


def test_the_dead_man_and_the_crew_door_never_read_the_warning():
    """Belt to the braces above: the two things that can actually stop or
    refuse over this room — `frame_watchdog`/`live_host` (the systemd
    dead-man's own pair) and `ops/spectra_service`'s two-writers gate (the
    loopback door the Infinitary crew calls) — must not read the
    reconciler's surface at all. A later edit wiring it in would fail
    here."""
    root = Path(__file__).resolve().parent.parent
    for relative in ("spectra/services/frame_watchdog.py",
                     "spectra/services/live_host.py",
                     "ops/spectra_service/gates.py",
                     "ops/spectra_service/core.py"):
        source = (root / relative).read_text()
        assert "second_writer" not in source, relative
        assert "ownership_reconciler" not in source, relative


# ── 5. what it still misses, said honestly ─────────────────────────────────

def test_a_second_program_on_this_host_is_still_missed(tmp_path, room):
    """THE CORRECTION HOUS-372-18 ASKED FOR, as a test rather than a claim
    in prose: a second program on SPECTRA's own computer sends from this
    same host, so the fixture reports this host's address and the read
    cannot be told from SPECTRA's own stream. This check does NOT catch it
    — the 2026-08-13 incident's own second writer included."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_OURS)))

    result = _run(room.recon.check())

    assert result.violated is False, (
        "if this ever starts failing, the check has grown a same-host "
        "signal — update the docstrings that say it has not")


def test_status_reports_a_quiet_room_without_pretending_to_more(tmp_path,
                                                                room):
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal", FakeWLED(LIVE_OURS)))

    assert room.recon.summary() == "not checked yet"
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["last_pass"]["checked"] == 1
    assert "report only this host" in status["summary"]
    assert status["reads_per_pass"] == 3
    assert status["warn_after_s"] == 60.0
