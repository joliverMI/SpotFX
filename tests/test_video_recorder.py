"""`spectra/services/video_recorder.py` — the synced video recorder's
capture (wave 1, row W1.1 of `data/spectra-video-recorder-plan/report.md`).

NOTHING HERE RUNS A REAL CAPTURE. Every test injects a fake spawn; no
PipeWire, no Snapcast, no live service, no device, no audio. `AGENTS.md`'s
"no live access from tests, ever", order 18 (no Snapcast reconfiguration)
and order 35 (no live test) all hold by construction.

THE FIRST GROUP OF TESTS IS A SAFETY GATE, not a unit test: River's
limits on the capture are asserted against the real argv and against the
module's own runtime enforcement (`ALLOWED_EXTERNAL_COMMANDS`,
`_assert_command_allowed()`), so a future edit that reaches for a graph
control tool or lowers the latency request fails the build."""
from __future__ import annotations

import asyncio
import time
import os
import signal

import pytest

from spectra.services import recordings_store as store
from spectra.services import video_recorder as vr


def _go(coro):
    return asyncio.run(coro)


# ── River's limits (the safety gate) ────────────────────────────────────────

def test_the_argv_is_exactly_the_documented_capture_line():
    argv = vr.capture_argv("/tmp/x/tap.flac")
    assert argv == [
        "pw-record",
        "--target", "snapcast.monitor",
        "--rate", "48000",
        "--channels", "2",
        "--format", "s16",
        "--latency", "100ms",
        "-P", "{ node.dont-reconnect = true }",
        "/tmp/x/tap.flac",
    ]


def test_the_target_is_named_never_an_id():
    # Ids change between boots; the name does not.
    assert vr.CAPTURE_TARGET == "snapcast.monitor"
    assert not vr.CAPTURE_TARGET.isdigit()


def test_the_latency_request_is_never_below_rivers_floor():
    assert vr.latency_ms() >= vr.MIN_LATENCY_MS
    assert vr.MIN_LATENCY_MS == 40.0
    # A bare number (a request in samples) resolves to 0 and would fail the
    # assertion above — the parser refuses to read one as acceptable.
    assert vr.latency_ms("512") == 0.0
    assert vr.latency_ms("1s") == 1000.0


def test_reconnection_is_refused_so_the_capture_can_never_follow_the_default_source():
    # River, 2026-12-07: if the snapcast sink disappears the capture must
    # STOP, never be re-linked onto whatever the default source is (which
    # could be a microphone in his room).
    assert "node.dont-reconnect = true" in vr.NODE_PROPERTIES
    argv = vr.capture_argv("/tmp/tap.flac")
    assert argv[argv.index("-P") + 1] == vr.NODE_PROPERTIES


