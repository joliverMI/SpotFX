"""Another engine is told, write for write, what today's engine is told.

Intent: the remote engine's ask that "the write records sent through
RemoteEngine match the in-process log in order", and that the old system can
be flipped back to at any time: with the mirror on, today's engine is told
exactly what it is told with it off.

The five whole songs of tests/test_engine_write_golden.py run dark three more
ways through tests/engine_run.py, each logging every write that crosses the
engine port as the message another engine is sent:

  port    today's engine in this process, alone
  remote  the ownership record names another engine: the music program
          writes through RemoteEngine to the recording stand-in
          (tests/engine_stand_in.py)
  mirror  today's engine with the mirror on, copying to the stand-in

The songs play at full room brightness, where what is asked of the port and
what an engine is sent are the same values; tests/test_engine_remote.py and
tests/test_engine_mirror.py own the scaling at another brightness.
"""
from __future__ import annotations

import json

import pytest

import engine_run

MODES = ("port", "remote", "mirror")


@pytest.fixture(scope="module")
def logs():
    return engine_run.run_all({
        (name, mode): {"scenario": name, "engine": mode}
        for name in engine_run.SCENARIOS for mode in MODES})


def _split(log: str) -> tuple[list[str], list[str]]:
    """(the port lines, every other line) of a log."""
    port, rest = [], []
    for line in log.splitlines():
        (port if line.split(" ", 2)[1] == "port" else rest).append(line)
    return port, rest


def _first_difference(was: list[str], now: list[str]) -> str:
    at = next((i for i, (a, b) in enumerate(zip(was, now)) if a != b),
              min(len(was), len(now)))
    line = lambda lines: lines[at][:400] if at < len(lines) else "(ends here)"
    return (f"{len(was)} expected, {len(now)} got; record {at + 1} differs\n"
            f"  expected: {line(was)}\n  got:      {line(now)}")


def _executor_writes(lines: list[str]) -> list[tuple]:
    """(ms, group, effect, settings, glide ms) of each `exec` line."""
    writes = []
    for line in lines:
        ms, call, body = line.split(" ", 2)
        if call == "exec":
            kind, args = body.split(" ", 1)
            args = json.loads(args)
            writes.append((int(ms), args["virtual_id"], args["effect_type"],
                           args["params"],
                           args["duration_ms"] if kind == "glide" else 0))
    return writes


def _settings_records(lines: list[str]) -> list[tuple]:
    """The same of each `port` line that moves settings or tells values."""
    records = []
    for line in lines:
        ms, _port, kind, body = line.split(" ", 3)
        if kind in ("move-settings", "tell-values"):
            msg = json.loads(body)
            records.append((int(ms), msg["group"], msg["effect_type"],
                            msg.get("params", msg.get("values")),
                            msg.get("glide_ms", 0)))
    return records


@pytest.mark.parametrize("scenario", list(engine_run.SCENARIOS))
def test_todays_engine_is_asked_through_the_port_for_what_the_stored_log_holds(
        logs, scenario):
    asked, rest = _split(logs[scenario, "port"])
    difference = engine_run.difference(scenario, "\n".join(rest) + "\n")
    assert difference is None, difference
    stored = (engine_run.EXPECTED / f"{scenario}.log").read_text(
        encoding="utf-8").splitlines()
    assert _settings_records(asked) == _executor_writes(stored)
    # Each song starts by firing a scene, which is one write of its own kind.
    assert asked[0].split(" ", 3)[2] == "set-effects"
    print(f"{scenario}: {len(asked)} writes cross the port")


@pytest.mark.parametrize("scenario", list(engine_run.SCENARIOS))
def test_the_other_engine_takes_the_same_records_in_the_same_order(logs, scenario):
    asked, _rest = _split(logs[scenario, "port"])
    taken, rest = _split(logs[scenario, "remote"])
    assert taken == asked, _first_difference(asked, taken)
    stored = (engine_run.EXPECTED / f"{scenario}.log").read_text(
        encoding="utf-8").splitlines()
    assert _executor_writes(rest) == _executor_writes(stored)
    # The engine in this process stays dark. Its own per-light and Pulse
    # layers are told to let go once, at the first reach that finds the other
    # engine holding the lights; nothing reaches them after that.
    assert rest[:2] == ["0 device_output.clear_all []",
                        "0 pulse_modulation.clear [[null],{}]"]
    assert {line.split(" ", 2)[1] for line in rest[2:]} == {"exec"}
    print(f"{scenario}: {len(taken)} records through RemoteEngine match in order")


@pytest.mark.parametrize("scenario", list(engine_run.SCENARIOS))
def test_with_the_mirror_on_todays_engine_is_told_the_same_and_the_other_a_copy(
        logs, scenario):
    asked, _rest = _split(logs[scenario, "port"])
    copies, rest = _split(logs[scenario, "mirror"])
    difference = engine_run.difference(scenario, "\n".join(rest) + "\n")
    assert difference is None, difference
    assert copies == asked, _first_difference(asked, copies)
    print(f"{scenario}: {len(copies)} copies through the mirror match in order")
