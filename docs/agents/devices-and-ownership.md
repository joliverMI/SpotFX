# Devices, timing equalization, A/V sync and S3 ownership

Moved from AGENTS.md during the 2026-11-09 trim (PR fm/spotfx-trim-agents-md).
Content below is verbatim from the prior AGENTS.md; see AGENTS.md's routing table
for when to read this file.

---

## Per-device timing equalization + the device page (`/devices`)

His ask (2026-08-28): "Different devices seem to have different network and
physical latencies... tune the per device settings so that they are timed
equally... negative is that it fires earlier", and "we need a device edit
page to edit and create devices... all the parameters that were tunable in
ledfx on one tab, as well as the groupings and namings".

**`DeviceSettings.timing_offset_ms` is OFFSET family (negative = EARLIER)
and RELATIVE ONLY — it can never move the room.** `spectra/models/
device_settings.py` is the field + sign law; `docs/SPECTRA_TIMING_
CONVENTIONS.md` carries its row against every other timing quantity. The
translation is `delay_i = offset_i - min_j(offset_j)`, always >= 0: a
fixture can only be made to WAIT, so "A earlier" is implemented as delay
for everyone else and the earliest device is delayed by exactly nothing.
All-offsets-equal (including the shipped all-zero default) is byte-identical
pacing to before the field existed — asserted at the transport, not claimed.
**Absolute alignment against the sound is still `av_sync_lead_ms`'s job**
(LEAD family, positive = earlier, applied at the trigger poll); the two are
never added with the same sign.

