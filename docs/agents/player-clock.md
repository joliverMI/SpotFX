# The player's own clock, and the speaker clock

The Admiral's plan, 2026-12-01 ("build the whole plan"). Study:
`data/spotify-visual-timing/report.md` (in the fleet data directory, not
this repo). Measurements below were taken on his live box the same day and
every one is cited with its sample count — re-measure rather than trust a
number that has moved.

**Read `docs/SPECTRA_TIMING_CONVENTIONS.md` before changing any sign in
this area.** Two families with opposite conventions for "earlier" meet in
`spectra/services/speaker_clock.py`.

## What it is, in one paragraph

SPECTRA reads the Spotify desktop client's **MPRIS `Position`** ~20 times a
second straight off the player, instead of interpolating SpotFX's 5 s
Spotify Web API poll, and composes every delay between that position and
his ears. The Web API stays the authority for song identity, context,
playlist and queue; MPRIS owns position and the song boundary. Nothing
reaches his lights without his switch **and** a stored calibration, and
every refusal falls back to the exact line the show ran on before.

## The files

| File | What it owns |
|---|---|
| `spectra/services/player_clock_reader.py` | The program that runs INSIDE his player's container. Stdlib + `dbus` only — it may not import anything from this repo. |
| `spectra/services/player_clock.py` | The lane that pipes that program in over `docker exec`, the freshness rule, the boundary record, the device name. |
| `spectra/services/speaker_clock.py` | The delay composition, the two references, the apply gate, the sign law, the diagnostics block, the confirmation ring. |
| `spectra/services/speaker_clock_calibration.py` | The one-time calibration: the two numbers it measures, the acceptance rules, the named refusals. |
| `spectra/api/timing.py` | `GET /api/timing/speaker-clock`, `POST /api/timing/speaker-clock/calibrate`. |
| `spectra/services/engine.py::_compose_show_clock` | THE ONE place that decides which clock the show runs on. |
| `scripts/measure_player_clock.py` | The live instrument. Read-only, and deliberately unable to drive his player. |
| `scripts/report_player_clock.py` | The error budget, computed from a run. Pure analysis. |
| `scripts/check_speaker_clock.py` | The composition and the budget against simulated rooms, offline. |

Settings (`RoomControlState`, all shipped off or at their live address):
`player_clock_enabled`, `player_clock_container`, `player_clock_sink`,
`speaker_clock_apply`, `speaker_clock_snapcast_url`.

Both modules' state is module-global with no DI seam, same class as
`known_buffer`'s — `tests/conftest.py`'s autouse `_isolated_player_clock`
fixture resets both and repoints `speaker_clock.STORE_FILE` into a temp
path every test, the same shape as `_isolated_known_buffer`.

## How it reads the player, and why nothing is installed

`docker exec -i <container> python3 -u -` with the reader piped in on
stdin. **No rebuild and no restart of his live player** — the decisive
practical constraint, because the in-container bridge `mpris_to_ledfx.py`
is `COPY`-ed into that image, so editing it would have cost exactly that
restart.

One long-lived reader, not one exec per sample: an exec costs 100-300 ms
and a fork.

**The bus address is discovered inside the container, never configured.** A
`docker exec` does NOT inherit `DBUS_SESSION_BUS_ADDRESS` (the container's
main process is `dbus-run-session`, so the address lives only in the
runtime environment of what it started — verified live). The reader scans
`/proc/*/environ` for it, so a reconnect re-discovers for free and a
container restart that moved the socket needs nothing changed.

`CLOCK_MONOTONIC` is shared with the host (Docker uses no time namespace by
default). Verified rather than assumed: `host_mono - mono` median
**0.511 ms** over 27 914 samples — that difference IS the pipe delivery.
Past `MONO_SKEW_LIMIT_S` the container's stamp is distrusted and our own
arrival stamp is used.

## What the position is worth (measured)

Five full songs, fitted against a straight line, outliers from the two pins
below excluded:

