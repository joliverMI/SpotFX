"""The Review page words a change a house mode put off as the house mode's,
with the mode's own sentence, never as a minimum-dwell hold.

The bug: `spectra/web/src/review/describeEvent.ts` sent every fire_history
"deferred" entry it had no branch for to "Held (minimum dwell): <key>", so
the put-offs DJ's rule 1.46 has the show log name (reason `house_mode`)
told whoever read the log that the scene's dwell held them.

The show log here is written by the five real writers of a `house_mode`
put-off, with a calm house mode in force so the sentence is the one
`house.scene_deferral()` really gives, and read back through the review
API's own merge. A dwell hold written by the real dwell path keeps its
words. `scripts/describe_review_events.mjs` runs the real describeEvent(),
which the list, the lane bar's hover and the note detail all show.

Skipped (not failed) when the frontend toolchain isn't installed, as
tests/test_absorb_page.py is.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "describe_review_events.mjs"
ESBUILD = REPO / "spectra" / "web" / "node_modules" / ".bin" / "esbuild"

pytestmark = pytest.mark.skipif(
    not ESBUILD.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + esbuild in spectra/web) not installed",
)


@pytest.fixture
def no_dwell_left_behind():
    from spectra.services import dwell
    dwell.reset()
    yield
    dwell.reset()


def _describe(items: list[dict], tmp_path: pathlib.Path) -> list[str]:
    path = tmp_path / "items.json"
    path.write_text(json.dumps(items))
    result = subprocess.run(["node", str(SCRIPT), str(path)], cwd=REPO,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    return json.loads(result.stdout)


def test_the_review_page_names_what_a_house_mode_put_off_and_why(
        monkeypatch, tmp_path, no_dwell_left_behind):
    from spectra.models.house_mode import HouseMode
    from spectra.models.scene import SceneV2
    from spectra.services import (dwell, engine, fire_history, house, scene_sequencer,
                                  scene_store, show_reconstruction)
    from spectra.services import lyric_events as le
    from spectra.services.trigger_engine import trigger_engine

    star, fish = SceneV2(name="Star"), SceneV2(name="Fish")
    scene_store.save(star)
    scene_store.save(fish)

    async def show():
        # No house mode yet: Star's minimum dwell holds a roll to Fish.
        dwell.note_fired(star, 0.5)
        await scene_sequencer.fire_scene_by_id(fish.id)
        # A calm mode keeps its look through the music.
        evening = HouseMode(name="Evening", music="calm")
        monkeypatch.setattr(house, "_live_mode", lambda: evening)
        await scene_sequencer.fire_scene_by_id(fish.id)
        await engine.fire_analysed_color_event(0.5, 0.5, fish.id)
        await engine.fire_drop_colour_event(0.8, None, moment="pre_drop")
        hit = le.WordHit(key="12-12", first_word=12, last_word=12, phrase="red",
                         label="red", line=3, ms=45_000.0, end_ms=45_400.0,
                         emphasis=1.0, strength=1.0, his=False, set_ids=("cs-red",))
        await engine.fire_lyric_colour_event(le.WordAction(hit, le.VERDICT_FIRE), 600)
        await trigger_engine._default_select_color_set("cs-sunset")

    asyncio.run(show())
    items = show_reconstruction.merge_timeline(fire_history.load_show_log(), [])
    assert [i["bucket"] for i in items] == ["deferred"] * 6

    dwell_row, *house_rows = _describe(items, tmp_path)
    assert dwell_row.startswith("Held (minimum dwell): Fish, "), dwell_row
    assert dwell_row.endswith("s left — update: no_active_scene"), dwell_row
    because = " — house mode 'Evening' keeps its look while music plays (calm)"
    assert house_rows == [
        "Held by the house mode: the scene change to Fish" + because,
        "Held by the house mode: the analysed moment's colour change" + because,
        "Held by the house mode: the drop colour change at its pre-drop" + because,
        'Held by the house mode: the colour of the word "red"' + because,
        "Held by the house mode: a colour trigger (set cs-sunset)" + because,
    ]
