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

        def fake_clock(self, step_s):
            """Drive the module's wall clock by hand, `step_s` per pass.

            HOUS-372-20: `run_supervised` sleeps TICK_S AFTER each pass, so
            real passes come TICK_S + the pass's own cost apart — House
            measured 3.0 s over his five WLEDs, so 33 s, not 30. Tests that
            stepped exactly 30 s could not see a rule that breaks at 99 s.
            Returns a `tick()` that advances the clock and runs one pass."""
            at = [1_000_000.0]
            monkeypatch.setattr(recon, "clock", lambda: at[0])

            def tick():
                result = _run(recon._tick())
                at[0] += step_s
                return result

            return tick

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


def test_one_read_of_the_pass_showing_a_foreign_address_counts(tmp_path,
                                                               room):
    """DJ's decision on House's first open point: `lip` follows whichever
    packet came last, so a pass counts a foreign address if ANY of its
    reads shows one — here the second read, with SPECTRA's own address
    either side of it."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_OURS, LIVE_FOREIGN, LIVE_OURS)
    room.lights(FakeDevice("crystal", wled))

    result = _run(room.recon.check())

    assert wled.reads == room.recon.READS_PER_PASS == 6, (
        "six reads a pass — House's measurement, HOUS-372-19")
    assert result.violated is True
    assert result.findings[0].saw == 1
    assert result.findings[0].of_reads == 6


def test_a_single_read_would_have_missed_it(tmp_path, room, monkeypatch):
    """The same fixture, read ONCE, shows this host and looks clean — which
    is exactly why the pass takes several. `monkeypatch`, not a hand-rolled
    try/finally: an earlier version of this test restored the constant to a
    hard-coded 3 and silently clobbered the module global for every test
    after it in this file, which is how the six-read change nearly shipped
    with half the file still running on three."""
    _spectra_owns(tmp_path)
    room.lights(FakeDevice("crystal",
                           FakeWLED(LIVE_OURS, LIVE_FOREIGN, LIVE_OURS)))

    monkeypatch.setattr(room.recon, "READS_PER_PASS", 1)
    result = _run(room.recon.check())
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


def test_a_warning_clears_when_the_other_program_really_stops(tmp_path,
                                                              room, caplog):
    """House's ask #5, on HOUS-372-19's terms: the other program REALLY
    stops, so three clean passes in a row land and the warning clears with
    its line. The first two clean passes do NOT clear it — that is the
    whole of the change House asked for."""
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
    for clean in range(1, room.recon.CLEAR_AFTER_CLEAN_PASSES):
        _run(room.recon._tick())
        status = room.recon.status()
        assert status["warning_count"] == 1, (
            f"{clean} clean pass(es) must not drop a named warning")
        assert status["warnings"][0]["clean_passes"] == clean
        assert status["last_pass"]["clearing"] == {"tv-backlight": clean}
        assert "on the way out" in status["summary"]

    _run(room.recon._tick())            # the third in a row

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["watching"] == []
    assert status["warnings_total"] == 1, "the count it happened stands"
    assert "second writer GONE" in caplog.text
    assert status["recent"][-1]["event"] == "cleared"
    assert "3 passes in a row" in status["recent"][-1]["how"]


def test_two_streams_with_occasional_clean_passes_keep_their_warning(
        tmp_path, room, caplog):
    """HOUS-372-19's headline ask. With two programs drawing at once `lip`
    follows whichever packet came last, so a whole pass can land on
    SPECTRA's own packets by chance. House measured the old rule — clear on
    ONE clean pass — leaving a named warning up only 67% of the time at
    30/30 packets a second, vanishing and then needing three more passes to
    come back. Here every third pass reads clean: the warning must STAY UP
    and be raised exactly ONCE."""
    _spectra_owns(tmp_path)
    caplog.set_level("CRITICAL",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("tv-backlight", wled, name="TV Backlight"))

    _run(room.recon._tick())
    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    # 21 more passes, every third one landing entirely on SPECTRA's packets.
    for pass_index in range(21):
        wled.infos = [LIVE_OURS if pass_index % 3 == 2 else LIVE_FOREIGN]
        _run(room.recon._tick())
        assert room.recon.status()["warning_count"] == 1, (
            f"the warning dropped on pass {pass_index} — a clean pass every "
            f"third pass must never reach {room.recon.CLEAR_AFTER_CLEAN_PASSES} "
            f"in a row")

    status = room.recon.status()
    assert status["warnings_total"] == 1
    raised = [e for e in status["recent"] if e["event"] == "raised"]
    assert len(raised) == 1, "raised once, not once per clean/dirty cycle"
    assert [e for e in status["recent"] if e["event"] == "cleared"] == []
    assert caplog.text.count("SECOND WRITER:") == 1


# ── passes at the REAL cadence, not an exact TICK_S (HOUS-372-20) ─────────

#: What a pass really costs HIM: `run_supervised` sleeps TICK_S AFTER each
#: pass and House measured a six-read pass over his five WLEDs at 3.0 s, so
#: passes land about 33 s apart, not 30. Every rule expressed in SECONDS has
#: to hold at this spacing, and the ones below did not.
REAL_PASS_INTERVAL_S = 33.0


def test_two_clean_passes_at_the_real_cadence_do_not_end_the_episode(
        tmp_path, room, caplog):
    """HOUS-372-20's fault, as House played it through this engine: named,
    two CLEAN passes, found again — F F F F C C F at 33 s a pass. The gap
    was measured from the last FINDING, so those two clean passes plus the
    next finding made 99 s, cleared the 90 s bar and ended the episode,
    logging "second writer GONE ... it went unread for 99s" about a light
    that had just been read clean twice. The warning must stay up, be
    raised once, and nothing may say GONE."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("tv-backlight", wled, name="TV Backlight"))
    tick = room.fake_clock(REAL_PASS_INTERVAL_S)

    for _ in range(4):                      # F F F F — named by the third
        tick()
    assert room.recon.status()["warning_count"] == 1

    wled.infos = [LIVE_OURS]                # C C — held by the hysteresis
    tick()
    tick()
    assert room.recon.status()["warning_count"] == 1

    wled.infos = [LIVE_FOREIGN]             # F — the other program is back
    tick()

    status = room.recon.status()
    assert status["warning_count"] == 1, (
        "two clean passes at 33s a pass must not end the episode — they are "
        "reads, and the clean-pass rule had just deliberately held this")
    named = status["warnings"][0]
    assert named["episodes"] == 1, "one episode, never interrupted"
    assert named["clean_passes"] == 0, "found again, so the clean run is over"
    assert status["warnings_total"] == 1
    assert len([e for e in status["recent"] if e["event"] == "raised"]) == 1
    assert "GONE" not in caplog.text
    assert "episode ENDED" not in caplog.text