def test_the_capture_inherits_the_environment_and_overrides_nothing():
    captured = {}

    async def spawn(*argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return _FakeProc()

    _go(_start(spawn=spawn))
    assert "env" not in captured["kwargs"]
    assert captured["kwargs"]["preexec_fn"] is vr._pdeathsig
    # River's limit, enforced at runtime (not merely absent from the
    # source): whatever program the spawn path actually ran is on the
    # module's own allowlist — the capture binary, nothing else.
    assert captured["argv"][0] in vr.ALLOWED_EXTERNAL_COMMANDS
    assert captured["argv"][0] == vr.CAPTURE_BINARY


def test_a_forbidden_graph_control_tool_is_refused_and_never_spawned(monkeypatch):
    """River's limit: never set a default, link, move or load anything.
    Simulates a future edit to the argv builder reaching for a graph
    control tool — `start()` must refuse at `_assert_command_allowed()`
    and never call spawn, rather than trusting the builder forever."""
    monkeypatch.setattr(vr, "capture_argv", lambda out_path: ["pw-link", "a", "b"])

    async def spawn(*argv, **kwargs):
        raise AssertionError("must not spawn a command outside the allowlist")

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        with pytest.raises(vr.RecorderUnavailable) as caught:
            await rec.start()
        return str(caught.value)

    message = _go(run())
    assert "pw-link" in message
    assert "not one of the commands" in message


def test_the_cap_is_two_hours():
    assert vr.MAX_RECORDING_S == 7200.0


# ── a fake capture child ────────────────────────────────────────────────────

class _FakeProc:
    """Stands in for the capture. `send_signal` finalises it the way the
    real tool finalises its file on SIGINT."""

    def __init__(self, *, pid: int = 424242, exit_at_once: bool = False) -> None:
        self.pid = pid
        self.returncode = 0 if exit_at_once else None
        self.signals: list[int] = []
        self._exited = asyncio.Event()
        if exit_at_once:
            self._exited.set()

    def send_signal(self, sig) -> None:
        self.signals.append(int(sig))
        if self.returncode is None:
            self.returncode = 0
            self._exited.set()

    async def wait(self) -> int:
        # A real `pw-record` child never resolves `wait()` within the same
        # event-loop tick it was signalled in; yield at least once for
        # real, rather than letting an already-set Event mask a bug in a
        # self-cancellation that only ever gets delivered at a genuine
        # suspension point.
        await asyncio.sleep(0)
        await self._exited.wait()
        return self.returncode

    def finish_on_its_own(self, returncode: int = 1) -> None:
        self.returncode = returncode
        self._exited.set()


class _FakeHouseWatch:
    def __init__(self, *, available=True, frames=100, silent=2) -> None:
        self._available = available
        self._frames = frames
        self._silent = silent
        self.stopped = False

    async def start(self) -> bool:
        return self._available

    async def stop(self) -> None:
        # The real `AudioReference.stop()` does real async work; yield at
        # least once for real here too, for the same reason as
        # `_FakeProc.wait()` above.
        await asyncio.sleep(0)
        self.stopped = True

    def drain(self) -> None:
        pass

    def summary(self) -> dict:
        return {"hub_available": self._available,
                "hub_frames_seen": self._frames,
                "silent_fraction": (round(self._silent / self._frames, 4)
                                    if self._frames else None),
                "reason": None if self._available else "no hub in a test process"}


def _deps(*, spawn, which=None, house=None, wall=None, probe=None,
          show_log=None, sleep=None, cap_sleep=None) -> vr.RecorderDeps:
    async def _no_sleep(_seconds):
        return None

    async def _never(_seconds):
        # The 2 hour cap, in a test: never reached unless a test asks for it.
        await asyncio.Event().wait()

    async def _probe(_path):
        return {"bytes": 123, "duration_s": 61.5, "rate": 48000,
                "channels": 2, "format": "flac"}

    return vr.RecorderDeps(
        spawn=spawn,
        which=which or (lambda name: f"/usr/bin/{name}"),
        wall_clock=wall or (lambda: 1_796_167_501.0),
        mono_clock=lambda: 614_221.0,
        sleep=sleep or _no_sleep,
        cap_sleep=cap_sleep or _never,
        house_watch_factory=house or _FakeHouseWatch,
        probe=probe or _probe,
        load_show_log=show_log or (lambda **_kw: []),
    )


async def _start(*, spawn, **kw):
    rec = vr.Recorder(_deps(spawn=spawn, **kw))
    manifest = await rec.start()
    return rec, manifest


async def _poll_until_finished(rec_id: str, *, attempts: int = 50) -> None:
    """Wait for an automatic stop's `_finish()` to actually COMPLETE and
    write the manifest — not just for `rec.running` to go False, which
    happens as soon as `_finish()` BEGINS (it clears `_rec_id`/`_proc`
    before any of its own awaits). The two are the same tick only when
    every await downstream resolves with zero real suspension, which is
    exactly the gap that masks the self-cancellation bug this file guards
    against (see the two `..._despite_cancelling_its_own_task` tests)."""
    for _ in range(attempts):
        await asyncio.sleep(0)
        current = store.read_manifest(rec_id)
        if current is not None and current.get("state") != "recording":
            return


# ── start ───────────────────────────────────────────────────────────────────

def test_start_spawns_the_capture_and_writes_a_manifest_with_both_clock_pairs():
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    rec, manifest = _go(_start(spawn=spawn))
    assert manifest["state"] == "recording"
    assert manifest["capture"]["pid"] == proc.pid
    assert manifest["capture"]["argv"][0] == "pw-record"
    assert manifest["started_wall_s"] == 1_796_167_501.0
    assert manifest["started_mono_s"] == 614_221.0
    assert manifest["capture"]["requested_wall_s"] == 1_796_167_501.0
    assert manifest["audio"] == {**manifest["audio"], "rate": 48000,
                                 "channels": 2, "format": "s16"}
    assert store.manifest_path(manifest["id"]).exists()
    assert rec.running is True
    assert rec.recording_id == manifest["id"]


def test_a_second_start_is_refused_by_name_with_the_time_the_first_began():
    async def spawn(*argv, **kwargs):
        return _FakeProc()

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        await rec.start()
        with pytest.raises(vr.RecorderBusy) as caught:
            await rec.start()
        return str(caught.value)

    message = _go(run())
    assert "already running" in message
    assert "stop it first" in message.lower()
    assert vr.RecorderBusy.status_code == 409


def test_start_refuses_when_the_capture_tool_is_not_installed():
    async def spawn(*argv, **kwargs):
        raise AssertionError("must not spawn")

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn, which=lambda _n: None))
        with pytest.raises(vr.RecorderUnavailable) as caught:
            await rec.start()
        return str(caught.value)

    message = _go(run())
    assert "pw-record" in message
    assert "Nothing was changed" in message
    assert vr.RecorderUnavailable.status_code == 503


