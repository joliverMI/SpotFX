"""A house look shows the frames today's house scene fire shows.

Intent: the look export's proof (spectra/services/house_looks.py). A look
replayed on virtual lights in stepped mode gives the same frames as today's
house scene fire, none differing, for both house scenes and both holiday
scenes in three colour cards each, from the modes and seasons that hold
them; a look built on request for a scene in no pool does the same. Each
comparison is two runs in their own interpreters (tests/house_look_run.py),
so it needs no recorded pictures and holds on any C library.
"""
from __future__ import annotations

import pytest

import house_look_run


@pytest.fixture(scope="module")
def comparisons():
    return {found["case"]: found for found in house_look_run.compare_all()}


@pytest.mark.parametrize("case", house_look_run.CASES, ids=lambda case: case.name)
def test_the_look_shows_the_frames_the_house_fire_shows(comparisons, case):
    found = comparisons[case.name]
    assert found["frames"] == house_look_run.SECONDS * house_look_run.FPS
    # a dark room would match a dark room and prove nothing
    assert found["lit"]
    assert (found["differing"], found["first"]) == (0, None)


def test_a_look_one_setting_off_differs_from_the_moment_it_shows():
    found = house_look_run.compare(house_look_run.CASES[0],
                                   break_look="first-write-dimmer")
    shown = house_look_run.FIRE_AT_MS * house_look_run.FPS // 1000
    assert found["differing"] > 0
    assert found["first"].endswith(
        f"differs first at frame {shown} ({shown / house_look_run.FPS:.2f} s)")