def test_two_unread_passes_at_the_real_cadence_do_not_end_the_episode(
        tmp_path, room, caplog):
    """The same shape with U U instead of C C — F F F F U U F — which House
    also measured ending the episode at 33 s a pass. Two missed reads are
    nothing like the hours the episode rule exists for: EPISODE_GAP_S is
    five minutes, about nine real passes."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("tv-backlight", wled, name="TV Backlight"))
    tick = room.fake_clock(REAL_PASS_INTERVAL_S)

    for _ in range(4):
        tick()
    assert room.recon.status()["warning_count"] == 1

    wled.raises = True                      # U U — asked, no answer
    tick()
    tick()
    assert room.recon.status()["warning_count"] == 1
    assert room.recon.status()["last_pass"]["unchecked"] == ["tv-backlight"]

    wled.raises = False
    tick()

    status = room.recon.status()
    assert status["warning_count"] == 1
    assert status["warnings"][0]["episodes"] == 1
    assert status["warnings_total"] == 1
    assert len([e for e in status["recent"] if e["event"] == "raised"]) == 1
    assert "GONE" not in caplog.text
    assert "episode ENDED" not in caplog.text


def test_the_episode_gap_is_measured_from_the_last_read_not_the_last_finding(
        tmp_path, room):
    """The rule behind both tests above, stated once: a CLEAN pass is a
    read, so it pushes the episode clock forward exactly as a finding does.
    Before HOUS-372-20 only a finding did, which is why clean passes
    accumulated into a "gap"."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled))
    tick = room.fake_clock(REAL_PASS_INTERVAL_S)

    tick()
    at_finding = room.recon._suspects["crystal"].last_read_wall

    wled.infos = [LIVE_OURS]
    tick()
    suspect = room.recon._suspects["crystal"]
    assert suspect.last_read_wall > at_finding, (
        "a clean pass is a read and must move the episode clock")
    assert suspect.last_read_wall > suspect.last_bad_wall, (
        "the read clock is ahead of the last finding, which is the whole "
        "distinction HOUS-372-20 asked for")

    wled.raises = True
    unread_at = suspect.last_read_wall
    tick()
    assert room.recon._suspects["crystal"].last_read_wall == unread_at, (
        "an unread pass is not a read and must NOT move the episode clock")


