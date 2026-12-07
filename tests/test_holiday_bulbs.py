"""THE HOLIDAY BULB MODEL (fx/effects/holiday_bulbs.py) — his two fixture
settings, and the arithmetic that makes a dense strip read like a string.

The Admiral, 2026-12-06, answering the plan's open question about the dense
strips: "add two settings, 'clump size' and 'gap size'. Defaults: clump = 3
consecutive LEDs, gap = 6 LEDs, so a dense strip reads like a string of
lights."

What is held here:
  * the layout is exactly `clump` lit then `gap` dark, repeating, truncated
    at the end of the strip and never wrapped;
  * both numbers clamp (a clump is at least one LED; a gap is never
    negative), because they arrive as floats off a slider and a tween;
  * a bulb's identity is its INDEX, so bulb 7 is bulb 7 before and after a
    clump change — that is what lets the effects re-lay the string without
    restarting it;
  * the GEOMETRY of his own two fixtures: what each setting means in
    millimetres, including the finding that clump 3 / gap 3 lands on the
    string's own 101.6 mm pitch while his default gap 6 is half again as
    wide;
  * `attack_decay` is FastLED's attackDecayWave8 — a fast attack and a slow
    decay, which is most of what makes a twinkle read as a bulb;
  * `cool_like_incandescent` only ever cools, never brightens.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fx.effects import holiday_bulbs as bulbs  # noqa: E402
import holiday_harness as H  # noqa: E402


# ── the layout ──────────────────────────────────────────────────────────────

def test_a_string_is_one_bulb_per_led():
    """clump 1 / gap 0 — the holiday strip, whose LEDs are already 101.6 mm
    apart and so are already bulbs."""
    nb, bulb_of, is_bulb = bulbs.layout(200, 1.0, 0.0)
    assert nb == 200
    assert np.array_equal(bulb_of, np.arange(200))
    assert is_bulb.all()


def test_his_defaults_lay_three_lit_leds_then_six_dark():
    nb, bulb_of, is_bulb = bulbs.layout(36, 3.0, 6.0)
    assert nb == 4                                   # 36 / (3 + 6)
    assert np.array_equal(bulb_of[:9], np.zeros(9, dtype=int))
    assert np.array_equal(bulb_of[9:18], np.ones(9, dtype=int))
    assert list(is_bulb[:9]) == [True] * 3 + [False] * 6
    assert list(is_bulb[9:18]) == [True] * 3 + [False] * 6


def test_a_clump_running_past_the_end_is_truncated_never_wrapped():
    """A wrap would light the far end of the string from the near end's
    bulb — a visible defect on a strip whose two ends are metres apart."""
    nb, bulb_of, is_bulb = bulbs.layout(11, 3.0, 6.0)
    assert nb == 2
    assert list(is_bulb) == [True, True, True] + [False] * 6 + [True, True]
    assert bulb_of[-1] == 1                           # not back to bulb 0


def test_both_settings_clamp_and_round():
    """They arrive as floats (a slider, and the tween engine lerps numerics),
    so the rounding happens once, here."""
    assert bulbs.layout(10, 0.0, 0.0)[0] == 10        # clump floors at 1
    assert bulbs.layout(10, 0.4, 0.0)[0] == 10
    assert bulbs.layout(10, 1.0, -5.0)[0] == 10       # gap floors at 0
    assert bulbs.layout(10, 2.6, 0.0)[0] == 4         # clump 3


def test_an_empty_strip_is_not_a_crash():
    """A virtual can report zero pixels mid-reconfigure; the effect must
    render nothing rather than raise on the render thread."""
    nb, bulb_of, is_bulb = bulbs.layout(0, 3.0, 6.0)
    assert nb == 0 and bulb_of.size == 0 and is_bulb.size == 0


def test_a_bulbs_identity_is_its_index_across_a_clump_change():
    """Bulb 3 is bulb 3 at clump 1 and at clump 3 — which is what lets an
    effect re-lay the string on a live settings change without re-rolling
    every bulb's clock."""
    for clump in (1.0, 2.0, 3.0, 7.0):
        nb, bulb_of, is_bulb = bulbs.layout(560, clump, 0.0)
        # the pixels of bulb 3 are exactly its own slice, wherever it lands
        own = np.flatnonzero(bulb_of == 3)
        width = max(1, int(round(clump)))
        assert own.size == width
        assert own[0] == 3 * width


def test_spread_broadcasts_a_bulb_and_leaves_the_gaps_dark():
    nb, bulb_of, is_bulb = bulbs.layout(18, 3.0, 6.0)
    values = np.array([[0.0, 255.0, 0.0], [255.0, 0.0, 0.0]])
    out = bulbs.spread(values, bulb_of, is_bulb)
    assert out.shape == (18, 3)
    assert (out[:3] == [0, 255, 0]).all()
    assert (out[3:9] == 0).all()                      # the gap
    assert (out[9:12] == [255, 0, 0]).all()
    assert (out[12:] == 0).all()


# ── his fixtures, in millimetres ────────────────────────────────────────────

@pytest.mark.parametrize("clump,gap,pitch_mm", [(3, 6, 150.0), (3, 3, 100.0),
                                                (3, 0, 50.0), (1, 0, 16.67)])
def test_what_the_settings_mean_on_the_dense_strip(clump, gap, pitch_mm):
    """A bulb repeats every clump+gap LEDs; on a 60/m strip that is 16.67 mm
    each. His default (3+6) puts a bulb every 150 mm; 3+3 puts one every
    100 mm, which is the holiday string's own 101.6 mm pitch to within 2%.
    Stated here because "so a dense strip reads like a string of lights" has
    a measurable target, and gap 6 overshoots it by half."""
    period_mm = (clump + gap) * H.DENSE["pitch_mm"]
    assert period_mm == pytest.approx(pitch_mm, rel=0.01)