def test_start_refuses_and_leaves_nothing_behind_when_the_capture_dies_at_once():
    """A missing target exits the tool immediately — he must learn that at
    the press, not from an empty file an hour later."""
    async def spawn(*argv, **kwargs):
        log = kwargs.get("stderr")
        if log is not None and hasattr(log, "write"):
            log.write(b"pw-record: target not found\n")
        return _FakeProc(exit_at_once=True)

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        with pytest.raises(vr.RecorderUnavailable) as caught:
            await rec.start()
        return str(caught.value), rec

    message, rec = _go(run())
    assert "stopped immediately" in message
    assert "target not found" in message
    assert "snapcast.monitor" in message
    assert store.list_ids() == []            # no half-recording in the list
    assert rec.running is False


def test_start_refuses_when_the_disk_budget_cannot_be_met():
    store.save_settings(store.RecorderSettings(recordings_budget_gb=0.5))
    # One recording whose finished video he has never downloaded, inside its
    # 7-day floor: untouchable, so the budget cannot be met.
    # Stamped from now: the prune the start runs reads the real clock, so a
    # typed date leaves the floor a week after it.
    now = time.time()
    rec_id = store.new_id(now - 3600)
    manifest = store.new_manifest(rec_id, started_wall_s=now - 3600,
                                  started_mono_s=1.0, argv=["pw-record"],
                                  pid=1, requested_wall_s=now - 3600)
    manifest["state"] = "stopped"
    manifest["videos"] = [{"id": "v1", "state": "done",
                           "downloaded_at_wall_s": None,
                           "job_finished_wall_s": now - 1800}]
    store.create(rec_id, manifest)
    (store.dir_for(rec_id) / "big.bin").write_bytes(b"0" * (700 * 1024 * 1024))

    async def spawn(*argv, **kwargs):
        raise AssertionError("must not spawn")

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        with pytest.raises(vr.RecorderNoSpace) as caught:
            await rec.start()
        return str(caught.value)

    message = _go(run())
    assert "budget" in message
    assert vr.RecorderNoSpace.status_code == 507
    assert store.read_manifest(rec_id) is not None   # the protected one survived


# ── stop ────────────────────────────────────────────────────────────────────

def test_stop_interrupts_the_capture_and_finalises_the_manifest():
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        started = await rec.start()
        stopped = await rec.stop()
        return started, stopped, rec

    started, stopped, rec = _go(run())
    # SIGINT first: the capture tool finalises its file on an interrupt, so
    # an interrupt is what makes the recording playable.
    assert proc.signals == [int(signal.SIGINT)]
    assert stopped["state"] == "stopped"
    assert stopped["stopped_by"] == "press"
    assert stopped["interrupted_reason"] is None
    assert stopped["stopped_wall_s"] == 1_796_167_501.0
    assert stopped["stopped_mono_s"] == 614_221.0
    assert stopped["clock_adjust_ms"] == 0.0
    assert stopped["audio"]["complete"] is True
    assert stopped["audio"]["duration_s"] == 61.5
    assert stopped["audio"]["channels"] == 2
    assert stopped["id"] == started["id"]
    assert rec.running is False
    assert vr.interrupted_sentence(stopped) is None


def test_stop_without_a_recording_is_refused_not_a_crash():
    async def run():
        rec = vr.Recorder(_deps(spawn=None))
        with pytest.raises(vr.RecorderNotRecording):
            await rec.stop()

    _go(run())
    assert vr.RecorderNotRecording.status_code == 409


def test_a_clock_step_across_the_recording_is_recorded_not_averaged_away():
    # wall_clock is read three times at Start (the id, the requested
    # stamp, the pair) and once at Stop; mono_clock once each side.
    walls = iter([1_000.0, 1_000.0, 1_000.0, 1_003.5])
    monos = iter([500.0, 502.0])
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        deps = _deps(spawn=spawn)
        deps.wall_clock = lambda: next(walls)
        deps.mono_clock = lambda: next(monos)
        rec = vr.Recorder(deps)
        await rec.start()
        return await rec.stop()

    stopped = _go(run())
    # wall moved 3.5 s while monotonic moved 2.0 s -> a 1.5 s step.
    assert stopped["clock_adjust_ms"] == 1500.0