def test_an_episode_still_ends_after_a_real_gap_at_the_real_cadence(
        tmp_path, room, caplog):
    """The rule still does its job at 33 s a pass: a light nobody can read
    for longer than EPISODE_GAP_S starts a fresh episode when it comes back,
    so the hours never end up inside its clock.

    The episode ends ON THE NEXT FINDING, not during the silence, and that
    is deliberate: an unread pass is not evidence of anything, so there is
    nothing to say while the light is quiet. The warning therefore STANDS,
    untouched, for the whole gap — which is the behaviour the dark-light
    watch has too — and is only restated as a fresh episode once there is a
    new reading to restate it from."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled, name="Crystal"))
    tick = room.fake_clock(REAL_PASS_INTERVAL_S)

    for _ in range(4):
        tick()
    assert room.recon.status()["warning_count"] == 1

    # Twelve unread passes — about 400 s, past EPISODE_GAP_S's 300 s.
    wled.raises = True
    unread_passes = 12
    for _ in range(unread_passes):
        tick()
    assert room.recon.status()["warning_count"] == 1, (
        "silence says nothing, so the standing claim is untouched")
    assert "episode ENDED" not in caplog.text

    # It answers again, still painted from the other address.
    wled.raises = False
    tick()

    assert room.recon.status()["warning_count"] == 0
    fresh = room.recon.status()["watching"][0]
    assert fresh["episodes"] == 2 and fresh["passes"] == 1
    assert fresh["seen_for_s"] < 1.0, "the gap is outside the fresh clock"
    assert "episode ENDED" in caplog.text
    assert "GONE" not in caplog.text
    assert unread_passes * REAL_PASS_INTERVAL_S > room.recon.EPISODE_GAP_S > (
        3 * REAL_PASS_INTERVAL_S), (
        "the bar must sit well above a few real passes and still inside a "
        "handful of minutes")


def test_an_unripened_finding_is_reset_by_three_clean_passes(tmp_path, room):
    """The other half of House's change: an un-ripened finding is reset the
    same way, so it needs a fresh minute rather than banking the passes it
    had before the other program stopped."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled))

    _run(room.recon._tick())
    _run(room.recon._tick())
    assert room.recon.status()["watching"][0]["passes"] == 2

    wled.infos = [LIVE_OURS]
    for _ in range(room.recon.CLEAR_AFTER_CLEAN_PASSES - 1):
        _run(room.recon._tick())
        assert room.recon.status()["watching"], (
            "an un-ripened finding must not be reset on one clean pass "
            "either — the same chance read drops it")
    _run(room.recon._tick())
    assert room.recon.status()["watching"] == []

    wled.infos = [LIVE_FOREIGN]
    _run(room.recon._tick())
    watching = room.recon.status()["watching"]
    assert watching[0]["passes"] == 1, "a fresh finding, not a continued one"
    assert watching[0]["episodes"] == 2