def test_clump_3_on_a_dense_strip_is_a_string_sized_bulb():
    """3 LEDs at 60/m is 50 mm of lit strip — within a hair of the holiday
    string bulb's own 52 mm emitting face."""
    assert 3 * H.DENSE["pitch_mm"] == pytest.approx(H.STRING["emit_mm"],
                                                    abs=5.0)


def test_the_gap_is_what_costs_light_and_the_clump_is_free():
    """Pure arithmetic of the model, before any rendering: the share of a
    strip that CAN light is clump/(clump+gap), independent of clump alone."""
    def ceiling(clump, gap):
        nb, _, is_bulb = bulbs.layout(5040, clump, gap)
        return is_bulb.mean()

    for clump in (1, 2, 3, 6, 12):
        assert ceiling(clump, 0) == 1.0               # grouping lights all
    assert ceiling(3, 6) == pytest.approx(1 / 3, rel=1e-6)
    assert ceiling(3, 3) == pytest.approx(0.5, rel=1e-6)
    assert ceiling(3, 9) == pytest.approx(0.25, rel=1e-6)


# ── the curves ──────────────────────────────────────────────────────────────

def test_attack_decay_is_a_fast_attack_and_a_slow_decay():
    curve = bulbs.attack_decay(np.linspace(0.0, 1.0, 2001))
    peak = int(np.argmax(curve))
    assert curve[0] == 0.0 and curve[-1] == 0.0
    assert curve.max() == pytest.approx(1.0, abs=0.01)
    # the peak sits at 86/256 of the cycle — a third of the way in, not half
    assert peak / 2000.0 == pytest.approx(86.0 / 256.0, abs=0.01)
    rising, falling = curve[:peak], curve[peak:]
    assert np.all(np.diff(rising) >= -1e-12)
    assert np.all(np.diff(falling) <= 1e-12)
    # and the decay is twice as long as the attack
    assert (1.0 - peak / 2000.0) / (peak / 2000.0) == pytest.approx(2.0,
                                                                    rel=0.05)


def test_cooling_does_nothing_over_the_first_half_of_a_fade():
    rgb = np.array([[0.0, 255.0, 0.0], [255.0, 255.0, 255.0]])
    for phase in (0.0, 0.2, 0.49):
        out = bulbs.cool_like_incandescent(rgb, np.full(2, phase), 1.0)
        assert np.allclose(out, rgb)


def test_cooling_never_brightens_a_pixel_and_pulls_toward_amber():
    rgb = np.tile(np.array([0.0, 255.0, 0.0]), (5, 1))
    phases = np.linspace(0.5, 1.0, 5)
    out = bulbs.cool_like_incandescent(rgb, phases, 1.0)
    assert out.max(axis=1).max() <= rgb.max(axis=1).max() + 1e-9
    # red climbs and green falls as the bulb dies: it goes amber, not white
    assert np.all(np.diff(out[:, 0]) >= -1e-9)
    assert np.all(np.diff(out[:, 1]) <= 1e-9)
    assert out[-1, 0] > out[0, 0]


def test_cooling_is_a_no_op_at_amount_zero():
    rgb = np.tile(np.array([0.0, 255.0, 0.0]), (3, 1))
    out = bulbs.cool_like_incandescent(rgb, np.full(3, 0.95), 0.0)
    assert out is rgb or np.allclose(out, rgb)


# ── the dice ────────────────────────────────────────────────────────────────

def test_the_bulb_dice_are_uniform_deterministic_and_stable_when_counters_grow():
    """The fade counters climb for as long as the effect runs, which is why
    this is an integer avalanche and not fract(sin(x)) — the trig hash loses
    its uniformity as its argument grows, and a density would drift over an
    evening."""
    salt = np.arange(4000) * 2654435761 & 0x7FFFFFFF
    for base in (0, 1_000, 500_000, 10_000_000):
        draw = bulbs.hash01(np.full(4000, base), salt)
        assert draw.min() >= 0.0 and draw.max() < 1.0
        assert abs(float(draw.mean()) - 0.5) < 0.02, base
        for q in (0.25, 0.5, 0.75):
            assert abs(float((draw < q).mean()) - q) < 0.03, (base, q)
    # deterministic
    assert np.array_equal(bulbs.hash01(np.arange(10), 7),
                          bulbs.hash01(np.arange(10), 7))
    # and two different salts disagree
    assert not np.array_equal(bulbs.hash01(np.arange(10), 7),
                              bulbs.hash01(np.arange(10), 8))


# ── the help topics the editor links ───────────────────────────────────────

ESBUILD = ROOT / "spectra" / "web" / "node_modules" / ".bin" / "esbuild"
HELP_TOPIC_SCRIPT = ROOT / "scripts" / "check_holiday_help_topics.mjs"


@pytest.mark.skipif(
    not ESBUILD.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + esbuild in spectra/web) not installed",
)
def test_the_holiday_help_topics_are_real_help_sections_entries():
    """Every `help_topic` the two effects' params name must be a real id
    inside helpContent.ts's own HELP_SECTIONS tree — evaluated by
    transpiling the real module with esbuild
    (scripts/check_holiday_help_topics.mjs), never a raw substring match,
    which a commented-out or differently formatted id would also satisfy.
    AGENTS.md's help-content rule: a setting the editor shows with no
    explanation behind its link is not done."""
    result = subprocess.run(
        ["node", str(HELP_TOPIC_SCRIPT)],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, (
        f"check_holiday_help_topics.mjs failed:\n{result.stdout}\n"
        f"{result.stderr}")
    assert "ALL OK" in result.stdout