def test_the_cap_stops_the_recording_by_itself():
    proc = _FakeProc()
    slept: list[float] = []

    async def spawn(*argv, **kwargs):
        return proc

    async def cap_sleep(seconds):
        # The cap wait returns at once, so the test sees the capped stop
        # without waiting two hours. The settle wait is untouched.
        slept.append(seconds)
        return None

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn, cap_sleep=cap_sleep))
        manifest = await rec.start()
        await _poll_until_finished(manifest["id"])
        return manifest["id"], rec

    rec_id, rec = _go(run())
    assert vr.MAX_RECORDING_S in slept
    assert rec.running is False
    final = store.read_manifest(rec_id)
    assert final["state"] == "stopped"
    assert final["stopped_by"] == "cap"
    assert proc.signals == [int(signal.SIGINT)]


def test_the_cap_stop_finishes_the_manifest_despite_cancelling_its_own_task():
    """`_run_cap` stops the recording FROM INSIDE the very task `_finish()`
    would otherwise cancel (self-cancellation). `_FakeProc.wait()` now
    yields for real, so a self-cancellation that isn't skipped is
    delivered mid-`_finish()` — before `stopped_wall_s`, the probed audio
    stats or `house.stop()` land — exactly the bug this guards against."""
    proc = _FakeProc()
    house_box: dict = {}

    def house_factory():
        house_box["watch"] = _FakeHouseWatch()
        return house_box["watch"]

    async def spawn(*argv, **kwargs):
        return proc

    async def cap_sleep(seconds):
        return None

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn, cap_sleep=cap_sleep,
                                house=house_factory))
        manifest = await rec.start()
        await _poll_until_finished(manifest["id"])
        return manifest["id"], rec

    rec_id, rec = _go(run())
    assert rec.running is False
    final = store.read_manifest(rec_id)
    assert final["state"] == "stopped"
    assert final["stopped_by"] == "cap"
    assert isinstance(final["stopped_wall_s"], (int, float))
    assert isinstance(final["stopped_mono_s"], (int, float))
    assert final["audio"]["duration_s"] == 61.5
    assert final["audio"]["channels"] == 2
    assert house_box["watch"].stopped is True


def test_spectra_exiting_stops_the_capture_and_says_why():
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        await rec.start()
        return await rec.stop_for_shutdown()

    manifest = _go(run())
    assert manifest["state"] == "interrupted"
    assert manifest["interrupted_reason"] == "spectra_exit"
    assert proc.signals == [int(signal.SIGINT)]
    assert "stopped early" in vr.interrupted_sentence(manifest)
    assert "can still be synced" in vr.interrupted_sentence(manifest)


def test_stop_for_shutdown_is_a_no_op_with_nothing_running():
    rec = vr.Recorder(_deps(spawn=None))
    assert _go(rec.stop_for_shutdown()) is None


def test_the_capture_ending_on_its_own_becomes_an_interrupted_recording():
    """River's reconnect refusal means the sink going away ENDS the
    capture. That must be an interrupted recording with a reason, never a
    quiet re-link onto a different source."""
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn))
        manifest = await rec.start()
        proc.finish_on_its_own(returncode=1)
        await _poll_until_finished(manifest["id"])
        return manifest["id"], rec

    rec_id, rec = _go(run())
    assert rec.running is False
    final = store.read_manifest(rec_id)
    assert final["state"] == "interrupted"
    assert final["interrupted_reason"] == "capture_stopped"
    assert final["audio"]["complete"] is False
    sentence = vr.interrupted_sentence(final)
    assert "house audio source went away" in sentence
    assert "never to follow it onto a different source" in sentence