def test_a_long_unread_gap_starts_a_fresh_episode(tmp_path, room, caplog):
    """House's small one: a light found once, then without power for eight
    hours, then found again was named with "seen for 28860 s" — a claim
    about hours nobody could read it. A finding older than EPISODE_GAP_S
    starts a FRESH episode: a fresh minute to ripen, and a time that leaves
    the gap out."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled, name="Crystal"))

    _run(room.recon._tick())
    room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    # Eight hours of a fixture nobody could read: the reads fail, so the
    # claim stands untouched the whole time (and never grows).
    eight_hours_s = 8 * 60 * 60
    wled.raises = True
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1
    suspect = room.recon._suspects["crystal"]
    suspect.first_bad_wall -= eight_hours_s
    suspect.last_bad_wall -= eight_hours_s
    # `last_read_wall` is the clock the episode gap reads (HOUS-372-20) —
    # eight hours of a fixture nobody could read moves THIS one.
    suspect.last_read_wall -= eight_hours_s

    # It comes back, painted from another address again.
    wled.raises = False
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0, (
        "the stale episode's claim does not carry over")
    fresh = status["watching"][0]
    assert fresh["device_id"] == "crystal"
    assert fresh["episodes"] == 2
    assert fresh["passes"] == 1, "a fresh minute, not a continued clock"
    assert fresh["seen_for_s"] < 1.0, (
        f"the time shown must leave the gap out, got "
        f"{fresh['seen_for_s']}s")
    assert fresh["seen_for_s"] < eight_hours_s
    # NOT reported as a clear, and deliberately not worded as one
    # (HOUS-372-20): nothing here says the second writer went away.
    ended = [e for e in status["recent"] if e["event"] == "episode-ended"]
    assert ended and "could not be read at all" in ended[-1]["how"]
    assert "episode ENDED" in caplog.text
    assert "GONE" not in caplog.text
    assert [e for e in status["recent"] if e["event"] == "cleared"] == []

    # And it can be named again, on its own fresh minute.
    room.ripen("crystal", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    named = room.recon.status()["warnings"][0]
    assert named["episodes"] == 2
    assert named["seen_for_s"] < eight_hours_s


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


def test_a_vanished_device_drops_its_warning_at_once(tmp_path, room, caplog):
    """A fixture that disappears from `live.host.devices` entirely — a
    reconfiguration, `/rooms`, any activation that rebuilds the registry
    without it — was never asked this pass, so it must not be treated as a
    clean read: the claim is dropped on the FIRST pass it goes missing,
    with its own honest line, never the "reported only this host on N
    passes in a row" sentence that would be a false all-clear."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    room.lights(FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN),
                           name="TV Backlight"))

    _run(room.recon._tick())
    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    room.lights(FakeDevice("crystal", FakeWLED(LIVE_OURS)))
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["watching"] == []
    how = status["recent"][-1]["how"]
    assert "passes in a row" not in how, (
        "a vanished device must never be waited out as a clean run")
    assert "no longer a fixture" in how
    assert "second writer GONE" in caplog.text


