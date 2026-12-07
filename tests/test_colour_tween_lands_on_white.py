"""A colour glide or jump to WHITE lands on white — on the real render path.

The Admiral, 2026-12-07: "As my color sets change between Christmas
classic, candy cane, and winter frost, it seems to keep some of the winter
frost blue on the strips and string. Not on the matrix."

Candy Cane's Strips entry is the only holiday entry with a WHITE background
(`#ffffff` at background brightness 1.0, storage/color_sets.json). Every
re-roll into it from a chromatic-background set wrote `background_color:
#ffffff` as a 3 s hue-blend glide (`drift_conductor.apply_set_directly` ->
`fx_executor.glide` -> `Effect.start_param_transitions(..., blend="hue")`)
and the strips and the string kept the previous set's colour instead — at
Candy Cane's full background brightness, so BRIGHTER than Winter Frost ever
showed. Two independent causes, both fixed (fx/VENDOR.md deviation 13):

  * `hue_tween_fields` adopted the other end's saturation for EVERY
    achromatic endpoint, so a chromatic -> white pair had a hue delta of 0
    (adopted), a saturation delta of 0 (adopted) and a value delta of 0
    (both ends are already fully lit) — the tween never moved.
  * `Effect._interp` returned a SAMPLE of that path on the final frame
    rather than the target itself, so even a path that ends elsewhere wrote
    its own last sample back into the config and stuck there.

The matrix changed cleanly because Candy Cane's Matrix entry has a red
(chromatic) background: a property of the data each fixture receives, not
of the matrix effect. These tests use his real values on his real string
(tests/holiday_harness.STRING, 200 bulbs) through `Effect._render` ->
`Virtual.assemble_frame`, and assert on the live effect's own `_config` —
the one place the truth lived, since the conductor's state, the executor's
`current` and the persisted fx-live config all recorded the TARGET either
way and so could not see the miss.
"""
from __future__ import annotations

import numpy as np

import holiday_harness as H

#: storage/color_sets.json, 2026-12-07 — the Strips entry of each set
FROST = {"gradient": "linear-gradient(90deg, #9fe8ff 0.00%,"
                     "#ffffff 50.00%,#5ec8f0 100.00%)",
         "background_color": "#008eff", "background_brightness": 0.3}
CANDY = {"gradient": "linear-gradient(90deg, #ff2800 0.00%,#ff0000 100.00%)",
         "background_color": "#ffffff", "background_brightness": 1.0}
#: Candy Cane's MATRIX entry is a SOLID white foreground on red — a
#: colour-kind (not gradient-kind) param whose target is white
CANDY_MATRIX_FG = {"gradient": "#ffffff", "background_color": "#ff0000",
                   "background_brightness": 0.4}
#: Christmas Classic paints one solid green on red, on Matrix and Strips alike
CLASSIC_MATRIX = {"gradient": "#00ff00", "background_color": "#ff0000",
                  "background_brightness": 0.8}

FPS = 10.0          # the string's resting frame rate
GLIDE_MS = 3000     # the Standard mode re-roll's own fade


def _string_on_frost():
    """His live Holiday Twinkle string, lit with Winter Frost."""
    config = dict(H.TWINKLE)
    config.update(FROST)
    return H.drive("twinkle", config, H.STRING, seconds=3.0, fps=FPS,
                   settle=2.0)


def _write(run, targets, ms):
    with H.installed(run.clock):
        run.effect.start_param_transitions(dict(targets), ms, "linear", "hue")


def _blue_share(frames) -> float:
    """Share of visibly lit pixel-frames whose blue channel dominates."""
    px = np.concatenate(list(frames), axis=0).astype(float)
    lit = px[px.max(axis=1) > H.LIT_THRESHOLD]
    if lit.size == 0:
        return 0.0
    return float((lit[:, 2] > lit[:, 0] + 20).mean())


def test_frost_to_candy_cane_glide_leaves_no_blue_on_the_string():
    run = _string_on_frost()
    assert _blue_share(run.frames[-5:]) > 0.5, "the fixture was not blue to begin with"
    _write(run, CANDY, GLIDE_MS)
    run.step(int(FPS * GLIDE_MS / 1000.0) + 2)
    tail = run.step(10)

    assert run.effect._config["background_color"] == "#ffffff"
    assert np.allclose(run.effect._bg_color, [255, 255, 255], atol=2), \
        run.effect._bg_color
    assert _blue_share(tail) == 0.0, \
        f"Winter Frost blue still on the string: {_blue_share(tail):.2f}"