def test_the_capture_dying_on_its_own_finishes_the_manifest_despite_cancelling_its_own_task():
    """`_watch_child` lands the `interrupted` manifest FROM INSIDE the very
    task `_finish()` would otherwise cancel — the `signalled=False` path,
    where the first real suspension is `house.stop()`, which now yields
    for real. Reproduces the self-cancellation bug on this second
    automatic-stop path (the cap-stop path above is the first)."""
    proc = _FakeProc()
    house_box: dict = {}

    def house_factory():
        house_box["watch"] = _FakeHouseWatch()
        return house_box["watch"]

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn, house=house_factory))
        manifest = await rec.start()
        proc.finish_on_its_own(returncode=1)
        await _poll_until_finished(manifest["id"])
        return manifest["id"], rec

    rec_id, rec = _go(run())
    assert rec.running is False
    final = store.read_manifest(rec_id)
    assert final["state"] == "interrupted"
    assert final["interrupted_reason"] == "capture_stopped"
    assert isinstance(final["stopped_wall_s"], (int, float))
    assert isinstance(final["stopped_mono_s"], (int, float))
    assert final["audio"]["duration_s"] == 61.5
    assert house_box["watch"].stopped is True


# ── startup recovery ────────────────────────────────────────────────────────

def test_a_manifest_left_recording_becomes_interrupted_at_startup():
    rec_id = store.new_id(1_796_000_000.0)
    manifest = store.new_manifest(rec_id, started_wall_s=1_796_000_000.0,
                                  started_mono_s=1.0,
                                  argv=vr.capture_argv("tap.flac"),
                                  pid=None, requested_wall_s=1_796_000_000.0)
    store.create(rec_id, manifest)
    store.audio_path(rec_id).write_bytes(b"partial flac")

    async def probe(_path):
        # Injected so recovery never reaches the host's own ffprobe.
        return {"bytes": 13, "duration_s": 3.2, "rate": 48000, "channels": 2,
                "format": "flac"}

    landed = _go(vr.recover_interrupted(probe=probe))
    assert [m["id"] for m in landed] == [rec_id]
    final = store.read_manifest(rec_id)
    assert final["state"] == "interrupted"
    assert final["interrupted_reason"] == "spectra_restart"
    assert final["orphan_capture_stopped"] is False
    assert final["orphan_exit_confirmed"] is None
    assert final["audio"]["complete"] is False
    assert final["audio"]["duration_s"] == 3.2
    # THE PARTIAL AUDIO IS KEPT — he filmed something during it.
    assert store.audio_path(rec_id).read_bytes() == b"partial flac"
    assert "stopped early" in vr.interrupted_sentence(final)


def test_recovery_waits_for_the_orphan_to_exit_before_probing_the_partial(monkeypatch):
    """`_signal_and_wait()`'s own stop path treats this wait as load-
    bearing (SIGINT is what makes `pw-record` finalise its file); startup
    recovery's orphan-stop branch must keep the same order: signal, THEN
    confirm the exit, THEN probe — never probe in the same breath as the
    signal."""
    events: list[str] = []
    rec_id = store.new_id(1_796_000_000.0)
    manifest = store.new_manifest(rec_id, started_wall_s=1_796_000_000.0,
                                  started_mono_s=1.0,
                                  argv=vr.capture_argv("tap.flac"),
                                  pid=9999, requested_wall_s=1_796_000_000.0)
    store.create(rec_id, manifest)
    store.audio_path(rec_id).write_bytes(b"partial flac")

    alive = {"value": True}

    def fake_is_our_capture(pid, rid):
        assert pid == 9999
        assert rid == rec_id
        events.append("check")
        return alive["value"]

    def fake_kill(pid, sig):
        events.append("kill")
        assert pid == 9999
        assert sig == signal.SIGINT

    async def fake_sleep(seconds):
        events.append("sleep")
        alive["value"] = False   # the capture exits during the first wait

    async def probe(_path):
        events.append("probe")
        return {"bytes": 20, "duration_s": 4.1, "rate": 48000, "channels": 2,
                "format": "flac"}

    monkeypatch.setattr(vr, "_is_our_capture", fake_is_our_capture)
    monkeypatch.setattr(vr.os, "kill", fake_kill)

    landed = _go(vr.recover_interrupted(probe=probe, sleep=fake_sleep))
    assert events == ["check", "kill", "check", "sleep", "check", "probe"]
    assert [m["id"] for m in landed] == [rec_id]
    final = store.read_manifest(rec_id)
    assert final["orphan_capture_stopped"] is True
    assert final["orphan_exit_confirmed"] is True
    assert final["audio"]["duration_s"] == 4.1


