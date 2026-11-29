"""THE DETECTOR'S TUNABLES (spectra/services/drop_tuning.py) and the genre
reader behind them (spectra/services/song_genres.py).

Two things these must hold above all:

  BASELINE IS THE RULES AS THEY SHIPPED. Every field of `BASELINE` is the
  module constant it replaced, so a baseline run is bit-identical to the
  old detector — without that, the whole baseline-vs-retune comparison
  measures nothing.

  A GENRE DEFAULT NEVER FIRES ON "WE CAN'T TELL". A song with no genres
  must fall through to the ordinary rules, never into the no-charge branch.
"""
from __future__ import annotations

import json

import pytest

import drop_synth

URI = "spotify:track:dropsynth1"


# ── the value ──────────────────────────────────────────────────────────────

def test_baseline_is_every_shipped_constant():
    from spectra.services import drop_detector as dd
    from spectra.services import drop_tuning as t
    b = t.BASELINE
    assert b.lull_short_beats == t.LULL_SHORT_BEATS == 1.25
    assert b.lull_ring_beats == t.LULL_RING_BEATS == 3.0
    assert b.lull_blob_back_beats == t.LULL_BLOB_BACK_BEATS == 4.0
    assert b.lull_bias_beats == 0.0
    assert b.charge_back_min_beats == dd.CHARGE_BACK_MIN_BEATS == 5.5
    assert b.charge_back_max_beats == dd.CHARGE_BACK_MAX_BEATS == 16.5
    assert b.charge_default_beats == dd.CHARGE_DEFAULT_BEATS == 10.0
    assert b.charge_score_floor == 0.06
    # and no genre rule at all
    assert b.no_charge_genres == () and b.no_charge_score_floor is None
    assert b.predrop_lead_target_ms is None


def test_what_ships_is_only_the_genre_no_charge_default():
    """The three levers the held-out measurement did not support are OFF in
    TUNED (drop_tuning.TUNED's own docstring names each and why)."""
    from spectra.services import drop_tuning as t
    assert set(t.TUNED.differs_from(t.BASELINE)) == {
        "no_charge_genres", "no_charge_score_floor"}
    assert t.TUNED.no_charge_score_floor == 0.10
    assert t.TUNED.lull_ring_beats == t.BASELINE.lull_ring_beats
    assert t.TUNED.lull_bias_beats == 0.0
    assert t.TUNED.predrop_lead_target_ms is None
    assert t.ACTIVE is t.TUNED


def test_the_ring_window_stays_below_the_look_back_or_the_rule_dies():
    """A ring window at or past the look-back makes place_lull's third
    branch unreachable, so EVERY lull lands on the look-back cap — a blunt
    "always N beats back" instead of the rule (drop_tuning.py's note)."""
    from spectra.services import drop_tuning as t
    assert t.TUNED.lull_ring_beats < t.TUNED.lull_blob_back_beats


def test_with_replaces_one_field_and_leaves_the_value_frozen():
    from spectra.services import drop_tuning as t
    other = t.BASELINE.with_(lull_ring_beats=3.5)
    assert other.lull_ring_beats == 3.5
    assert t.BASELINE.lull_ring_beats == 3.0            # untouched
    with pytest.raises(Exception):
        other.lull_ring_beats = 9.0                     # frozen


# ── the genre rule ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("genres,expected", [
    (["reggaeton", "latin"], True),
    (["trap latino"], True),
    (["Urbano Latino"], True),                          # case-insensitive
    (["argentine trap"], True),
    (["edm", "dubstep"], False),
    (["classic rock"], False),
    (["progressive house"], False),
    ([], False),                                        # "we can't tell"
    (None, False),
])
def test_no_charge_song_matches_his_latin_urban_genres_only(genres, expected):
    from spectra.services import drop_tuning as t
    assert t.TUNED.no_charge_song(genres) is expected


def test_a_tuning_with_no_genre_words_never_matches():
    from spectra.services import drop_tuning as t
    assert t.BASELINE.no_charge_song(["reggaeton"]) is False
    # ... and its floor is the ordinary one whatever the song is
    assert t.BASELINE.charge_floor_for(["reggaeton"]) == 0.06
    assert t.BASELINE.charge_fallback_for(["reggaeton"]) is True


def test_the_floor_and_the_fallback_follow_the_genre():
    from spectra.services import drop_tuning as t
    assert t.TUNED.charge_floor_for(["reggaeton"]) == 0.10
    assert t.TUNED.charge_fallback_for(["reggaeton"]) is False   # no build, no charge
    assert t.TUNED.charge_floor_for(["edm"]) == t.TUNED.charge_score_floor
    assert t.TUNED.charge_fallback_for(["edm"]) is True
    assert t.TUNED.charge_fallback_for([]) is True                # unknown genre