**ONE application point: `fx/devices/__init__.py::_flush_timed`** (the
device flush layer, `fx/VENDOR.md` deviation #24). `Device.update_pixels`
is the only live-path caller of `self.flush()`, so every driver's transport
is covered by it — Hue's entertainment DTLS stream, WLED via its DDP/UDP
subdevice, e131/ddp/udp/dummy. `E131Device.deactivate()`'s own direct
`flush()` of a blackout frame is deliberately NOT routed through it. Held
frames are COPIED (`assemble_frame` can hand back the device's own buffer)
into a bounded deque and released on the next frame's arrival once due — no
timer, no thread in the write path. **A release is ALWAYS ONE FRAME**
(`_release_due`, 2026-11-29): where several held frames come due at once the
NEWEST is shown and the superseded ones dropped. In steady state at any rate
exactly one frame is due per arrival, so the pacing is the single emit it
always was; what this bounds is a CHANGE OF THE VIRTUAL'S FRAME RATE — a
house mode's resting cap taking the single-pixel strips from ~49 fps to 10
made every frame of the primed delay (97 ms on the porch rail, 75 ms on the
TV backlight) due on one arrival, and the old "release every due frame" loop
flushed that backlog as a burst the fixture showed as a flicker. A changed
delay still drains before the new one applies, also as one frame. `fx/device_timing.py` holds the
arithmetic and the process-global delay map; **`fx/` may not import
`spectra/`**, so SPECTRA PUSHES (`device_settings.push_offsets`, called on
every save and at `live_host.activate` against the host's own roster) and
fx never pulls. Proof: `tests/test_device_timing_landing.py` — two dummy
devices on the real pipeline, both light edges measured AT THE TRANSPORT,
byte-identity negative control, and a test that goes red when the seam is
bypassed.

**The device page (`/devices`, `spectra/web/src/devices/DevicesPage.tsx`)
renders a field list it does not own.** `fx/device_schema.py` introspects
each vendored driver's OWN merged `CONFIG_SCHEMA` — the exact validator
`Device.update_config` runs — so the page cannot drift from what the driver
accepts; 19 distinct config keys across the six vendored types, plus the
timing field. ONE TAB (his hard constraint), grouped within it as Base /
Type / Groupings & naming / Timing, where the Base/Type split is derived
from the class hierarchy, not a second list. While the new system holds the
lights the page lists its engine's own settings instead
(`docs/agents/engine-port.md`, "The engine's setting names"). **`udp` was
missing from `fx.host.VENDORED_DEVICE_TYPES` while its driver was vendored
and registered** — added 2026-08-28, because that set gates the handover
readiness check and offering a type it would refuse to count is a trap.

**TWO WRITE BRANCHES, mutually exclusive by construction** (`spectra/
services/device_console.py`'s docstring is the binding statement): SPECTRA
owns AND the stack is up → every write goes through `fx.facade` (new routes
`GET/POST /api/devices`, `PUT /api/devices/{id}`), which runs the vendored
create/`update_config` and `save_config` in one call; otherwise → the same
validated entry written atomically into `storage/spectra/fx-live/config.json`,
the file the go-day seeder owns and nothing else is writing while the stack
is down. Both branches STATE which ran (`applied: "live" | "stored"`), so an
edit made while the room is dark is never lost and never claimed live.
**DELETE is deliberately not built** — he asked to edit and create, and
removing a device tears down its virtuals and rewrites his scenes.
Groupings are the shared category registry, which maps a CATEGORY to
VIRTUAL ids, so a device's grouping is its virtuals' membership; a category
is never invented from a typed name.

**A NEWLY CREATED DEVICE'S VIRTUAL HAS NO EFFECT, and that used to be able
to fail a whole scene fire** (found live 2026-11-30, his new 100-LED WLED).
`create_device` makes the device and the virtual that renders onto it and
stops there — deliberately: seeding an effect would LIGHT a fixture the
moment it is registered. Add that virtual to a category and the next fire
of any scene with that category's entry addresses it, because
`scene_compiler.compile_scene` resolves a category target through
`device_model.get_virtuals_for_category` afresh (mtime-cached, so a
grouping edit lands with no restart). The write is an effects **PUT**,
which `fx/facade.py::_effects_put` refuses on a virtual with nothing to
update — and `fx_seam`'s loop `raise_for_status()`es each write in turn, so
that refusal also dropped every write QUEUED AFTER it (his porch rail and
dining table, which follow the strips). `fx_seam._refuses_for_no_effect` /
`_seed_effect` now turn exactly that one refusal into the CREATE
(`set_virtual_effect`, the POST) and carry on; every other failure still
raises. Counted as `first_effects_set` on the seam's `stats()`.
(Over HTTP to the separate LedFX program — the retired second world — this
refusal and every other `invalid_request` failure arrived as an ordinary HTTP
200 with a failed body, not a 400, because LedFX defaults an
`invalid_request`'s `resp_code` to 200 "so that snackbar works";
`_raise_for_failed_body` existed for exactly that. The seam has only ONE
transport now, the in-process facade, which answers this refusal as a 400 —
so that function and its two proofs went with the program, the Admiral,
2026-12-24.) `tests/test_fx_seam_first_effect.py` is the regression. **Registering a WLED
while house lighting is on also powers it ON within about a second** —
`house_fixtures`' default target for
any controllable WLED with no mode row is `TARGET_ON` ("streamed — its
power follows the house mode"). Check the fixture's power before adding one
at night.

**Measuring it: `/avsync`'s PER-DEVICE mode** (`av_sync_pattern.
PatternDriver.start(device_id=...)` narrows the flash to the virtuals ONE
device backs and leaves every other virtual playing the show — the
"later per-category selector" that module's docstring always flagged).
`spectra/services/device_equalization.py` turns a set of those runs into
proposed offsets and is the binding statement: the shared audio path
cancels in the BETWEEN-DEVICE differences, so those are the answer; the
SLOWEST device is the reference, so every proposal is a WAIT (>= 0,
positive = later) and nothing is asked to fire before its frame exists;
and **the delay THAT RUN was taken under is subtracted back out of it**
(`intrinsic(run) = av_offset(run) - applied_delay_ms(run)`, the delay
`av_sync_session._record` stamped on the record off `fx/device_timing.py`
as the run started) — the per-device analogue of the room lead's
add-don't-assign rule, without which every re-measure would chase its own
tail. **PER RUN, NOT PER PRESS** (2026-12-27, his report "AV Sync proposes
a different light delay after each Apply", found 2026-12-01): subtracting
TODAY's delay from every stored run made the press itself change how the
same runs read, so each Apply moved the next proposal — it DOUBLED the
correction every press — and let the median mix runs taken under different
delays. Stamping the delay on the run fixes both, and repeated Apply with
no new measurement now leaves every `proposed_timing_offset_ms` identical
(`delta_ms` falling to 0 is the press landing, not the proposal moving).
Records written before the stamp carry none, and nothing rewrites a stored
measurement file: per device, any stamped run means the unstamped ones are
EXCLUDED (`ignored_runs` says how many), and a device with no stamped run
at all falls back to the old today's-delay reading, saying so in
`delay_source == "current"` until one new measurement retires it. It NEVER
writes: `GET /api/av-sync/device-proposal` is
read-only and applying is his press per device through
`PUT /api/devices/{id}/timing`. Equalizing moves the whole room later by
the spread; that global shift is absorbed by the EXISTING room
re-measure + apply loop, and every result says so (`after_note`). His
Hue-slower-than-WLED belief is a hypothesis this measures — nothing in the
arithmetic knows a device's type.

**`storage/device_categories.json` IS NOT UNDER `SPECTRA_STORAGE`** —
`fx.device_model.CATEGORIES_FILE` is a fixed repo-relative path, so
`SPECTRA_STORAGE_DIR` does NOT repoint it. An isolated instance run for a
screenshot writes the WORKTREE'S REAL registry the moment anything touches
the device page's grouping controls (found doing exactly that, 2026-08-28 —
one virtual silently left a category). Set `device_model.CATEGORIES_FILE`
explicitly, or check the file back afterwards.

**ONLY THE DEVICES HE USES ARE LISTED BY DEFAULT** (2026-08-28, his ask:
"only devices i use should be visible on default. can show more with
expansion tab"). `spectra/services/device_usage.py` is the rule and the
binding statement: a device is IN USE iff it backs a virtual in
`room_topology.genuinely_driven_virtual_ids()` — the compiler's own ground
truth, computed AT REQUEST TIME and never stored, so adding a device to a
grouping or a scene moves it into the default view on the next load with
nothing to migrate. Type is never consulted: 2 of his 10 in-use devices are
DUMMIES (`gap-crystal-mapper` in the mapper chain, `radial-dummy`) and 11 of
21 are LedFX-seed machinery (gap placeholders, mask/foreground/background
layer dummies) plus one genuine duplicate. An EMPTY ground truth means NO
restriction (a fresh install shows everything, never an empty page). The
listing still returns EVERY device with `in_use`/`duplicate_of` stamped on
it — hiding is the page's default view, not a server-side omission — and
`usage` carries the counts so the expansion control can name the hidden
number. Duplicates (same name + same type + backing nothing) are FLAGGED,
never deleted; the page deliberately has no delete. `/devices` and
`/avsync`'s per-device rows share the one server flag. Help: `devices-in-use`.
Spec: `tests/test_device_usage.py` (his real 21-device config shape, the
10/11 split, and the liveness proof).

**Sonic parity**: a `device` domain (`device_console.OPERATIONS`, 11 ops)
merged into `settings_agent.ALL_OPERATIONS` — remember the hand-written
`settings_mcp_server.py` wrapper per op AND the CLI fixture manifests
(`tests/fixtures/cli_transcript_synthetic_*.json`), where the three
`_scene_*` and the three original real captures are DELIBERATELY STALE
(tests assert they are refused) and must not be "fixed". Help:
`devices-page` (+ `device-timing-offset`, linked from the page). While the
new system holds the lights these commands read and save its engine's
lights instead (`device_engine_console.py`; `docs/agents/engine-port.md`'s
"The pages on the two systems").

**Category CRUD was a real gap until 2026-10-09** (the Admiral asked
Sonic to "add a device category called 'Single WLED' and put the porch
rail and dining table in it" and it couldn't) — `set_device_categories`
only ever edits an EXISTING category's membership, by design (a typo
must never invent one), so there was no operation that could create the
container itself. `create_device_category`/`rename_device_category`/
`delete_device_category` (+ `list_device_categories`) close that gap,
resolving a category BY NAME via `name_resolve.resolve_name` (the Force
Scene/Force Colour precedent) rather than an opaque id; a name already in
use (case-insensitive) is refused on create/rename rather than minting a
silent duplicate. His actual ask was done by hand first (`POST
/api/device-categories` on the root process, the app's own category
CRUD API — categories live in `storage/device_categories.json`, read by
`fx/device_model.py`, written by `services/device_category_service.py`
on spot-effects' side): the "Single WLED" category holds the
`single-color-effect` virtual, which — checked first, not assumed —
backs ONLY the `porch-rail` and `dining-table` WLED devices and nothing
else, so no virtual-routing change was needed to give those two their
own category.

## Live `pixel_count` resize on an already-active device (2026-12-06)

`Device.update_config` (`fx/devices/__init__.py`) now resizes `self._pixels`
to the new `pixel_count` itself, right after validating the config and
before anything else (segment re-activation, a flush-on-deactivate
zero-fill) touches it. Before this, `self._pixels` was only ever (re)sized
in `activate()`, which is never called again on a device that is already
active — so a device's own PUT (`PUT /api/devices/{id}`, the endpoint the
device-edit page's `pixel_count` field hits) grew or shrank `pixel_count`
in config while the buffer that actually gets sent to the fixture stayed
the OLD size forever, with no restart able to see the new length. Growing
silently dropped every write past the old length (the shape guard in
`update_pixels` skips a mismatched assignment rather than resizing); with
`flush_on_deactivate` on, it crashed outright — `Device.clear_virtual_
segments`'s zero-fill assigning a NEW-length zero array into the OLD-size
buffer, "could not broadcast input array from shape (new,3) into shape
(old,3)" — the exact 400 a live resize of the Holiday Strip (100 -> 200
LEDs) returned. `clear_virtual_segments` also now clips the segment it is
zeroing to `self._pixels`'s actual bounds (sizing the zero array from that
clipped range, not the segment's own width), so the crash can't recur
regardless of which side — segment metadata or the pixel buffer — updates
first. Regression coverage: `tests/test_device_live_resize.py`, offline via
`fx.headless`'s dummy-device harness.

## A per-LED `pixel_map` on a device (the TV ring, 2026-11-12)

`fx/devices/__init__.py` (VENDOR.md #93): every device accepts `pixel_map`
(default empty) — physical LED i shows effect pixel `pixel_map[i]`, applied
in `assemble_frame` after `center_offset`, for every effect alike; a bad
map is ignored with one warning. Why it exists: `tv-mapper` is a COPY-
mapped virtual (the 560-px TV strip + two kitchen sconces), so a sconce ring
gets the whole 560-px picture resampled and looks radial, while the TV got
it one-to-one along its frame. `scripts/tv_ring_pixel_map.py` (dry run /
`--apply` / `--revert`, a backup, DJ applies at deploy) builds the TV's
table from the strip's REAL geometry in `config/tv_backlight_layout.json`
(HyperHDR's LED layout read off the strip's own Pi, 2026-11-12:
one clockwise loop seen from the front, LED 0 at the bottom-right corner,
0–199 left along the bottom, 200–259 up the left edge, 260–479 right along
the top, 480–559 down the right; River: DDP pixel i IS physical LED i, no
remap) — each LED shows the strip pixel at its ANGLE about the screen
centre (aspect-corrected), a permutation of 0..559; the old `center_offset`
90 is SUPERSEDED and set to 0 (a ring pattern's start angle has no visible
meaning, so there is nothing to fold in) — the old value is kept in the
revert sidecar so undo restores it. The strip is the Pi stand-in (WLED 16.0.1
emulation, `product tv-strip-standin`); the fixture's own geometry lives
there, not in any SpotFX store. A `spectra` restart loads the new device
config (the restart hazard in AGENTS.md applies). Help topic
`tv-ring-mapping`; proof `tests/test_star_improve.py`.

## The TV strip's power is Home Assistant's — Spectra only ever sends `{"live": false}` (2026-11-12)

The Admiral via River, after `tv-backlight` went dark under a playing Roku:
"the hand-back must be live:false only - never on:false or bri on
tv-backlight when handing back to HyperHDR (HA owns the strip power/master
brightness)". Every TV strip (`HouseSettings.tv_strips`,
`house_fixtures.is_tv_strip`) gets exactly one kind of Spectra write: lent to
Hyperion, a `{"live": false}`; not lent, it is only streamed. Closed paths,
each with a test: `house_fixtures.desired()` (a mode's off list, a fixture
override, a mode power-on), `_tick`'s "switched back on after the mode is
cleared", `_transition` (refuses ON/OFF for a TV strip outright),
`_remember_before`/`_hand_back` (never recorded, a stale pre-take entry is
dropped unwritten), and `night_power.owned()` (a TV strip found off is left
off and named — so a night's capture of it while HA has it off measures an
unlit strip). `bri` cannot reach any WLED from this codebase at all:
`fx/utils.py::WLED._wled_request` refuses it (VENDOR #78). So a `bri` POST
the stand-in logs while the strip is lent is NOT Spectra's. The only thing
Spectra sent a lent strip on a ~5 s clock was the retired Hyperion check's
`json/info` GET (`HYPERION_CHECK_S`, removed with the gate), so after the
one `{"live": false}` a lent strip now gets no Spectra traffic at all. The same night
(22:04:23–44) neither `spectra`'s nor `spotfx`'s journal showed any write
and no LedFX was running on this host. Our unconfirmed guess is HyperHDR's
own WLED driver switching the strip on with its "overwrite brightness"
default; check the source address in the stand-in's own log. Binding
statement: the `house_fixtures.py` module docstring, "TV STRIP POWER IS HOME
ASSISTANT'S".

## SPECTRA phone A/V-sync instrument (`/avsync`) — MEASURE the audio/visual offset, don't argue it

`spectra/services/av_sync_{correlate,audio_ref,pattern,session}.py` +
`spectra/api/av_sync.py` + `spectra/web/src/avsync/` (built 2026-08-22,
PR fm/phone-audio-video-capture-for-measured-a-7b; `docs/SPECTRA_SPEC.md`
§93). His phone's mic + camera are reduced ON THE PHONE to two number
streams (raw media never leaves it) and correlated server-side against
SPECTRA's own live audio hub (`live.hub`, snapcast.monitor = speaker
time, server timestamps) and a light reference (a random-hold white flash
PATTERN driven over fx_seam with snapshot/revert, or the show's own
writes). Result: `av_offset_ms` (positive = lights BEHIND the sound,
negative = AHEAD — the sign row is in `docs/SPECTRA_TIMING_CONVENTIONS.md`,
it is neither LEAD nor OFFSET family, it is a MEASUREMENT) plus a
statistical ± and NAMED systematic terms with direction; a weak/ambiguous/
unstable correlation REFUSES by name, never guesses. The measurement is
still never applied automatically — see the APPLY section immediately
below for the button that closes the loop on his press. Three things to
know before touching it: (1) the
flash pattern's RANDOM holds are load-bearing (a periodic blink is refused
as ambiguous by design) and the light correlation is on signed EDGES, not
levels (`av_sync_correlate.signed_edges` docstring has the measured why);
(2) the ONLY file it writes is `storage/spectra/av_sync_measurements.json`
(numbers + statement, last 100) — keep it that way, the privacy statement
in help topic `av-sync-privacy` promises it; (3) **camera/mic need a
secure context** — since 2026-10 he reaches SPECTRA at
`https://serenity.tailb5ca89.ts.net` (`tailscale serve` → :8000, see
`docs/SPECTRA_PROCESS_SPLIT.md`'s "His remote path"), a secure context;
the page still detects a plain-http origin and names the two fixes
(Chrome's per-origin flag, or HTTPS in front of :8000 — which is what the
serve route provides) for anyone reaching it another way. The vision/ArUco stage is deliberately NOT built — only its seam
(`FrameRing`, frame tap OFF by default) is. Proof without a room:
`scripts/check_av_sync.py` (simulated rooms through the real code);
`tests/test_av_sync_*.py`.

**THE CAMERA NEED NOT BE A PHONE (2026-09-07, PR fm/spectra-avsync-on-
kiosk-brio-mic).** `spectra/capture_client/avsync_session.py` is a SECOND
client speaking the identical wire from a fixed kiosk camera with the
Brio's own built-in microphone beside it — `--avsync` on the existing
capture client, whose mapping path is untouched (a different mode, taken
before the mapping camera is even constructed). **The server correlation,
references, clock map, statement and refusals are unchanged**; the only
server edit is five `hello` keys the record now KEEPS (`source`/`client`/
`client_version`/`host`/`pose_name`) so a stored measurement says which
camera took it instead of reading like a phone run. Three things before
touching any of it:

- **The reductions are the whole payload and they are pure stdlib**
  (`avsync_reduce.py` is the binding statement): one log-energy dB per
  ~11 ms hop, and per frame one mean + a 4x4 grid of region means. The
  browser's 32x24 canvas is deliberately NOT reproduced — a box-mean
  downscale followed by a proportional partition gives the same region
  means as the partition alone, so the grey8 frame is partitioned
  directly with the browser's own index arithmetic (asserted against a
  line-for-line port of `luminanceOf`, not argued). Measured cost 0.72 ms
  a frame + 30 us a hop, which is why there is no numpy and why
  `check_capture_client_deps.py` still holds at httpx + websockets — that
  script now names EVERY client module, because these three are imported
  lazily and a package-level import would never have asked the blocker
  about them.
- **THE AUDIO CLOCK IS THE FRAGILE PART, and it is where a silent wrong
  answer comes from.** `avsync_reduce.SampleClock` maps sample INDEX ->
  monotonic seconds through one anchor, taken as the MINIMUM over the
  warm-up reads (`ClockMap`'s own min-RTT discipline) and then FROZEN —
  an anchor that keeps improving puts a step in the middle of the window
  being correlated. Stamping a batch when the read returned instead moves
  the answer ~88 ms with nothing downstream able to notice; that is one
  of the two RED CONTROLS in `scripts/check_avsync_kiosk.py`, and the
  other is a flipped sign. Do not "simplify" either away.
- **It reports `capture_time_available: false` and `latency_s: null` on
  purpose.** A v4l2 pipe cannot say when a frame's photons landed, so the
  server names the camera-pipeline term (80 ms, lights_look_later) and the
  microphone term (40 ms, lights_look_earlier) rather than a correction
  nobody measured; they push OPPOSITE ways and are constant for one camera
  in one place. Claiming a capture time here would silently delete the
  larger of the two. **`arecord` has never met a real ALSA device on any
  build machine** (recorded in `docs/CAPTURE_CLIENT_HOST.md`'s ledger);
  every way that can be wrong is a named refusal and a non-zero exit,
  never a silent envelope of zeros. The microphone is bound BY NAME
  (`plughw:CARD=BRIO,DEV=0`), never a card index — that is USB
  enumeration order, not a fact.

Launching it, and the preconditions: `docs/UNATTENDED_CAPTURE.md`'s "THE
OTHER INSTRUMENT" section (SPECTRA must own the lights and music must be
playing, or the client refuses BEFORE flashing his room).

### Applying it: `RoomControlState.av_sync_lead_ms` — the ONLY authored term in SPECTRA's fire clock

Built 2026-08-28 (PR fm/avsync-apply-button, his ask: "when I run avsync
how do I update the offset value based on that data?"). **Read
`spectra/services/av_sync_lead.py`'s module docstring before touching
anything here — it is the binding statement** (the sign law, the
add-don't-assign translation, and why the two lookalike settings are
different jobs). The short list:

- **THE TARGET HAD TO BE CREATED, because it did not exist.** Before
  this, SPECTRA's fire clock had exactly ONE correction term and it isn't
  authored: `bridge.effective_position_ms()` = raw position +
  `shape_offset_ms` (spot-effects' machine-learned per-song xcorr number,
  which WANDERS mid-song). `spectra/config.py` and `RoomControlState`
  carried no latency/offset/lead/delay field at all.
- **The two numbers that LOOK like the target are different jobs, not
  older values of this one** — worth knowing before anyone "reuses" one:
  `settings.audio_latency_ms` (root, LIVE) aligns WAV capture boundaries
  for the xcorr training corpus and is **the number he remembers as
  "150"**; `settings.ledfx_trigger_buffer_ms` (root, LEAD family) is
  LedFX-HTTP write-transport compensation read ONLY by the retired legacy
  engine, and holds an inert **−800** on his box. Neither is reachable
  from `spectra/` anyway (import discipline + the read-only bridge), and
  nothing in the apply path may seed from either — pinned by a test.
- **LEAD family, positive = fire EARLIER**, applied as a clock shift at
  **exactly one place**, `spectra/services/engine.py`'s trigger poll, via
  `av_sync_lead.show_clock_ms(...)`. A second application point is the
  thing to never add; `tests/test_av_sync_apply.py` pins it with a
  behavioural spy on `av_sync_lead.show_clock_ms` counting calls per
  tick, not a source grep (a grep false-positived on a display-copy
  reader, `spectra/services/tv_feed.py`, from 2026-11-01 onward).
- **`None` (default) means NEVER CALIBRATED, deliberately not `0`** —
  identical at the light, different in the dialogue ("none yet" vs
  "0 ms"), so nothing about his show changed on deploy and no borrowed
  number is ever shown as a previous value of this one.
- **The translation ADDS, never assigns**: `proposed = current +
  round(av_offset_ms)`, because the measurement is taken with the current
  lead already running. Assigning would undo the previous calibration on
  every re-measure. Worked examples both directions are in the
  `av_sync_lead_ms` row of `docs/SPECTRA_TIMING_CONVENTIONS.md`.
- **The write is his press through `PUT /api/room-controls`** (the
  established save path, one field, then a real GET read-back — a PUT
  echoing its own body is not a read-back). Server-side
  `GET /api/av-sync/apply-proposal` owns the sign translation so the page
  renders it and never re-derives it — the flare-preview inverted-sign
  precedent. Excluded from Sonic's registry on `force_scene_*`'s own
  precedent. UI: `spectra/web/src/avsync/ApplyOffsetDialog.tsx`, help
  topic `av-sync-apply` (linked, not orphaned).
- **PROOF BAR: a setting that reads back is not evidence.**
  `tests/test_av_sync_lead_landing.py` measures the LIGHT EDGE moving on
  the real render pipeline (the §84 landing-instrument pattern through
  `fx.headless`) by exactly the amount set, both directions, with an
  uncalibrated negative control — and was verified to go RED when the
  clock shift is removed. Any future change to how this setting reaches
  the show must clear that bar, not a round-tripped JSON value.

## SYNCED VIDEO RECORDER (`/record`) — the house's own sound, lined up to a phone video

**The three service modules' own docstrings are the binding statements**:
`spectra/services/video_recorder.py` (the capture and River's limits),
`recordings_store.py` (the layout, the manifest, the disk budget and the
pruning) and `recorder_jobs.py` (the job's shape and the plain-words
failure table). `spectra/api/video_recorder.py` carries the API contract.
The plan is `data/spectra-video-recorder-plan/report.md` (scout report,
2026-12-07, accepted by firstmate); this section is the durable summary.

**What it is for.** He presses Start in SPECTRA, films with the phone's
ordinary camera app, presses Stop, drops the video on the page, and gets
the finished video back with the house's clean stereo sound lined up to
the picture. Wave 1 was the server side: the recorder, its storage and
the API. Wave 2 (also here) is the `/record` page. Wave 3 is the job
runner that actually lines a video up — `spectra/recorder_worker/`, in a
separate worker process around VLAD's `vlad-capture-avsync` — never in
this one. Nothing of this is deployed by being merged: the live
`spectra.service` runs what was last restarted on the host, and the
wheel has to be installed there too.

**THE CAPTURE IS ONE ORDINARY READER AND NOTHING ELSE.** Exactly one
command per recording, `pw-record` on `snapcast.monitor` BY NAME at
48 kHz stereo s16 with the tool's own 100 ms latency, writing FLAC into
the recording's directory. That is the whole of its contact with the audio
graph: no graph control of any kind, no default-source change, no
loopback, no quantum request, and no environment override (the child
inherits SPECTRA's environment verbatim, which is also how it finds the
user's PipeWire socket). `tests/test_video_recorder.py` asserts every one
of those limits against the module's own runtime enforcement
(`ALLOWED_EXTERNAL_COMMANDS`, checked by `_assert_command_allowed()` at
BOTH of the module's spawn sites — the capture and the `ffprobe` probe),
so an edit that reaches for a disallowed tool is refused at runtime
rather than merely caught by review.

**WHY NOT THE EXISTING AUDIO HUB.** The hub (`fx/audio_ingest.py`) is
MONO channel 0 at 44.1 kHz, every consumer assumes mono blocks (the
melbank the room's lights actually hear), and the stream is CLOSED
whenever SPECTRA does not own the room or the house has been quiet for two
minutes under a house mode — a recording riding it would go silent
mid-way. The recorder reads the same monitor in its own process instead,
and the hub is untouched. The hub's one job here is the "was the house
actually making a sound" check, through `av_sync_audio_ref.AudioReference`
used exactly as it is.

**RECONNECTION IS REFUSED ON PURPOSE** (River, 2026-12-07): the capture
carries `node.dont-reconnect = true`, so if the snapcast sink disappears
the capture STOPS. It must never be re-linked onto whatever the default
source happens to be — which could be a microphone in the room. A capture
that ends that way is an `interrupted` recording with a sentence he can
read, never a silently different recording.

**A CAPTURE MUST NEVER OUTLIVE THE PROCESS THAT OWNS IT.** Four belts,
because this is the one failure that writes to his disk unattended: the
2 hour cap (`MAX_RECORDING_S`, a clean automatic stop); the lifespan stop
in `spectra/app.py` after `yield`; `PR_SET_PDEATHSIG` on the child for a
crash with no lifespan at all; and an `atexit` hook as the synchronous
last resort. On the way back up, `recover_interrupted()` lands any
manifest still saying `recording` to `interrupted` with its partial audio
KEPT and probed. A child is only ever stopped BY ITS EXACT PID, and a
recovered orphan only after `/proc/<pid>/cmdline` confirms both the
capture binary and that recording's own id — never a pattern match on an
argv (`AGENTS.md`), which here would also match the live house's own
long-running readers of this same monitor.

**THE MANIFEST IS THE RECORDING'S WHOLE TRUTH**
(`storage/spectra/recordings/<stamp>-<6hex>/manifest.json`): both clock
pairs (wall and monotonic, read back to back at Start and at Stop, with
`clock_adjust_ms` recording any step between them — the only honest way
to convert one of SPECTRA's monotonic light stamps into wall time), the
audio's own probed facts, which songs played (read at Stop from the show
log, zero new taps), the house-audio silence fraction, and one entry per
uploaded video. `silent_fraction` is `null`, never `0.0`, when no hub was
open: "SPECTRA was not driving the room" is a different fact from "the
room was silent". A recording is never REFUSED for being silent — the
check is a sentence, because that is the one thing he cannot tell from a
waveform.

**STORAGE AND THE BUDGET.** Everything lives under
`storage/spectra/recordings/`, which is gitignored in full — the one hard
requirement on the location, asserted against `git check-ignore` itself in
`tests/test_video_recorder_storage.py`, because this is a PUBLIC
repository and these are his media files. Settings in
`storage/spectra/recorder.json`: `recordings_budget_gb` (20),
`recordings_keep_days` (30), `verify_tolerance_ms` (40), `mic_pass_mark`
(2.0), `max_upload_gb` (4). `prune()` runs at every Start and after every
job: retention age first, then the budget, oldest first. Two protections,
and the second is the one to read before changing anything here — a
recording whose finished video he has NEVER DOWNLOADED is pruned last of
all, and inside `UNDOWNLOADED_FLOOR_DAYS` (7) of its job it is not a
candidate at all. If the budget cannot be met without crossing that
floor, pruning REFUSES and says `over_budget`, and the API turns that into
a sentence rather than deleting the one file he was coming back for.
Retention days is still absolute: a months-old recording goes at 30 days
even if its video was never collected (`tests/
test_video_recorder_storage.py` states that interaction explicitly).

**THE JOB RUNS IN A CHILD PROCESS (wave 3).**
`spectra/recorder_worker/` is the worker: `python -m
spectra.recorder_worker <job-dir>`, spawned by
`spectra/services/recorder_runner.py`. The live process is the room's
render loop and engine, so a whole-recording FFT and two ffmpeg passes
belong anywhere but here (`docs/SPECTRA_PROCESS_SPLIT.md`, the 9.7 s
freeze), and the child is also what keeps VLAD's package out of
`sys.modules` here — installed or missing. `recorder_jobs.DEFAULT_RUNNER`
is that runner; a missing package is still the stated refusal, "the sync
package is not installed on serenity", and never a crash.
`tests/test_video_recorder_api.py` asserts the absence on `sys.modules`
itself, which a source grep cannot do.

**ONE `produce` CALL, ON THE WHOLE UNCUT RECORDING.** Not the
align → deliver → verify chain the plan first sketched: VLAD's
interface 0.2.0 moves `produce`'s outputs to their names only after the
master AND the share copy have been MEASURED against the phone's own
sound, so a file that failed its check never exists where the page could
pick it up. The recording goes in as it is — a rival placement outside a
pre-cut would go unseen, which is exactly how a clip gets confidently
placed in the wrong place (VLAD's answer 4). Three things are never asked
for, each for a reason: `--lights` (light matching placed an approved clip
0.99 s wrong and cannot place a clip at all), `--tap-early` (a MEASURED
offset already contains the 150 ms the recorded source runs ahead of the
rooms — adding it again would move every finished video by 150 ms), and
`--force` (every job has a fresh directory, so an output already there
means this job has already run).

**THE JOB DIRECTORY IS THE WHOLE PROTOCOL**, with no pipe and no shared
state: the live process writes `job.json` (absolute paths, HIS
`verify_tolerance_ms` and `mic_pass_mark`), and the child writes
`progress.json` while it works, `result.json` when it is done, and
`log.txt` throughout — including the package's ENTIRE JSON, which is
what VLAD reads when something looks wrong. So a job survives the live
process restarting under it: `recorder_runner.recover_jobs()` at startup
ADOPTS a result the child finished while we were down, and otherwise
lands the video as `interrupted` with the sentence that says the uploaded
file is kept and it can be run again. A card never sits at "Matching…"
for ever.

**A JOB IS DISPATCHED, NOT AWAITED.** The upload and `POST .../run` both
answer at once with the video `queued` (`recorder_jobs.start_job`), and
the page polls `GET .../videos/{v}`, whose `progress` comes from the
child's own file. A real job is minutes — VLAD measured `produce` at
269 s for a 31 s clip on one core, writing the share copy dominating —
and a POST that held his phone open for that long would time out
somewhere in between. A second press while one is in flight starts
nothing. The child is niced to 10 with its numpy/ffmpeg threads capped at
2, gets its own session so a timeout can stop IT AND ITS OWN ffmpeg by
that session's id (never a pattern on an argv), and carries
`PR_SET_PDEATHSIG` so a restart cannot leave an hour of ffmpeg running.
`recorder_runner.timeout_s()` is derived from VLAD's measurements rather
than guessed: 900 s plus 25 s per clip second, capped at 90 minutes,
about six times the measured cost.

**THE PAGE'S FIGURE IS `worst_residual_ms`, AND THE SPREAD IS NOT FOLDED
IN** (VLAD's answer 9). The headline is the worst of the finished clip's
start, middle and end — not the whole clip's `residual_ms`, because the
end of a clip can be out while the whole reads well — across BOTH
checked files, rounded UP to 5 ms so it is never understated, and worded
one way only: "the clean sound matches your phone's own sound to within
N ms". Never as the picture or the lights being within N ms: the check
compares sound with sound, and the phone's own picture-to-sound offset is
measured by nothing here. The measurement's own spread rides beside it as
`spread_ms`, and the reason it is not added into the headline is on
record: the 2026-12-01 file that was 987 ms late reported a spread of
0.03 ms, and the flash calibration reported 9 ms of agreement on the same
file. A tight spread is not evidence of a right answer; `strength`
(`peak_over_rival`) is.

**HIS OWN PASS MARK IS A SECOND, STRICTER GATE.** VLAD's mark of 2 is
fixed in the package and provisional — it rests on two clips from one
session, which scored 4.7 and 3.4, against at most 1.6 for audio that did
not contain the clip. `mic_pass_mark` in his recorder settings can only be
STRICTER, and when a clip clears VLAD's mark but not his, the worker
DELETES the files the package wrote: a file that did not meet the mark he
set must not be downloadable. The first real recordings get looked at,
because two clips from one session is what the mark rests on.

**THE PACKAGE ARRIVES AS A HASH-PINNED WHEEL, OUTSIDE THIS REPOSITORY.**
`requirements-recorder.txt` names `vlad-capture-avsync` by `file://` URL
and sha256, with the directory given as `$SPECTRA_RECORDER_WHEEL_DIR` so
this PUBLIC file carries nobody's home path; installed with
`pip install --no-deps --require-hashes -r requirements-recorder.txt`
(numpy and scipy come from `requirements.txt`, and a hash-pinned file may
not name an unpinned dependency). `vlad-capture` is PRIVATE and this
repository is PUBLIC: no wheel, no URL and no credential for one may ever
be committed here, and his own filmed clips — private footage — never
enter the repository, a test fixture or a committed log.
`scripts/check_recorder_deps.py` holds all of that: one requirement
pinned by one hash, no `.whl` tracked anywhere, no home path in the pin,
the live modules importing with the package BLOCKED at the meta path, the
package named in exactly one module of ours (the worker's
`load_package()`), and the worker's own modules importing with the whole
server stack blocked — which is why the failure table lives in
`spectra/recorder_worker/outcome.py`. It exits 0 whether or not the
package is installed, and says which it found: being absent is not a
failure.

**THE SHAPE WAVE 2'S PAGE READS.** One shape for success and failure,
so a card never has to guess which kind of result it has.
`GET /api/record/{rec}/videos/{v}` is the manifest's video entry plus
`steps`, `progress`, `running`, `confidence_sentence`,
`strength_sentence` and `recording_state`; `result` is what the worker
wrote (`result_version` 1):

| Field | Means |
|---|---|
| `ok` | true only when the files exist and passed their own check |
| `reason_code` / `reason` | the recorder's code, and THE SENTENCE to show; `null` / the confidence sentence on success |
| `detail` | the technical account (the package's own message) — for the log and for VLAD, never the card |
| `step` | which step it reached: `reading`, `producing`, `finishing` |
| `within_ms` | the page's figure: the size of `worst_residual_ms`, rounded up to 5 ms |
| `worst_residual_ms` / `spread_ms` | the measurement and its spread, signed; negative means the clean sound is late |
| `strength` | `peak_over_rival` — how many times better than the nearest rival; VLAD's provisional mark is 2 |
| `offset_s` / `drift_ppm` | where the clip sits in the recording, and any clock drift corrected |
| `short_clip_note` / `drift_note` | extra lines to show when they are not `null` |
| `clip_s`, `tolerance_ms`, `pass_mark`, `elapsed_s`, `package_version` | what the job was run with, and what it cost |
| `files` | the child's absolute paths; the page uses `outputs` instead |
| `outputs` | `raw`, and on success `synced`, `share`, `phonemic` — the `{kind}` of the download route. A FAILED job leaves only `raw` |

`progress` is `{step, label, steps, note, updated_wall_s}` read from the
child's own file, so the page can show where a running job has got to,
and `running` says whether this process still has a task for it.

**THE FAILURE TABLE IS THE PRODUCT.** `recorder_jobs.REASONS` (defined in
`spectra/recorder_worker/outcome.py` and re-exported) is the plan's §6
table: one sentence per way this can fail, written for a person.
`outcome.PACKAGE_REASONS` joins VLAD's stable codes to it, and two joins
matter more than the rest — `bad_arguments` (his exit 64) is NEVER shown
as "could not sync this clip", because it means the recorder asked
wrongly and sending him off to film again for our bug is the worst answer
available; and `out_of_sync` versus `not_checked` is the difference
between "measured and wrong" and "could not be measured", which are
different sentences and must stay so.
`reason` is the sentence and nothing else; the technical `detail` stays
its own field, for the job's log and for VLAD. The confidence figure is
worded as VLAD asked — "the clean sound matches your phone's own sound to
within N ms" — never a bare offset, and never the flash calibration's own
`confidence_ms`, which reported 9.3 ms on the clip that turned out to be
0.99 s wrong.

**THE LIGHT EVENT LOG IS DELIBERATELY NOT BUILT** (the plan's §4). Light
matching placed an approved clip 0.99 s wrong and ordinary show events
could not place either clip; SPECTRA has no per-fixture write stamp, a
virtual fans out to several devices, and the package ignores `device_id`
anyway. The phone-mic whole-recording match is the main and only method.
What wave 1 keeps so a v2 is cheap: the clock pairing in the manifest, the
recording id, and `device_console`'s existing device table.

**THE API CONTRACT** (`spectra/api/video_recorder.py`, what wave 2's page
is built on): `GET /api/record/status`, `POST /api/record/start`,
`POST /api/record/stop`, `GET|PUT /api/record/settings`,
`GET /api/record/recordings`, `GET|DELETE /api/record/{rec}`,
`GET /api/record/{rec}/audio`, `POST /api/record/{rec}/videos` (streamed
to disk in 1 MiB chunks, never read whole; extension gate then an
`ffprobe` gate requiring a picture AND the phone's own sound and ten
seconds), `GET /api/record/{rec}/videos/{v}`,
`POST /api/record/{rec}/videos/{v}/run`,
`DELETE /api/record/{rec}/videos/{v}`, and
`GET /api/record/{rec}/videos/{v}/download/{synced|share|phonemic|raw}`.
A recording id must match `recordings_store.ID_RE`, so the static
segments can never be read as one and no caller's string is ever joined
onto a path unchecked. Downloading the SYNCED video is what tells the
pruner he has collected it.

**DELETING A RECORDING REFUSES; DELETING ONE VIDEO CANCELS.**
`DELETE /{rec}` is 409'd by a still-running recording AND by any of its
videos whose job is still running — it asks him to wait rather than
cancel on his behalf. `DELETE /{rec}/videos/{v}` goes the other way:
`recorder_jobs.cancel_job` cancels that one job and AWAITS the task, so
`run_worker_job()`'s own `CancelledError` handler has actually stopped
the worker child by its session id before the video's outputs, upload
and job directory are removed — a delete can never race a child still
writing into the files it is about to unlink.

**HIS UPLOAD PATH.** `tailscale serve` sends
`https://serenity…/spectra` straight to this process, so an upload from
the phone does NOT cross spot-effects' reverse proxy and its 60 s read
timeout. Only an upload addressed to port 8000 would.

**THE PAGE** (`/record`, Engine ▾ Record beside AV Sync — wave 2,
`spectra/web/src/record/`). Four cards in one column at every width,
because the phone is where he reads it: the house recording with its
Start/Stop, the clip with its drop zone and each clip's job, the
recordings list, and where the files go. `RecordPage.tsx`'s docstring says
why it is NOT part of `/avsync` (that page's session dies on navigation
and promises never to write media; this one writes media on purpose and
must survive the phone going into a pocket).

Three rules the page is built to hold, each with a test behind it in
`scripts/check_record_page.mjs` (run by `tests/test_record_page.py`, no
socket opened — `fetch` and `XMLHttpRequest` are both faked):

  * **THE SENTENCES ARE THE SERVER'S.** Every refusal and every job
    outcome is written once in `recorder_jobs.REASONS` and friends, and the
    page renders those verbatim. It never shows a job's `detail`, and
    never a status code or a method in front of a sentence — which is why
    `api/client.ts`'s `ApiError` now carries a bare `detail` beside its
    developer-facing `message`.
  * **A MISSING FIELD IS AN ABSENT LINE, NEVER A ZERO.** The confidence
    and strength sentences come from the server; the drift line and the
    short-clip caveat are the page's. Wave 1 sends none of them and the
    card is still honest. `recordWords.ts` owns every sentence the page
    decides for itself, pure and testable, for the reason
    `absorb/absorbSummary.ts` exists.
  * **AN EMPTY STATE IS DRAWN.** Nothing recorded, a recording with no
    clip, a host missing `pw-record`, a recording still running — each
    says what it is and what to do, never `return null` (the
    design-fidelity audit's own lesson).

The upload is the one call that does not go through `api/client.ts`:
`record/upload.ts` uses `XMLHttpRequest`, because it is the only portable
byte counter there is and a gigabyte clip over a phone's network needs a
progress bar that moves.

**NO MOCKUP FRAME EXISTS FOR THIS PAGE, and none was invented.** The
Admiral-approved artifact (`data/ui-layout-plan/explainer-final.html`, and
its mechanical copy `docs/design/spectra-ui-mockups.html`) predates the
recorder and contains no Record frame, so `scripts/check_ui_fidelity.py`
has no pair to render for it — and hand-adding one to the frozen reference
would claim an approval he never gave AND be erased by the next
`scripts/regenerate_ui_mockups.py` run, which copies that artifact
verbatim. What the page is held to instead is the set of rules that audit
produced, asserted in `check_record_page.mjs`'s §8: the app's own `.card`
/ `.card-title` / `.empty-note` / chip / meter vocabulary, ONE help
affordance per page (the menu row's "?", no circle of the page's own —
audit item S3), every hover tip actually opening the topic it names, a
disabled button that looks disabled, and one column at every width.

**THE FIVE RECORDER SETTINGS HAVE NO EDITING SURFACE YET**
(`recordings_budget_gb`, `recordings_keep_days`, `verify_tolerance_ms`,
`mic_pass_mark`, `max_upload_gb`). `PUT /api/record/settings` is a true
partial update and the page reads them, but nothing writes them — the
plan's §2.2 draws the budget as a LINE, not an editor, so one was not
built. The consequence to know: the §6 disk-budget sentence says "raise
the budget in Settings" and there is no such control, so until one exists
the answer is to download a finished video or delete a recording (both of
which the page does offer). Sonic has no recorder domain either
(`.claude/skills/sonic-ops` is the checklist when one is added).

## A LIGHT WE ARE STREAMING TO THAT IS NOT LIT (`dark_fixture_watch.py`)

**`spectra/services/dark_fixture_watch.py`'s module docstring is the binding
statement.** Read it before touching anything that claims a fixture is
healthy. His `tv-backlight` (WLED, 560 px, the Living Room's only capture
carrier) went dark under SPECTRA's stream twice — `on=false` while streaming
at ~54 fps (2026-08-15) and off the network entirely under the same take
(2026-09-06) — and **every** reading we serve said FINE both times. Five
things:

- **THREE SIGNALS THAT LOOK LIKE HEALTH AND ARE NOT.** (1) `live_host.
  probe_device_live` asks WLED's `json/info` for `live`, which means
  "realtime data is arriving" and is TRUE of a switched-off fixture — his
  2026-08-15 state passes it. (2) `activation_report.recheck()` re-asks only
  devices already named dark AT ACTIVATION (`report.still_dark`), so by
  construction NOTHING in this codebase re-probed a confirmed device; a
  light that was fine and then went was invisible forever. (3) liveness's
  `devices[].online` is `Device._online`, set True when the driver is built
  and cleared only by an `OSError` out of `sendto`, which a UDP unicast to a
  dead host does not raise — and the payload read `bool(d.is_online)` on the
  **METHOD OBJECT**, i.e. hardcoded `true` for every device on every
  response (fixed here; the honest limit above still stands, so never read
  it as reachability).
- **BEING STREAMED IS THE PRECONDITION, and it is what keeps the two
  detections from claiming the same silence.** `live_host.LiveLights.
  streaming_device_ids()` is devices behind a virtual that is active AND
  flushing fresh frames, onto an active device — "we are writing light into
  this fixture right now". A fixture nobody writes to may be off; a virtual
  that stopped flushing is `activation_gaps`' business, already named there.
- **ONE READ, TWO JUDGEMENTS.** `LiveLights.read_emission` is the single
  definition of what a fixture is doing (`json/info` for `live`/`lip`,
  `json/state` for `on`/`bri` — WLED splits them, `fx/VENDOR.md` #8).
  `probe_device_live`'s judgement is UNCHANGED (unreachable or `live=false`
  = an activation gap) and asks with `read_state=False`, deliberately: the
  activation gate is a poll-until-live loop and must not add HTTP load to a
  fixture during its own come-up ramp. The watch's judgement adds
  `on=false` / `bri=0`. **The `unreachable` kind claims only what the read
  established** — no reply within `HTTP_TIMEOUT_S` (3 s), which is handed
  to the vendored transport explicitly (`WLED._wled_request(timeout=)`):
  its own default is 0.5 s, and a budget that only bounds the outer
  `wait_for` never binds (the first shipped version declared 3 s and
  decided at 0.5 s). Its sentence says "not answering", never "dark" — a
  controller too busy taking the stream to answer HTTP reads the same as
  one off the network. `probe_device_live` keeps the vendored default
  (`http_timeout_s=None`), so the activation gate's timing is
  byte-identical. **The read is OFF THE EVENT LOOP** — `fx.utils.
  WLED`'s methods are `async def` wrappers around blocking `requests`, so
  awaiting one parks the loop that drives the bridge poll, the trigger tick
  and every WS broadcast; a sweep over dead fixtures would stall all three.
  Proven, not argued: `test_a_dead_fixture_does_not_stall_the_event_loop`.
- **IT NEVER WRITES, and that is structural** (the backlog's own ruling,
  "BUILD THE DETECTION, NOT THE CURE"): no power-on, no refresh-rate change,
  no driver re-init, no release. Repair already has owners
  (`activation_report.recheck`, `device_relocation`); a second, differently-
  motivated writer is how two mechanisms start fighting over one light.
  `test_it_writes_nothing_to_the_fixture_ever` asserts the stub fixture saw
  GETs and nothing else across a whole raised fault.
- **NAMED, NEVER `healthy`.** It lands on `GET /api/liveness` →
  `dark_fixtures`, `GET /api/ownership` → `dark_fixtures` (the room bar's
  `DarkFixtureStrip`, beside the activation strip), `GET /api/engine/status`,
  and a CRITICAL log. It is additive and informational ONLY — the systemd
  dead-man and the fleet checker read `healthy`, and a restart cannot switch
  a light back on while it certainly would darken the ones that work (the
  owner's own 2026-08-21 partial-activation trade). Threshold
  `FAULT_AFTER_S`=60 s over ≥3 reads at a 30 s sweep, so ≤90 s to name and
  no accusation on one noisy read. **An UNKNOWN reading never clears a
  named fault** — a lost `json/state` reply (json/info still answering) is
  listed as `unchecked` and leaves the suspicion and its clock untouched,
  and so is the reader itself raising; only a read that positively says
  lit clears one. The summary line counts only reads that positively said
  lit as "confirmed lit"; its "reading dark or not answering, not yet
  named" clause is built from the STANDING suspicions, not this sweep's
  reads, so a watched fixture stays in the sentence across a lost reply;
  and "not checkable" is said only of a device that cannot be asked at
  all (`uncheckable`), never of a lost reply or reader crash on a fixture
  we can ask (`unchecked this sweep`). The per-fault ages on the strip
  and the Status page are TWO clocks with two labels: "last confirmed
  dark" (`last_checked_age_s` = the last read that positively said dark
  or did not answer — an unknown read does not move it) beside "watch
  swept" (`last_sweep_age_s`), so a light dropping replies is visibly
  different from a stalled watch; never label both "last read". The four
  timing constants have their row in `docs/SPECTRA_TIMING_CONVENTIONS.md`'s
  master table, per that document's own rule. Stands down entirely
  (dropping every suspicion) while the stack is down, SPECTRA does not
  own, a preview/capture hold has the room, or the engine is dark.

**ROOT CAUSE, as far as an offline investigation can honestly go: nothing in
the SPECTRA write path distinguishes .236 from the WLEDs that survive.**
`WLEDDevice.flush` → `DDPDevice.flush` → `send_out` is one code path with no
per-device branch; packet shape is a pure function of `pixel_count`
(560 px = 2 DDP datagrams/frame, ~120/s and ~100 KB/s at the default 60 fps)
and his heavier fixtures send strictly MORE through the same code without
dropping. The fault tracks the STREAM (appears on activation, clears on
release), which is the signature of a controller saturating, not of a wrong
address or a malformed packet. **What DID change on SPECTRA's side is the
rate, and it changed for a good reason**: before the S3 process split her
render threads were frozen by spot-effects' 90 ms–5 s GIL bursts, and the
split plus `sys.setswitchinterval(0.001)` measurably restored them to ~57 fps
(see the S3 section above). A fixture that used to receive a stuttering,
starved stream now receives a steady one at its configured rate — his
observed ~54 fps. That is the fix working, not a defect; but it is the best
available answer to "why SPECTRA, why now", and it is what makes the
per-device rate the right correction rather than a workaround.
**The SPECTRA-side lever therefore already exists and needed no code**: `refresh_rate` is a per-device config field
(base `Device.CONFIG_SCHEMA`, default 60) editable on `/devices`, and
`Virtual.refresh_rate = min(device.max_refresh_rate ...)` — lowering it on
that one device halves its datagram rate. **Its trade, named**: that `min`
means the whole virtual slows, so on his copy-mapped `tv-mapper` it would
also slow both kitchen sconces (the sibling-capping problem open PR #58 is
about). No throttle was invented next to a knob that already works.

**FLAGGED, NOT BUILT: the unified detection.** This watch generalises
cleanly to the other carded blind-spot defects (`spectra-dark-fixture-
detection-unified`) — the read, the streamed-to precondition, the
persistence threshold and the surfacing are all defect-agnostic. That is a
shape decision for firstmate/the captain, not one to take in passing.

**ADJACENT FINDING, NOW FIXED (HOUS-372-18)**: `ownership_reconciler.
_foreign_wled_sources` used to read `wled.get_state()` and test
`wled_state.get("live")`, but WLED reports `live` under `json/info` ONLY
(`fx/VENDOR.md` #8), so that foreign-writer check was dead and could never
fire. It was left for its own card (ownership logic, and arming a dormant
CRITICAL over his live room is a decision); the Admiral decided it —
*"Repair it: it warns, and never changes a light"* — and it now reads
`json/info`, warns on this watch's own 60 s terms, and changes nothing. See
"Two-writers prevention build" below for the full account, including what
the repaired check still MISSES.

Spec: `tests/test_dark_fixture_watch.py` (real `fx.headless` render host,
real production `fx.utils.WLED` transport, a real HTTP fixture that can be
taken dark or off the network out of band; the founding test asserts every
OLD signal still reads healthy over his exact 2026-08-15 state before
asserting the watch names it, and a test proves the pre-fix rule names
nothing). Help: `dark-fixture-watch`.

## SPECTRA param orphan watchdog (the safety net under momentary releases)

`spectra/services/param_watchdog.py` (own supervised task in `spectra/app.py`'s
lifespan, his ask 2026-08-21 after an effect was left stuck running backwards:
"some kind of watchdog system to make sure that parameters are set correctly
like that"). Every 10s it compares each engine-tracked virtual's LIVE effect
config (read off the in-process host under the effect's own lock) against the
conductor's `VirtualState.param_baseline`, and restores any param away from
baseline with NOTHING holding it for 30s continuously — loudly (WARNING log
naming virtual/param/found/restored/age, `fire_history` bucket `"watchdog"`,
`engine.status()["param_watchdog"]`, an additive `param_watchdog` key on
`GET /spectra/api/liveness`, never part of `healthy`). Read its module
docstring before touching anything that moves a param outside the engine's
bookkeeping — three things to know: (1) **"nothing holding it" is three
structural holders** — a pending release (`ResponseEngine.pending_release_keys`),
a drift mechanism owning the param, a tween in flight on the live effect — and
**the permanent/momentary discriminator is `param_baseline` itself**: a
permanent kind's carry moves the baseline (`conductor.on_surge`), a momentary
kind never does, so the watchdog cannot fight an authored permanent flare by
construction. The restore target is `ResponseEngine.release_target` — a thin
wrapper over the SAME `_carried_value` `flush_releases` uses; never introduce a
second definition of "baseline" next to it (`flush_releases` additionally falls
back to an entry's spike-time `return_to` for a param with NO baseline at all —
a never-authored param — which the watchdog deliberately keeps no opinion on;
`_pending_releases` holds `PendingRelease` dataclass entries since
fm/reverse-flare-glide-and-stuck, owned per fire and armed at spike landing —
see the "reverse flare's ~2x dwell overrun" entry above for why). (2) **`background_brightness`/
`background_color` are out of scope by name** — the conductor's own colour-set
landings write them to the wire WITHOUT moving `param_baseline` (a pre-existing
bookkeeping gap, left alone), and Dark/Light mode own both keys too; `brightness`
is compared against baseline × any `brightness_multiplier` seen since the last
scene fire (the dimmer doesn't rewrite live brightness until the next write —
also pre-existing). If you add a NEW writer that moves a baselined param outside
the engine's carry (another fx_seam path, a new room mode), either move the
baseline with it or gate/exclude it here — otherwise the watchdog will, after
30s, correctly-by-its-own-lights undo it and log an orphan. (3) It stands down
entirely while the engine is dark, the live stack is down, or `preview_pause`/
`flare_preview_hold` is active. (4) **While another engine holds the lights**
(the ownership record names `engine`; `docs/agents/engine-port.md`, "The other
engine") the same sweep runs against that engine: the live config is its own
answer for its light groups (`RemoteEngine.group_settings`, read every second),
"a tween in flight" is a glide or blend this side sent that has not ended by
this side's clock (`RemoteEngine.in_flight`), and the restore goes out through
the port in the music show's turn and is logged the same way. It stands down
while the music show does not have the lights, until the music program is on
that engine, and when that engine's word is older than `REMOTE_READ_STALE_S`
(5 s); `tests/test_param_watchdog_remote.py`. A restore that doesn't take is retried at most 3
times then given up on at CRITICAL (named in status) until the next scene fire —
a "PARAM ORPHAN NOT TAKING" line means something keeps re-moving the param or the
schema rejects the write; find that, don't tune the watchdog. Module-global state
(no DI seam — `tests/conftest.py`'s autouse `_isolated_param_watchdog` resets
it); the `Deps` dataclass is the injection seam. Spec:
`tests/test_param_watchdog.py`; timing constants recorded in
`docs/SPECTRA_TIMING_CONVENTIONS.md`; `docs/SPECTRA_SPEC.md` §90.

## SPECTRA dynamic colour on songs with no authored trigger (2026-09-25)

His report: colour barely drifts on analysed-only songs. Three changes:

- **A same-scene re-fire keeps colour custody** (`DriftConductor.is_refire`/
  `refire_palette`, called from `scene_compiler.fire_scene`'s live branch):
  same scene id AND same colour set (`None` = the room's active set) keeps
  the journey's destination and wears the palette the room is SHOWING, not
  the set's unrotated hues. Mechanisms still re-baseline; a different scene
  or set clears the bearing as before. Trigger-driven picks never exclude
  the current scene, so this is common.
- **Every GENERATED `fire_scene` cue on a song with no authored trigger
  lands a colour moment** (`trigger_engine._fire_analysed_color` →
  `engine.fire_analysed_color_event` → `ResponseEngine.analysed_color_jump`)
  whether the scene fired, re-fired, was dwell-deferred or picked nothing.
  It runs AFTER the scene fire in the same `_fire` call and glides over the
  scene's own crossfade (`scene_transition_lead.crossfade_ms_for`), so its
  middle lands on the mark like the scene's. Precedence is in
  `analysed_color_jump`'s docstring (deferral > force colour > gradient kick
  > live rainbow > the existing `_color_jump`). The trigger-engine hook
  defaults to a NO-OP and is wired in `engine.py`, like `_intensity_event`.
  "Untriggered" is `TriggerEngine.song_untriggered()` (reuses `tick()`'s own
  read; `None` when unknown, which never counts as untriggered).
- **The trigger-timed colour journey REPLACES the untriggered-song gradient**
  (2026-09-26, the Admiral: "Shouldn't [the journey] have a destination
  based on when the next trigger is going to hit" / "yes, replace").
  `untriggered_gradient_enabled`/`_id` are RETIRED (dropped on load);
  `effective_gradient_id()` is now just the manual `active_gradient_id`.
  `color_journey.py`'s TRIGGER-TIMED section is the binding statement. The
  horizon is `TriggerEngine.next_colour_cue()` — exactly what `tick()`
  would fire (same effective mode + `_trigger_allowed`), narrowed to
  `fire_scene`/`select_color_set`, with the analysed plan's kept cues
  standing in before auto-generation (`analysed_flares.
  scene_change_moments`, the ONE list `GET /api/analysed-plan` also
  uses); `None` on a stale show clock (`POSITION_STALE_S`). The conductor
  paces to ARRIVE on it (`color_journey.timed_pace`, 2-720°/min), the last
  leg glides over exactly the time left, arrival commits the destination
  as `active_set_id` (so the cue's scene fire wears it) and holds until the
  cue passes; a fired cue calls `conductor.on_colour_cue` (wired in
  `engine.py`), which re-plans after `CUE_SETTLE_S`. The analysed colour
  jump AGREES with it (`conductor.cue_destination`): arrived → no jump,
  not arrived → it lands the walk's set. Spec:
  `tests/test_timed_colour_journey.py`.

Spec: `tests/test_dynamic_colour_untriggered.py` (includes his real Wonder
cue list), `scripts/check_drift.py`. Help: `journey-refire`,
`journey-destination`, `analysed-colour-jump`.

## SPECTRA two-dimensional drift gradient + Rainbow select

Owner ask 2026-08-20 (`data/two-dimensional-drift-gradient-and-rainb-imfg/
HIS-VERBATIM-WORDS.md`). Two independent features, one PR.

**The 2D drift gradient**: `spectra/models/gradient2d.py` (`GradientProfile`:
`top`/`bottom`, each the SAME "#rrggbb or linear-gradient(...)" string every
colour value in this app already uses — his ask "very similar to the
current gradient picker, just make it a square" is literal: each edge
reuses `ColorGradientPicker` verbatim, `GradientEditor2D.tsx` just stacks
two of them with a square bilinear preview between; `x_mode: "loop"|
"bounce"`, pure `sample()`/`advance_x()` — no spot-effects import, local
reimplementation of the stop-parsing grammar `spectra/services/
color_rotate.py` already established the precedent for). Stored/picked
exactly like a sequencer curve profile (`spectra/services/
gradient2d_store.py`, `storage/spectra/gradients2d.json`,
`GET/PUT /api/gradients2d`) — **not** via `CurveAttachmentEditor.tsx`: a
gradient has exactly ONE room-level attachment point
(`RoomControlState.active_gradient_id`), not a per-entry map, so the
one-off/shared-profile machinery that shape needs doesn't apply; editing is
a local draft with two explicit buttons, "Save" (overwrites its own id) and
"Save as new…" (forks a fresh id) — his literal "save as new or overwrite"
wording, not a detach/revert dance. UI: `DriftGradientBar.tsx`, mounted in
`RoomControlsBar.tsx`'s top-bar group-button row.

X is time, Y is intensity, vertices only at top (y=1) and bottom (y=0),
linear between — **along the hue wheel, never in RGB** (`gradient2d.
_lerp_hex`, mirrored by `lib/gradient2dSample.ts` for the square preview,
parity: `node scripts/check_gradient2d_hue_blend.mjs`): an RGB mix of two
distant hues lands near grey, and a Hue bulb renders grey as WHITE — his
2026-09-26 "blending through white" report. Explicitly **not** rotation (he pre-empted the
misreading himself). Wired into `drift_conductor.py`'s `tick()`: an active
gradient **replaces** the wheel-based colour journey for that leg (held
exactly like a live rainbow palette already holds it — a different colour
source has taken over), never runs alongside it. X advances a fixed
fraction of `RoomControlState.gradient_x_period_s` every leg, looping or
bouncing per the gradient's own `x_mode`; Y drifts toward a target
(`RoomControlState.gradient_y_slew_s` paces it) rather than snapping.
**The "ahead of arrival" problem, his proposal, adopted as-is** (asked to
propose, said "if this is a good starting place, just go with it"): the Y
target changes only on a trigger firing or an analysed song transition
firing, not continuously every leg — `DriftConductor.on_intensity_event()`
re-anchors the target to the live intensity at that moment;
`trigger_engine.py`'s `_fire()`/`_fire_transition()` call it via a
constructor injectable (`intensity_event`) whose **default is a safe
no-op**, deliberately NOT a lazy import of the production `engine.conductor`
singleton the way `fire_scene`/`fire_response` are — those are the subject
of every trigger_engine test and always explicitly stubbed; this one small
side call is easy to forget to stub, so its own default costs nothing when
forgotten. Production wiring is one explicit line in `services/engine.py`
(`trigger_engine._intensity_event = conductor.on_intensity_event`), the
same place that module already owns constructing the `conductor`/
`responses` singletons. Flares are UNCHANGED — a flare colour jump
(`scene_response.py`) still writes `state.gradient`/`background_color`
directly via `apply_color_set`'s instant jump; the next gradient leg's own
ABSOLUTE `(x, y)` sample (not a delta) simply overwrites it on its own
20s-leg schedule, the same way the wheel journey's rotation already gets
overwritten-then-resumed around a flare jump.

**Any new test/script that calls `DriftConductor.tick()`
must pass `room_controls=`/`gradient_profiles=` explicitly (or isolate
`scfg.ROOM_CONTROLS_FILE`/`GRADIENT2D_FILE` under its own temp
`SPECTRA_STORAGE`)** — `tick()` now reads `room_controls().active_gradient_id`
on every leg to decide the branch above, so an unstubbed default silently
touches real storage (`spectra/services/drift_conductor.py`'s own
`_default_room_controls`/`_default_gradient_profiles` lazy-import the real
stores, matching every other `_default_*` injectable in that file). Found
this while adding the feature: `test_spectra_engine.py`'s shared `_engine()`
helper had to gain `gradient_profiles=lambda: {}` +
`room_controls=lambda: rc.RoomControlState(...)` for exactly this reason —
copy that shape, don't rediscover the gap.

**Rainbow select**: `models/color_set.py` `ColorSetCard.is_rainbow`
(mirrored in `spectra/services/color_sets.py`'s read-only projection — the
usual "defined twice" trap) is **ENUMERATED, never inferred from name** —
his own instruction, since several of his other sets have colourful names
and are not rainbows. Exactly five cards are marked: Hype 1, Hype 2,
Hype 3, the Hype group, Black Hole Rainbow —
`scripts/mark_rainbow_color_sets.py` (dry-run default, `--apply`, raw-dict
patch + backup, matches `set_scene_colorset_preference.py`'s convention;
not run against live storage by this build). `RoomControlState.
rainbow_select_limit` (default 0.9, his words) — above it, automatic
colour-set selection is restricted to `is_rainbow=True` cards only; at or
below it, to `is_rainbow=False` ("single") cards only — a clean exclusive
partition (`spectra/services/rainbow_select.eligible()`), never both, never
neither. Wired into `scene_sequencer._default_eligible_sets` (and
`scene_sequencer.automatic_pool_cards`, which the drop colour change
reuses) — the SAME one automatic-selection choke point
`mode_availability`/`color_set_preferred` already reach, following that
established precedent. As of 2026-11-11 (owner report: rainbow sets kept
appearing on flares even at low Energy) `scene_response`'s flare
colour-jump pool (`_default_eligible_sets`) applies this gate too, at the
flare's own intensity — it still deliberately does NOT apply
`mode_availability`/`color_set_preferred`, out of that fix's scope.
`drift_conductor`'s destination pool remains the one pool with none of the
three gates (checked, not an oversight). A Group card is never itself a selector
candidate here (unchanged, pre-existing), so a Group's own `is_rainbow`
mark has no effect on this gate — it exists for completeness/authoring
symmetry only. UI: `RainbowToggle.tsx` on `ColorSetsPage.tsx`, next to
`ModeAvailabilityToggle`; the limit lives in `DriftGradientBar.tsx`'s panel.

Neither feature is deployed against his live room by this build — land and
verify only. Specs: `tests/test_gradient2d.py`,
`tests/test_drift_conductor_gradient.py`, `tests/test_rainbow_select.py`,
`tests/test_gradient_retarget_hook.py`, `tests/test_mark_rainbow_color_sets.py`.

**Every linear-gradient in this app is HORIZONTAL by convention (`90deg`),
and the angle carries NO engine meaning anywhere** — `spectra/models/
gradient2d.py::parse_stops` discards the head segment before the first
comma, `spectra/services/color_rotate.py` passes it through verbatim, and
the vendored `fx/color.py` parses it into an `angle` attribute no effect
reads (grep-confirmed). It decides only how a value PAINTS as CSS, which is
why a stray vertical angle showed up as his 2026-08-25 report: the 2D
gradient editor's edge strips (a wide 22px bar) painted across the bar
instead of along it. Cause, measured live against the real widget (not
inferred): react-gcolor-picker bakes its OWN angle into everything it emits
— its built-in quick-pick gradients carry 0/45/270/315deg, and a
solid→gradient conversion starts from its internal 180deg default — and
PR #171 hid the angle dial (`showGradientAngle={false}` gates only the
control's render, never the emit), removing the only way to correct one.
`ColorGradientPicker.normalizeGradientAngle` therefore CANONICALIZES to
90deg — rewriting a wrong or keyword direction, not merely supplying a
missing one — and is applied on emit AND on display (the swatch and the
widget both paint a re-angled copy), so a value stored vertical between
#171 and the fix paints correctly with no data migration. Proof, extracted
verbatim from the TSX so it can't drift: `scripts/
check_gradient_angle_canonicalization.mjs`. `web/src/components/
ColorGradientPicker.tsx` (the frozen SpotFX twin) deliberately does NOT
canonicalize — its angle dial is still visible, so a rewrite there would
silently overrule a control the user can see.

**A `ColorGradientPicker` nested inside a `TopBarGroupButton` panel closed
the WHOLE panel on TOUCH (not mouse) the instant he tapped anything inside
the nested picker — fixed 2026-08-20.** His report on `DriftGradientBar`
(top bar → "Gradient"): opening the panel and picking an existing gradient
worked (PR #152's New-draft-race fix, unrelated), but tapping the Solid/
Gradient tab or the hue/saturation area inside the Top/Bottom edge's
colour picker closed the entire Drift gradient panel out from under him.
Root cause, general to BOTH `ColorGradientPicker.tsx` copies (`spectra/
web/src/components/` and `web/src/components/`) and any future consumer
with the same shape: its popover is its OWN `createPortal(...,
document.body)`, a DOM **sibling** of the panel it was opened from, not a
descendant — an enclosing panel's own outside-click dismissal
(`TopBarGroupButton`'s `document.addEventListener('mousedown', ...)`
containment check) can't see the popover's subtree and reads every tap
inside it as an outside click. **Reproduced only under REAL touch
(`Input.dispatchTouchEvent`, letting Chrome synthesize the compat mouse
sequence) — a CDP mouse-only click (`Input.dispatchMouseEvent`/
Puppeteer's `page.click()`) on the identical element did NOT reproduce
it**, so a click-only eye-check of this class of bug can pass while the
real phone still fails; test dialog-closing reports with a raw
`Input.dispatchTouchEvent` tap (see git history for the throwaway CDP
script), not `page.click()`. Fixed at the source, not per-consumer:
`ColorGradientPicker`'s own popover div stops the `mousedown` from
bubbling past itself (`onMouseDown={(e) => e.stopPropagation()}`) — it
never reaches ANY ancestor's document-level listener, regardless of DOM
position, and the picker's own `onDocDown` already excluded clicks inside
its own `popoverRef` so nothing relied on the event still bubbling.
Fixed only in `spectra/web/`'s copy (his actual report); `web/`'s copy
has the identical `createPortal` + document-mousedown shape and is a
same-class latent risk for any future outside-click panel there, not
touched by this fix.

## SPECTRA Sonic token-usage record (review page)

`spectra/services/sonic_usage.py` — durable per-call token usage, his ask:
last query / this day / this week, on the Review page (not settings
console — that's where he asked). Captured at the runtime response itself
(`settings_agent.py`'s Anthropic SDK `response.usage`, summed across a
turn's tool rounds; `settings_agent_cli.py`'s `claude -p` final `result`
event's own `usage`/`modelUsage`/`total_cost_usd`) — never estimated; a
call the runtime doesn't report usage for records nothing, no fabricated
zero. **Day/week are FIXED periods anchored Monday 22:00 America/New_York
(stdlib `zoneinfo`, DST-aware), NOT rolling 24h/7d** — his own overruling
ask, because that boundary was aligned to his subscription's own quota
reset, so the figure read as "how much is left," not just "how much was
spent." (Since 2026-11-17 every call bills his API key instead, so the
anchor no longer lines up with a quota — the window is kept because it is
his stated preference and because re-bucketing history is a read-time
decision, not because of the quota. The `backend` field now means
transport, not billing: `docs/agents/sonic-and-colour.md`'s "WHO PAYS".) Bucketed at READ time against stored `wall_ms`
timestamps (`storage/spectra/sonic_usage.json`), never pre-assigned at
write time, so a future anchor correction re-buckets history correctly.
No DI seam (same class as `fire_history.py`) — `tests/conftest.py`'s
autouse `_isolated_sonic_usage` repoints `config.SONIC_USAGE_FILE`; a new
script reaching `record()`/`summary()` for real needs the same repoint.

**Since the lyrics plan's step 3, this is no longer only Sonic's record**:
`spectra/services/claude_text.py` (the one Claude call behind lyric reading
and colour-meaning drafting, see `docs/agents/testbed-and-drops.md`'s
"Sung labels and word matches" section) records every call here too, `session_id="lyric-reading"`/`"colour-
meanings"` — same account, same backend switch, so the Review page's
"how much of his allowance is gone" figures include those calls, not only
Sonic's.

## SPECTRA S3 light ownership + handover (BUILT AND PROVEN, GATED OFF)

**SPECTRA IS THE ONLY WORLD** (the Admiral, 2026-12-24: "we don't ever use the
old spotfx world or old ledfx, only spectra"). `fx/light_ownership.py`'s
`WORLDS` holds SPECTRA alone, the shipped default is now `released` (nobody
drives the room) and the `spot-effects` side of the handover — the code that
stopped and started the separate LedFX program — is gone. The ordering below
is unchanged and still enforced: it is what a take-back from `released`
runs, and the offline proofs exercise it by NAMING a second world
(`tests/conftest.py`'s `OTHER_WORLD`, `scripts/check_ownership.py`'s own).

Exactly one process owns the lights. The durable record is
`storage/spectra/ownership.json` via `fx/light_ownership.py` (shared library;
missing or unreadable file = `released`). Enforced in the write paths, not
convention: `spectra/services/fx_seam` refuses unless the record grants
SPECTRA the room (and refuses mid-handover, and while the live stack is
still starting); `fx/host.py` refuses non-dummy devices without a step-gated
ActivationGrant; the legacy `api/ledfx_client._request()` sheds every call
unconditionally — `_spot_effects_owns()` returns False by construction now,
so that write plane can never reach anything. Two-step handover
`spectra/services/handover.py` (READINESS GATE first — the order-8 fix: a
missing/empty/unusable fx-live config REFUSES with HTTP 412 before the record
moves or anything quiesces, naming the seeder; then quiesce → verify →
activate → commit; every failure lands single-owner), live stack `spectra/services/live_host.py`
(device layer + audio hub + frame-freshness tap). THE LIVENESS ENDPOINT
CONTRACT: `GET /spectra/api/liveness` (`spectra/api/ownership.py`) — never
delete or repoint without the Admiral's word. The handover API is inert until
`SPECTRA_HANDOVER_ARMED=1`; arming and running it is the owner's word —
procedure in `docs/SPECTRA_HANDOVER.md` (go-day seeder
`scripts/seed_spectra_fx_live.py`). **STANDING DESIGN, Admiral 2026-09-07:
that latch is kept ARMED PERMANENTLY** (already set on the deployed
`spectra.service`; no default changed) because River's take-back button —
the interactive handover TO spectra — is a first-class control, not a
one-off ceremony; there is no "disarm afterwards" step any more. The panic
RELEASE stays un-gated as before, and the self-taking night's
`SPECTRA_NIGHT_SELF_TAKE` is a SEPARATE, still-absent-by-default latch that
this decision does not touch — don't conflate the two. Full note:
`docs/SPECTRA_HANDOVER.md` § "STANDING DESIGN". Spec:
`.venv/bin/python scripts/check_ownership.py` + `tests/test_handover.py`.

### THE HANDOVER ROUTE NAMES ITS CALLER — and it names the CALLER, not itself

Two unannounced takes in two days (2026-09-09 18:10:31, 2026-09-10 19:59:45)
moved his room and the origin could only be INFERRED, because nothing on
`POST /spectra/api/ownership/handover` recorded who asked.
**`spectra/services/caller_identity.py`'s module docstring is the binding
statement.** Every call to that route now logs peer address:port, User-Agent
and — for a caller on this host — the pid, cwd and (redacted) command line of
the process that actually asked, at WARNING, BEFORE anything is decided, so a
REFUSED take is named too. Four things:

- **RESOLVE THE CLIENT END OF THE SOCKET, NEVER THE SERVER'S.** River built
  the same capture on her own endpoint and it printed the pid/cmdline of her
  own LISTENING process — it named herself every time and identified nobody.
  The two ends of one connection are mirrors, so `find_socket_inode` matches
  `local == the peer AND rem == the server` in `/proc/net/tcp{,6}`, then walks
  `/proc/<pid>/fd/*` for that inode. A lookup keyed on the other end is the
  defect; `tests/test_handover_caller_logging.py` asserts the discriminating
  pair (the resolved pid IS a known child's and IS NOT this process's own),
  and was verified RED against a re-introduced wrong-side lookup.
- **A CALLER THAT CANNOT BE RESOLVED IS SAID SO, NEVER GUESSED.** A remote
  peer has no pid here; printing a local one is River's failure inverted.
  Each unresolvable case gets its OWN sentence (remote / socket already
  closed / rewritten in between / no peer at all).
- **A BEST-EFFORT LOOKUP OFF THE LOOP MUST BE A *DAEMON* THREAD, not
  `asyncio.to_thread`** — measured, and it generalizes past this module:
  `to_thread` runs on the loop's default executor, whose threads are JOINED at
  loop shutdown, so a lookup abandoned at its budget still held the process
  (a deliberately wedged one held a test teardown 30 s after the route had
  already returned in 200 ms). On his box that is a wedged read sitting in
  front of a `spectra.service` restart — the thing a stuck room is recovered
  with. A daemon thread is joined by nobody.
- **NO SECRETS.** Headers come from an explicit allowlist (`SAFE_HEADERS`),
  never a loop over what arrived, so `Authorization` cannot leak by accident;
  and the cmdline is redacted PER ARGV ELEMENT (`redact_argv`) — a
  `-H 'Authorization: Bearer <token>'` is two words inside one argument, so
  the mask has to be greedy within it, and redacting the joined string ate the
  `-d` payload after it.

Observation only: it reads /proc and logs, changes no ownership behaviour and
writes nothing. The route function keeps a defaulted `request` parameter so it
stays callable as a plain coroutine (several tests drive it that way); an
in-process call has no peer and is logged as exactly that.

The `engine` owner state (`fx/light_ownership.ENGINE`, see
`docs/SPECTRA_HANDOVER.md`) has no activation grant and no write grant, so
most senders already refuse it. The ones that are not behind a grant must
ask: `fx/devices/hue.py` session starts, `ambient.room_available()`,
`night_window.close_for_run`, the driver retry shared by the activation
report and the house recheck (`activation_report._retry_driver_init`), and
`house_fixtures`, before each power post, and
`WLEDDevice.reconcile_address`, before it adopts a new address. A new
sender that does not go through `fx_seam` or a grant needs the same check.
A stand-down (`spectra/services/stand_down.py`) gets there by freezing the
output in the same step (`handover.yield_to_engine`): a frame reaches a light
only through `Device._emit_frame`, which hands over nothing while
`fx/device_output.halted()`, so a driver must send frames nowhere else. A
take clears it (`live_host.activate`). A new driver that writes on its own
`deactivate` must skip that write while halted, and must drop its transport
attribute (`_sock`, `_sacn`, `serial`) once closed, which is what the
stand-down report reads.

A third owner state, `released` (`fx/light_ownership.RELEASED`), is the
owner's panic handle — `spectra/services/release.py`, `POST
/spectra/api/ownership/release`, the SPECTRA UI's red button
(`RoomOwnershipBar.tsx`). Unlike the handover above it is NOT armed-gated
(going to no-writer is always safe; it is refused only mid-handover or while
the record names `engine`): one atomic step sheds both worlds'
write grants, then each device is told to let go explicitly rather than
left to time out — WLED gets the JSON API's `{"live": false}`
(`fx/utils.py WLED.release_realtime`, wired in `fx/devices/wled.py`; WLED's
own firmware then resumes its on-device show, unlike Hue below), Hue gets
BOTH a bridge-side dim-to-off fade over direct REST
(`spectra/services/release_fade.py`, run before the stream itself stops —
2026-08-14 fix: stopping the entertainment session alone left the bulb
holding SPECTRA's last streamed frame indefinitely, since Hue has no
on-device show to fall back to) and the entertainment session stop
(already explicit — `fx/devices/hue.py`), the external LedFX service's
active virtuals are deactivated over its API. The off write's own 2xx is
not trusted either (spectra-audit-2xx-proof, 2026-08-16, `docs/
SPECTRA_SPEC.md` §64): `release_fade.py` reads each light back after the
off write (one paced retry if still on) and returns any still-on light's
bridge name in `still_on` — his Hue bridge 2xx's a write whether or not
the physical bulb took it (D6), the same fact `ambient.py`'s own
`_hold_and_confirm` was built for, just never applied here until this
pass.
Cleanup runs on every press regardless of what the record said owned — a
rogue writer the record doesn't know about is tonight's-incident-shaped and
must still be addressed — see `spectra/services/release.py`'s module
docstring. (That night's rogue was the separate LedFX program, resurrected by
systemd's `Wants=` behind the record's back. The direct httpx client that
reached it, `spectra/services/ledfx_release.py`, went with the program.)
`release_room()` also verifies afterward (`_verify_released()`): SPECTRA's
stack via `live.active`, PLUS, since the §64 fix above, any `still_on` light
`release_fade.py`'s own read-back named. It returns a `ReleaseResult` (record/verified/problems) — the
record always lands `released`, but the API reports
`result="released-unverified"` (HTTP 207) with the specific `problems`
when a device (the live stack, or a Hue bulb by name) couldn't be confirmed
dark, instead of silently claiming success.
The way back is the SAME guarded handover, still armed- and readiness-gated
(`run_handover`'s `from_world=="released"` skips the vacuous quiesce step).
Spec: `tests/test_release.py` (+ `tests/test_release_fade.py` for the Hue
fade itself) + `check_ownership.py` §12. Live-fixture proof after a real
press (offline tests can't reach a bridge): `scripts/verify_release_fixtures.py`
— read-only, GET-only CLIP v2 + WLED `json/info`, no writes.

### The way back from `released` TOLERATES a partial activation (2026-08-21)

His ruling: "one unreachable device must not be able to keep his entire
room dark" — after six aborted take-backs in one night on one WLED whose
mDNS name would not resolve (and two sconces the morning before that
merely answered too slowly), each abort tearing down the twenty lights
that HAD come up. `handover.run_handover` step 2 now commits a PARTIAL
activation (stack up, ≥1 expected virtual driving, some devices/virtuals
unconfirmed) when `from_world` is `RELEASED` or `ENGINE` — aborting there lands on
darkness, not safety, and never saves the unreachable light. **Scope is
bounded and must stay bounded**: a handover FROM a running world keeps
its strict all-or-nothing rollback; a HARD failure from released (stack
never up, or not one expected virtual driving) still aborts. The policy
reads `SpectraSide.activation_outcome()` (structured — `ActivationOutcome.
partial`), mirrors `resume_own_room`'s 2026-08-13 tolerance, and the
skipped light is NAMED everywhere he looks via `spectra/services/
activation_report.py` (the take-back response `committed-partial`, `GET
/ownership` → `activation` → `RoomOwnershipBar`'s amber `ActivationStrip`
on every page, the Status page line, liveness `activation` — additive,
NEVER `healthy`, since the frame watchdog's dead-man must not restart-loop
the service over one dark fixture — and the record's own history note via
`light_ownership.commit(detail=)`). The report is a SNAPSHOT: its
`run_supervised()` rechecks still-dark lights every 30 s through the SAME
probe `device_gaps()` polls (`live_host.probe_device_live`), marks
recovery, and re-runs the vendored driver's own `async_initialize()`+
`activate()` for a never-resolved device — nothing in the render loop ever
re-resolves an inactive device, so without it a fixed light needs a whole
release+take-back cycle to collect one fixture. **The relocate/re-init half
of that recheck is held back while a night, capture run or camera/colour
preview holds the room** (HOUS-310-1 fix 2, same `show_output.
standdown_reason()` predicate `house_fixtures.recheck`'s own deferral
reads, so the two can never disagree) — the probe above still runs every
pass, only the write half waits for the hold to clear. Before diagnosing "the
take-back failed on device X": read `GET /spectra/api/ownership`'s
`activation` and the record's history — a 200 `committed-partial` is NOT a
failure. Proofs: `tests/test_take_back_partial.py` (real FxHost + real
WLED driver against a `.invalid` name through the real armed route — never
his data, never his network), `tests/test_activation_report.py`,
`scripts/check_ownership.py` §12b. Known environmental note: this worktree
carried his real `storage/device_categories.json` (gitignored), which makes
`tests/test_crystal_activation_verify.py`'s fixture rooms intersect to an
empty `expected_active_ids` — pre-existing, fails identically on pristine
master here; `test_take_back_partial.py` stubs `room_topology.
genuinely_driven_virtual_ids` for exactly that reason.

### THE RENDER-PLANE DEAD-MAN, and the 2026-12-25 watchdog kill

`spectra.service` is `Type=notify` with `WatchdogSec=90` (`deploy/
spectra.service`), fed by `spectra/services/frame_watchdog.py`: it sends
`WATCHDOG=1` ONLY while every ACTIVE virtual has flushed a frame recently
(`live_host.fresh()`), and **cessation is the actuation signal** — a stall
stops the pings and systemd restarts the service. On 2026-12-25 it killed
the live process at 21:48 EST after tripping three times in 82 minutes, and
the core dump of the killed process showed every render thread alive and
pacing in `time.sleep()`, the asyncio loop idle and no lock contention. The
render plane was running; the dead-man's own bookkeeping was wrong. Full
read-only diagnosis: `data/spectra-watchdog-1225/report.md`; the house's
Home Assistant record of the same three trips: HOUS-372-14. Five things
changed, and all five are the definition of this surface now.

**1. THE FRESHNESS MARK DID NOT SURVIVE A DEACTIVATION.** (Written up as
"AND THAT WAS THE SOURCE" when this landed; corrected below — HOUS-372-15
found a second, independently proven source, and neither is established as
the one that fired.) Nothing per-virtual ever cleared `FrameFreshness.marks`, so a
virtual that went down and came back carried a mark from its PREVIOUS
activation. `fresh()` read that as "stamped and then stopped" — fatally
stale, with no grace and no name — for the whole window between
`Virtual.activate()` setting `_active` True and the first new frame. That
window is not milliseconds: `activate()` marks the virtual active BEFORE
`activate_segments()` has brought a single device's driver up, and the
render thread starts after that. The house's record fits exactly: trip 1
came 6 s after the porch rail, both kitchen sconces and the crystal went
unavailable-and-back; trip 3 came 9 s after Bedtime switched the sconce
dimmer off; trip 2 had no HA-visible trigger at all, which SPECTRA's own
scene/colour writes (and `facade._verify_effect_took`'s re-activation
repair) explain. `FrameFreshness` now also listens to fx's own
`VIRTUAL_PAUSE` event: a deactivation DROPS the mark and a re-activation
stamps `freshness.activations[vid]`. The virtual is then "never stamped
since it came up", which is the one case the grace below exists for.

**2. "NEVER STAMPED" IS NO LONGER `inf`.** `ages.get(vid, float("inf"))`
gave a virtual with no stamp zero grace and no name.
`live_host.NEVER_STAMPED_GRACE_S` (10 s) is a bounded window, measured FROM
THE ACTIVATION fx reported (so sampling cannot re-arm it, and a virtual
that never draws still trips a fixed time after it came up), with a named
WARNING while it holds. **"Stamped and then stopped" keeps `STALE_AFTER_S`
(2.0 s) exactly** — that half is not softened, and neither limit was
raised: raising `WatchdogSec` or `STALE_AFTER_S` is the report's one
explicitly-not-recommended fix, because both hide the bookkeeping fault.

**3. THE TRIP NAMES WHAT IT SAW, AND THE RECORD SURVIVES THE KILL.** The old
CRITICAL line carried `evaluate()`'s generic sentence and nothing else — no
virtual id, no age, no count — which is why diagnosing this needed an 827 MB
core dump. `live_host.render_stall()` is now the one computation behind the
log, the endpoint and the record: per stale virtual its id, its age (or
`never_stamped`), how long it has been unstamped, and a REASON read off the
live virtual (`LiveLights.virtual_stall_reason` — no effect instance, a
deactivated effect under it, paused, render thread gone, or alive-but-not-
flushing). Every trip is also written to `fire_history`'s durable
`"watchdog"` bucket (the param orphan watchdog's own precedent), so the
next recurrence is a five-minute diagnosis off `GET /api/show-log`.

**4. ONE FRESHNESS PREDICATE, SHARED WITH THE ENDPOINT.** `GET /spectra/api/
liveness`'s `healthy` bit now reads `render_stall is None` — literally
`live.fresh()` — instead of its own re-derived `all(v["fresh"] ...)`, and
carries `render_stall` + `never_stamped_grace_s` as additive keys.
`virtuals[].fresh` stays STRICT and ungraced (it is the raw fact) and gains
`never_stamped` + a `reason`. **The one remaining difference between the two
predicates is deliberate and one-directional**, and `live_host.
liveness_stall_virtual_ids()` plus `activation_gaps()`'s own docstring are
where it is written down: the endpoint ALSO reports `activation_gaps`
(`expected_active_ids` — what the config wanted at activation time), which
a restart does not reliably fix and which must never restart-loop the
service. So the endpoint may be STRICTER than the dead-man, never laxer.
Note the report's §5.2 reads this the other way; master's `healthy` already
required every active virtual fresh, so the two agreed on the freshness
term before this change — what was missing is that the identity was neither
documented nor pinned, and the grace window is exactly the kind of edit
that would have broken it silently.

**5. HYSTERESIS, NOT A LONGER LEASH.** The predicate used to be sampled ONCE
every `TICK_S` (30 s) and a single stale sample withheld a ping, so a
two-second blip was one coin-flip from restarting his house at bedtime —
which is precisely what happened (two of the three trips cleared on the
very next tick; the liveness poll nine seconds before the kill answered
200). The plane is now sampled every `SAMPLE_S` (1 s) and pings are
withheld only after a CONTINUOUS `STALE_RUN_S` (6 s); one fresh sample
resets the run. **Real detection got FASTER, not slower**: worst case falls
from 30 s to 7 s, and `WatchdogSec` is untouched. The run requirement
applies to the render stall ALONE — an ownership fault (a live stack while
the record says `released`: a rogue writer) still stops the pings on the
first sample.

**THE LET-GO WINDOW.** A release (`release.release_room`) and a stand-down
(`stand_down.stand_down`) move the record first and take the stack down
last, so for those seconds the dead-man used to log CRITICAL and write a
`watchdog` trip record on every ordinary release. Each now runs its record
move and teardown inside `frame_watchdog.letting_go(owner)`: while it runs,
for at most `LETTING_GO_BUDGET_S` (30 s), a split-brain verdict AT THAT OWNER
logs one WARNING and keeps pinging, with no trip record. The rule itself is
untouched: `evaluate_detail` still answers split-brain, a dead-man already
tripped stays tripped, a window excuses no other owner, it ends with its
step, and a teardown still up past the budget trips exactly as before. A new
step that moves the record before it stops the stack needs the same window;
never widen one to cover work after the teardown. Tests:
`tests/test_render_dead_man.py` section 8.

**AND A SOURCE, CLOSED AT ITS SOURCE** (`fx/VENDOR.md` #113): `Virtual.
set_effect(None)` used to clear the active effect, attach the None, log
"Skipping activation" at WARNING and return — leaving an ACTIVE virtual
with NO rendering effect, permanently silent and fatal to the process a
minute later. `utils.py Registry.create()` answers None, with a warning and
no raise, for an effect type that is not registered, and three callers hand
its result straight in (`facade._effects_put`'s two branches, `spectra/
services/night_held_dark.py`'s `_black_out`/`_restore_effects`). It is now
refused at the top of the method: nothing changes and the virtual keeps
driving what it was driving. **Honest limit**: that is a PROVEN REACHABLE
source of exactly the fault shape, not proof of which one fired on
2026-12-25 — the journal holds no such write, and item 1's naming above is
what makes the next occurrence say so itself.

**WHAT THE DEACTIVATION FAULT DOES NOT EXPLAIN — AND WHAT THE SCONCES
ACTUALLY COST** (HOUS-372-14 and HOUS-372-15; a FOURTH trip at 23:18:20
landed in a process that started at 21:48 and never ran the 2026-12-25
rehearsal, so that rehearsal is not required either). Three of the four
trips follow a kitchen-sconce event by 1-6 s — the sconces going UNPOWERED
(trips 3 and 4) or UNAVAILABLE (trip 1) — and trip 2 follows nothing
visible at all. **Do not read this section as "the sconces are not
involved": they are, by a second mechanism, and that one is fixed.** What
remains true is only that neither sconce event reaches the stale-mark fault
of item 1, which `tests/test_render_dead_man.py`'s section 7 keeps standing
on a real `FxHost`:

- **Mains off** is `house_fixtures._push_withheld` -> `device_output.
  set_withheld` plus `house_energy`'s parking, and nothing else —
  `_transition(TARGET_UNPOWERED)` writes to no device at all ("the withheld
  set, pushed this pass, IS the act") and no path off it touches a
  virtual's `.active`. The virtual stays active, keeps flushing at the
  parked cadence (worst age ~0.5 s, which is what `fx/device_rate.py`'s
  `PARKED_FPS` floor is for) and fires no `VirtualPauseEvent`.
- **A fixture going unavailable** is the device driver going inactive (what
  `activation_report._retry_init`'s `device.activate()` reverses). A dead
  device stops one segment's packets, not the render loop: the external
  virtual spanning it keeps stamping at full rate.

**THE SECOND SOURCE, PROVEN AND FIXED (HOUS-372-15): A SILENT LIGHT FROZE
THE WHOLE EVENT LOOP.** `ownership_reconciler._foreign_wled_sources()` ran
every 30 s — the dead-man's own period — and awaited the WLED read (then
`get_state()`, now `get_info()` — HOUS-372-18) for each WLED IN TURN. That
call ends in `WLED._wled_request`, an `async def` that calls `requests.get`
directly, so it ran ON THE LOOP;
`fx/devices/wled.py::read_info`'s docstring had warned of exactly this
since the identity probe was written. A fixture that is unpowered or off
the network costs ~0.5 s to connect and up to ~0.5 s more to give up, and
the costs ADD. **A kitchen sconce going unpowered at bedtime is precisely
that silent light** — which is why three of four trips sit 1-6 s behind a
sconce event. Measured, offline, against real sockets that accept the
connection and never answer (`tests/test_wled_reads_off_loop.py`, House's
own figures reproduced): one silent light 0.5 s, five silent lights
**2.51 s with the loop running nothing at all** — no HTTP answer, no
WebSocket frame, no trigger tick, no timer — while every render thread kept
drawing. House measured the live shape of the same thing on 2026-12-25:
Spectra's answers ran at a 0.05 s median over 459 samples with three
outliers of 1.09/1.29/1.30 s about 31 s apart, and the Home Assistant mains
report that brackets trip 4 took 1.92 s, the slowest of 116 house calls
that evening. **The fix** is `spectra/services/wled_offloop.py`: every
`fx.utils.WLED` call under `spectra/` now runs the UNMODIFIED vendored
transport on a pool thread, as `live_host.read_emission` and
`house_fixtures` already did. Five callers were on the loop and all five
moved — the reconciler's pass (one hop for the whole pass),
`night_exit._read_wled`, `night_power`'s read AND its set (where a silent
light delayed a STOP during a night, with his switch waiting on the
`finally`), `night_held_dark.quiesce_in_scope_device_before_power_off`'s
`release_realtime`, and `fixture_brightness.read_one`, which is the
costliest of the family at `WLED_BRIGHTNESS_TIMEOUT_S` (3 s, `fx/VENDOR.md`
#34) per fixture. Still on the loop and deliberately out of scope:
the vendored driver's own activation and teardown reads (`fx/devices/
wled.py`'s `_contact`/`async_initialize`/`add_postamble`/
`_async_release_realtime`, `fx/devices/__init__.py`'s `get_config` and
`flush_sync_settings`) — activation is already a known slow path and
changing it means changing the vendored pipeline.

**THE HONEST LIMIT ON THAT SECOND SOURCE, measured rather than assumed.**
The freeze is real and its cost is real, but it is NOT established that it
is what tripped the dead-man. `frame_watchdog` and `GET /api/liveness` both
read `live.fresh()` ON THIS LOOP, and the render thread's
`VirtualUpdateEvent`s queue up in `loop._ready` during a hold
(`fx/events.py::Events.fire_event` dispatches with `call_soon_threadsafe`);
CPython drains that queue before the expired timer that resumes the
sampler, so **by the time anything on the loop looks, the marks read fresh
again**. The offline rig shows exactly that: 5 silent lights, 2.51 s held,
10 stale freshness reads taken by an OFF-LOOP observer at wall-clock time
and **zero** taken on the loop. House's own report hedges the same way ("a
live hold above 2 s" was not shown; the evening's were 1.3 s). So:
**the 2026-12-25 source is still not fully accounted for.** What IS proven
reachable as the fault SHAPE, and is closed by item 1, is the eviction: a
write that activates a device's OWN virtual deactivates every external
virtual on that device (`Device.add_segments_batch`, deviation #29) and the
reverse evicts it back, so `tv-mapper` — the one virtual spanning the TV
backlight and both sconces — goes down and comes back on an ordinary scene
or device write. The loop freeze is proven as a FREEZE and fixed as one; it
is not proven to be a source of that shape. Items 1-3 and 5 are what make
the next occurrence name itself rather than needing another core dump.

**WHAT THE HYSTERESIS COSTS A REAL STALL, stated precisely** (HOUS-372-15's
reading of PR 600, which the "sooner" above does not by itself say). The
ALARM comes sooner — worst-case detection falls from `TICK_S` (30 s) to
`SAMPLE_S + STALE_RUN_S` (7 s) — but the RESTART lands up to 6 s later,
because the stale run has to complete before a due ping is withheld. A real
stall now ends in a restart **69-98 s after it starts, against 63-92 s
before**, with `WatchdogSec=90` untouched in both — the authoritative
figures, pinned by `tests/test_render_dead_man.py::
test_the_restart_window_a_real_stall_now_falls_in`. HOUS-372-15's own
replay of master against PR 600 instead puts the shortest stall that can
end the process at about 30 s on master to about 66 s on PR 600 — a
blip-driven case under master's once-per-30-s sampling, a different
quantity from the continuous-stall window above and not pinned by any
test here — and that pair is still the whole point, since two of the four
trips cleared on the very next tick.

Proofs: `tests/test_render_dead_man.py` (the bookkeeping on a fake render
plane with an injected clock; the `set_effect` and silent-loop proofs on a
real headless `FxHost` over vendored dummy devices in a fresh interpreter)
and `tests/test_wled_reads_off_loop.py` (the loop freeze and its fix, over
real sockets that accept and never answer). Before diagnosing a watchdog
restart: read the CRITICAL line, then `GET /api/show-log`'s `watchdog`
bucket, then `GET /spectra/api/liveness`'s `render_stall` — all three now
name the virtual.

### A TAKE AND A RELEASE ARE SCOPED TO THE FIXTURES THEY ACTUALLY DRIVE

2026-09-07, the Admiral verbatim: "you turned off the bathroom light... be
more selective about which lights you turn off." A kitchen capture run took
the whole room — which on his config means ONE virtual, `hues`, spanning
BOTH Hue bridges and the two entertainment configurations behind them,
seventeen bulbs from the hallway to the bathroom — drove every one of them,
and switched every one of them off on the way out. **Neither half was a bug
in the release: the release let go of exactly what the take had taken. The
TAKE was the wrong size.** Two halves, and each is a fact rather than a
policy:

- **`spectra/services/take_scope.py` is the binding statement for how much
  of his house a take may bring up.** A device is activated by ONE thing —
  a virtual with segments on it activating (`Virtual.activate_segments`) —
  so the scope is computed as a set of DEVICES (a room → its carriers →
  the devices those carrier virtuals touch) and the virtual scope handed to
  the take is then *every config virtual whose segments touch only in-scope
  devices*. That makes "no out-of-scope fixture can be activated by this
  take" STRUCTURAL: there is no virtual left able to reach one. It reads
  the STORED `fx-live/config.json` plus the room map, because the scope has
  to be known before there is any host to ask. **Unresolvable widens to the
  whole room WITH A STATED REASON** (unknown room, no carriers, a carrier
  that is not a virtual): a wrongly-narrow take wastes a night, a
  wrongly-wide one is only today's behaviour. An EMPTY intersection is a
  hard refusal in `live_host.activate` — a take with nothing to bring up
  would pass the freshness gate vacuously.
  Threaded as `live_host.activate(scope=)` → `FxHost.start(only_active=)` →
  `Virtuals.create_from_config(only_active=)` (`fx/VENDOR.md` #36), and
  `handover.SpectraSide(scope=)`/`production_sides(scope=)` →
  `night_take.take_room(scope=)`, computed in `night_run.start` from the
  DECLARED queue. `None` everywhere else is byte-identical to before.
- **`release_fade.fade_and_release_hue` fades only Hue devices this stack
  ACTUALLY STREAMED TO** (`Device.ever_activated`, `fx/VENDOR.md` #35 —
  sticky, not "active right now", so a substitute stood down mid-run is
  still owed its let-go). The whole argument for the fade is that a Hue
  bulb holds SPECTRA's last streamed frame; a device never activated holds
  nothing of ours. **The panic release is UNCHANGED** — on a whole-room
  take-back every Hue device comes up, so every one is in scope. A Hue
  device left alone is REPORTED (`untouched`), never silently skipped.

**THE HONEST UNIT IS THE ENTERTAINMENT GROUP, NOT THE BULB, and it is
measured rather than argued** (`tests/test_scoped_take_release.py::
test_a_hue_group_is_indivisible_at_the_wire`): `HueDevice.flush` sends the
WHOLE channel set in one DTLS datagram, and `Device.update_pixels` scatters
every virtual's segments into one shared buffer, so streaming any part of a
group drives every bulb in it (the unwritten ones to black). Every bulb in
a streamed group is therefore holding a frame of ours and is owed the fade.
Splitting finer is a bridge-side grouping decision this code cannot invent.

**AMBIENT AND DARK/LIGHT STAY INSIDE THE TAKE TOO (2026-10-04).** Ambient
drives Hue over bridge REST, outside the render path, so the virtual scope
above never reached it: a take scoped to the Living Room held all seventeen
Hue bulbs because his stored Ambient was on, and it landed three seconds
BEFORE the commit (a bridge broadcast's reconcile saw a live stack).
`live.scope_device_ids()` is the scope as devices; `ambient._hue_devices`
filters by it, `ambient.room_available()` refuses while a handover is in
flight, and `dark_light` writes only in-scope virtuals. Spec:
`tests/test_ambient_take_scope.py`.

**AND A LATER WRITE STAYS INSIDE IT (2026-10-04, D4).** The scope at START
said nothing about what a later write may bring up: a scene fire wrote the
held-back house `hues` virtual and the facade's activate-on-write repair
(#29) brought it — and both Hue areas — up for four minutes.
`FxHost.virtual_in_scope` is now the write boundary (`fx/VENDOR.md` #42):
the facade refuses effect writes/activations outside it, `fx_seam` and the
engine's `FacadeExecutor` skip them, and the Light Show's targets list only
`scope_device_ids()`. A new writer that bypasses those two seams must ask
`facade.out_of_scope()` itself. Spec: `tests/test_scene_fire_scope.py`.

`night_exit`'s own `release_fade.read_hue_light_states` is deliberately NOT
scoped: it is READ-ONLY and its attribution (`outside_run`) is what makes
an out-of-scope lit bulb legible rather than blamed.

Proofs: `tests/test_scoped_take_release.py` (the whole night through the
real `night_run.start` → `take_room` → `run_handover` → a real
`fx.headless` host with the REAL `HueDevice` class, transport stubbed —
every frame that reaches a device and every REST call that reaches a
bridge, with an `unscoped` run of the identical night as the red control,
reproducing "his bathroom was switched off" by name) and
`tests/test_take_scope.py` (the rule, and every case it refuses to narrow).

### Two-writers prevention build (2026-08-13 incident: `Wants=ledfx.service`
in the unit resurrected a deliberately-quiesced LedFX on a routine
`systemctl restart spotfx` while SPECTRA owned — see
`/home/javi/fleet-spotfx/data/spectra-two-writers/report.md`)

`deploy/spotfx.service` names `ledfx.service` in neither `Wants=` nor
`After=` any more — the unit it ordered against is retired and nothing in
this repository starts or stops it (the Admiral, 2026-12-24; the unit file
itself is untouched on his machine). ONE continuous reconciler now —
`spectra/services/ownership_reconciler.py` — periodically asserts the
ANTI-state (never its own health) rather than trusting the ownership record
forever once proven true at handover time: while spectra owns, no FOREIGN
realtime source may hold her WLEDs, read via each device's own
`wled.get_info()` `live`/`lip`. **Its pass runs on a worker thread**
(`spectra/services/wled_offloop.py`, HOUS-372-15) — one hop for the whole
pass, because on the loop it froze this process for seconds whenever a
fixture was unpowered; see "THE SECOND SOURCE" under the render-plane
dead-man above. Its companion predicate (`ledfx.service` must be inactive)
and the second reconciler (`services/spectra_liveness_reconciler.py`, which
ran only while spot-effects owned) are gone with the program.

**WHAT IT CATCHES, AND WHAT IT STILL MISSES — the correction HOUS-372-18
asked for.** This file, `data/legacy-cleanup/report.md` and
`tests/test_ownership_reconciler.py` all used to say the WLED probe
"catches any rogue process painting a strip". **That was wrong.** It is an
ADDRESS check: it catches a second writer on ANOTHER MACHINE, and it does
NOT catch a second program on SPECTRA's own computer, which sends from this
same host — the fixture reports this host's address in `lip` and the read
is indistinguishable from SPECTRA's own stream. The 2026-08-13 incident's
own second writer was exactly that (a separate LedFX on this machine), so
**the check would not have caught that night**. Catching a same-host writer
needs a different instrument (who holds the output socket, or who is
running); nothing in this repository attempts one. Pinned as a test rather
than left as prose:
`test_a_second_program_on_this_host_is_still_missed`.

**REPAIRED, HOUS-372-18 (2026-12-26)** — the Admiral's choice on House's
card, verbatim: *"Repair it: it warns, and never changes a light"*.
`live`/`lip` are now read off `json/info`, where WLED actually reports them
(`fx/VENDOR.md` #8), so the check is no longer dormant; the read is still
off the loop. Four more properties, each with its own test:
  * **SIX READS A PASS** (`READS_PER_PASS`, round-robin, `READ_SPACING_S`
    between rounds, all on the one worker hop). With two programs sending,
    `lip` follows whichever packet arrived last, so one read — or a whole
    pass of them — can show this host while somebody else is painting too;
    a pass counts a foreign address if ANY of its reads shows one. **Three
    was not enough** (HOUS-372-19): House drove this engine on a fake clock
    for 36 simulated hours against two unsynchronised streams and at 30/25
    packets a second a warning was up only 52% of the time; six reads plus
    the clearing rule below made it 100%. A fixture that fails a round is
    dropped from the rest of that pass — a silent light costs a full
    timeout each time it is asked and cannot be painting anything anyway,
    and that drop is what keeps the pass bounded. **What a pass costs**:
    5 x `READ_SPACING_S` = 2.0 s of deliberate waiting plus the reads, so
    about 3 s of worker-thread wall time every 30 s for his five lights
    (House measured a three-read pass over the real five at 1.3 s, 0.8 s of
    it spacing). `wled_offloop.run`'s budget is the hung-call guard above
    that, never the figure that decides whether a fixture answered.
  * **THREE PASSES TO NAME IT, THREE CLEAN ONES TO DROP IT** —
    `WARN_AFTER_S` 60 s across at least `MIN_BAD_PASSES` 3 consecutive
    passes to NAME one (the dark-light watch's own pair and its own
    reasoning, which also absorbs HyperHDR still sending for a moment after
    a lend ends), and `CLEAR_AFTER_CLEAN_PASSES` 3 passes IN A ROW that
    read the fixture and found only this host to DROP one. **The asymmetry
    is the point** (HOUS-372-19): clearing on a single clean pass made a
    named warning vanish on a chance read and then need three more passes
    to come back — up only 67% of the time at 30/30 packets a second, with
    a first warning as late as 156 s. HyperHDR's tail after a lend still
    never warns, since it does not survive three passes with a finding. An
    UNREADABLE fixture clears nothing and advances no clean run; a pass
    that stood down, or a lend arriving, drops the claim at once with its
    own line. **The PASS COUNTS are published, not a second-precise
    ceiling** (HOUS-372-20): `run_supervised` sleeps `TICK_S` AFTER each
    pass, so passes land `TICK_S` plus the pass's own cost apart — House
    measured a six-read pass over his five WLEDs at 3.0 s, making three
    passes about 99 s, not 90, so publishing 90 as a worst case was
    publishing a number the engine does not keep. The payload now carries
    `name_within_passes`/`clear_within_passes` (exact and enforced,
    pinned by `test_the_pass_counts_the_surfaces_state_are_the_ones_it_
    enforces`), `pass_sleep_s`, the measured `last_pass.took_s`, and a
    hedged phrase for the page and the help topic to quote. **A
    VANISHED device clears the same way, not as a clean run**: a review
    round on this same PR caught that a device gone entirely from
    `live.host.devices` (a reconfiguration, `/rooms`, any activation that
    rebuilds the registry without it), or one whose WLED controller has
    detached, lands in none of `found`/`unchecked`/`skipped` — so it was
    accumulating clean passes it was never actually asked for, a false
    all-clear. `ReconcileResult.enumerated` now carries every id the pass
    could even consider, and `_record_pass` drops any standing suspect
    outside it at once, mirroring `dark_fixture_watch.py`'s own "a fixture
    we have stopped streaming to is no longer a claim we make".
    `test_a_vanished_device_drops_its_warning_at_once` and
    `test_a_detached_wled_controller_drops_its_warning_at_once` pin it.
  * **A NEW EPISODE AFTER A GAP, MEASURED FROM THE LAST READ** — a fixture
    that has not been READ AT ALL (clean or found) for longer than
    `EPISODE_GAP_S` (5 minutes, about nine real passes) starts a fresh
    episode: a fresh minute to ripen and a `seen_for_s` that measures this
    episode only. Without it a light found once, unpowered for eight hours
    and found again read "seen for 28860 s" — a claim about hours nobody
    could read it (House, HOUS-372-19). The stale episode ends with its own
    line when it was already named, worded as an **episode ENDED** rather
    than a second writer **GONE**, since nothing there says the other
    program left; `episodes` counts them. **The clock is
    `Suspicion.last_read_wall`, never `last_bad_wall`** (HOUS-372-20): at
    the original 3-pass-interval bar measured from the last FINDING, two
    CLEAN passes at a real 33 s a pass plus the next finding added up to a
    99 s "gap", ended an episode the clean-pass rule had just deliberately
    held, and logged "it went unread for 99s" about a light read clean
    twice. A clean pass is a read and stamps that clock; an unread pass
    leaves it alone. `test_two_clean_passes_at_the_real_cadence_do_not_end_
    the_episode` and its `_two_unread_passes_` twin drive the module's
    `clock` seam at 33 s a pass, which is why a test could finally see it:
    3 × 30 is 90 and 3 × 33 is 99, so every earlier test stepping an exact
    `TICK_S` was blind to a rule that breaks at 99.
  * **A LENT OR BORROWED FIXTURE IS NOT CLAIMED ABOUT** — every fixture
    `house_fixtures.lend_reasons()` names (the TV strip handed to
    Hyperion/HyperHDR, or any explicit `lent_to`) plus the strip
    `house_voice.borrowed_device()` is borrowing back is skipped, not even
    read. The SAME strip painted from another address while it is NOT lent
    IS named — that is HyperHDR drawing over SPECTRA's stream.
  * **IT NEVER CHANGES A LIGHT.** The `SPECTRA_RECONCILER_ESCALATE=1` knob
    that armed a sustained-violation drop to `released` is **removed, not
    defaulted off** — releasing the room is itself a change to every light
    in it. Nothing here POSTs to a fixture, calls `release_room`, touches
    the handover or reaches the house seam, and the warning is additive on
    `GET /spectra/api/ownership` → `second_writers` and
    `GET /spectra/api/liveness` → `second_writers` but **never part of
    `healthy`**, so it can never restart SPECTRA. Surfaced where he looks:
    the `/status` page's "Lights painted from another address" line (help
    topic `second-writer-warning`), beside a CRITICAL log line when named
    and a WARNING when it clears.

`spectra/services/handover.py`'s `run_handover`
re-verifies `from_side.verify_quiesced()` immediately before `commit()`
(closes the verify→commit resurrect gap). The companion hardening of the
legacy LedFX-restart watchdog — a genuinely dead probe plus a named veto
checked immediately before spawning `systemctl` — is moot: that watchdog is
gone, and so is `tests/test_ledfx_watchdog_veto.py`. Spec:
`tests/test_ownership_reconciler.py`, `tests/test_handover.py`.

The crystal lazy-activation class (a handover/resume brought up only SOME
config-declared virtuals and still reported success — a mapper-chain
virtual excluded from the old "every ACTIVE virtual" freshness check is
invisible to it, vacuously healthy): `spectra/services/live_host.py`'s
`LiveLights.activation_gaps()`/`wait_fully_active()`/`device_gaps()`
compare the fx-live config's declared-active virtuals (whatever a scene
fire or the seeded baseline persisted) against runtime reality — per-virtual
frame freshness AND, for WLED-backed virtuals, the device's own `live` flag,
never assumed from the host's in-memory state alone. A fresh handover
(`SpectraSide.verify_active()`) rolls back on ANY gap — there's a known-good
from-world to fall back to. `resume_own_room` (process restart while
already owner, no from-world to fall back to) instead reports every gap
loudly (CRITICAL + the liveness endpoint's `activation_gaps` field) and
leaves every other device driving — one failing device must never strand
the rest. Spec: `tests/test_crystal_activation_verify.py`.

The fresh-handover path's naming gap (SpectraSide.verify_active() used to
return a bare bool — a refused take-back couldn't say which light):
`live_host.describe_gaps()` builds a named detail from `activation_gaps()`/
`device_gaps()`, `verify_active()` logs it CRITICAL and stashes it on
`verification_detail()`, and `run_handover` folds that into the
`HandoverFailed` message the `/ownership/handover` API's `error` field
returns verbatim — read by `spectra/web/src/api/client.ts`'s `errorDetail()`
(which must check BOTH `detail` — FastAPI's default HTTPException shape —
and `error` — this route's own JSONResponse shape — or a named refusal is
silently dropped before it reaches the toast). `resume_own_room`'s own
naming (above) is untouched; both callers now name every gap, by design,
in the paths built for each.

`expected_active_ids` (what the gate above validates against) used to be
EVERY virtual fx-live/config.json declares active — that config is seeded
VERBATIM from the old LedFX world and inherits its dynamic tricks (mask/
foreground/background layer virtuals, gap-dummy placeholders, a full-span
duplicate of a mapper virtual, legacy contextual rooms SPECTRA's own scene
engine never addresses), so the gate could refuse forever on layers never
supposed to rise. `spectra/services/room_topology.py`'s
`genuinely_driven_virtual_ids()` — the SAME ground truth
`scene_compiler.compile_scene()` itself resolves real fires against
(`fx.device_model`'s imported category topology ∪ stored scenes' literal
`target_kind="virtual"` targets) — is intersected into `expected_active_ids`
at every activation; an ABSENT ground truth (no categories imported, no
scenes) falls back to the raw declared set rather than vacuously passing.
`scripts/check_spectra_expected_active.py` is the evidence-printing,
dry-run-by-default correction script (the `seed_spectra_fx_live.py`
pattern) for the PERSISTED config — diagnostic/belt-and-braces, since the
runtime intersection above is the actual fix. Spec:
`tests/test_spectra_activation_truth.py`.

