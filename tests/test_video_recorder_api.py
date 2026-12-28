"""Route-shape proofs for `spectra/api/video_recorder.py` over FastAPI's
`TestClient` (the `test_av_sync_api.py` pattern) — wave 1, row W1.3 of
`data/spectra-video-recorder-plan/report.md` §5.2, §6.

THE API CONTRACT WAVE 2'S PAGE IS BUILT ON is asserted here path by path,
so a change that breaks the page's shape fails here first.

NOTHING RUNS A REAL CAPTURE OR A REAL JOB. The capture is a fake spawn,
`ffprobe` is a fake probe, and `recorder_jobs.RUNNER` is `None` for the
whole suite (`tests/conftest.py`'s `_isolated_video_recorder`), so an
upload never launches a worker child behind a test's back. No PipeWire,
no Snapcast, no live service, no device.

A JOB IS DISPATCHED, NOT AWAITED (wave 3), so an upload answers with the
video `queued` and the outcome lands a moment later. `_settle()` is how
these tests wait for that landing without a sleep in the body of a
test."""
from __future__ import annotations

import asyncio
import io

import pytest

from spectra.services import recorder_jobs
from spectra.services import recordings_store as store
from spectra.services import video_recorder as vr

NOW = 1_796_167_501.0


def _settle(client, rec_id: str, video_id: str = "v1", tries: int = 200) -> dict:
    """Wait for a DISPATCHED job to land, then return the video as the API
    serves it. The job runner is `None` all suite long, so this is only
    ever waiting for one already-scheduled coroutine to be stepped by the
    test client's own loop — never for real work."""
    import time

    for _ in range(tries):
        body = client.get(f"/api/record/{rec_id}/videos/{video_id}").json()
        if body.get("state") in ("done", "failed"):
            return body
        time.sleep(0.01)
    raise AssertionError(f"job {rec_id}/{video_id} never landed: {body}")


def _client():
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    return TestClient(create_app())


class _FakeProc:
    def __init__(self, pid: int = 515151) -> None:
        self.pid = pid
        self.returncode = None
        self.signals: list[int] = []
        self._exited = asyncio.Event()

    def send_signal(self, sig) -> None:
        self.signals.append(int(sig))
        if self.returncode is None:
            self.returncode = 0
            self._exited.set()

    async def wait(self) -> int:
        await self._exited.wait()
        return self.returncode


class _FakeHouseWatch:
    async def start(self) -> bool:
        return True

    async def stop(self) -> None:
        return None

    def drain(self) -> None:
        return None

    def summary(self) -> dict:
        return {"hub_available": True, "hub_frames_seen": 90,
                "silent_fraction": 0.01, "reason": None}


@pytest.fixture(autouse=True)
def _fake_capture(monkeypatch):
    """The one recorder instance the router reads, wired to fakes for every
    test in this file."""
    async def spawn(*argv, **kwargs):
        return _FakeProc()

    async def no_sleep(_seconds):
        return None

    async def never(_seconds):
        await asyncio.Event().wait()

    async def probe(_path):
        return {"bytes": 4096, "duration_s": 120.0, "rate": 48000,
                "channels": 2, "format": "flac"}

    deps = vr.RecorderDeps(
        spawn=spawn, which=lambda name: f"/usr/bin/{name}",
        wall_clock=lambda: NOW, mono_clock=lambda: 614_221.0,
        sleep=no_sleep, cap_sleep=never,
        house_watch_factory=_FakeHouseWatch, probe=probe,
        load_show_log=lambda **_kw: [
            {"wall_ms": int(NOW * 1000), "uri": "spotify:track:abc"}])
    monkeypatch.setattr(vr.recorder, "deps", deps)
    yield


def _fake_video_probe(monkeypatch, **overrides):
    answer = {"has_video": True, "has_audio": True, "duration_s": 42.0,
              "width": 1920, "height": 1080, "creation_time": "2026-12-07T23:16:00Z",
              "reason": None, "bytes": 9}
    answer.update(overrides)

    async def probe_video(_path, **_kw):
        return answer

    monkeypatch.setattr(vr, "probe_video", probe_video)


def _upload(client, rec_id, *, name="clip.mp4", data=b"0" * 4096):
    return client.post(f"/api/record/{rec_id}/videos",
                       files={"file": (name, io.BytesIO(data), "video/mp4")})