def test_an_orphan_outliving_its_grace_still_completes_recovery_uncertainly(monkeypatch):
    """A capture that never confirms its exit must not block startup
    forever: recovery still lands the manifest and probes the file, but
    marks the duration it found as unconfirmed rather than pretending the
    wait succeeded."""
    rec_id = store.new_id(1_796_000_000.0)
    manifest = store.new_manifest(rec_id, started_wall_s=1_796_000_000.0,
                                  started_mono_s=1.0,
                                  argv=vr.capture_argv("tap.flac"),
                                  pid=9999, requested_wall_s=1_796_000_000.0)
    store.create(rec_id, manifest)
    store.audio_path(rec_id).write_bytes(b"partial flac")

    monkeypatch.setattr(vr, "_is_our_capture", lambda pid, rid: True)
    killed: list[tuple] = []
    monkeypatch.setattr(vr.os, "kill",
                        lambda pid, sig: killed.append((pid, sig)))
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    async def probe(_path):
        return {"bytes": 999, "duration_s": 999.0, "rate": 48000,
                "channels": 2, "format": "flac"}

    landed = _go(vr.recover_interrupted(probe=probe, sleep=fake_sleep))
    assert killed == [(9999, signal.SIGINT)]
    assert len(sleeps) > 0
    assert [m["id"] for m in landed] == [rec_id]
    final = store.read_manifest(rec_id)
    assert final["orphan_capture_stopped"] is True
    assert final["orphan_exit_confirmed"] is False
    # Recovery still completes and probes — it does not block startup.
    assert final["audio"]["duration_s"] == 999.0


def test_recovery_is_a_no_op_for_a_recording_that_already_stopped():
    rec_id = store.new_id(1_796_000_000.0)
    manifest = store.new_manifest(rec_id, started_wall_s=1_796_000_000.0,
                                  started_mono_s=1.0, argv=["pw-record"],
                                  pid=None, requested_wall_s=1_796_000_000.0)
    manifest["state"] = "stopped"
    store.create(rec_id, manifest)

    async def never_probed(_path):
        raise AssertionError("a stopped recording must not be re-probed")

    assert _go(vr.recover_interrupted(probe=never_probed)) == []
    assert store.read_manifest(rec_id)["state"] == "stopped"


def test_recovery_with_nothing_on_disk_is_a_no_op():
    async def never_probed(_path):
        raise AssertionError("nothing to probe")

    assert _go(vr.recover_interrupted(probe=never_probed)) == []


def test_an_orphan_is_only_ever_matched_on_the_binary_and_the_recordings_own_id():
    """Never a pattern match on a bare argv (`AGENTS.md`): the live house
    has its own long-running readers of this same monitor, and a pid is
    reused."""
    rec_id = "20261207T231501Z-a1b2c3"
    me = os.getpid()
    # This process is python, not the capture binary, and its argv does not
    # carry the recording id — so it can never be mistaken for the orphan.
    assert vr._is_our_capture(me, rec_id) is False
    assert vr._is_our_capture(2 ** 30, rec_id) is False


# ── the songs that played ──────────────────────────────────────────────────

def test_the_songs_come_from_the_show_log_window_only():
    log = [
        {"wall_ms": 900, "uri": "spotify:track:before"},
        {"wall_ms": 1_500, "uri": "spotify:track:a"},
        {"wall_ms": 2_000, "uri": "spotify:track:a"},
        {"wall_ms": 2_500, "uri": "spotify:track:b"},
        {"wall_ms": 9_000, "uri": "spotify:track:after"},
        {"wall_ms": 2_600, "uri": None},
    ]
    songs = vr.songs_in_window(1.0, 3.0, load_show_log=lambda **_kw: log)
    assert [s["uri"] for s in songs] == ["spotify:track:a", "spotify:track:b"]
    assert songs[0] == {"uri": "spotify:track:a", "first_wall_ms": 1_500,
                        "last_wall_ms": 2_000, "events": 2}


def test_an_unreadable_show_log_leaves_the_songs_empty_rather_than_failing():
    def boom(**_kw):
        raise RuntimeError("no show log here")

    assert vr.songs_in_window(1.0, 2.0, load_show_log=boom) == []


def test_stop_folds_the_window_s_songs_into_the_manifest():
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    log = [{"wall_ms": int(1_796_167_501.0 * 1000), "uri": "spotify:track:z"}]

    async def run():
        rec = vr.Recorder(_deps(spawn=spawn, show_log=lambda **_kw: log))
        await rec.start()
        return await rec.stop()

    stopped = _go(run())
    assert [s["uri"] for s in stopped["songs"]] == ["spotify:track:z"]


# ── the house-audio silence check ───────────────────────────────────────────

class _FakeSeries:
    def __init__(self, t, v):
        self.t = t
        self.v = v