| | |
|---|---|
| rate | 0.9999997 – 1.0000003 (within ±0.3 ppm of true) |
| residual SD | **0.15 – 0.21 ms** |
| residual peak-to-peak | 4.7 – 6.0 ms per song |
| read cost | 509 µs median, 1 184 µs p95 |
| sample cadence | 50.0 ms median, 50.4 ms p95 |

## The two pins his player actually produces — neither is a bug

Both measured on the blended playlist he supplied, 8 transitions:

1. **The start pin.** The trackid flips, then `Position = 0` with
   `PlaybackStatus = Playing` for **0.20 s / 2.20 s / 6.90 s** on three
   different transitions, then the position advances from 0.
2. **The end pin.** The OLD track pins at exactly `mpris:length` for
   **2.00 s**, and then the new trackid appears already **8 697 ms** in —
   the blend had been playing underneath the whole time.

`player_clock.position_ms()` clamps to `mpris:length` so pin 2 cannot
invent a position past the end of the song, and `player_clock.stalled()` /
`Boundary.advanced_at` make both visible. **Nothing gates on either**: the
position served during a pin is exactly what the player says, which is also
exactly what the Web API would say about the same player, only 1.6-2.9 s
later. `Boundary.advanced_at` is the instant the song actually began, known
to within one 50 ms sample — a better song-start signal than either the
trackid flip or the Web API, and the one a capture lane would want.

**And the one the capture lane now takes.** `Boundary.song_start()`
(`advanced_at` wound back by `advanced_from_ms`) is the honest instant this
song's audio began, as a raw host-wide `CLOCK_MONOTONIC` value;
`player_clock.state()` publishes every kept boundary with it under
`boundaries`, newest first, so another process on this box subtracts its own
`time.monotonic()` from it directly. SpotFX's root sweep reads exactly that,
once per finished play, through `services/player_boundary.py` — one
best-effort GET of `/spectra/api/timing/speaker-clock`, no Web API request,
no write, and None (not a guess) whenever the clock is off, SPECTRA is
unreachable or no boundary into that song was heard. It is the only
instrument that can tell a wrong SAVED OFFSET from a wrong CAPTURE CLOCK,
which is what the whole-song check mistook on Dopamine, 2026-12-01: pin 1
above, 5.85 s of it, saved as an offset. See
`docs/agents/audio-analysis.md`'s "A STRONG VOTE IS NOT ENOUGH". Still
nothing in SPECTRA's own show gates on a boundary — this is a read by the
other process, not a new gate here.

## The transport: Pause rewinds, Play does not jump

Measured the same day, three pauses and two resumes on his own player:

* **Pause rewinds the position**, by **975 ms / 922 ms / 63 ms** — the
  player discarding audio it had buffered but not yet played out. The
  amount varies with how much was buffered.
* **Play does not jump.** Both resumes continued smoothly FROM the rewound
  value (192 996 → 193 046 and 8 065 → 8 099, each in one 50 ms sample).
  The scout's earlier note of a +281 ms jump on Play was NOT reproduced in
  either of these two; the discontinuity is on Pause, backwards.
* **Next** behaves like a natural transition: the old position is abandoned
  and the new track appears at 664 ms / 0 ms.

Nothing ratchets the position forward over a pause rewind. A monotonic
guard would hold a position up to a second past where the audio will
actually resume, which is worse than the jump it would hide — and the
rewound number is the truth about where playback picks up. **Watch item for
whoever works here next:** a ~1 s backwards step on the show clock could in
principle re-arm trigger marks between the old and new position
(`SHOW_CUE_SEEK_SKIP_MS` is 3 000 ms, so a 1 s step is not treated as a
seek). This is NOT new — today's Web API clock takes the same step at its
next poll — but it now arrives within 50 ms instead of up to 10 s, so it is
more likely to be seen.

## The sink latency is read, reported, and NOT applied

The plan named the player's PulseAudio sink latency as the one
un-instrumented delay between MPRIS position and the governor. It is
instrumented now, and **the instrument says it must not be added.**

`spotify-out` is a **null sink**: it renders on its own timer at real time,
and its reported latency is how far AHEAD the player has written, not how
late the audio is. Measured, 1 382 sink reads and 3 303 paired position
samples on one song:

| | |
|---|---|
| sink latency | 0.0 – 199.9 ms, median 98.3, **SD 57.6 ms** (a full ~200 ms sawtooth under a configured 200 ms), 1 785 reads |
| MPRIS position residual | SD 0.15 – 0.21 ms |
| correlation of the two | **−0.038 … +0.027** across seven whole songs, 3 400 – 4 600 paired samples each (slopes ≤ 1.1 × 10⁻⁴ ms per ms) |

His player reports Position from the audio clock, so Position already
corresponds to what the sink is rendering — which is what the monitor hands
the governor. Adding the sink latency would inject that whole 200 ms
sawtooth into the show clock as pure error, two orders of magnitude worse
than the budget this feature aims at. The reading is surfaced on the
diagnostics with `sink_applied: false`. **If that is ever to change it
should change on a measurement, not on a reading of a docstring.**

## The applied correction: a delta, not the absolute delay

The composed absolute delay from the player's position to the Effects
Host's ear is ~2.1-2.3 s and can be read from published numbers. But the
trigger marks SPECTRA fires against live in the frame of each song's own
stored audio shape, which was captured at the ear and labelled with the
player's position at capture — so every song carries its own constant
offset between the two frames. **That per-song constant is what the xcorr
lock measures and nothing here can replace it** (measured the same day:
`shape_offset_ms` −920 ms while the composed path delay was 2 232 ms).

So the lock stays, and the speaker clock does the one thing the lock
cannot: it applies the CHANGE in the delay the moment it happens, instead
of waiting for the lock's own chase (at most 2 recoveries per play — the
follow-up `known_buffer.py` named and left undone).

    show_position_ms = player_position_ms
                     - source_bias_ms        (calibrated; keeps the room put)
                     + shape_offset_ms       (the lock, LEAD family, ADDED)
                     - path_delay_delta_ms   (OFFSET-like, SUBTRACTED)

    path_delay_ms    = river + snapserver_buffer + effects_host_latency
                       (the sink is NOT in this sum — see above)

Two references, because the authority differs:

* **lock present** → the delay as it stood when the lock last changed. The
  delta measures only drift the lock has not yet spoken about, so the
  double-correction objection ratified 2026-09-17 is answered by
  construction rather than by refusing to apply anything.
* **no lock** → the CALIBRATED delay. Same shape
  `known_buffer.compensation_ms()` already applies, widened from River's
  term alone to the whole chain.

**River's term is inside that delta, so `known_buffer.compensation_ms()` is
NOT also passed** on the speaker branch. `tests/test_speaker_clock_seam.py`
pins that.

The two snapcast terms are **read live** (`Server.GetStatus`), not
hardcoded: they are constants only until he changes one. A missing applied
term makes the total unknown and applies NOTHING — the documented 1000/150
are kept only to say what the live read is compared against, and are never
substituted for a failed read.

## The calibration, and the guarantee

`POST /api/timing/speaker-clock/calibrate` watches 120 s of whatever is
already playing (it cannot start anything) and stores two numbers in
`storage/spectra/speaker_clock.json`:

* `source_bias_ms` — the mean of (player position − Web API position). The
  Web API number is biased early by about one HTTP hop, because
  `progress_ms` is measured at Spotify's server and stamped AFTER the
  response came back (`api/spotify_client.py`'s `t_fetched`).
* `reference_path_delay_ms` — the mean composed delay over the window.

**The guarantee is arithmetic:** at calibration `total == reference` and
`source_bias == mean(player − web)`, so the speaker clock IS
`web_position + shape_offset` — today's clock. The day his switch goes on
the room does not move; what is gained is the precision and the boundary.
**That is also why no new `/avsync` run is needed to go live** — his room's
alignment lives in `av_sync_lead_ms` (57 ms), measured against today's
clock, and carries over untouched. Nothing here reads, proposes or writes
that setting; the calibration records it only as provenance.

Refusals are named and store nothing usable: `no_music`, `too_short`,
`not_enough_samples`, `bias_unstable`, `delay_unstable`.

## The Spotify Web API rate did not go up

Zero added requests, structurally: `spectra/` has no Spotify credential, no
client and no route to one. `tests/test_spotify_poll_rate_unchanged.py`
pins the eight cadence values in effect on 2026-12-01 **and** asserts that
nothing under `spectra/` can reach `api.spotify.com`, `spotipy` or the root
Spotify client.

**The deliberate non-goal.** SpotFX's end-of-song burst (500 ms through the
last 8 000 ms) is now REDUNDANT for boundary detection — the player's
trackid flips 1.6-2.9 s earlier on his own blended playlist. Removing it
would lower the rate further, but it is root `config.py` and only takes
effect on a **SpotFX restart**, which the work that built this was not
authorized to perform. It is left exactly as it is.