def test_the_glide_travels_to_white_instead_of_holding_and_snapping():
    """Halfway through the 3 s fade the background is a PALE blue — hue
    held, saturation part-way down — not still full-saturation blue."""
    run = _string_on_frost()
    _write(run, CANDY, GLIDE_MS)
    run.step(int(FPS * GLIDE_MS / 1000.0 / 2))
    r, g, b = (int(c, 16) for c in (run.effect._config["background_color"][1:3],
                                    run.effect._config["background_color"][3:5],
                                    run.effect._config["background_color"][5:7]))
    assert b > 200, f"not still travelling toward white: {(r, g, b)}"
    assert 40 < r < 200 and 40 < g < 230, \
        f"expected a pale blue midway, got {(r, g, b)}"
    assert run.effect._tweens, "the tween landed early"


def test_a_one_millisecond_jump_to_white_lands_on_white():
    """`fx_executor.jump` (a flare's colour jump, Force Colour, a manual
    apply) is the same tween at 1 ms."""
    run = _string_on_frost()
    _write(run, CANDY, 1)
    run.step(3)
    assert run.effect._config["background_color"] == "#ffffff"
    assert run.effect._config["gradient"] == CANDY["gradient"]
    assert run.effect._tweens is None


def test_a_solid_white_foreground_lands_too():
    """Christmas Classic -> Candy Cane on the MATRIX entries: solid green to
    solid white. A solid-to-solid `gradient` classifies as a COLOUR-kind
    param (`_classify_param` only picks the gradient path when either end is
    a gradient string), so it took the same broken tween. Latent on his
    matrix today only because Christmas Classic is display-availability
    `light` and was not in the observed rotation."""
    config = dict(H.TWINKLE)
    config.update(CLASSIC_MATRIX)
    run = H.drive("twinkle", config, H.STRING, seconds=3.0, fps=FPS, settle=2.0)
    assert run.effect._tweens is None
    _write(run, CANDY_MATRIX_FG, GLIDE_MS)
    run.step(int(FPS * GLIDE_MS / 1000.0) + 2)
    assert run.effect._config["gradient"] == "#ffffff"
    assert run.effect._config["background_color"] == "#ff0000"


def test_a_chromatic_target_still_lands_as_it_always_did():
    """Christmas Classic (solid green on red) was never affected; it must
    stay unaffected."""
    run = _string_on_frost()
    _write(run, {"gradient": "#00ff00", "background_color": "#ff0000",
                 "background_brightness": 0.8}, GLIDE_MS)
    run.step(int(FPS * GLIDE_MS / 1000.0) + 2)
    tail = run.step(10)
    assert run.effect._config["background_color"] == "#ff0000"
    assert _blue_share(tail) == 0.0


def test_a_glide_to_black_still_ramps_brightness_in_place():
    """The black half of the rule, on the real path: the background dims in
    its own colour and arrives at black."""
    run = _string_on_frost()
    _write(run, {"background_color": "#000000"}, GLIDE_MS)
    run.step(int(FPS * GLIDE_MS / 1000.0 / 2))
    mid = run.effect._config["background_color"]
    assert mid[1:3] == "00" and int(mid[5:7], 16) > int(mid[3:5], 16), \
        f"left its hue on the way to black: {mid}"
    run.step(int(FPS * GLIDE_MS / 1000.0) + 2)
    assert run.effect._config["background_color"] == "#000000"


def test_interp_finalises_on_the_target_even_if_the_path_misses_it():
    """The second belt, on its own: `_interp`'s last frame is the TARGET,
    not a sample of the path. Fed a degenerate hue path (all-zero delta —
    exactly what a chromatic -> white pair used to produce) it still has to
    return the target, so the config the engine persists and the config the
    effect renders from can never disagree again."""
    from fx.color import parse_color
    from fx.effects import Effect, rgb_curve_to_hsv

    start = np.array(parse_color("#008eff"), dtype=float).reshape(3, 1)
    tw = {"kind": "color", "start": "#008eff", "target": "#ffffff",
          "current": "#008eff",
          "hsv_start": rgb_curve_to_hsv(start),
          "hsv_delta": np.zeros((3, 1))}
    effect = Effect.__new__(Effect)
    assert Effect._interp(effect, tw, 0.5) == "#008eff"   # the path, unchanged
    assert Effect._interp(effect, tw, 1.0) == "#ffffff"   # the target, always