class _FakeReference:
    def __init__(self, frames, *, available=True):
        self._frames = frames
        self._available = available
        self.stopped = False

    def start(self):
        return self._available

    def unavailable_reason(self):
        return None if self._available else "SPECTRA's live audio hub is not open"

    def series(self, since_s=None):
        return _FakeSeries([t for t, _ in self._frames],
                           [v for _, v in self._frames])

    async def stop(self):
        self.stopped = True


def test_the_silence_check_counts_each_frame_once_and_reports_a_fraction():
    reference = _FakeReference([(1.0, -20.0), (2.0, -80.0), (3.0, -70.0),
                               (4.0, -10.0)])
    watch = vr.HouseAudioWatch(reference=reference)
    assert _go(watch.start()) is True
    watch.drain()
    watch.drain()                     # the same frames again — never recounted
    _go(watch.stop())
    summary = watch.summary()
    assert summary["hub_frames_seen"] == 4
    assert summary["silent_fraction"] == 0.5
    assert summary["hub_available"] is True
    assert reference.stopped is True


def test_a_closed_hub_means_unknown_never_a_confident_zero():
    """"SPECTRA was not driving the room" is a different fact from "the
    room was silent", and the manifest must not conflate them."""
    reference = _FakeReference([], available=False)
    watch = vr.HouseAudioWatch(reference=reference)
    assert _go(watch.start()) is False
    _go(watch.stop())
    summary = watch.summary()
    assert summary["silent_fraction"] is None
    assert summary["hub_available"] is False
    assert "not open" in summary["reason"]


def test_a_mostly_silent_recording_gets_the_plans_sentence_and_a_loud_one_does_not():
    assert vr.silent_sentence({"house_audio": {"silent_fraction": 0.95}})
    assert "silent for most of this recording" in vr.silent_sentence(
        {"house_audio": {"silent_fraction": 0.95}})
    assert vr.silent_sentence({"house_audio": {"silent_fraction": 0.1}}) is None
    # Unknown is not silent.
    assert vr.silent_sentence({"house_audio": {"silent_fraction": None}}) is None
    assert vr.silent_sentence({}) is None


def test_a_recording_is_never_refused_for_being_silent():
    """The silence check is a sentence on the page, not a gate — he may be
    recording precisely because something is wrong with the sound."""
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    async def run():
        rec = vr.Recorder(_deps(
            spawn=spawn,
            house=lambda: _FakeHouseWatch(frames=100, silent=100)))
        await rec.start()
        return await rec.stop()

    stopped = _go(run())
    assert stopped["state"] == "stopped"
    assert stopped["house_audio"]["silent_fraction"] == 1.0
    assert vr.silent_sentence(stopped)


# ── status ──────────────────────────────────────────────────────────────────

def test_status_is_honest_when_nothing_is_recording():
    rec = vr.Recorder(_deps(spawn=None, which=lambda _n: None))
    status = rec.status()
    assert status["recording"] is None
    assert status["tools"]["capture_available"] is False
    assert status["tools"]["capture_binary"] == "pw-record"
    assert status["settings"]["recordings_budget_gb"] == 20.0
    assert status["disk"]["recordings"] == 0


def test_status_reports_the_running_recording_with_its_elapsed_time():
    proc = _FakeProc()

    async def spawn(*argv, **kwargs):
        return proc

    walls = iter([1_000.0, 1_000.0, 1_000.0, 1_061.0])

    async def run():
        deps = _deps(spawn=spawn)
        deps.wall_clock = lambda: next(walls)
        rec = vr.Recorder(deps)
        manifest = await rec.start()
        store.audio_path(manifest["id"]).write_bytes(b"x" * 2048)
        return rec.status()

    status = _go(run())
    assert status["recording"]["elapsed_s"] == 61.0
    assert status["recording"]["max_s"] == 7200.0
    assert status["recording"]["channels"] == 2
    assert status["recording"]["rate"] == 48000
    assert status["recording"]["audio_bytes"] == 2048


# ── the ffprobe seam ────────────────────────────────────────────────────────

class _FakeProbeProc:
    def __init__(self, stdout: bytes = b"{}", stderr: bytes = b"",
                 returncode: int = 0) -> None:
        self._out = stdout
        self._err = stderr
        self.returncode = returncode

    async def communicate(self):
        return self._out, self._err


def _probe_spawn(payload, *, returncode=0, stderr=b""):
    import json as _json

    async def spawn(*argv, **kwargs):
        assert argv[0] == "ffprobe"
        return _FakeProbeProc(_json.dumps(payload).encode(),
                              stderr=stderr, returncode=returncode)

    return spawn