## The error budget, measured

One 32-minute run on the blending playlist he supplied, 2026-12-01 13:14-13:46
EST: 36 007 position samples, 11 tracks, 9 song changes, 1 785 sink reads,
121 distinct River publishes. Raw run and the computed figures are in the
fleet data directory under `mpris-timing/`.

| | today | with this | 
|---|---|---|
| **source clock** — the Web API position against the player's own | per-song SD **73 – 109 ms** (one outlier 244), per-song peak-to-peak **497 – 838 ms** (one 1 558); overall mean +33.7 ms, SD 112.2 ms, 1 568 pairs | residual SD **0.15 – 0.21 ms**, rate 0.9999997 – 1.0000003 |
| **path-delay drift** | uncorrected within a song beyond the lock's own ≤2 recoveries per play: River's within-180 s peak-to-peak **122 ms** median, 175 p90, 199 max | applied the moment a publish lands; what is left is the publish granularity below |
| **boundary detection** | the Web API's URI change | **1.6 / 1.7 / 2.0 / 2.6 / 2.8 / 2.9 / 3.2 / 4.6 s earlier** on 8 blended transitions (median 2.7 s), and **23.8 s earlier** from a cold start |
| **song-start instant** | not available | known to one 50 ms sample (`Boundary.advanced_at`) |
| same-song offset spread | **498 ms** median, 1 275 ms p90 (99 songs with repeats, last 500 plays, read 13:44) | the two rows above are removed from it; the per-song constant the lock owns is unchanged |
| time to lock | 33.8 s median, 120.0 s p90 | unchanged mechanism, better starting guess |

Offline, against a simulated room parameterised from those measurements
(`scripts/check_speaker_clock.py`): absolute error **165.7 ms median →
25.9 ms** (6.4x), p90 428 → 59 ms.

### The ~15 ms target is NOT met, and here is exactly why

**The binding limit is River's publishing cadence, measured: it publishes
every 15.0 s and its value moves 75 ms (p90 109, max 128) between
consecutive publishes.** Holding the latest publish therefore leaves up to
that much uncorrected — about 37 ms on average mid-interval, 128 ms worst
observed. That single term is larger than the whole 15 ms budget, and it is
not under this repo's control.

The other two terms are both inside the budget or outside this work's
scope: the player's own clock contributes **0.2 ms**, and the per-song
constant the xcorr lock owns is unchanged by any of this (its own
resolution is 25 ms bins, so a 15 ms same-song spread is below the
resolution of the instrument that would have to measure it — the
end-to-end figure he can read off `lock_history.json` will stay dominated
by the lock, not by the clock).

**What would close it**, named rather than attempted: River publishing on a
~3 s period (75 ms × 3/15 = 15 ms), or publishing its drift RATE so the
ramp can be interpolated between publishes. Interpolating it here was
considered and deliberately NOT done — `known_buffer.py`'s ratified rule is
that SPECTRA mirrors River's number and never filters it, and an
extrapolation through an unannounced drain would overshoot by the whole
drain. That is River's half of the plan, not this one's.

## The one gotcha for whoever works here next

`speaker_clock` and `speaker_clock_calibration` reach the ENGINE'S bridge
instance (`from spectra.services.engine import bridge`), exactly as
`known_buffer.lock_present()` does. Importing `spectra.services.bridge` —
the module that defines the class — returns an object with no feeds on it,
so every read comes back None and the gate reads as shut forever, silently.
This cost a debugging round during the build.