def _started(client) -> str:
    response = client.post("/api/record/start")
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _stopped(client) -> str:
    rec_id = _started(client)
    assert client.post("/api/record/stop").status_code == 200
    return rec_id


# ── the routes exist where the page expects them ────────────────────────────

def test_every_documented_path_is_mounted():
    """FastAPI hides an included router's own paths behind
    `_IncludedRouter` (memory: fastapi-included-router-paths-hidden), so
    the mount is proven by CALLING each one, never by reading a path set."""
    client = _client()
    assert client.get("/api/record/status").status_code == 200
    assert client.get("/api/record/settings").status_code == 200
    assert client.get("/api/record/recordings").status_code == 200
    # A well-formed id that is not on disk is a 404 with a sentence — proof
    # the route matched rather than fell through to the SPA.
    missing = "20261207T231501Z-a1b2c3"
    for path in (f"/api/record/{missing}",
                 f"/api/record/{missing}/audio",
                 f"/api/record/{missing}/videos/v1",
                 f"/api/record/{missing}/videos/v1/download/synced"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert "pruned" in response.json()["detail"] or "no recording" in \
            response.json()["detail"].lower()


def test_the_static_segments_are_never_read_as_a_recording_id():
    """`start`, `stop`, `status`, `settings` and `recordings` sit on the
    same prefix as `{rec_id}`. The id pattern is what makes that safe."""
    client = _client()
    assert client.get("/api/record/status").json()["recording"] is None
    for word in ("start", "stop", "status", "settings", "recordings"):
        assert store.valid_id(word) is False


# ── status ──────────────────────────────────────────────────────────────────

def test_status_carries_the_tools_the_disk_and_the_settings():
    status = _client().get("/api/record/status").json()
    assert status["recording"] is None
    assert status["tools"]["capture_binary"] == "pw-record"
    assert status["tools"]["capture_available"] is True
    assert status["disk"]["budget_bytes"] == int(20 * 1024 ** 3)
    assert status["settings"]["recordings_budget_gb"] == 20.0


# ── start and stop ──────────────────────────────────────────────────────────

def test_start_returns_the_recording_and_status_then_shows_it_running():
    client = _client()
    body = client.post("/api/record/start").json()
    assert body["state"] == "recording"
    assert store.valid_id(body["id"])
    status = client.get("/api/record/status").json()
    assert status["recording"]["id"] == body["id"]
    assert status["recording"]["channels"] == 2
    assert status["recording"]["max_s"] == 7200.0


def test_a_second_start_is_409_with_the_sentence():
    client = _client()
    _started(client)
    response = client.post("/api/record/start")
    assert response.status_code == 409
    assert "already running" in response.json()["detail"]


def test_stop_returns_the_finished_recording_with_its_songs():
    client = _client()
    rec_id = _started(client)
    body = client.post("/api/record/stop").json()
    assert body["id"] == rec_id
    assert body["state"] == "stopped"
    assert [s["uri"] for s in body["songs"]] == ["spotify:track:abc"]
    assert body["audio"]["duration_s"] == 120.0
    assert body["interrupted_sentence"] is None
    assert body["silent_sentence"] is None


def test_stop_with_nothing_running_is_409():
    response = _client().post("/api/record/stop")
    assert response.status_code == 409
    assert "No recording is running" in response.json()["detail"]


def test_start_refuses_503_when_the_capture_tool_is_missing(monkeypatch):
    monkeypatch.setattr(vr.recorder.deps, "which", lambda _n: None)
    response = _client().post("/api/record/start")
    assert response.status_code == 503
    assert "pw-record" in response.json()["detail"]
    assert "Nothing was changed" in response.json()["detail"]


# ── the list ────────────────────────────────────────────────────────────────

def test_the_list_is_newest_first_with_the_disk_line():
    # Built on disk with distinct stamps: two recordings started inside the
    # same second would only differ by their random suffix, and the order
    # this asserts is the id's own chronological one.
    client = _client()
    ids = []
    for at in (NOW - 7200.0, NOW - 3600.0):
        rec_id = store.new_id(at)
        manifest = store.new_manifest(rec_id, started_wall_s=at,
                                      started_mono_s=1.0, argv=["pw-record"],
                                      pid=None, requested_wall_s=at)
        manifest["state"] = "stopped"
        store.create(rec_id, manifest)
        ids.append(rec_id)
    body = client.get("/api/record/recordings").json()
    assert [r["id"] for r in body["recordings"]] == [ids[1], ids[0]]
    assert body["disk"]["recordings"] == 2
    assert body["running_id"] is None
    assert all("bytes" in r for r in body["recordings"])


def test_a_recording_still_running_cannot_be_deleted_or_downloaded():
    client = _client()
    rec_id = _started(client)
    assert client.delete(f"/api/record/{rec_id}").status_code == 409
    assert client.get(f"/api/record/{rec_id}/audio").status_code == 409


def test_delete_removes_the_recording_and_its_media():
    client = _client()
    rec_id = _stopped(client)
    store.audio_path(rec_id).write_bytes(b"sound")
    body = client.delete(f"/api/record/{rec_id}").json()
    assert body["deleted"] == rec_id
    assert store.read_manifest(rec_id) is None
    assert not store.dir_for(rec_id).exists()


def test_the_audio_download_serves_the_finished_file():
    client = _client()
    rec_id = _stopped(client)
    store.audio_path(rec_id).write_bytes(b"FLaC fake")
    response = client.get(f"/api/record/{rec_id}/audio")
    assert response.status_code == 200
    assert response.content == b"FLaC fake"
    assert response.headers["content-type"] == "audio/flac"


# ── uploading ───────────────────────────────────────────────────────────────

def test_an_upload_lands_on_disk_in_chunks_and_the_job_refuses_in_wave_1(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    body = _upload(client, rec_id).json()
    video = body["video"]
    assert video["id"] == "v1"
    assert video["bytes"] == 4096
    assert video["file"] == "uploads/v1.mp4"
    assert (store.uploads_dir(rec_id) / "v1.mp4").read_bytes() == b"0" * 4096
    # THE JOB STARTS BY ITSELF, and the response does NOT wait for it: a
    # real one is minutes of matching and two ffmpeg passes.
    assert video["state"] == "queued"
    assert video["result"] is None
    assert video["probe"]["creation_time"] == "2026-12-07T23:16:00Z"
    assert [s["key"] for s in video["steps"]] == [
        "reading", "producing", "finishing"]

    # ... and then it lands, here as the stated "no worker" refusal.
    landed = _settle(client, rec_id)
    assert landed["state"] == "failed"
    assert landed["result"]["reason_code"] == "package_missing"
    # The SENTENCE is the sentence; the technical detail is its own field.
    assert landed["result"]["reason"] == recorder_jobs.REASONS["package_missing"]
    assert "no recorder worker" in landed["result"]["detail"]
    assert "worker" not in landed["result"]["reason"]


def test_uploading_to_a_running_recording_is_409(monkeypatch):
    client = _client()
    rec_id = _started(client)
    _fake_video_probe(monkeypatch)
    response = _upload(client, rec_id)
    assert response.status_code == 409
    assert "still running" in response.json()["detail"]


@pytest.mark.parametrize("name", ["clip.txt", "clip", "clip.jpg", "clip.wav"])
def test_a_file_that_is_not_a_video_is_refused_by_its_name_first(monkeypatch, name):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    response = _upload(client, rec_id, name=name)
    assert response.status_code == 415
    assert response.json()["detail"].startswith(
        recorder_jobs.REASONS["bad_format"].split(".")[0])
    assert store.read_manifest(rec_id)["videos"] == []


def test_a_video_with_no_sound_is_refused_with_the_plans_sentence(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch, has_audio=False)
    response = _upload(client, rec_id)
    assert response.status_code == 422
    assert response.json()["detail"] == recorder_jobs.REASONS["no_audio_stream"]
    # The refused file is not left on disk.
    assert not (store.uploads_dir(rec_id) / "v1.mp4").exists()
    assert store.read_manifest(rec_id)["videos"] == []


def test_a_file_with_no_picture_is_refused(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch, has_video=False)
    response = _upload(client, rec_id)
    assert response.status_code == 422
    assert response.json()["detail"] == recorder_jobs.REASONS["no_video_stream"]


def test_a_clip_shorter_than_ten_seconds_is_refused(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch, duration_s=4.0)
    response = _upload(client, rec_id)
    assert response.status_code == 422
    assert "too short to match" in response.json()["detail"]
    assert "4.0 s" in response.json()["detail"]


def test_a_missing_ffprobe_is_a_503_that_names_what_is_absent(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch, has_video=False, has_audio=False,
                      reason="ffprobe is not installed on this host")
    response = _upload(client, rec_id)
    assert response.status_code == 503
    assert response.json()["detail"].startswith(
        recorder_jobs.REASONS["tools_missing"].split(".")[0])
    assert "ffprobe" in response.json()["detail"]


def test_an_upload_over_the_ceiling_is_413_and_keeps_no_partial_file(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    store.save_settings(store.RecorderSettings(max_upload_gb=0.1))
    big = b"0" * (int(0.1 * 1024 ** 3) + 1024)
    response = _upload(client, rec_id, data=big)
    assert response.status_code == 413
    assert "larger than the recorder's upload limit" in response.json()["detail"]
    assert not (store.uploads_dir(rec_id) / "v1.mp4").exists()
    assert store.read_manifest(rec_id)["videos"] == []


def test_a_second_upload_gets_its_own_id(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    assert _upload(client, rec_id).json()["video"]["id"] == "v1"
    assert _upload(client, rec_id).json()["video"]["id"] == "v2"
    assert len(store.read_manifest(rec_id)["videos"]) == 2


def test_an_upload_to_an_interrupted_recording_is_allowed(monkeypatch):
    """§6: "Clips inside the recorded part can still be synced." """
    client = _client()
    rec_id = _started(client)
    assert asyncio.run(vr.recorder.stop_for_shutdown())["state"] == "interrupted"
    _fake_video_probe(monkeypatch)
    body = _upload(client, rec_id).json()
    assert body["video"]["id"] == "v1"
    recording = client.get(f"/api/record/{rec_id}").json()
    assert "stopped early" in recording["interrupted_sentence"]


# ── the job endpoints ───────────────────────────────────────────────────────

def test_running_a_job_again_dispatches_it_and_the_refusal_lands(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id)
    _settle(client, rec_id)
    response = client.post(f"/api/record/{rec_id}/videos/v1/run")
    assert response.status_code == 200          # a real failure, not an HTTP error
    assert response.json()["state"] == "queued"
    body = _settle(client, rec_id)
    assert body["state"] == "failed"
    assert body["result"]["reason_code"] == "package_missing"
    assert "ask VLAD" in body["result"]["reason"]
    assert body["confidence_sentence"] is None


def test_a_job_for_a_video_that_is_not_there_is_404():
    client = _client()
    rec_id = _stopped(client)
    assert client.post(f"/api/record/{rec_id}/videos/v1/run").status_code == 404
    assert client.get(f"/api/record/{rec_id}/videos/v9").status_code == 404
    assert client.get(f"/api/record/{rec_id}/videos/nope").status_code == 404


def test_a_download_of_something_the_job_never_made_explains_why(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id)
    _settle(client, rec_id)
    response = client.get(f"/api/record/{rec_id}/videos/v1/download/synced")
    assert response.status_code == 404
    assert response.json()["detail"] == recorder_jobs.REASONS["package_missing"]


def test_an_unknown_download_kind_names_the_kinds_that_exist(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id)
    response = client.get(f"/api/record/{rec_id}/videos/v1/download/wrong")
    assert response.status_code == 404
    assert "synced" in response.json()["detail"]


def test_the_raw_uploaded_video_can_always_be_downloaded_back(monkeypatch):
    """§3.4: the raw file is kept with its recording, so a re-mux or a
    later cross-check always has its input."""
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id, data=b"phone bytes")
    response = client.get(f"/api/record/{rec_id}/videos/v1/download/raw")
    assert response.status_code == 200
    assert response.content == b"phone bytes"


def test_downloading_the_synced_video_is_what_releases_it_to_the_pruner(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id)
    # Stand in for a wave-3 job having produced a synced file.
    manifest = store.read_manifest(rec_id)
    video = store.find_video(manifest, "v1")
    out = store.job_dir(rec_id, "v1")
    out.mkdir(parents=True, exist_ok=True)
    (out / "OUT.mp4").write_bytes(b"synced")
    video["state"] = "done"
    video["outputs"] = {"synced": "jobs/v1/OUT.mp4"}
    video["job_finished_wall_s"] = NOW
    video["result"] = {"ok": True, "within_ms": 15.0, "strength": 3.4}
    store.write_manifest(rec_id, manifest)

    before = client.get(f"/api/record/{rec_id}/videos/v1").json()
    assert before["downloaded_at_wall_s"] is None
    assert before["confidence_sentence"] == (
        "The clean sound matches your phone's own sound to within 15 ms, checked.")
    assert before["strength_sentence"] == (
        "The match was 3.4x stronger than its nearest rival.")

    response = client.get(f"/api/record/{rec_id}/videos/v1/download/synced")
    assert response.status_code == 200
    assert response.content == b"synced"
    after = client.get(f"/api/record/{rec_id}/videos/v1").json()
    assert after["downloaded_at_wall_s"] == NOW


def test_deleting_a_video_removes_its_files_and_leaves_the_recording(monkeypatch):
    client = _client()
    rec_id = _stopped(client)
    _fake_video_probe(monkeypatch)
    _upload(client, rec_id)
    raw = store.uploads_dir(rec_id) / "v1.mp4"
    assert raw.exists()
    body = client.delete(f"/api/record/{rec_id}/videos/v1").json()
    assert body["deleted"] == "v1"
    assert not raw.exists()
    assert store.read_manifest(rec_id)["videos"] == []
    assert store.read_manifest(rec_id)["state"] == "stopped"


def _no_orphan_directories() -> None:
    """`list_ids()` lists every directory on disk; `list_manifests()`
    skips any one `prune()` cannot see because its manifest is missing —
    the exact leak a delete racing a still-running job can create."""
    seen = {m.get("id") for m in store.list_manifests()}
    assert set(store.list_ids()) == seen


def _live_client():
    """A `TestClient` used as a context manager keeps ONE portal — and so
    one event loop — for every call made through it, the same shape the
    real server's own persistent loop has. A job dispatched by one call
    through it is still genuinely running when a later call checks on
    it; `_client()`'s bare instance tears its portal down, and the task
    with it, at the end of each individual call."""
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    return TestClient(create_app())


def test_deleting_a_recording_with_a_running_job_refuses_409(monkeypatch):
    _fake_video_probe(monkeypatch)

    async def fake_runner(_rec_id, _video_id, _manifest):
        await asyncio.Event().wait()                       # never resolves
        return {"ok": True, "within_ms": 5.0, "files": {}}      # pragma: no cover

    monkeypatch.setattr(recorder_jobs, "RUNNER", fake_runner)

    with _live_client() as client:
        rec_id = _stopped(client)
        _upload(client, rec_id)
        assert recorder_jobs.is_running(rec_id, "v1")

        response = client.delete(f"/api/record/{rec_id}")
        assert response.status_code == 409
        assert "v1" in response.json()["detail"]
        assert "still being synced" in response.json()["detail"]
        # Refused, not cancelled: the job the 409 named is still running.
        assert recorder_jobs.is_running(rec_id, "v1")
        assert store.read_manifest(rec_id) is not None
        _no_orphan_directories()


def test_deleting_one_video_waits_for_its_job_to_actually_stop_first(monkeypatch):
    _fake_video_probe(monkeypatch)
    hold = asyncio.Event()

    async def fake_runner(rec_id, video_id, _manifest):
        job_dir = store.job_dir(rec_id, video_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            await hold.wait()
        except asyncio.CancelledError:
            # Stands in for the worker child's own `log()`/`_write_json()`
            # helpers, which `mkdir(parents=True, exist_ok=True)` and keep
            # writing for a moment after being asked to stop — the exact
            # race a delete that does not wait would lose.
            (job_dir / "late_write.txt").write_text("late")
            raise
        return {"ok": True, "within_ms": 5.0, "files": {}}      # pragma: no cover

    monkeypatch.setattr(recorder_jobs, "RUNNER", fake_runner)

    with _live_client() as client:
        rec_id = _stopped(client)
        _upload(client, rec_id)
        assert recorder_jobs.is_running(rec_id, "v1")
        job_dir = store.job_dir(rec_id, "v1")
        for _ in range(200):
            if job_dir.exists():
                break
            client.get(f"/api/record/{rec_id}/videos/v1")
        else:
            raise AssertionError("the fake job never started")

        response = client.delete(f"/api/record/{rec_id}/videos/v1")
        assert response.status_code == 200
        assert response.json()["deleted"] == "v1"
        # The job was actually stopped, including its trailing write,
        # before its directory was removed — otherwise "late_write.txt"
        # would have recreated it after the delete.
        assert not job_dir.exists()
        assert not recorder_jobs.is_running(rec_id, "v1")
        assert store.read_manifest(rec_id)["videos"] == []
        _no_orphan_directories()


# ── settings over HTTP ──────────────────────────────────────────────────────

def test_settings_put_is_a_partial_update_and_a_bad_value_is_422():
    client = _client()
    body = client.put("/api/record/settings",
                      json={"recordings_budget_gb": 35}).json()
    assert body["recordings_budget_gb"] == 35.0
    assert body["recordings_keep_days"] == 30.0        # untouched
    bad = client.put("/api/record/settings", json={"recordings_budget_gb": -1})
    assert bad.status_code == 422
    assert "between" in bad.json()["detail"]
    assert client.get("/api/record/settings").json()["recordings_budget_gb"] == 35.0


def test_an_unknown_setting_is_refused_by_name():
    response = _client().put("/api/record/settings", json={"budget": 10})
    assert response.status_code == 422
    assert "unknown setting" in response.json()["detail"]


# ── the failure table ───────────────────────────────────────────────────────

def test_every_failure_reason_the_plan_names_has_a_sentence_written_for_a_person():
    for code in ("weak", "ambiguous", "unstable", "overlap", "verify_failed",
                 "verify_refused", "no_audio_stream", "package_missing",
                 "tools_failed", "disk_budget", "house_silent",
                 "recording_interrupted"):
        text = recorder_jobs.REASONS[code]
        assert text[-1] in ".?" and len(text) > 30
        assert "Traceback" not in text and "Error" not in text


def test_an_unknown_reason_code_still_gets_a_sentence():
    text = recorder_jobs.sentence("something-new")
    assert "not one the recorder has words for yet" in text
    assert recorder_jobs.sentence("weak", detail="peak 1.1x").endswith("(peak 1.1x)")


def test_the_confidence_wording_is_the_one_vlad_asked_for():
    """VLAD, 2026-12-07: say it as "the clean sound matches your phone's
    own sound to within N ms" — not a bare offset, which says nothing
    about how well it is known."""
    text = recorder_jobs.confidence_sentence({"within_ms": 25})
    assert text == ("The clean sound matches your phone's own sound to within "
                    "25 ms, checked.")
    assert recorder_jobs.confidence_sentence({}) is None
    assert recorder_jobs.confidence_sentence({"within_ms": None}) is None


def test_the_default_runner_is_the_worker_and_the_package_stays_out_of_here(
        tmp_path, monkeypatch):
    """TWO HALVES. `DEFAULT_RUNNER` is the worker runner, so a deployment
    with the package installed really does run jobs (the suite itself
    holds `RUNNER` at `None` so no test spawns a child). And the other
    half — that running a job never imports VLAD's package into the
    LIVE process — is checked on `sys.modules` itself, which a source
    grep for "import vlad" cannot see past (it would miss
    `importlib.import_module("vlad")` or an import nested under a
    guard).

    The second half runs a real job through the default runner, its real
    child included, with a stand-in package this process could import as
    well as the child: without one the check passes only because the
    package is absent, as it is on every machine but his."""
    import importlib.util
    import os
    import sys

    from spectra.services import recorder_runner
    from tests.test_recorder_worker import _recording

    assert recorder_jobs.DEFAULT_RUNNER is recorder_runner.run_worker_job
    assert recorder_jobs.RUNNER is None          # tests/conftest.py, by design

    # tests/test_recorder_worker_real.py imports the real package here
    for name in [n for n in sys.modules if n.startswith("vlad_capture")]:
        monkeypatch.delitem(sys.modules, name)
    package = tmp_path / "standin" / "vlad_capture_avsync"
    package.mkdir(parents=True)
    imported_by = tmp_path / "imported-by"
    (package / "__init__.py").write_text(
        "import os\n"
        "import pathlib\n"
        f"pathlib.Path({str(imported_by)!r}).write_text(str(os.getpid()))\n"
        "\n"
        "def produce(*args, **kwargs):\n"
        "    raise RuntimeError('a stand-in has no answer')\n")
    monkeypatch.syspath_prepend(str(package.parent))
    monkeypatch.setenv("PYTHONPATH", str(package.parent))
    assert importlib.util.find_spec("vlad_capture_avsync") is not None

    rec_id, _ = _recording()
    monkeypatch.setattr(recorder_jobs, "RUNNER", recorder_jobs.DEFAULT_RUNNER)
    video = asyncio.run(recorder_jobs.run_job(rec_id, "v1"))

    assert video["result"]["reason_code"] == "package_crashed", video
    assert int(imported_by.read_text()) != os.getpid()
    assert not any(name.startswith("vlad_capture") or name.startswith("vlad-capture")
                   for name in sys.modules)
