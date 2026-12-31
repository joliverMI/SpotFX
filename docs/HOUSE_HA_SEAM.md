# House lighting ↔ Home Assistant: the seam (phase 2)

The final wire shapes for River's side of the standard-lighting plan
(`/home/javi/fleet-spotfx/data/standard-lighting-plan/report.md` §5, River's
asks R1–R17). Phase 1 shipped `POST/PUT/GET /house/mode`; this document is
everything phase 2 adds. **Nothing here should go live in Home Assistant
until DJ confirms the matching Spectra build is deployed.**

**Base URL:** `http://203.0.113.145:8010/spectra/api` (a placeholder address:
use the one Spectra's computer has on the house network) — Spectra's own port
(R11), so a SpotFX restart never cuts Home Assistant off. Every route is open
(no token), JSON in and out, and answers within milliseconds: none of them
waits on a fixture.

## The one rule

Every report is **recorded** whatever the room is doing (a TV Music report
while the room is released is still true later) and **acted on only while a
house mode drives the room**: a mode is set, Spectra holds the room, and
nothing (a preview, a camera run, a night run) has it on standby. Each
response says which: `"acting": false` plus a `note`/`reason` when it was
only recorded. With no modes in the library everything is inert.

**Phase 4 added the CUTOVER SWITCH** (`"enabled"` in the settings below,
OFF as shipped): while it is off nothing is acted on even with a mode set,
so the seeded modes change nothing in the room until River's cutover is
done and house lighting is switched on (the House tab's power button, or
`PUT /house/settings {"enabled": true}`). Everything is still recorded and
mapped, and `GET /house/mode` names the mode HA's word maps to.

## Home Assistant's lighting words (phase 4)

Every value `input_select.lighting_mode` can take reaches a mode:

| HA sends | Spectra mode |
|---|---|
| `Daytime` | Standard |
| `Party` | Standard (there is no Party mode; HA's own crystal script treats Party as Daytime) |
| `Evening` | Evening |
| `Dim` | Dim |
| `Bedtime` | Night light |
| `Travel` | Away |
| `Away` | Away |
| media `playing` | TV (by name) |
| media `paused` | TV paused (by name) |
| media `idle` | recorded, but never selects a mode — not "paused" (fixed 2026-10-17) |

`unknown` / `unavailable` (while HA restarts) are deliberately unmapped: an
unmapped word keeps the current mode, so a restart never flips the house to
Standard in the middle of the night.

## Calls

| Call | Body | Answer | Replaces (R#) |
|---|---|---|---|
| `GET /house/heartbeat` | — | `{"state", "lighting_ok", "house_enabled", "mode", "clock_mode", "ha_value", "phase", "media", "tv_music", "tv_power", "media_lighting", "tv_strip", "tv_strip_borrowed_by_voice", "voice", "voice_borrow", "withheld", "owner", "uptime_s", "at_ms"}` | R17's fallback read |
| `PUT /house/mode` *(phase 1)* | `{"ha_mode": "<lighting_mode>", "source": "ha"}` | `status`: applied / unchanged / held_manual / unmapped | R1 |
| `PUT /house/tv-music` | `{"on": true \| false}` | `status`: recorded / unchanged; `tv_strip` | R6 |
| `PUT` / `POST /house/tv-power` *(2026-12-03, fm/tv-off-spectra-owns)* | `{"state": "<media_player.lg_webos_tv_oled83c4pua_3 state>", "source": "ha"}` | `status`: recorded / unchanged / unrecognized; `tv_power`; `tv_strip` | — |
| `PUT /house/media` | `{"source": "roku" \| "switch" \| "bluray" \| …, "state": "playing" \| "paused" \| "idle" \| "stopped"}` | `status`: applied / recorded / unchanged; `note` when no mode answers | R7 |
| `GET` / `POST /house/media-lighting` *(2026-11-30)* | `{"on": true \| false, "source": "ha"}` | `status`: applied / recorded / unchanged; `media_lighting`: `{"on", "reported", "since_ms", "source"}` | R18 |
| `PUT /house/fixture/{id}` | `{"state": "on" \| "off"}`, `{"color": "#rrggbb" \| null}` and/or `{"lent_to": "hyperion" \| null}` | `status`: recorded / unchanged; `override`, `color`, `color_showing`, `color_hidden_by`, `applied`, `acting` | R6, R9, HOUS-413-1 |
| `GET /house/fixtures` | — | every override, the held colour and whether it is showing, what was applied, rechecks | — |
| `POST /house/voice` | `{"state": "listening" \| "processing" \| "responding" \| "handed_off" \| "idle"}` | `status`: painted / cleared / skipped / unchanged / released | R8 |
| `POST /house/recheck` | `{"fixtures": ["sconce-kitchen-left", "sconce-kitchen-right"]}` | `status`: rechecking / deferred *(HOUS-310-1)* / skipped / nothing_to_recheck | R16 |
| `PUT /house/mains` *(phase 3)* | `{"fixtures": ["sconce-kitchen-left", "sconce-kitchen-right"], "on": false \| true}` | `status`: recorded / unchanged; `mains_off`; with `on: true` also the recheck's answer | R16 |
| `GET` / `PUT /house/settings` | partial settings object | the settings | — |

`PUT` and `POST` are the same call on every route above that lists `PUT`
(fixture, tv-music, media). A bad request is a 4xx naming the field: an
unknown fixture is 404, an invalid state 422.

### Heartbeat states (R17)

| `state` | meaning | `lighting_ok` |
|---|---|---|
| `driving` | a mode drives the room — leave every Spectra fixture alone | true |
| `standby` | a preview / camera run / night run holds the room for now | true |
| `idle` | Spectra holds the room but no mode drives it: none is set, or house lighting is switched off (`house_enabled: false`) | false |
| `on_paper` | Spectra holds the room with its engine not live (a quiet take) | false |
| `down` | the record says Spectra owns, but its light stack is not up | false |
| `released` | nobody drives the room | false |
| `not_owner` | the new engine holds the lights, or a handover is in flight | false |

Suggested fallback (River's review, with its hysteresis): apply the old
time-of-day scenes when the heartbeat is unreachable, or `lighting_ok` is
false with `state` in `down` / `released` / `not_owner`, for 2 minutes AND
the WLEDs report `live: false`. Re-assert the mode (R1) when it comes back.

### TV strip (R6)

- `tv-music` OFF lends the TV strip (`settings.tv_strips`, default
  `["tv-backlight"]`) to Hyperion: Spectra sends it **nothing** (not even
  black) and posts `{"live": false}` once. The sconces on the same effect keep
  going. A media source ACTIVE (`state` playing / paused — not `idle`,
  which is reported but inert) lends it too.
- **The lend applies whenever Spectra holds the room, whether or not a mode
  drives it** (fixed 2026-11-12, fm/tv-lend-no-mode): with no mode set,
  every other fixture stays inert as before, but the TV strip is still
  withheld and told `{"live": false}` — Hyperion's own frames must never be
  dropped by Spectra's stream just because house lighting has no mode.
- **Spectra never writes the TV strip's power or brightness** (2026-11-12,
  fm/tv-handback-no-off — the Admiral via River: "the hand-back must be
  live:false only - never on:false or bri on tv-backlight when handing back
  to HyperHDR (HA owns the strip power/master brightness)"). Lent, the only
  write is `{"live": false}`; not lent, Spectra just streams to it. No
  mode's off list, fixture override (`PUT /house/fixture/tv-backlight
  {"state": ...}` is recorded but never acted on), mode power-on,
  post-release hand-back or night run ever sends it `{"on": ...}` or `bri`.
  SUPERSEDED: the 2026-10-05 rule that switched a mode-off strip off unless
  Hyperion was confirmed streaming — straight after a lend Hyperion is not
  streaming yet, so it powered the strip off under a playing Roku. HA owns
  switching the strip off when nothing should light it.
- It comes back when TV Music is ON **and** no media source is on: the
  stream simply resumes — no power write.
- Recommended HA order: TV Music ON → call `tv-music {"on": true}`; TV Music
  OFF → call it with `false`. The data-line switch is physical either way;
  the call is what stops Spectra streaming to a strip nobody sees.
- **One exception** (2026-11-15, fm/spectra-voice-indicators): a lent TV
  strip in `settings.voice_fixtures` can be borrowed by the voice overlay
  instead of left to Hyperion/HyperHDR — see Voice (R8) below.

### TV power fact (2026-12-03, fm/tv-off-spectra-owns)

The night of 2026-12-02/03 the TV strip sat showing HyperHDR's no-signal
pattern for hours: the LG TV and media centre were off since 03:12 EST, and
`switch.tv_music_lighting` was manually switched off at 03:17, so the lend
rules above handed the strip to HyperHDR even though HyperHDR had no real
HDMI signal to paint — only its own no-signal grabber output.

- `PUT`/`POST /house/tv-power` reports `media_player.lg_webos_tv_oled83c4pua_3`'s
  own HA state (the **raw string**, e.g. `"on"`, `"playing"`, `"off"`,
  `"unavailable"`, `"standby"` — not a bool). Spectra normalises it:
  `on`/`playing`/`paused`/`idle`/`buffering` → TV on; `off`/`unavailable`/
  `standby` → TV off; anything else is recorded (`status: "unrecognized"`)
  but never flips the stored fact.
- **While the TV reads off, the TV-Music-off and media-active lend reasons
  above do NOT lend the TV strip** — Spectra keeps streaming it. An
  explicit `lent_to` override (`PUT /house/fixture/tv-backlight {"lent_to":
  "hyperion"}`) is unaffected either way. While the TV reads on, the lend
  rules above apply exactly as written.
- Never reported (`tv_power: null`) is today's behaviour, unchanged — so
  shipping this endpoint changes nothing in his room until Home Assistant
  starts posting to it.
- **Post on every state change of `media_player.lg_webos_tv_oled83c4pua_3`,
  plus once at HA start** (the same "also pull/post at startup" shape as
  R18's media-lighting flag, so a state that changed while Spectra was down
  is not lost). Read it back from `tv_power` on `GET /house/mode`,
  `GET /house/heartbeat`, and `GET /house/fixtures`.

### Media / TV mode (R7)

- `playing` selects the mode answering to `"TV (<source>)"`, else `"TV"`.
  `paused` selects the one answering to `"TV paused (<source>)"`, else
  `"TV paused"`. `idle` is recorded (`media.state`) but is NOT active and
  never selects a mode — a Roku at its home screen is not "paused" (fixed
  2026-10-17, previously `idle` wrongly behaved like `paused` and could
  not be cleared by re-picking a mode, only by HA sending `stopped`).
  `stopped` returns to the clock's mode.
- It is an overlay: the clock's word (R1) keeps being recorded underneath, so
  a clock change during a film shows when the film ends.
- A media word no mode answers to changes nothing about the mode (the strip
  is still lent). With no clock mode set, media never switches the house on.
- Switch and Blu-ray need new HA triggers (River's media-lights list); the
  call shape is the same for every source.

### Media lighting — the arming flag (R18, 2026-11-30)

His ask, routed through River: one button on his media dashboard
(`input_boolean.media_lighting`) that arms every automatic lighting change
media and music make. HA POSTs it on every change and at its own start,
with a 5 s timeout, and carries on if the call fails.

- **Never reported reads as ON**, so shipping the endpoint changed nothing.
  The flag is kept in `house_state.json` and survives a restart.
- **ON is exactly the behaviour that predates the flag**: the TV / TV paused
  modes overlay, and each mode's own `music` / `music_hue` policy applies.
- **OFF disarms two things.** `media_mode()` answers None, so a playing or
  paused source never overlays a TV mode — the clock's mode stays and every
  fixture keeps its clock look; and `effective_music()` / `effective_music_hue()`
  answer `"ignore"` / `"hold"` for EVERY mode, so music on Serenity reads
  like silence to the house (no hand-in, no scene changes, no flares, Hue
  held at the mode's look). No mode's stored data is ever written.
- **THE TV STRIP IS NOT ARMED BY IT.** `house_fixtures.lend_reasons` reads
  `media_active()` and `tv_music` directly, so Hyperion still gets the strip
  for the Roku, the Switch or the Blu-ray whenever `tv_music` is false or a
  source is on, flag or no flag.
- **A flip lands at once.** OFF leaves the TV mode or the music takeover and
  glides back to the clock mode over `house.MEDIA_LIGHTING_OFF_GLIDE_S` (5 s,
  his own number). ON enters the TV mode, or hands the room to the show, on
  the very next tick if media or music is live then.
- The flag appears in `GET /house/media-lighting`, in `/house/mode` (and the
  `lighting` key of `/api/engine/status`) as
  `media_lighting: {"on", "reported", "since_ms", "source"}`, and in
  `/house/heartbeat` as a plain `media_lighting` boolean. `status.music`
  reports the EFFECTIVE `policy`/`hue` plus the mode's authored
  `mode_policy`/`mode_hue`.
- Party mode's precedence is untouched: HA stops sending media reports while
  Party is on, so the flag never meets it.
- **SPECTRA PULLS THE FLAG BACK AT STARTUP** (2026-11-30, after the deploy).
  HA POSTs it only on change and at her own start, so a report sent while
  SPECTRA is DOWN is lost — it was, at this deploy: HA had said OFF before
  the endpoint existed and SPECTRA came up on the default, ON.
  `house.pull_media_lighting()` reads it back with one outbound
  `GET {SPECTRA_HA_URL}/api/states/input_boolean.media_lighting` (the
  `ha_client` seam, the only direction SPECTRA calls OUT) and adopts `"on"` /
  `"off"`, persisted as a POST is with `source: "ha-pull"`. HA wins over the
  persisted value; a later POST still wins over the pull. Unconfigured, HA
  down, a non-2xx, the entity missing or any other `state` word leaves the
  stored flag alone and logs once. `run_media_lighting_pull_supervised()`
  (SPECTRA's `spectra-media-lighting-pull` task) asks again every 60 s ONLY
  while HA was unreachable, which is the "on reconnect" behaviour.
- The one DATA change it needed — Evening's `music_hue` `hold` -> `room` —
  is `scripts/migrate_media_lighting_modes.py`, run once at deploy (dry run
  by default, backs the file up, idempotent, `--modes` defaults to Evening
  alone). It changes ONE field on ONE mode and never touches `music`:
  Standard and Dim already let the music take the room. The code half ships
  without touching his modes.

### Buttons (R9)

- `PUT /house/fixture/crystal {"state": "off"}` → no stream, `{"live":
  false}`, then `{"on": false}` (confirmed by read-back). `"on"` → `{"on":
  true}` (power only — see Brightness below) first, then the stream. `"state": null` hands the fixture
  back to the mode.
- Only a WLED can be switched off here; a Hue area answers 422 (its look is
  the mode's `hue` setting). A single bulb (Kitchen Infuse) is not
  addressable here yet — named, not built.
- Fixture ids: `crystal`, `tv-backlight`, `porch-rail`, `dining-table`,
  `sconce-kitchen-left`, `sconce-kitchen-right`, `hue-lights`, `dining-hues`
  (a fixture's name, e.g. `"Porch Rail"`, works too).

### Held colour (HOUS-413-1)

One optional `color` on the same fixture override. A `#rrggbb` string,
case-insensitive on the wire and stored lowercase — the same spelling the
voice colours use. **No brightness field and no list of colours**: a steady
look in Spectra is one colour per fixture, and brightness is Home
Assistant's (below). Only a WLED carries one; a Hue area answers 422 (its
colour is the mode's Hue look).

```
PUT /house/fixture/dining-table
{"state": "on", "color": "#ffb070"}   colour, power left to the mode
{"color": "#ffb070"}                  colour alone is fine too
{"color": null}                       drop the colour, keep any power
{"state": null}                       drop the whole override, as today
```

A bad value is a **422 naming the field and changes nothing** — including a
colour the fixture is already holding. A field left out is left alone;
`null` is not "left out". The one exception is the hand-back above: a bare
`{"state": null}` drops the WHOLE override, so a colour (and a lend) left
out of that body goes with the power rather than standing on alone. A field
named in the same body still wins — `{"state": null, "color": "#ffb070"}`
releases the power and keeps the colour, and `{"color": null}` on its own
never touches the power.

**It is part of the mode's own resting look, not a layer above it**
(`show_output.set_base`'s `"steady"` state, from `house.build_plan()`).
Everything else follows from that and needs no policy of its own:

- **It can never light anything.** A held colour is only ever seen on a
  fixture the current mode already leaves streamed and powered — a mode's
  own `off` wins inside the same dict, and `plan.power_off` still switches
  that fixture off. It cannot turn a fixture on.
- **A light show wins while it runs, and the colour comes back after.** The
  music hand-in takes the whole resting look off the room, held colour
  included; the hand-out re-derives it over the mode's
  `music_return_glide_s`. The Light Show proper and the voice overlay both
  sit above the base, so a Steady / Dark / Freeze step or a voice colour
  wins the fixture and letting go fades back into the held colour.
- **A night never loses it and a held colour never defeats a night.** A
  night is a `standby` for this layer (#598): no writes, the base left
  installed, the colour not dropped. The redarken's scoped suspension
  passes the raw engine frame — the night's own black — straight through
  for the fixtures it measures.

**Spectra drops it itself when the effective mode changes.** Do not rely on
Home Assistant's `null` for a colour: the failure mode of a missed null is
an amber dining table standing against every mode for days, and nobody
pressing a panel has reason to think a second call is owed. The colour is
stored with the mode stamp it was set under (`override.color_mode`) and is
dropped the moment that stamp changes:

- **drops it**: a clock mode change, his own manual pick, Away, and a TV /
  TV paused overlay starting or ending (the Admiral, 2026-12-27: "Yes, your
  default" — one named constant, `house.HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY`);
- **keeps it**: a Spectra restart, a mode edit, a season coming on or off, a
  resume after standby, and the music hand-out — all of which re-enter the
  same mode.

Only the colour is dropped: a power or lend override on the same record
stands. Sending the `null` from Home Assistant as well is still welcome, as
a second belt. The colour and its stamp persist in `house_state.json`, so a
restart keeps them; a build from before this change reads the record and
ignores both fields.

#### The read-back, per fixture in `GET /house/fixtures`

So a panel can never show a colour that is not on the strip:

| field | meaning |
|---|---|
| `color` | the held colour (`"#rrggbb"`) or `null` |
| `color_showing` | `true` only when that colour is actually on the fixture right now: the base is carrying it AND nothing above it (a Light Show hold, the voice) and nothing below it (no stream at all) is keeping it off |
| `color_hidden_by` | why it is not, or `null` |

`color_hidden_by`'s whole vocabulary, in the order it is asked:

| value | meaning |
|---|---|
| `not_acting` | no mode drives the room (none set, house lighting switched off, or the room is not Spectra's) |
| `night` | a night run / preview / camera run holds this fixture; its raw frames pass straight through |
| `lent` | lent to another controller (the TV strip to Hyperion) |
| `mains_off` | Home Assistant reports its mains off |
| `switched_off` | switched off — no stream at all |
| `powering_on` | being switched back on; the stream has not resumed |
| `withheld` | not streamed, for another reason |
| `music_show` | music has the room; the hand-out will bring the colour back |
| `light_show` | a Light Show hold (Steady / Dark / Freeze) has it |
| `voice` | Serenity's voice colour is on it right now |
| `mode_off` | the current mode's own look has it dark |
| `not_applied_yet` | recorded, but the house layer has not entered since |
| `unknown` | the room's state could not be read |

`override.color_mode` is the mode stamp above; a panel needs it for nothing
and may ignore it.

**Deploy condition.** Ship this only onto a build that also carries SpotFX
#598 (the night-standby gate order). On a build without it, a night's
redarken makes the gate answer `refused`, which lifts the whole house look —
a held colour included — for the length of the night.

### Brightness is Home Assistant's (2026-10-12)

The Admiral's ruling (data/wled-bri-audit/report.md): **Spectra never writes
a WLED's master brightness** (`json/state` `bri`, nor a segment's, nor
`live.maxbri` / Force max brightness, which stays off). HA — or the WLED's
own web page — owns it, and it scales Spectra's stream: what shows is the
mode's `level` (pixel brightness) x the WLED's `bri`. This replaces R4's
"HA removes its WLED brightness writes" for **brightness** (HA's per-mode /
time-of-day WLED brightness goes back in HA); R4's **preset/effect** half
still stands — HA must not fire WLED presets or effects while Spectra
streams.

- Every power write is exactly `{"on": true}` or `{"on": false}` (plus a
  `{"live": false}` before an off), including every retry, so a WLED comes
  back at its own last brightness. The one WLED transport refuses any body
  carrying `bri` or `maxbri` (`fx/utils.py`, VENDOR #78).
- **Power follows the mode, never re-asserted (D2a).** Spectra switches a
  WLED's power only when the effective house mode changes (a TV source
  starting counts), a lend ends, an override is posted, or the mains come
  back. There is no periodic drift check: an HA "off" stands until the next
  mode change. A Spectra restart under the same mode writes nothing.
- Every WLED row's mode `level` / `music_level` was set to 100% at ship
  (`scripts/migrate_house_wled_levels_full.py`, D3a), so HA carries the
  brightness until the two are tuned together.
- Capture / calibration runs never raise a dim fixture (D1a): they warn
  ("raise it to 100% in Home Assistant") and measure as is; a night run
  records the same request for the morning read. If HA should raise the
  run's WLEDs for a night, do it on the `window_open` ping and restore on
  `window_close`.
- `own_brightness` / `owned_brightness` are retired: a `PUT
  /house/settings` naming either is refused (422) by name.

### Voice (R8)

- `POST /house/voice` paints the crystal and both sconces
  (`settings.voice_fixtures`) in HA's own colours — listening `#0000ff`,
  processing `#26a269`, responding `#613583`, all at 100% — and `idle` fades
  back over 1 s to what each fixture should show now.
- **`handed_off` (2026-12-13, the Admiral — in place of River's spoken
  "Passing along to River")**: a fixed solid red (`#ff0000`, 100%; never one
  of the editable `voice_looks` colours above) on the same fixtures, the
  same skip rules and the same borrowed-TV-strip path. **Send no end call**
  — Spectra times it: the red starts to let go 1 s after this call and
  fades out over 0.3 s on its own. While it is showing, `processing`/
  `responding`/`idle` are ignored outright (no repaint, no shortened hold,
  no replay once it lets go); `listening` cuts in at once (a real new
  utterance), and a second `handed_off` restarts the second.
- **Never waits**: the route does no I/O. Call it with a short timeout
  (e.g. 2 s) and `continue_on_error`; a missed call is a missed colour.
- Skipped per fixture when the Light Show holds it, it is lent or off, or the
  room is on standby; skipped entirely with no mode. A colour nobody cleared
  lets go after 120 s (`handed_off`'s own 1 s hold above is separate and
  much sooner).
- **The one exception to "lent is skipped"** (2026-11-15,
  fm/spectra-voice-indicators, voice-tuning-plan §7/§9.3 2.2): a TV strip
  lent to Hyperion/HyperHDR — never one lent to an explicit scene/override —
  is borrowed back for the voice colour instead, if it is one of
  `settings.voice_fixtures`. It paints at 60% while a media source is active
  (`house.media_active()`), else at the state's own level, and is capped at
  its own 20 s (`VOICE_BORROW_MAX_S`, independent of the 120 s cap above) —
  a stuck borrow lets go of the strip long before a stuck overlay on the
  other fixtures would expire. Release (idle, the cap, or the mode stopping)
  sends the one `{"live": false}` through the ordinary TV-strip lend path
  above — never a second hand-back call, never a Hyperion/HyperHDR restart.
  `GET /house/heartbeat`'s `tv_strip_borrowed_by_voice` (the borrowed
  device id or null) and `voice_borrow` (`{"device", "since_ms", "cap_s",
  "level"}` or null) report it in progress.

### Sconce mains (R16)

After HA switches `light.dimmer_kitchen_sconce` ON, call
`POST /house/recheck {"fixtures": ["sconce-kitchen-left",
"sconce-kitchen-right"]}`. Spectra re-finds them by hardware identity (a mains
cycle can change the DHCP address), re-inits a driver that never resolved,
and re-applies the mode's power (never a brightness) the moment they answer — looking
for up to 45 s. It returns at once; progress is in `GET /house/fixtures`
`rechecks`.

**`status: "deferred"` (HOUS-310-1 fix 2, 2026-12).** While a night, a
capture run or a camera/colour preview holds the room, the relocate and
driver re-init above are deferred rather than started — a second writer
reaching for the same fixture a run is actively driving would fight its
own choreography. The mains fact is still recorded regardless (and still
clears a mains-off report); only the search is held back. Spectra retries
the hold on its own, every few seconds, and runs the real recheck the
instant it clears — nothing further to call. The reply carries `reason`
(why it is holding, in the same words the house's own standby state
uses) and `deferred` (every fixture currently queued, this one included).
Fire-and-forget either way: nothing in this seam has HA branch on the
reply body for `/recheck` or `/mains` — see "The one rule" above for the
`acting`/`note` shape it does read.

### Sconce mains OFF (phase 3, energy)

When HA switches `light.dimmer_kitchen_sconce` OFF, call
`PUT /house/mains {"fixtures": ["sconce-kitchen-left", "sconce-kitchen-right"],
"on": false}`. While a mode drives the room Spectra then sends them nothing
and stops searching for them (no 30 s re-checks, no network sweeps — a
fixture with no power cannot answer). When the mains go back ON, either call
`PUT /house/mains {... "on": true}` or keep the existing `POST /house/recheck`
— both clear the report and re-find the sconces at once. If an ON is ever
missed, Spectra knocks once every 10 minutes on the address each sconce last
had and picks it up when it answers. Spectra never switches the mains.
Recommended: send the mains state on every change of the dimmer, and at HA
start.

### Releases hand power back (phase 3)

Before its first power write to a WLED, Spectra records whether it was on;
when the room is RELEASED it writes `{"on": <before>}` back — only where
Spectra's own last switch left it different — and checks it, so a fixture
that was off before Spectra took the room is off after, even one River's
restore does not capture (the dining-table under-glow). No brightness is
ever handed back (Spectra never changed it). A restart keeps the picture and
hands nothing back.

### Restarts

While a mode drives the room a Spectra restart keeps a WLED's last picture
(it is told to hold the frame, not let go to its own preset) but a Hue
bulb's entertainment session IS stopped and restarted (HOUS-319-1 round 4,
reverted from an attempt in HOUS-319-3 to hold it too, which broke the
NEXT activation's DTLS handshake on a bridge not told the old session had
ended — a worse regression than the brief gap this causes). Separately
held (frozen) Hue areas stay held either way. The realtime timeout is 50 s
on the crystal and the porch rail only, and 2.5 s on the TV strip, the dining
table, the holiday strip and both kitchen sconces;
`scripts/set_wled_realtime_timeout.py --apply` raises the sconces' to 50 s (an
operator step on the fixtures, not run by Spectra).

### Night run — the quiet redarken (HOUS-319-1)

A night that runs on a room Spectra already holds the ordinary way now
measures with the engine quietly darkened, never released, and hands the
room back live driving whatever house mode is current when the night ends
— as of round 4 (option 3, "engine stand-down"), WITHOUT ever tearing the
live stack down: only the night's own in-scope fixtures go black (an
in-memory effect swap on the same running stack), and no other fixture's
stream, power or look changes at all for the night. `GET
/api/night-run/would-start` carries a preflight field, `will_redarken_room`,
and the night record carries a `redarken` block (darkened/restored, both
timestamped). Home Assistant does not need to read either — they exist for
a person reading the preflight or the record, same as the existing
`will_take_room`/`take` fields.

### Night run — River's window_close answer

A `202` answer to River's `window_close` ping is now recorded on the night
record as `sent` (she accepted the close and runs it on her side), with a
detail sentence that no longer claims his bedtime baseline or away
automations may still be held. Any other non-`200` answer still records as
`failed` with that same sentence. Home Assistant does not read this field
either.

## Settings (`GET/PUT /house/settings`)

```json
{"enabled": false,
 "hue_excluded_lights": [],
 "tv_strips": ["tv-backlight"],
 "voice_fixtures": ["crystal", "sconce-kitchen-left", "sconce-kitchen-right"],
 "voice_looks": {"listening": {"color": "#0000ff", "level": 100},
                 "processing": {"color": "#26a269", "level": 100},
                 "responding": {"color": "#613583", "level": 100}}}
```

`voice_looks` holds only these three — `handed_off`'s red is a fixed look,
never a key here. An unknown key is refused outright, deliberately: that is
what keeps `house_modes.json` loadable by code from before `handed_off`
existed, if his room is ever rolled back to it.

A partial `PUT` keeps everything it does not name (one voice state's colour
can be changed alone). `enabled` is the cutover switch; `hue_excluded_lights`
names the Hue bulbs a mode never writes — empty by default, since every bulb
in his Spectra home is an ordinary house-mode bulb; it is the mechanism for
a future bulb he genuinely wants left to Home Assistant, never a standing
exclusion. A `PUT` that changes either applies at once and answers with
the `lighting` status too.
