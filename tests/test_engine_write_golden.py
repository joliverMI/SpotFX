"""The music engine tells the lights exactly what it told them before.

Intent (SPEC-28 part write-golden; Javi, "be able to flip back and forth
between old and new systems until new is all set"): a repeatable run that
proves a later refactor changes nothing. Whole songs from the real stored
triggers, drop sequences and scenes in tests/fixtures run dark through
tests/engine_run.py, and every call bound for the lights is compared, in order
and with its time, with tests/fixtures/engine_writes/. Between them the songs
hold charges, lulls, drops, scene changes and a forced scene.

A change that is meant to alter what the lights are told rewrites the expected
files with `python tests/engine_run.py --update`; review their diff.
"""
from __future__ import annotations

import importlib
import json

import pytest

import engine_run

#: index of the 100 Millones fire_scene trigger at 30.28 s
MOVED = 1


@pytest.fixture(scope="module")
def logs():
    runs = {name: {"scenario": name} for name in engine_run.SCENARIOS}
    # A second run under another hash seed: set and dict iteration order is
    # one more source of chance.
    runs["again"] = {"scenario": "fina_analysed", "hash_seed": "1"}
    runs["earlier"] = {"scenario": "millones_full", "shift": (MOVED, -10)}
    runs["probe"] = {"scenario": "dopamine_full", "probe": True}
    return engine_run.run_all(runs)


@pytest.mark.parametrize("scenario", list(engine_run.SCENARIOS))
def test_the_writes_are_the_expected_ones(logs, scenario):
    difference = engine_run.difference(scenario, logs[scenario])
    assert difference is None, difference


def test_two_runs_give_byte_identical_logs(logs):
    assert logs["again"].encode() == logs["fina_analysed"].encode()


def test_a_trigger_10ms_earlier_is_reported_with_its_song_and_write(logs):
    difference = engine_run.difference("millones_full", logs["earlier"])
    assert difference is not None
    assert difference.startswith("100 Millones (millones_full): write ")
    expected, got = (line.split(":", 1)[1].split(None, 1)
                     for line in difference.splitlines()[1:])
    assert int(expected[0]) - int(got[0]) == 10
    assert expected[1] == got[1]


def test_per_light_output_calls_are_in_the_log(logs):
    calls = {line.split(" ", 2)[1] for line in logs["probe"].splitlines()}
    assert {"background_fade.set_default_s", "device_output.flash",
            "device_rate.set_park_idle", "device_timing.clear",
            "hue_freeze.clear", "pulse_modulation.clear",
            "virtual_gain_mask.clear"} <= calls


@pytest.mark.parametrize("name", list(engine_run.MUTATORS))
def test_no_way_to_change_a_light_goes_unlogged(name):
    module = importlib.import_module(f"fx.{name}")
    listed = engine_run.MUTATORS[name] | engine_run.READERS[name]
    assert engine_run.public_functions(module) == listed


def test_the_songs_hold_a_drop_a_lull_a_scene_change_and_a_forced_scene(logs):
    def writes(name):
        for line in logs[name].splitlines():
            ms, call, rest = line.split(" ", 2)
            if call == "facade" and rest.startswith("PUT "):
                method, path, body = rest.split(" ", 2)
                yield int(ms), path.split("/")[3], json.loads(body)

    analysed = list(writes("fina_analysed"))
    phases = {body.get("config", {}).get("phase") for _, _, body in analysed}
    assert {"charge", "lull", "drop"} <= phases
    matrix = {body["type"] for _, vid, body in analysed if vid == "crystal-mapper"}
    assert len(matrix) > 1
    # Squiggles V2 is forced from 40 s to 120 s: nothing else may take the matrix.
    forced = {body["type"] for ms, vid, body in writes("fina_forced_scene")
              if vid == "crystal-mapper" and 40_000 <= ms < 120_000 and "type" in body}
    assert forced == {"squiggles"}
