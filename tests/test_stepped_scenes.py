"""The drawing code shows the same pictures it showed before.

Intent: proof step 1 of the lighting engine plan, that a new engine shows the
same pictures. Whole scenes are drawn in stepped mode on virtual lights shaped
like the real ones (tests/stepped_run.py), and every frame of every light group
and every packet bound for a device is compared with
tests/fixtures/stepped/records/. Three scenes run here; the rest are the sweep,
`python tests/stepped_run.py`.

A change that is meant to alter what the lights show records again with
`python tests/stepped_run.py --update`.
"""
from __future__ import annotations

import concurrent.futures
import getpass
import importlib.metadata
import os
import platform
import tempfile
from pathlib import Path

import numpy as np
import pytest

import stepped_run

#: the real lights of the hex panel, of the 72 x 37 = 2664 it is addressed as
CRYSTAL_CELLS = 976


@pytest.fixture(scope="module")
def frames_dir(tmp_path_factory):
    # this session's own: gates run side by side must not read each other's
    return tmp_path_factory.mktemp("frames")


@pytest.fixture(scope="module")
def runs(frames_dir):
    jobs = {(scene, energy, fps): {"args": (scene, energy, fps),
                                   "frames": frames_dir / scene}
            for scene in stepped_run.GATE
            for energy in stepped_run.ENERGIES for fps in stepped_run.FPS}
    # Fish again under another hash seed (set and dict iteration order is one
    # more source of chance), and once with one effect default changed that
    # the scene does not set
    jobs["again"] = {"args": ("fish", 0.9, 60), "hash_seed": "7",
                     "frames": frames_dir / "again"}
    jobs["changed"] = {"args": ("fish", 0.9, 60),
                       "default": ["fish", "trail_decay", 0.6],
                       "frames": frames_dir / "changed"}
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        futures = {name: pool.submit(
            stepped_run.run, *job["args"],
            **{k: v for k, v in job.items() if k != "args"})
            for name, job in jobs.items()}
        return {name: future.result() for name, future in futures.items()}


@pytest.mark.parametrize("scene", stepped_run.GATE)
def test_the_scene_is_drawn_as_recorded(runs, scene):
    record = stepped_run.unpack(stepped_run.record_path(scene).read_bytes())
    differences = [stepped_run.difference(scene, energy, fps,
                                          runs[scene, energy, fps], record)
                   for energy in stepped_run.ENERGIES for fps in stepped_run.FPS]
    assert [d for d in differences if d] == [], stepped_run.platform_note()


def test_two_runs_are_identical(runs):
    assert runs["again"] == runs["fish", 0.9, 60]


def test_a_changed_effect_default_names_the_scene_light_group_and_frame(
        runs, frames_dir):
    record = stepped_run.unpack(stepped_run.record_path("fish").read_bytes())
    found = stepped_run.difference("fish", 0.9, 60, runs["changed"], record)
    # the frame to name, read off the two runs' pictures
    was, now = (np.load(frames_dir / run / f"{stepped_run.run_name(0.9, 60)}.npz")
                ["crystal-mapper"] for run in ("fish", "changed"))
    first = int(np.flatnonzero((was != now).any(axis=(1, 2)))[0])
    assert found == (f"Fish at energy 0.9, 60 fps: light group crystal-mapper "
                     f"differs first at frame {first} ({first / 60:.2f} s)")


def test_a_crystal_frame_holds_only_its_real_cells(runs, frames_dir):
    frames = np.load(frames_dir / "fish" / f"{stepped_run.run_name(0.9, 60)}.npz")
    assert frames["crystal-mapper"].shape == (60 * 60, CRYSTAL_CELLS, 3)
    assert frames["crystal-mapper"].any()


@pytest.mark.parametrize("reach_out, refusal", [
    ("socket", "reached outside the process: socket.sendto"),
    ("sound", "import of sounddevice halted"),
])
def test_a_run_opens_no_light_or_sound_device(reach_out, refusal, tmp_path):
    with pytest.raises(AssertionError, match=refusal):
        stepped_run.run("fish", 0.9, 60, seconds=1, reach_out=reach_out,
                        frames=tmp_path)


def test_each_user_has_their_own_frames_folder(monkeypatch):
    monkeypatch.delenv("SPECTRA_STEPPED_FRAMES", raising=False)
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    assert stepped_run.frames_root() == (
        Path(tempfile.gettempdir()) / "spectra-stepped-frames-alice")


def test_a_difference_on_other_libraries_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(stepped_run, "RECORDS", tmp_path)
    recorded = "numpy 1.0.0, glibc 2.0, aubio-ledfx 0.1.0"
    (tmp_path / "made-with.txt").write_text(recorded + "\n", encoding="utf-8")
    assert stepped_run.platform_note() == (
        f"the records were made with {recorded}; this run used "
        f"numpy {np.__version__}, {' '.join(platform.libc_ver())}, "
        f"aubio-ledfx {importlib.metadata.version('aubio-ledfx')}")
