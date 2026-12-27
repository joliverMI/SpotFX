"""HOUSE LIGHTING's base layer, measured AT THE TRANSPORT on the real render
pipeline (the rig of tests/test_device_output_landing.py: one virtual
spanning two dummy devices, the vendored singleColor effect, every frame
each device's real flush() is handed).

A base level that round-trips through a dict proves nothing about a light.
These prove, on the frames that reach the device:

  * a mode's level on ONE fixture of a shared virtual dims that fixture and
    leaves its neighbour exactly as the show renders it;
  * a Light Show Level on top multiplies (base × show), and End show fades
    back to the BASE — the mode's look — not an undimmed picture;
  * clearing the base hands the fixture back to the show untouched;
  * A HELD COLOUR (HOUS-413-1) replaces one fixture's picture with its own
    rgb and leaves its neighbour exactly as the show renders it, and
    dropping it hands the fixture back to the picture, in step.
"""
from __future__ import annotations

import numpy as np

from spectra.services import show_output
from tests.test_device_output_landing import D1, D2, _peak, _run_sync


def test_a_mode_level_dims_one_fixture_and_leaves_its_neighbour(tmp_path):
    def script(i, _e):
        if i == 10:
            show_output.set_base({D1: 0.25}, {})
    log = _run_sync(tmp_path, script, tag="base", color="#ff0000")
    assert _peak(log.frames[D1][5]) > 240
    assert 55 < _peak(log.frames[D1][-1]) < 72        # 255 × 0.25
    assert all(_peak(f) > 240 for f in log.frames[D2])


def test_a_show_level_multiplies_and_end_show_returns_to_the_mode(tmp_path):
    def script(i, _e):
        if i == 10:
            show_output.set_base({D1: 0.5}, {})
        if i == 30:
            show_output.add_level([D1], 0.5, until="released")
        if i == 60:
            show_output.release_all(fade_ms=0)
    log = _run_sync(tmp_path, script, tag="compose", color="#ff0000")
    assert 120 < _peak(log.frames[D1][20]) < 135      # base alone: half
    assert 60 < _peak(log.frames[D1][50]) < 68        # base × show: a quarter
    assert 120 < _peak(log.frames[D1][-1]) < 135      # End show → the mode, not 255


def test_a_mode_off_is_dark_and_clearing_hands_the_fixture_back(tmp_path):
    def script(i, _e):
        if i == 10:
            show_output.set_base({}, {D1: "dark"})
        if i == 40:
            show_output.set_base({}, {})
    log = _run_sync(tmp_path, script, tag="off", color="#ff0000")
    assert _peak(log.frames[D1][30]) == 0.0
    assert _peak(log.frames[D1][-1]) > 240
    assert all(_peak(f) > 240 for f in log.frames[D2])


def test_a_held_colour_replaces_the_picture_on_one_fixture_only(tmp_path):
    """HOUS-413-1's held colour, AT THE TRANSPORT. The engine renders red;
    the base holds `dining-table` steady amber, so that fixture's frames go
    out amber while its neighbour on the same virtual keeps the red the
    show is rendering. Dropping the colour hands the fixture back to the
    picture, in step, with nothing to go stale."""
    def script(i, _e):
        if i == 10:
            show_output.set_base({}, {D1: "steady"}, colors={D1: (255, 176, 112)})
        if i == 40:
            show_output.set_base({}, {})
    log = _run_sync(tmp_path, script, tag="held", color="#ff0000")
    before = np.asarray(log.frames[D1][5])
    assert before[:, 0].max() > 240 and before[:, 1].max() < 10, "red before"
    held = np.asarray(log.frames[D1][30])
    assert held[:, 0].max() > 240          # 255
    assert 160 < held[:, 1].max() < 195    # 176
    assert 95 < held[:, 2].max() < 130     # 112
    after = np.asarray(log.frames[D1][-1])
    assert after[:, 0].max() > 240 and after[:, 1].max() < 10, "the picture back"
    for f in log.frames[D2]:
        n = np.asarray(f)
        assert n[:, 0].max() > 240 and n[:, 1].max() < 10, "its neighbour: red"


def test_a_mode_off_and_a_held_colour_cannot_both_hold_one_fixture(tmp_path):
    """The base layer keeps ONE state per device, and a mode's own `off`
    wins — `house.build_plan()` never puts "steady" on a fixture it has
    already marked "dark" (report §4.1). Proven here at the layer itself:
    a "steady" with no colour beside it is DROPPED, never pushed, because
    the output layer rightly refuses a steady with no colour."""
    def script(i, _e):
        if i == 10:
            show_output.set_base({}, {D1: "steady"})      # no colour given
    log = _run_sync(tmp_path, script, tag="nocolor", color="#ff0000")
    assert show_output.base_state(D1) == "show"
    assert show_output.base_color(D1) is None
    assert np.asarray(log.frames[D1][-1])[:, 0].max() > 240
