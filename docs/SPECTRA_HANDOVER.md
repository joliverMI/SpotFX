# SPECTRA light handover — operator procedure

> **SPECTRA IS THE ONLY WORLD** (the Admiral, 2026-12-24: *"let's clean up:
> we don't ever use the old spotfx world or old ledfx, only spectra."*) The
> second world this record used to arbitrate against — spot-effects driving
> the separate LedFX program — is retired, and so is the code that could
> have started, stopped or handed the room back to it. **The go-day switch
> and the rollback-to-spot-effects below are history, not procedure**: they
> are kept, clearly marked, because the ordering they describe is the
> machinery that still runs, and because the record's own history on his
> machine refers to them. The live procedures are the take-back and the
> panic release.

SPECTRA takes the room only on the product owner's explicit word. Nothing
here runs on its own: the handover API refuses until the process is
deliberately armed.

The binding rule (Admiral's architecture decision): exactly one process owns
the lights — never two writers, by construction. The durable record is
`storage/spectra/ownership.json`; its settled states are now **`spectra`**,
**`released`** (the panic handle), **`engine`** and the transient
**`handing-over`**, and a missing or unreadable record means the shipped
default: **`released`** — nobody drives the room until something takes it.

`engine` means an engine outside Disco Lights holds the lights. The record's
`switch` counter goes up with each change of engine. While it names `engine`,
Disco Lights starts nothing on a light and sends no take or release message, the
release handle and the Spectra service's room verbs are refused, and the only
way back is come-back (below), whose body carries the current counter `N`.
The handover route refuses every take while the record names `engine` and
names come-back in its answer. `N` is the `switch` field of
`GET /spectra/api/ownership` (0 before the engine first changes). A stack
already running when the record changes keeps streaming until it is stopped, and only for a short time:
`frame_watchdog` reads `engine` with a live stack as split-brain and withholds
its pings at once, so within `WatchdogSec` (90 s) systemd kills and restarts
Spectra, which then stays dark. A stand-down's own teardown is excused for at
most 30 seconds (`frame_watchdog.letting_go`, which a release uses too): it
logs a WARNING instead of tripping, and a stack still up past that trips as
above. A stand-down has to finish inside that time; the same rule is the
backstop when it fails. Deleting the record leaves
`released`, from which an ordinary take works again.

## Stand-down and come-back

The switch between engines uses two calls. Each carries the switch's counter,
and a counter older than the record's is refused.

Both calls need the switch's shared secret as
`Authorization: Bearer <token>`. Disco Lights reads it from
`SPECTRA_SWITCH_TOKEN` in its own environment at each call, compares it in
constant time and never logs what was presented. Without the right token, or
while the variable is unset, both calls answer 401 and change nothing. The
release handle (`POST /spectra/api/ownership/release`) needs no token: it is
the panic handle.

`POST /spectra/api/ownership/stand-down` with `{"switch": N}` records `engine`
at `N` in the same step as it stops handing frames to any light, so a light
held off or dimmed stays as it was. It then stops the drawing stack without
telling a strip to let go and without fading a Hue bulb: a strip keeps its
last picture for its own realtime timeout, and each Hue session is stopped, so
the bulbs keep the last colour they were sent. The realtime timeout is a WLED
setting: 50 seconds on the crystal and the porch rail only, and 2.5 seconds on
the TV strip, the dining table, the holiday strip and both kitchen sconces.
Nothing is sent to River. The answer's `report` is read from the running
objects and the Hue bridges:
`drawing_stack_down`, `senders_closed` and `no_hue_session_open`, with what is
still open named. All three true answers 200; anything else answers 207 with
the record still naming `engine`, and the same call asks again. It is refused
(409) for an old counter, during a handover and while a stack is still coming
up, and (403) on a process that is not armed, which could not take the lights
back.

`POST /spectra/api/ownership/come-back` with
`{"switch": N, "other_side_stopped": true}` is refused unless the record names
`engine` at exactly `N`. It runs the ordinary take, so the readiness gate, the
message before a take and `wait` behave as they do on the handover route. It
has no clock check of its own: the night rule is applied by whatever calls it,
as it is for the take.

Come-back also reads every configured Hue area's status before the take.
While an area is still streaming it answers 409
`refused-other-engine-writing`, naming it, and the record stays `engine`. A
bridge that does not answer is not counted. With `"wait": false` that refusal is
only logged.

No strip can refuse come-back: one holding its last picture reads live whoever
sent it, so waiting for that to lapse would leave the lights dark. For strips
the proof is the other engine's own report that its senders are closed. Just
before the take, come-back reads each configured WLED's `json/info` once and
puts it in its answer as `strips`: `live`, `lm`, `lip` and `fps` (WLED's
`leds.fps`) per strip, or `"answered": false` with the error. A strip that is
live with frames arriving `looks_written`: Disco Lights sends nothing while
the record names `engine`, so someone else is. `strip_warning` and one WARNING
log line name every such strip, a lent one with its lend, and the take goes
ahead. A strip at 0 fps proves nothing: a strip held on one colour gets no
frames while it is driven. A refusal from the take carries `strips` and
`strip_warning` too, beside its own `detail` or `result`, such as a 409 for an
old counter or for a stand-down begun meanwhile. A refusal before the read (no
token, `other_side_stopped` not true, or a record that does not name `engine`)
has no readings to carry.

The house layer keeps each strip's power from before the take, and the powers it
applied, aside while the record names `engine`. They come back into use when the
record leaves `engine`, unless it has lost its switch counter, so a strip that was off before the
take is off again after a round trip and the next release.

## Rolling back

The record carries a `format` number beside `switch` once a switch has happened.
This code reads a record with a newer number as `engine`, which drives nothing.

**Do not roll Disco Lights back to a version without the `engine` owner while
the record names `engine`.** Such a version reads the record as `released` and
takes the lights on the next request, with no counter, while the other engine is
still writing them. Come back first, then roll back.

## A night window left open

If the switch to `engine` lands while a night run has River's window open, the
close is held back, because it would move lights the other engine holds. The
marker `night_window.json` in Disco Lights' storage says a window is open, and
leaving `engine` sends nothing by itself. To close it:

1. Come back, so that the record no longer names `engine`.
2. When the room may change, restart Disco Lights. Its cold start sends the close
   and removes the marker. The next night run's exit does the same.

Until then River holds the away automations, and her own morning routine is what
restores the house. That morning restore does not yet know the `engine` owner
and stands aside only while the record names `spectra`, so until SPEC-58 teaches
it, a window still open when it runs means River restores the house over lights
the other engine holds. Deleting the marker tells nobody and leaves her window
open.

## STANDING DESIGN (Admiral, 2026-09-07): the latch stays ARMED

`SPECTRA_HANDOVER_ARMED=1` is kept set **permanently** on `spectra.service`.
It is already set in the deployed unit; nothing below re-arms anything and no
default in the code changed. This section records the INTENT, so the latch is
never read as a temporary go-day arm that somebody should tidy away
afterwards.

Why: River's take-back button — the interactive handover **to** SPECTRA
(`POST /spectra/api/ownership/handover` with `{"to": "spectra"}`, the way back
from `released`) — is a **first-class control he presses whenever he wants the
room back**, not a one-off switchover ceremony. A latch that has to be worded
and restarted first would make that button fail at exactly the moment it is
wanted. This is the operator's deliberate standing posture; disarming is now a
decision he takes, not a step the procedure owes.

What this does NOT change:

- **The panic RELEASE stays un-gated, exactly as before.**
  `POST /spectra/api/ownership/release` was never behind this latch (see
  "Panic release" above and `spectra/services/release.py`) — going to
  no-writer is always safe. It is refused while the record names `engine`.
- **The readiness gate, the staged switch and the rollback are untouched.**
  Armed only means the route is reachable; every refusal below (412 readiness,
  409 in-flight, 502 failed-and-landed-single-owner) is unchanged.
- **The self-taking night is a SEPARATE, INDEPENDENT latch and is UNCHANGED.**
  `SPECTRA_NIGHT_SELF_TAKE` (`spectra/config.py::night_self_take`,
  `spectra/services/night_take.py`) is a different env var read by a different
  function and is **absent by default**; this decision says nothing about it
  and does not arm it. Do not conflate the two — an unattended night taking a
  released room by itself is a different act from a human pressing a button,
  and each keeps its own consent.

The go-day procedure below is kept verbatim as the record of what arming does
and how the switch runs; its "disarm afterwards" line is superseded by this
section.

## Addresses

Since the S3 process split, SPECTRA runs as her own process
(`spectra.service`, port 8010 — `docs/SPECTRA_PROCESS_SPLIT.md`). Every
port-8000 address below still works verbatim through the spot-effects
reverse proxy; the same paths on port 8010 reach the SPECTRA process
directly and are preferred for the fleet checker (they do not share the
spot-effects event loop's stalls).

| What | Address |
|---|---|
| Ownership record (inspect) | `GET http://<host>:8000/spectra/api/ownership` |
| **Liveness (THE binding contract)** | `GET http://<host>:8000/spectra/api/liveness` (direct: `:8010`, same path) |
| Handover (armed only) | `POST http://<host>:8000/spectra/api/ownership/handover` |
| Orphan recovery | `POST http://<host>:8000/spectra/api/ownership/recover` |
| The record as the legacy app reads it | `GET http://<host>:8000/api/debug/ledfx-health` (`light_ownership` field — that app's write plane is inert now, but it still reports the record it reads) |
| **Panic release (NOT armed-gated)** | `POST http://<host>:8000/spectra/api/ownership/release` |

The liveness endpoint serves per-virtual frame-flush freshness from the real
render/write path (HTTP 200 healthy / 503 not), computed inside the SPECTRA
process. **Never delete or repoint it without the Admiral's word** (the
contract in `data/spectra-design-decisions.md`).

While a capture run holds the room, the carrier it took off the air to light a
fixture's own strip is left out of `activation_gaps`, and `mapping_hold` names
it (`off_air`) beside the strips standing in (`stand_ins`). A stand-in that
stops rendering, any other gap or stale virtual, or a run that lets the hold
lapse past its grace still answers 503.

## Panic release — the emergency exit, no arming required

Unlike the handover below, `POST /spectra/api/ownership/release` is NOT
gated by `SPECTRA_HANDOVER_ARMED` and needs no body — one call (the bare
POST, or holding the small release icon at the end of the SPECTRA UI's
room-controls bar — see helpContent.ts topic `panic-release` for that
control's own hold-to-confirm behaviour) and whichever world owned the room
lets go: the ownership record moves to `released`
first (every write gate sheds immediately), then each device is told to let
go explicitly — WLED gets the JSON API's `{"live": false}`, Hue's
entertainment session is stopped. Home Assistant then has ordinary
direct control of every device. Idempotent (press it again, nothing errors);
refuses (409) if a handover happens to be mid-flight at that exact instant
(wait a beat and press again), or while the record names `engine`.

The way back is the SAME guarded handover as below (`{"to": "spectra"}`),
still armed- and readiness-gated — released is just another `from_world` to
it, with nothing to quiesce. See `fx/light_ownership.py` (the `RELEASED`
state) and `spectra/services/release.py` for the implementation; per-device
RELEASED semantics are documented in `spectra/web/src/help/helpContent.ts`
(topic `panic-release`).

**The way back TOLERATES a partial activation (owner ruling 2026-08-21:
"one unreachable device must not be able to keep his entire room dark").**
Before this, the take-back aborted the whole room — tearing down every
light that HAD come up — the instant any one device could not be confirmed
driving, and landed "back" at released, which is darkness, not safety; he
hit it six times in one night on one WLED whose mDNS name would not resolve
and twice the morning before on two sconces that merely answered too
slowly. Aborting never saved the unreachable light. Now, when the stack
comes up with at least one expected virtual driving but some device (or
virtual) could not be confirmed, the take-back **commits**: HTTP 200,
`result: "committed-partial"`, with an `activation` report naming every
skipped light and why (`spectra/services/activation_report.py`); the
ownership record's own history note for that commit names it too; the
same report rides on `GET /spectra/api/ownership` (`activation`) and, as an
informational (never `healthy`-affecting) key, on `GET /spectra/api/
liveness`; the SPECTRA UI shows an amber strip on every page and a line on
the Status page. Every 30 s the still-dark lights are re-asked (the same
probe the activation used) and a light whose name never resolved gets its
own driver re-initialized, so a light fixed afterwards joins the running
show by itself — no second release/take-back cycle to collect one fixture.
A HARD failure — the stack never comes up, or not one expected virtual is
driving — still aborts back to released exactly as before (502). **Scope
is bounded**: only the way back from `released` or `engine` is tolerant; a
handover FROM a running world keeps its strict all-or-nothing rollback below.
Proofs: `tests/test_take_back_partial.py` (real FxHost + real WLED driver
against a genuinely unresolvable `.invalid` name, through the real armed
route), `scripts/check_ownership.py` §12b.

## Preparation (any time before go day, all read-only for the room)

1. SPECTRA's live device config (`storage/spectra/fx-live/config.json`) must
   be present and usable. It was originally seeded from the then-running
   LedFX install; **`scripts/seed_spectra_fx_live.py` no longer defaults its
   `--source`** and must never be pointed back at `~/.ledfx/config.json` —
   that snapshot predates every device change since, and re-seeding from it
   would overwrite the live device layer with stale definitions:

       .venv/bin/python scripts/seed_spectra_fx_live.py --source <config.json>            # dry-run report
       .venv/bin/python scripts/seed_spectra_fx_live.py --source <config.json> --apply    # writes storage/spectra/fx-live/config.json

   **This step is ENFORCED, not remembered** (the order-8 correction): the
   switch itself checks it as a precondition and REFUSES — before quiescing
   the current owner, with the room untouched — when the fx-live config is
   missing, unreadable, empty, or has zero virtuals backed by a vendored
   driver type. The refusal (HTTP 412) names the missing preparation and
   this seeder command. Skipping this step can no longer dark the room; it
   just refuses the switch.
2. Confirm the record and the dark liveness state:

       curl -s localhost:8000/spectra/api/ownership | jq .owner        # "released"
       curl -s localhost:8000/spectra/api/liveness  | jq .state        # "released", healthy: true
3. Run the proofs:

       .venv/bin/python scripts/check_ownership.py
       .venv/bin/python -m pytest tests/test_handover.py -q

Preparation accounting — every rememberable step is either enforced by the
switch or stated here as why it stays an operator note:
- Step 1 (fx-live seed): **enforced** (the readiness gate above).
- Step 2 (record + liveness confirm): **enforced structurally** — an
  in-flight or already-owner record refuses at `begin_handover` (409), and
  a live stack without ownership trips the liveness split-brain 503.
- Step 3 (proofs): development-time, not checkable at switch time.

  (A fourth step used to live here: the legacy `song_source = "ledfx"` setting
  meant stopping LedFX also stopped track detection. Both the setting and the
  in-repo client that read it are gone; Spotify is the only song source.)

## Go day — taking the room (HISTORY: spot-effects → SPECTRA)

> This switch ran once. The `spot-effects` side of it no longer exists in the
> code; step 2's quiesce in particular has no implementation any more. It is
> kept because steps 0 and 3-5 ARE the machinery the take-back from `released`
> still runs, in this order.

1. **Arm** (the owner's word, expressed as an env latch on the process —
   since the process split the handover API runs in the SPECTRA process,
   so the latch goes on HER unit). **Already done and kept that way** as of
   2026-09-07 — see the standing-design section above:

       systemctl --user edit spectra    # add:
       # [Service]
       # Environment=SPECTRA_HANDOVER_ARMED=1
       systemctl --user restart spectra

2. **Switch**:

       curl -s -X POST localhost:8000/spectra/api/ownership/handover \
            -H 'content-type: application/json' -d '{"to": "spectra"}' | jq .

   A caller with its own tight client timeout (Home Assistant's
   `rest_command`, which once outran a slow activation and reported the
   call failed even though it landed moments later) should add
   `"wait": false` to the body: every cheap, inline refusal (already-owner
   409, readiness 412) still answers immediately, but the slow part
   (quiesce/activate/verify/commit) runs in the background behind an
   immediate `202 {"result": "accepted"}` — poll `GET /spectra/api/ownership`
   for the outcome (its `handover` block while in flight, then
   `owner`/`activation` once it lands). Omit it, or send `true`, for the
   exact old blocking shape used above and by the SPECTRA UI's own
   "Take back" button.

   A caller that must know its own take again, even when the answer was
   lost, adds `"request_id"` (letters, digits, `_` and `-`, at most 64). It
   is kept on the record's `handover_begin` row, in `history`.

   What runs, in order (services/handover.py):
   0. **readiness gate** — SPECTRA's fx-live config is checked (present,
      readable, at least one virtual backed by a vendored driver type). A
      problem REFUSES the whole handover right here: HTTP 412, the record
      never moves, LedFX keeps running, the room is untouched. This is the
      enforced form of preparation step 1.
   1. record → `handing-over/quiescing`; both write planes shed instantly.
   2. quiesce: the from-world is stopped and VERIFIED stopped (Hue DTLS
      session released, DDP sending stopped), then a 5 s grace for the
      bridge to free the session. Coming from `released` there is nothing to
      quiesce and this step is skipped — which is every take-back today.
   3. record → `activating` (only now can the device grant mint).
   4. activate: FxHost on `storage/spectra/fx-live` (real driver init —
      Hue handshake, DDP senders), the Stage-2 audio hub opens the capture
      device, the engine swaps to the facade executor, and the handover
      waits for every active virtual to flush fresh frames.
   5. record → `owner: spectra` (commit).

3. **Verify**:

       curl -s localhost:8000/spectra/api/liveness | jq '{state, healthy, virtuals}'
       curl -s localhost:8000/api/debug/ledfx-health | jq .light_ownership   # "spectra"

   A `502` response instead means a step failed and the handover **landed
   back at the from-world** (`released` or `engine`, record settled) — read
   `.error` and the record's `history`; the room never splits. (From
   `released` or `engine` only: a `200` with `result: "committed-partial"` means the
   room came up minus the lights named in `.activation` — see "Panic
   release" above.)

4. **Repoint the fleet checker** to `GET /spectra/api/liveness` (200/503).

## Rollback — giving the room back

**There is no world to hand the room back TO any more.** The way out is the
panic release (above): `POST /spectra/api/ownership/release` moves the record
to `released`, tears the live stack down (render threads joined, devices
deactivated — Hue session released, DDP stopped, audio closed) and verifies
it by reading real state back, leaving Home Assistant in ordinary direct
control of every device.

> HISTORY: this section was `{"to": "spot-effects"}` — a guarded handover in
> reverse, whose readiness gate required the LedFX service unit to exist so a
> missing unit refused the switch while SPECTRA was still running rather than
> surfacing after she went dark. That direction, that gate and that unit
> check are all gone with the program (the Admiral, 2026-12-24).

**Disarming is no longer part of the procedure** — see "STANDING DESIGN
(Admiral, 2026-09-07): the latch stays ARMED" above. The latch is kept set
permanently so River's take-back button works at any time; removing the
Environment line is a deliberate decision, not a tidy-up step.

**Restart while SPECTRA owns**: a spectra.service restart (deploy, crash,
watchdog) auto-resumes — at process start, a record that says `spectra`
reactivates the live stack through the same guarded path the handover uses
(grant + frame-freshness readiness gate; `handover.resume_own_room`). No
handover cycle needed. If the resume FAILS outright (stack never up, seed
missing), the process lands dark-but-owned and keeps serving — liveness
answers 503 `state: "dark"` and the record is untouched; fix the cause and
restart spectra, or hand the room back manually. A PARTIAL resume (the
stack is up, one device could not be confirmed) keeps every other light
driving and reports the skipped light the same way a partial take-back
does (the `activation` report above; liveness `activation_gaps` still
flips `healthy` for a virtual that never came up).

## If things go wrong

- **Caller reports failure (timeout/500) but the handover actually
  landed**: the caller's own client timeout outran a slow activation
  (e.g. two unreachable sconces each retrying before a partial commit) —
  nothing was wrong on SPECTRA's side. Use `"wait": false` (see "Switch"
  above) for any caller with a tight timeout; it answers at once and
  leaves `GET /ownership` as the source of truth for the outcome.
- **Refused handover (HTTP 412)**: not a failure — the readiness gate
  stopped the switch BEFORE anything happened. The room is untouched, the
  record never moved, nothing to clean up. The `.error` names the missing
  preparation and its command; do it and switch again.
- **Failed handover**: lands single-owner automatically (the proofs cover
  the §4d failure modes: Hue session exclusivity, handshake timeouts, a
  quiesce that lies). Nothing to clean up; retry when ready.
- **Partial take-back (from released, HTTP 200 `committed-partial`)**: not
  a failure — the room is up on every light that answered; the named
  light is dark because it could not be reached. Fix the light (power,
  network, its mDNS name); SPECTRA rechecks it every 30 s and brings it
  in on its own. Do NOT release and take back again just for it — that
  blinks every other light for nothing.
- **Crash mid-handover**: the record may be orphaned at `handing-over` —
  both worlds refuse to write (dark but safe). It lands back at the
  from-world automatically at the next engine start (age-gated, 120 s), or
  immediately via `POST /spectra/api/ownership/recover`.
- **Manual last resort** (process down, room dark):

      systemctl --user stop spectra            # the only possible writer
      rm storage/spectra/ownership.json        # missing record = released
      systemctl --user start spectra           # resumes nothing: released is not hers

  Starting `spectra` again with the record gone leaves the room released and
  the stack dark; press the take-back when you want it back.

- Watchdog note: the systemd write-plane watchdog is now a plain
  process-liveness ping. Every predicate it used to evaluate was about the
  legacy LedFX write plane, which can no longer write at all, so there was
  nothing left for it to judge — the liveness endpoint above is the room's
  health signal. (The companion note here, that the legacy LedFX-restart
  watchdog stayed dormant while not owner so it could not resurrect a
  quiesced LedFX — merge-scout §4d's resurrect trap — is moot: that watchdog
  is gone.)

## Standing constraints

- Never run a second writer against the lights. The gates enforce it, don't
  fight them — and the reconciler still watches for one the record does not
  know about (a WLED reporting a realtime source that is not this host,
  `spectra/services/ownership_reconciler.py`). Read what that check does and
  does not reach before relying on it: it is an ADDRESS check, so it catches
  a writer on ANOTHER MACHINE and still misses a second program on SPECTRA's
  own computer, which shares this host's address. It WARNS — a line on
  `/status`, `second_writers` on the ownership and liveness payloads, a
  CRITICAL log line — and **never changes a light**: no write, no release, no
  restart (the Admiral, HOUS-372-18).
- The SPECTRA sequencer stays dark (`storage/spectra/sequencer.json`
  `enabled: false`) — enabling it is a separate owner decision.
- The `deploy/spotfx.service` watchdog lines remain a separate owner action;
  nothing in the handover changes the unit.