def test_a_detached_wled_controller_drops_its_warning_at_once(tmp_path,
                                                               room, caplog):
    """The other enumeration gap: the device id stays in `live.host.devices`
    but its own WLED controller has detached (`device.wled is None`) —
    equally unaskable, equally not a clean read, and equally dropped on the
    first pass rather than waited out as three clean passes. A second,
    healthy device keeps the pass itself from gating out on "no WLED to
    ask", so this proves `_record_pass`'s own enumerated-device check
    rather than the separate stand-down path."""
    _spectra_owns(tmp_path)
    caplog.set_level("WARNING",
                     logger="spectra.services.ownership_reconciler")
    device = FakeDevice("tv-backlight", FakeWLED(LIVE_FOREIGN),
                        name="TV Backlight")
    room.lights(device, FakeDevice("crystal", FakeWLED(LIVE_OURS)))

    _run(room.recon._tick())
    room.ripen("tv-backlight", passes=room.recon.MIN_BAD_PASSES - 1)
    _run(room.recon._tick())
    assert room.recon.status()["warning_count"] == 1

    device.wled = None
    room.lights(device, FakeDevice("crystal", FakeWLED(LIVE_OURS)))
    _run(room.recon._tick())

    status = room.recon.status()
    assert status["warning_count"] == 0
    assert status["watching"] == []
    how = status["recent"][-1]["how"]
    assert "passes in a row" not in how
    assert "no longer a fixture" in how
    assert "second writer GONE" in caplog.text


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
    dead-man's own pair, proved behaviourally by
    `test_a_named_warning_leaves_healthy_true_on_the_liveness_endpoint`:
    `render_stall` stays `None` and `live.fresh()` stays `True` while a
    named warning stands) and `ops/spectra_service`'s two-writers gate (the
    loopback door the Infinitary crew calls) — must not refuse a room verb
    over a standing second-writer warning."""
    from ops.spectra_service import gates

    ownership = {"owner": "spectra"}
    warned = {"state": "live", "second_writers": {"warning_count": 1,
              "warnings": [{"device_id": "tv-backlight",
                            "name": "TV Backlight"}]}}
    quiet = {**warned, "second_writers": {"warning_count": 0, "warnings": []}}

    assert gates.two_writers(ownership, warned) is None
    assert gates.two_writers(ownership, quiet) is None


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


def test_the_pass_counts_the_surfaces_state_are_the_ones_it_enforces(
        tmp_path, room):
    """HOUS-372-19 point 3, corrected by HOUS-372-20: the surfaces quote
    what it takes to name a second writer and to drop one. The PASS COUNTS
    are exact and enforced, and are published as
    `name_within_passes`/`clear_within_passes` so there is one place to
    read them; this pins them to what the engine actually does. The TIME is
    deliberately NOT published as a second-precise ceiling any more —
    `run_supervised` sleeps `TICK_S` AFTER each pass, so passes come
    `TICK_S` plus the pass's own cost apart (House measured 3.0 s over his
    five real WLEDs, making three passes about 99 s, not 90), and claiming
    90 s was a ceiling the engine does not keep."""
    _spectra_owns(tmp_path)
    wled = FakeWLED(LIVE_FOREIGN)
    room.lights(FakeDevice("crystal", wled))
    published = room.recon.status()

    passes_to_name = 0
    while room.recon.status()["warning_count"] == 0:
        _run(room.recon._tick())
        passes_to_name += 1
        # The minute is satisfied by the clock, as it is in his room; the
        # PASS COUNT is what this test is measuring.
        if "crystal" in room.recon._suspects:
            room.recon._suspects["crystal"].first_bad_wall = (
                room.recon._suspects["crystal"].last_bad_wall
                - room.recon.WARN_AFTER_S - 1)
        assert passes_to_name <= 10, "it never named a plain foreign address"

    assert passes_to_name == published["name_within_passes"]

    wled.infos = [LIVE_OURS]
    passes_to_clear = 0
    while room.recon.status()["warning_count"] == 1:
        _run(room.recon._tick())
        passes_to_clear += 1
        assert passes_to_clear <= 10, "it never dropped a stopped writer"

    assert passes_to_clear == published["clear_within_passes"]
    assert published["name_within_passes"] == 3
    assert published["clear_within_passes"] == 3
    # The phrase hedges and names the passes; it never states a ceiling.
    for phrase in (published["name_within"], published["clear_within"]):
        assert phrase.startswith("about ")
        assert "3 passes" in phrase
    assert "name_within_s" not in published, (
        "a second-precise worst case is exactly what HOUS-372-20 asked us "
        "to stop publishing — the pass's own cost rides on every sleep")
    assert "clear_within_s" not in published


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
    assert status["reads_per_pass"] == 6
    assert status["warn_after_s"] == 60.0
    assert status["clear_after_clean_passes"] == 3
    assert status["episode_gap_s"] == 300.0
    assert status["last_pass"]["took_s"] >= 0.0