def test_lead_preference_is_one_at_the_target_and_falls_away():
    from spectra.services import drop_tuning as t
    assert t.lead_preference(850, 850, 900) == 1.0
    assert t.lead_preference(1750, 850, 900) == pytest.approx(0.5)
    assert t.lead_preference(3000, 850, 900) < 0.2
    assert t.lead_preference(3000, None, 900) == 1.0     # no target: untouched
    assert t.lead_preference(850, 850, 0) == 1.0         # a zero width never divides


# ── the genre reader ───────────────────────────────────────────────────────

@pytest.fixture
def _stores(tmp_path, monkeypatch):
    from spectra import config as scfg
    from spectra.services import analysis_reader, song_genres
    shapes, profiles = tmp_path / "audio_shapes", tmp_path / "profiles"
    shapes.mkdir()
    profiles.mkdir()
    monkeypatch.setattr(scfg, "AUDIO_SHAPES_DIR", shapes)
    monkeypatch.setattr(scfg, "PROFILES_DIR", profiles)
    analysis_reader._shape_index.clear()
    analysis_reader._index_built = False
    song_genres.reset()
    yield shapes, profiles
    song_genres.reset()
    analysis_reader._shape_index.clear()
    analysis_reader._index_built = False


def test_the_capture_sidecar_wins_over_the_profile(_stores):
    from spectra.services import song_genres
    shapes, profiles = _stores
    (shapes / "Song.json").write_text(json.dumps(
        {"spotify_uri": URI, "genres": ["Reggaeton", "Latin"]}), encoding="utf-8")
    (profiles / "p.json").write_text(json.dumps(
        {"spotify_uri": URI, "artist_genre": ["edm"]}), encoding="utf-8")
    assert song_genres.genres_for(URI) == ["reggaeton", "latin"]


def test_the_profile_is_the_fallback(_stores):
    from spectra.services import song_genres
    shapes, profiles = _stores
    (shapes / "Song.json").write_text(json.dumps({"spotify_uri": URI}),
                                      encoding="utf-8")
    (profiles / "p.json").write_text(json.dumps(
        {"spotify_uri": URI, "artist_genre": ["Trap Latino"]}), encoding="utf-8")
    assert song_genres.genres_for(URI) == ["trap latino"]


def test_a_song_neither_source_knows_has_no_genres(_stores):
    from spectra.services import song_genres
    assert song_genres.genres_for("spotify:track:nobody") == []


# ── the detector, end to end on a synthetic song ───────────────────────────

def _song(genres=None):
    from spectra import config as scfg
    drop_synth.one_drop_song(scfg.AUDIO_SHAPES_DIR, URI)
    if genres is not None:
        scfg.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        (scfg.PROFILES_DIR / "p.json").write_text(
            json.dumps({"spotify_uri": URI, "artist_genre": genres}), encoding="utf-8")


def test_the_genre_default_removes_the_fallback_charge_on_a_latin_song(_stores):
    """one_drop_song has no build before its lull — the rules fall back to
    "10 beats before". On a no-charge-genre song that fallback is exactly
    what the default takes away, and nothing else about the sequence
    changes."""
    from spectra.services import drop_detector as dd
    from spectra.services import drop_tuning, song_genres
    _song(["reggaeton"])
    song_genres.reset()
    base = dd.detect_uri(URI, tuning=drop_tuning.BASELINE).sequences[0]
    tuned = dd.detect_uri(URI, tuning=drop_tuning.TUNED).sequences[0]
    assert base.charge_ms is not None
    assert tuned.charge_ms is None
    assert (tuned.drop_ms, tuned.lull_ms, tuned.tier) == (base.drop_ms, base.lull_ms,
                                                          base.tier)


def test_the_same_song_on_an_edm_genre_keeps_its_charge(_stores):
    from spectra.services import drop_detector as dd
    from spectra.services import drop_tuning, song_genres
    _song(["dubstep"])
    song_genres.reset()
    assert dd.detect_uri(URI, tuning=drop_tuning.TUNED).sequences[0].charge_ms \
        == dd.detect_uri(URI, tuning=drop_tuning.BASELINE).sequences[0].charge_ms


def test_a_song_with_no_genres_keeps_its_charge(_stores):
    from spectra.services import drop_detector as dd
    from spectra.services import drop_tuning, song_genres
    _song(None)
    song_genres.reset()
    assert dd.detect_uri(URI, tuning=drop_tuning.TUNED).sequences[0].charge_ms is not None


def test_his_own_plus_charge_never_obeys_the_genre_default(_stores):
    """A default shapes what the detector PROPOSES; ＋ Charge is his, and
    must always place one (drop_detector.place_charge's own docstring)."""
    from spectra.services import drop_sequences, song_genres
    _song(["reggaeton"])
    song_genres.reset()
    drop_sequences.ensure_detected(URI)
    seq = drop_sequences.view(URI)["sequences"][0]
    assert seq["charge_ms"] is None                   # the default took it away
    drop_sequences.apply_edit(URI, "fill", key=seq["key"], handle="charge")
    after = drop_sequences.view(URI)["sequences"][0]
    assert after["charge_ms"] is not None and after["charge_ms"] < after["lull_ms"]