def test_ffprobes_own_spawn_site_is_also_allowlisted(monkeypatch, tmp_path):
    """The allowlist guards BOTH of this module's spawn sites, not just the
    capture. Simulates a future edit to `_ffprobe_argv()` reaching for a
    tool outside the allowlist: `ffprobe_json` must refuse with its own
    stated-reason contract — never an exception — and never call spawn."""
    monkeypatch.setattr(vr, "_ffprobe_argv", lambda path: ["pw-cli", "a", "b"])

    async def spawn(*argv, **kwargs):
        raise AssertionError("must not spawn a command outside the allowlist")

    data, reason = _go(vr.ffprobe_json(tmp_path / "tap.flac", spawn=spawn))
    assert data is None
    assert "pw-cli" in reason
    assert "not one of the commands" in reason


def test_the_uploaded_video_gate_reads_both_streams_and_the_phones_clock(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 64)
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920,
             "height": 1080},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "42.512",
                   "tags": {"creation_time": "2026-12-07T23:16:00.000000Z"}},
    }
    probe = _go(vr.probe_video(clip, spawn=_probe_spawn(payload)))
    assert probe["has_video"] is True
    assert probe["has_audio"] is True
    assert probe["duration_s"] == 42.512
    assert probe["width"] == 1920
    assert probe["creation_time"] == "2026-12-07T23:16:00.000000Z"
    assert probe["reason"] is None
    assert probe["bytes"] == 64


def test_a_video_with_no_sound_track_is_reported_as_such(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0")
    payload = {"streams": [{"codec_type": "video", "codec_name": "h264"}],
               "format": {"duration": "30.0"}}
    probe = _go(vr.probe_video(clip, spawn=_probe_spawn(payload)))
    assert probe["has_video"] is True
    assert probe["has_audio"] is False


def test_a_failing_probe_is_a_stated_reason_never_an_exception(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not a video")
    probe = _go(vr.probe_video(
        clip, spawn=_probe_spawn({}, returncode=1,
                                 stderr=b"clip.mp4: Invalid data found\n")))
    assert probe["has_video"] is False
    assert "Invalid data found" in probe["reason"]


def test_the_recordings_own_probe_reports_its_stream_facts(tmp_path):
    tap = tmp_path / "tap.flac"
    tap.write_bytes(b"0" * 1000)
    payload = {"streams": [{"codec_type": "audio", "codec_name": "flac",
                            "sample_rate": "48000", "channels": 2}],
               "format": {"duration": "271.004"}}
    probed = _go(vr.probe_audio(tap, spawn=_probe_spawn(payload)))
    assert probed == {"bytes": 1000, "duration_s": 271.004, "rate": 48000,
                      "channels": 2, "format": "flac"}


def test_a_missing_recording_file_probes_to_zero_rather_than_raising(tmp_path):
    probed = _go(vr.probe_audio(tmp_path / "gone.flac",
                                spawn=_probe_spawn({})))
    assert probed["bytes"] == 0
    assert probed["duration_s"] is None


def test_a_missing_ffprobe_is_named_not_guessed_at(tmp_path, monkeypatch):
    tap = tmp_path / "tap.flac"
    tap.write_bytes(b"0")
    monkeypatch.setattr(vr.shutil, "which", lambda _n: None)
    probed = _go(vr.probe_audio(tap))
    assert probed["bytes"] == 1
    assert probed["duration_s"] is None
    assert "not installed" in probed["probe_reason"]


class _FakeHungProbeProc:
    """A `ffprobe` that never answers. `communicate()` hangs forever, so
    `ffprobe_json`'s own timeout is what has to end it — and must KILL the
    child rather than merely give up on waiting for it, or a hung ffprobe
    leaks a process for the life of the host SPECTRA process."""

    def __init__(self) -> None:
        self.returncode = None
        self.killed = False
        self._dead = asyncio.Event()

    async def communicate(self):
        await asyncio.Event().wait()   # never resolves on its own

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self._dead.set()

    async def wait(self) -> int:
        await self._dead.wait()
        return self.returncode


def test_a_hung_ffprobe_is_killed_rather_than_leaked(tmp_path):
    tap = tmp_path / "tap.flac"
    tap.write_bytes(b"0")
    proc = _FakeHungProbeProc()

    async def spawn(*argv, **kwargs):
        return proc

    data, reason = _go(vr.ffprobe_json(tap, spawn=spawn, timeout_s=0.01))
    assert data is None
    assert "ffprobe could not read the file" in reason
    assert proc.killed is True
