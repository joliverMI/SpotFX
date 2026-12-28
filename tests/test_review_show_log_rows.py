"""What the Review page's show log says about a change that was held back,
and that a phone shows all of it.

The wording bug: `spectra/web/src/review/describeEvent.ts` sent every
fire_history "deferred" entry it had no branch for to "Held (minimum
dwell): <key>". So the put-offs DJ's rule 1.46 has the show log name (reason
`house_mode`), and the scene changes a Preview holds (reason `preview`),
told whoever read the log that the scene's dwell held them.

The layout bug: a row whose sentence was longer than a phone's screen was
cut at its edge, in the list and in the note detail, with no way to read the
rest.

The show log here is written by the real writers: a dwell hold, a scene
change under a Preview, and the five put-offs of a calm house mode, whose
sentence is the one `house.scene_deferral()` really gives. It is read back
through the review API's own merge. `scripts/describe_review_events.mjs`
runs the real describeEvent(), which the list, the lane bar's hover and the
note detail all show; `scripts/measure_review_rows.mjs` draws the real list
and note detail in a headless Chromium.

Skipped (not failed) when the frontend toolchain isn't installed, as
tests/test_absorb_page.py is; the layout test also when there is no
Chromium, as tests/test_jukebox_cards.py is.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
DESCRIBE = REPO / "scripts" / "describe_review_events.mjs"
MEASURE = REPO / "scripts" / "measure_review_rows.mjs"
ESBUILD = REPO / "spectra" / "web" / "node_modules" / ".bin" / "esbuild"

pytestmark = pytest.mark.skipif(
    not ESBUILD.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + esbuild in spectra/web) not installed",
)


@pytest.fixture
def held_back(monkeypatch):
    """The review timeline of one moment in a song where seven changes were
    held back: by dwell, by a Preview, then five by a calm house mode."""
    from spectra.models.house_mode import HouseMode
    from spectra.models.scene import SceneV2
    from spectra.services import (dwell, engine, fire_history, house, preview_pause,
                                  scene_sequencer, scene_store, show_reconstruction)
    from spectra.services import lyric_events as le
    from spectra.services.trigger_engine import trigger_engine

    # The note detail shows only entries that have a place in the song.
    monkeypatch.setattr(fire_history, "_current_track_state",
                        lambda: ("spotify:track:held", 45_000))
    # A dwell hold plays an update on the scene showing, and the engine is
    # shared with every earlier test, so say that none is.
    monkeypatch.setattr(engine.conductor, "scene", None)
    star, fish = SceneV2(name="Star"), SceneV2(name="Fish")
    scene_store.save(star)
    scene_store.save(fish)

    async def show():
        # No house mode yet: Star's minimum dwell holds a roll to Fish.
        dwell.note_fired(star, 0.5)
        await scene_sequencer.fire_scene_by_id(fish.id)
        preview_pause.start(60.0)
        await scene_sequencer.fire_scene_by_id(fish.id)
        preview_pause.clear()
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

    dwell.reset()
    try:
        asyncio.run(show())
        items = show_reconstruction.merge_timeline(fire_history.load_show_log(), [])
        assert [i["bucket"] for i in items] == ["deferred"] * 7
        yield items
    finally:
        preview_pause.clear()
        dwell.reset()


def _run(script: pathlib.Path, items: list[dict], tmp_path: pathlib.Path, *args: str):
    path = tmp_path / "items.json"
    path.write_text(json.dumps(items))
    result = subprocess.run(["node", str(script), str(path), *args], cwd=REPO,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    return json.loads(result.stdout)


def test_the_review_page_names_what_a_house_mode_put_off_and_why(held_back, tmp_path):
    dwell_row, _preview_row, *house_rows = _run(DESCRIBE, held_back, tmp_path)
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


def test_the_review_page_names_a_scene_change_a_preview_held(held_back, tmp_path):
    preview_row = _run(DESCRIBE, held_back, tmp_path)[1]
    assert preview_row == "Held by a Preview: the scene change to Fish"


def test_a_phone_shows_the_whole_of_a_long_row(held_back, tmp_path):
    sys.path.insert(0, str(REPO / "scripts"))
    from check_ui_fidelity import find_chrome
    chromium = find_chrome()
    if chromium is None:
        pytest.skip("no Chromium to draw the rows with")
    page = _run(MEASURE, held_back, tmp_path, chromium, "390")
    assert page["width"] == 390
    rows = page["rows"]
    assert [r["where"] for r in rows] == ["list"] * 7 + ["detail"] * 7
    cut = [r for r in rows if r["textRight"] > r["rowRight"] or r["rowRight"] > 390
           or r["textBottom"] > r["rowBottom"]]
    assert not cut, cut
    # The house mode's sentences are too long for one line of a phone.
    assert all(r["lines"] > 1 for r in rows if r["text"].startswith("Held by the house mode"))
