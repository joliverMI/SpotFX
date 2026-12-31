# The Spectra service

The javi-owned loopback door the **Infinitary** crew uses for everyday
Spectra and SpotFX work, so that crew never holds a Home Assistant token, an
SSH key or the Anthropic key. Built in phase 1 of the DJ → Infinitary
transition; the design is
`/home/javi/fleet-spotfx/data/dj-infinitary-transition/report.md` sections 3
(shape, menu, invocation, read-only, secrets), 4 (emergency mode) and 5
(phases). That report is the specification; this page is what the code does
and the traps around it.

| Thing | Where |
|---|---|
| The code | `ops/spectra_service/` |
| The unit | `deploy/spectra-service.service` |
| The installer | `scripts/install_spectra_service.py` (dry run by default) |
| The crew's client | `ops/spectra_service/client.py` |
| The tests | `tests/test_spectra_service_*.py`, fakes in `tests/spectra_service_fakes.py` |

**Nothing in this repository installs, starts or calls it.** Installing is
the owner's action; the runbook is in the report. The merge of this code
changes nothing on the live machine — the same rule as every other deploy
here (AGENTS.md: "merging a PR does not deploy it").

## Shape

A systemd **user** unit of javi's, on `127.0.0.1:8742` (8737 is the House
service; 8740 was the original choice but is taken on Serenity by another
project's container, `soundscape-web`, on the host network, so the service
could not bind it at install; 8742 is a port the house's wall does not close
either, which is why the `infinitary` account can reach it while the wall
keeps the rest shut — check `/usr/local/sbin/infinitary-wall` before ever
picking a different port here). One address, `POST /v1`. Three things must
hold before a request is read:

1. the kernel says the other end is `infinitary` or `javi` — the uid out of
   `/proc/net/tcp` (`peer.py`), so the crew holds no key at all;
2. `X-Spectra-Service: 1` — a page in his browser cannot add it without a
   preflight that fails here;
3. a task id like `SPEC-12`, so every line in every record points at a piece
   of work.

It runs under the **system** interpreter, not the apps' venv, so it can
still answer `status` and `logs` while a deploy it is running has the venv
half-upgraded.

## Where the mechanics came from

The caller-uid check, the one-time-code phone tap and the testing-switch
judgement are **re-implemented here** from the same design as the House
service (`~/.local/libexec/house-service/`). That service belongs to
Homelab/House; this repository reads it and never edits or imports it. If
its tap mechanism changes, this one does not follow automatically — that is
deliberate, and it is the cost of not sharing a code path across two
projects' deploys.

## The gates (`gates.py`)

Every judgement is a pure function of its inputs, so each can be read and
tested without a running service.

- **Master switch** `input_boolean.spectra_crew_access`. Anything but `on` —
  including missing and unreadable — is OFF. An unreachable Home Assistant
  is never permission.
- **`input_boolean.sleeping`**, and order 27: nothing that makes a sound
  while he sleeps, and an unreadable switch counts as asleep.
- **The House testing switch**, judged *exactly* as
  `/home/javi/fleet-spotfx/data/house-testing/gate.py` judges it: state
  `open`, `0 < until - now < 86400`, `-5 <= now - checked < 180`, house not
  asleep. The constants are named in `gates.py` next to that claim, and
  `tests/test_spectra_service_gates.py` pins each threshold to the second.
  **One deliberate difference:** `gate.py` reads "asleep" from Spectra's own
  `/api/house-audio`; the service reads `input_boolean.sleeping` from Home
  Assistant, because it must still judge the switch when Spectra is the
  thing being restarted.
- **The held-deploy list** `storage/spectra/held_deploys.json`. His list,
  written only through `hold`, which is his tap and nothing else. A list
  that exists but will not parse **refuses every deploy** — a broken file is
  not an empty one.
- **The room's owner and the two-writer check**, from `GET /api/ownership`
  and `GET /api/liveness`. Either half unreadable is a refusal for a room
  verb, not a pass. A handover in flight is read from the record **before**
  liveness, as the record spells it — `handing-over`
  (`fx/light_ownership.HANDING_OVER`), or any `handover` block — and refuses
  every room verb. The service cannot import that module (it is installed
  apart from the app), so `gates.HANDING_OVER` and `gates.ENGINE` are copies
  and a test holds them equal; a different spelling once let a take through
  in the middle of a handover whenever liveness answered settled.
- **The engine switch's record rules** (`gates.switch_refused`): a stand-down
  takes a counter newer than the record's, or the record's own while
  `engine` already holds; a come-back takes exactly the record's counter,
  from `engine`; neither goes while a handover is in flight or the owner
  cannot be read. Disco Lights judges each call itself too; this only keeps
  a call it would refuse off his phone.
- **The night rule**: 22:30–08:30 local, no fixture switched from off to on,
  so a take of a room Spectra does not already hold is refused outright in
  those hours. No switch between engines runs in those hours either:
  `stand_down` and `come_back` are both refused, because a stand-down at
  night would leave the new engine holding the lights until a come-back is
  allowed again at 08:30. A dry run of either sends nothing, so the night
  rule does not stop it (see the engine switch's calls below).
- **Busy**: a running night run (`storage/spectra/night_runs.json`) or a
  running capture (`GET /api/rooms/capture-queue`) refuses every restart,
  deploy and rollback — one shared check, `verbs.require_restart_safe` — and
  every `stand_down` and `come_back`, through the same `verbs.busy_because`.

Three permission levels, declared per verb in `verbs.MENU`:

| Level | What it needs |
|---|---|
| `READ` | the caller's account, and nothing else |
| `LIVE` | crew access on, plus the testing switch open **or** his tap on this exact step (a switch back's may be asked ahead, see `come_back_ask`) |
| `TAP` | crew access on and **his tap, always**, whatever the switch says |

`TAP` holds `hold`, `music`, `kiosk`, `script --apply` and all of
`emergency`.

### The one reconciliation in the design

Report 3.1 says "off = the service does nothing but answer status". Report
3.2's gates column says `status`, `logs`, `health` and `files` need no gate.
Phase 1's exit criterion is literally "status, logs, health, files answered
to the infinitary account from a test call" — with crew access **off**, as
the same phase installs it. The code follows 3.2 and the exit criterion: the
switch governs every **change** and nothing that only reads. A crew that
cannot read the journal cannot tell a switch that is off from a service that
is broken, which is precisely the state phase 1 leaves behind. The
reasoning is also written at `verbs.handle`, where someone will look for it.

### Reaching SPECTRA's API

`spectra_url` (`config.py`) is `http://127.0.0.1:8010/spectra`, not
`:8010` bare: SPECTRA's standalone process (`spectra/app.py`'s
`_standalone`) mounts its whole FastAPI app under `/spectra`, the same path
spot-effects' reverse proxy uses on port 8000, so the real endpoints are
`:8010/spectra/api/liveness`, `:8010/spectra/api/ownership`, and so on —
never `:8010/api/...`, which 404s. `health`, `ownership` and `liveness`
all build their path by appending `/api/...` to `spectra_url`, so this one
config value is the only place that prefix needs to live.

## The menu

`status`, `logs`, `health`, `files`, `runs`, `storage`,
`house_plan_read`, `switch_state`, `switch_export` (read);
`restart spectra|spotfx|spotfx-capture-lane|spotfx-jukebox-guest`, `deploy <commit>`, `rollback <run>`,
`room take|release`, `api`, `script`, `stand_down <switch>`,
`come_back_ask <switch>`, `come_back <switch>` (live);
`music`, `kiosk`, `hold` (his tap);
`emergency open|close|run|status` (his tap).

The switch's calls are in their own module, `switch.py`, and have their
own section below.

**There is no `restart ledfx`** and there never was one here: the separate
LedFX program is stopped and retired (report 7.2), and a test asserts the
verb's absence so nobody adds it back by habit. "LedFX" in this project means
the engine vendored inside Spectra (`fx/`).

Notable refusals, each one a test:

- **While the ownership record names `engine`**, `room take`, `room release`
  and restarting spotfx are all refused, before any announcement or approval.
  `come_back` is the way back.
- **While a handover is in flight** (`handing-over`, or a `handover`
  block), every room verb, `stand_down` and `come_back` are refused, before
  any announcement or approval. `restart spectra` is not, and it is the way
  out when a crash leaves the record at `handing-over`: Disco Lights' own
  start-up (`spectra/app.py`'s `_standalone_lifespan` calls `engine.start()`,
  whose first step sends `RecoverHandover`, which runs
  `fx.light_ownership.recover_stale_handover`) lands a handing-over record
  older than two minutes (`HANDOVER_STALE_S`) back at the owner it came
  from, before the resume that follows looks at the record. So restarting
  spectra clears the orphan and the refusals with it, and lights nothing:
  a handover only ever starts from `released` or `engine`, and the resume
  re-lights only a room Spectra owns. spot-effects' own start runs the same
  landing (`main.py`), so `restart spotfx`, which is not refused in that
  state either, clears it too. A younger record may be a handover still
  running; wait out the two minutes first.
  `tests/test_spectra_start_lands_an_orphaned_handover.py` holds this to
  the real start-up.
- **Restarting spotfx is refused while Spectra owns the room** — whether
  that restart comes from `restart spotfx`, a `deploy` whose units include
  `spotfx`, or a `rollback` of a run that restarted it. spot-effects runs
  the only reverse proxy onto `/spectra/*`, so the restart takes every
  port-8000 address away — including his remote path — and drops the music
  bridge Spectra's engine reads.
- **`api` writes** pass only on `config.API_WRITE_ALLOWED`, take a storage
  snapshot first and leave a run record with the snapshot to undo from.
  Anything that drives light directly (`ownership`, `engine/event`, `fire`,
  the night, the TV, house audio) is refused on **every** method: the room
  has its own verb, and a take announces itself.
- **A web build that fails stops a deploy before any restart**, and the
  checkout and every page built so far are put back to where they were.
- **A page whose built folder cannot be copied is not built over**, so the
  deploy stops there, before any restart.
- **A deploy restarts every unit that runs code that moved, and no other**
  (`verbs.RUNS`, read from the real imports); a frontend-only change restarts
  nothing.
  - `spectra/` restarts spectra.
  - `fx/` restarts spectra, spotfx and `spotfx-capture-lane`: all three import
    it, `fx/light_ownership.py` included.
  - `main.py`, `config.py`, `api/`, `routers/`, `services/`, `models/`,
    `bench/` and `scripts/tune_triggers.py` and `score_triggers.py` restart
    spotfx and `spotfx-capture-lane`.
  - `capture_lane/` restarts `spotfx-capture-lane` and `jukebox_guest/`
    restarts `spotfx-jukebox-guest`. Neither drops the proxy, the music bridge
    or a light, and both pass while Spectra owns the room. Spotfx reads both
    keys with their `key.py` files, so those restart it as well.
  - `requirements.txt` restarts all four, which share one environment.

  So a deploy that moves `fx/` or `requirements.txt` is refused while Spectra
  owns the room, as every spotfx restart is: release the room first.
- **A rollback restarts the run's units and every other unit whose code goes
  back with the checkout**, such as one a later deploy moved. A unit the record
  names and the service may not restart is left alone.

**`music spotify-recreate`** (`player.py`) is the runbook's step for a
player that says playing without sound: it runs the watchdog program's
`--save-diag`, because a recreate destroys the state the fault is read from,
then `docker compose ... up -d --no-deps --no-build --force-recreate
spotify` in `player_compose_dir`, and touches no other container. It never
restarts `spotify-watchdog.service`, which recreates nothing. `recreated`
is answered only when `docker ps` shows a different container id than
before, still running `health_gap` seconds later. The same container, none,
one that is not running, or a docker that does not answer is `failed` with
which it was, and with compose's own last line. A save that fails is named in
`diagnostics` and does not hold up the repair. The music does not resume by
itself afterwards: the call neither selects the source nor presses play, and
`not_done` in its answer says that someone has to do both.

It refuses for 10 minutes after `spotify-watchdog` recreated the player,
because that program's own limits (one in 10 minutes, three in an hour) do not
count this call. Both of the watchdog's kinds of recreate hold it off, the one
for a silent player and the one after a playlist ran out. They are read from
its log (`player_watchdog_log`) and from the saves it takes just before
(`player_watchdog_saves`), once before the phone is asked and once more just
before the recreate. One of the two is enough to go by; when neither can be
read the call refuses. A save made by hand, this call's own included, is not a
recreate of the watchdog's. A record counts as read only when all of it was:
a rolled-over log longer than the call reads, a line whose date is no date, or
a save that is cut short leaves it to the other record. The log's times carry
no offset, so in the hour that comes twice when summer time ends a line counts
as either. The watchdog keeps its ten newest saves; more than ten within the
ten minutes, with a log that cannot be read, could hide a recreate.

**`music snapserver-restart`** (`speakers.py`) reads every speaker's volume,
mute and group first, and refuses when it cannot: with nothing to put back, a
restart can leave the whole house at full volume. The settings go into the run
record before the restart. Afterwards each speaker is set again as soon as the
server answers for it, for up to a minute, and the answer counts as `restored`
only what was read back as right. A speaker that is still away or different
then ends the call as a failure that names it and the run holding the
settings. A speaker's volume and mute are set until they have read back right
once, and then left alone: somebody who turns that speaker later in the minute
keeps their volume. A group's stream and mute go back with it. Names and
latencies are neither saved nor compared. A speaker that was not there before
and joins a restored group meanwhile is moved out into a group of its own; its
volume is never touched.
A speaker that was off before, and that the restarted server does not know,
cannot be set: it is not counted as restored, and `warning` names it, because
it comes back at the server's own volume.

A restart that did not put every speaker back stays open
(`speakers-open-run.json` in the state folder names its run), one the service
did not live to finish included. Another one is refused while it is: it would
read the loud values and keep them as the settings from before. Once the
speakers are right, by hand or because one came back, `music --do
snapserver-restart --run <that run>` goes ahead from what they are at then.
A `speakers-open-run.json` that cannot be read names no run: the restart is
refused with the file's path, and deleting it, once the speakers are right, is
the way on. When every speaker is back but the file cannot be removed, the
restart is answered as done, with a `warning` that says so.

**`kiosk update-client`** (`camera.py`) first asks the camera computer, read
only, how the client runs: one status of `spectra-capture-client` from the
user's service manager and one from the system's. The one that is running
decides. The code goes into `spectra/capture_client` under the folder that
process runs from, and the same manager restarts the unit (`sudo -n` for the
system's). It refuses, before a file is sent or anyone is asked, when a
manager does not answer, when the client runs in both scopes or in neither,
when the folder holds no client, and during a night run or a capture (looked
at again after the phone has answered). It answers `updated` only when a new
process was still up a few seconds later. Its dry run asks the same questions
and says the folder and the scope. It sends code only: a change to
`requirements-capture-client.txt` still needs `scripts/install_capture_client.sh`
there.

Every live verb takes `dry_run: true`, and `config["dry_run"]` (or
`--dry-run` on the unit's command line) forces it on for the whole service.
The tests use the global mode to walk the whole menu with the fakes
asserting that no command ran at all.

## The built pages, copied and put back (`pages.py`)

git does not carry a built page: `git reset` alone leaves every browser on
the new page. So:

- **Four pages, four builds.** A deploy builds the ones whose source changed:

  | Page | Built folder | Its source | Command |
  |---|---|---|---|
  | `web` | `web/dist` | `web/` | `npm run build` |
  | `spectra` | `spectra/web/dist` | `spectra/web/`, except the TV app, the guest page and the harness | `npm run build` |
  | `tv` | `spectra/web/tv-dist` | `tv/`, `src/tv/`, `src/lib/` | `npx tsc --noEmit`, then `npx vite build -c vite.tv.config.ts` |
  | `guest` | `spectra/web/guest-dist` | `guest/`, `src/guest/` | `npx tsc --noEmit`, then `npx vite build -c vite.guest.config.ts` |

  The package files and `tsconfig.json` in `spectra/web` belong to all three
  pages there. `npm ci` runs once in a folder before its first build: it
  refuses a lock file that disagrees with `package.json`, where `npm install`
  would rewrite it in the live checkout and stop the next deploy's
  fast-forward. All four check the types first; that check does not read
  `vite.tv.config.ts`, which uses Node's modules and `@types/node` is not
  installed. The
  harness is a development tool and is never built. `pages.PAGES` is this
  table; a test fails when the TV app or the guest page imports a file the
  table does not count as its source.
- **A build is judged by the page it wrote**, not by its exit code: one that
  ended well and wrote nothing stops the deploy like one that failed. The
  answer gives each page's short hash `before` and `after`, and `status`
  gives all four under `dist`. The type check, which reads all of
  `spectra/web/src` for any of the three pages there, needs about 600 MB of
  memory, so a memory limit on the unit must leave room for it.
- **Before a build**, each page folder that will be built is copied beside
  itself under its own name, as `dist.bak-YYYYmmdd-HHMMSS` or
  `tv-dist.bak-YYYYmmdd-HHMMSS`. git ignores the copies. A page whose source
  did not change is neither copied nor built. The copies are in the answer
  and in the run record, under `pages`.
- **`rollback <run>`** checks the previous commit out, then takes back every
  page whose source differs between that commit and the live one, whichever
  deploy moved it. A page this run copied is `restored` from that copy. A
  page with no copy, or whose copy is gone, is `rebuilt` at the previous
  commit, and the answer and the END line both say there was no copy.
- **A page that could be neither restored nor rebuilt** does not stop the
  units going back, but the call ends as a failure that names the page.
- **The run record is written before the restart**, and again with the health
  after it, so a deploy whose restart failed can still be rolled back.

A copy stays after a rollback used it. **Old copies go after a deploy that
finished and after a rollback**, and the answer names them under `cleared`.
What stays, per page: the newest five (`pages.KEPT`), and every copy named by a
run the `runs` call still lists, which is the newest fifty of any kind. An
older run can still be rolled back, and its pages are then rebuilt. While one
of those records will not open, nothing is cleared. A copy made by hand counts
too when its name is exactly `dist.bak-YYYYmmdd-HHMMSS`; any other name is left
alone. Both `.gitignore` files beside the pages cover the copies.

**A restore cut short** (the service stopping between the two renames of
`put_back`) leaves the page's folder set aside as `dist.going` and nothing
served. The service puts it back when it starts, and before it copies or
restores that page.

A rollback does not reinstall the Python requirements.

## The check after a restart (`readback.py`)

`restart`, `deploy` and `rollback` end with it. It looks at every light once
before the restart, then every 5 seconds for 45, and judges the end against
the look before. `health` is the same check on demand: two looks,
`health_gap` seconds apart, with no restart to compare with and no journal.

| What | How it is read |
|---|---|
| Spectra | `GET /api/liveness`, also when it comes with a 503: that is the report that says what is wrong |
| Each WLED strip | its own `/json/state` (on, brightness) and `/json/info` (live) |
| Each Hue bridge | its lights (on, brightness, colour) and its entertainment areas (streaming or not) |
| The unit | its state and process number, twice |
| The journal | since the restart began, at the start and at the end of those 45 seconds |

**Not good**, each with its reason in `why` and in the END line: Spectra does
not answer, is not healthy, or only just settled; a group never came up or is
not drawing; a light that answered before does not now, or was on before and
is off now; a bridge does not answer; an area streams while the Hue Hold is
on; the unit is not active, or started again by itself.

**Told, and not a fault**: error lines in the journal, counted in the END
line; a strip that did not answer before either; lights that came on for a
while and went off again; an area that streamed before and does not now; a
light in Spectra's settings of a kind this check cannot read; and `unwatched`, when Spectra does not hold the room and so drew
nothing anyone could judge. The Hue Hold that only holds while the music is
paused is not judged, because whether it holds depends on the music.

A bulb in a streaming area has its on or off read and no colour or
brightness: the bridge gives those from before the stream.

The lights are asked directly because Spectra's own `online` flag stays true
for a strip with no power. The addresses and the bridges' key come from
Spectra's own light settings (`storage/spectra/fx-live/config.json`) at that
moment. The key goes to the bridge and nowhere else, and neither the key nor
an address is in an answer, a log or a record. Every such request goes
through `System.look`, which sends a GET and can send nothing else.

## The engine switch's calls (`switch.py`)

The crew's switch moves the lights between Disco Lights and the new engine
and back. These are the calls it makes here, beside `status`, which answers
`come_back_ask: true` so the switch knows the yes can be asked first:

| Call | Level | What it does |
|---|---|---|
| `switch_state` | read | Owner, switch counter, whether a handover is in flight (and its block), `armed`, and the last stand-down report this service stored. Answers with the master switch off. |
| `stand_down --switch N` | live | `POST /api/ownership/stand-down {"switch": N}`: the record names `engine` at N and Disco Lights stops drawing; the lights hold their last picture. Disco Lights' report is returned and kept as the last stand-down report. A 207 (something left open) is `done` with `verified: false`. |
| `come_back_ask --switch N` | live | The yes for the switch back at N, asked while the new engine still draws. Sends Disco Lights nothing. Answers `asked: "come_back"`, `switch`, `how` (`tapped`, `testing open`, or `kept yes (tapped)` when a yes asked earlier still stood) and `kept_for_s`: 300 after a tap, 0 when the testing switch let it through and nothing is kept. A `dry_run` ask keeps a standing yes as it is. |
| `come_back --switch N --other-side-stopped` | live | `POST /api/ownership/come-back {"switch": N, "other_side_stopped": true, "wait": true}`: Disco Lights takes the lights back from `engine` at exactly N. Its report on the strips, read just before the take (`live`, `lm`, `lip` and `fps` per strip, and a warning naming any strip that still looks written), is lifted to `strips` and `strip_warning` and ends the END line; its whole answer comes back in `answer`, redacted and otherwise as given. A refused take passes the strip warning on in its refusal. |
| `switch_export` | read | Light settings, delays, roles, house modes, seasons and the allowed Hue bulbs for the copy step (below). |

**The yes before anything stops.** `come_back` is the switch's last order on
the way back, sent after the new engine has stopped, so a phone asked at that
moment leaves the lights still or dark until the tap. `come_back_ask` makes
every check below that a live `come_back` at that counter makes (it needs no
`other_side_stopped`, the engine has not stopped), then puts that come-back's
own step to the same gate, so the testing panel and the phone know one step
whether it is asked early or late. The phone's question says the new engine
goes on drawing until the answer.

A yes is kept only when Allow was tapped on the phone. With the testing
switch open nobody is asked, the answer is `how: testing open` with
`kept_for_s: 0`, and each later order is judged by the switch as it stands
then: open, it goes; closed by then, the phone is asked.

One Allow covers what the question lists, and nothing else
(`switch.covered_by_one_yes`, which changes together with `covered_words`):

| Covered step | Times | What for |
|---|---|---|
| `come_back --switch N` | 2 | The switch back, and the same order once more if it failed. One that landed ends this part. |
| `stand_down --switch N+1` | 1, and 1 more | The lights back to the new engine, whether or not the switch back went: sent after a failed or a landed switch back, or before one when the new engine's stop is not proven. Once more only when its report leaves a sender open (207). |

A yes is kept `switch.KEPT_S` (300 s), counted from when it was given, in
memory only (`core.KeptYes`):

- It is for the task and account that asked. A call that found another run
  under way has spent nothing. An order Disco Lights refused or did not answer
  has spent its time.
- A later `come_back_ask` drops the whole yes when it is put, not when the
  phone answers it, so two asks at once can leave a yes standing after he
  refuses the later one; that yes still covers only the earlier Allow's words
  and orders. A dry-run ask drops nothing: a rehearsal leaves a standing yes
  as it is. A `stand_down` that goes through also drops the whole yes, but for
  the one repeat of the undo after a 207. A third try, and a `stand_down` at
  any other counter, ask the phone. So does a second try after an undo Disco
  Lights refused or did not answer: no report says a sender stayed open.
- At each covered call the master switch, the record, the busy check, the
  night rule and the secret are all read again, and a house that sleeps or
  cannot be read answers `waiting`, kept yes or not. A tapped yes holds
  however the testing switch has moved since.
- A service restarted in between has lost it, and each call asks as it would
  with none.
- A yes tapped at a `come_back` or `stand_down` call itself lists only that
  order and covers only it.

No yes, whether refused, unanswered or a caller that went away, keeps nothing
and sends nothing. A requested dry run asks and keeps nothing. In global
dry-run mode the call is refused, because the switch stops the engine on any
`done`.

Order of the checks on the live calls, each before anything is announced or
anyone is asked: the counter is a whole number from 1 (and `come_back` has
`other_side_stopped: true`); the master switch; `gates.switch_refused` on
the record; busy; the night rule; the shared secret is there. Then
`Service.authorize` at `LIVE` — the testing switch open, a kept yes, or his
tap on this exact step, and `waiting` with the phone not asked while the
house sleeps or the sleeping switch cannot be read. A dry run
(`dry_run: true`, or the global mode) is held back by neither the night
rule nor the shared secret: it needs no secret, runs at night too, and its
request line reads `dry run`. It stops at `authorize`, having sent nothing,
and answers what it would post, the hidden bearer, the record it would
start from, the testing switch as it reads now, and `live_would_be_refused`:
which of those two checks a live call sent now would be refused for (empty
when neither). A live call takes the one-run lock, writes BEFORE / START /
END, a steps line and a run record whose undo is the other call
(`come_back` at N for a stand-down, `stand_down` at N+1 for a come-back). A
come-back that lands also writes RELEASE after its END, as `room release`
does: the stand-down's BEFORE opened an action in his room that lasts as
long as the new engine holds the lights, and this closes it. A come-back
Disco Lights refused or did not answer writes no RELEASE, because the room
is not back.

**The shared secret.** Disco Lights checks a bearer on both routes, the way
its night-run and pre-take routes already do, against `SPECTRA_SWITCH_TOKEN`
in its own environment (401 without it, and for every call while that
variable is unset). A deploy does not need it: unset, both calls answer 401
and change nothing. Before the first switch it is set through a systemd
drop-in `EnvironmentFile=` for `spectra.service`, never in the checked-in
unit (`deploy/spectra.service`'s header says how), with the same value as
`switch_token_file`. The service reads that value at call
time from `switch_token_file` (`~/.config/spectra-service/switch_token`,
mode 600, outside this repository) and sends `Authorization: Bearer ...`.
`Service.switch_token` adds the value to the secrets every record and answer
is scrubbed with before it is used, and `System.http` follows no redirect
on a call that carries `Authorization` (urllib would copy the header onto
the redirected request). A missing or empty file is a refusal of a live call
naming the file, before anyone is asked; a 401 from Disco Lights is a
refusal naming the file and saying the two secrets do not match or Disco
Lights holds none.
`FILES_CLOSED` closes `switch_token` wherever it appears.

**Mode 600 is enforced, for both token files.** `core.read_token` reads this
file and the Home Assistant token's (`key_file`) through `gates.read_plain`
with `private`: a symlink, anything but a plain file, a file another account
owns, and a file with any group or other permission bit set are not used.
The mode and owner are read off the open descriptor, so the file cannot be
swapped between the check and the read. A refused switch secret is a
refusal of a live call that names the file and the reason, never the
content. A refused Home Assistant token leaves the service with no token —
every switch then reads as unreadable, so every gate is closed — and the
service says so in its own journal at start; it reads that file only then,
so a fixed file needs a restart of the service.

**Answers Disco Lights gives instead of doing it**: 401, 403 (not armed),
409, 412 and 422 are `refused` with Disco Lights' own reason; no answer at
all is `failed` and says to read `switch_state`, because the record may
have moved; anything else is `failed`.

**The export.** `config.EXPORT_SOURCES` names the six files below the live
checkout: `storage/spectra/fx-live/config.json` (its `devices` and
`virtuals` only — the rest is LedFX's own state, integrations included),
`storage/spectra/device_settings.json` (delays),
`storage/device_categories.json` (roles), `storage/spectra/house_modes.json`,
`storage/spectra/seasons.json` and `storage/spectra/hue_scope.json` (its
`lights` only: the Hue bulbs Disco Lights may write, id to name; with the
file missing nothing allows a bulb). Each comes back as `{"source",
"present", "data", "hidden"}`, or with `error`; a missing file is named in
`absent`, one that will not read, parse or fit `EXPORT_MOST` (16 MB, never
cut) in `unreadable`, and `complete` is true only when all six were read.
Everything goes through `redact.scrub` with three additions for this call:
the values held under a secret name anywhere in the six files are hidden by
value too (`redact.named_secrets`); a canonical UUID under an id name
(`id`, `scene_id`, `parent_id`, `card_ids`, ...) is kept, so the copy can
follow scene, colour set, category and entertainment-area ids
(`keep_ids=True`); and `hidden` lists every path that was hidden, so a
hidden field is never read as an empty one. A Hue sign-in is three values
in a LedFX device's config — `username`, `clientkey`, `hue_application_id`
— and all three are secret names (`redact.SECRET_NAME`).

## A room take's deadline (`take.py`)

`room take` names 1 to 120 minutes, and the service keeps that deadline
itself. The attempt is written to `room-take.json` before Spectra is asked
(a deadline that cannot be written means no take), and a thread of its own
looks every 15 seconds and once at start:

- **Whose take it is** comes from the ownership record's history: a hold is
  named by the stamp of the `handover_commit` that began it. A room given
  back and taken again by somebody else is therefore never released at this
  service's deadline.
- **A take that did not answer yes** stays this service's only when the record,
  read right after, shows a handover that carries its id, landed or still under
  way. One that shows nothing, or a record that cannot be read, is let go and
  said (`nothing here releases it`): the next take is somebody else's. If the
  record later shows a hold that carries its id, the NOTE on that hold
  says that it may be this one. An attempt nobody settled and that came to
  nothing gets a NOTE (`was cut short`) after 3 minutes, and is forgotten.
- **What a take can claim** is only a handover that carries its own id. The
  service makes the id with the attempt and sends it as `request_id`, and
  Spectra writes it into the `handover_begin` row. The time is a second bound:
  it began within 3 minutes of the request (`take.BEGAN_WITHIN`; a real one
  needs about 50 seconds at the worst). By the time alone, somebody else's
  take right after a request that was lost would be released as this
  service's. The time the request goes out is written into the attempt just
  before it does
  (`posted`). An attempt without it, left by a service that died before it
  asked, claims nothing.
- **A yes** is judged by the record it carries, so a hold that began right
  after it is never taken for this one. It needs no id: a take that a Spectra
  from before the ids said yes to is released at its deadline too. A take
  that such a Spectra gave no answer to is never claimed; it is reported and
  held until `room release`. So Spectra is deployed with the ids before this
  service is installed.
- **At the deadline** the room is released, with a steps line and RELEASE,
  under the same one-run-at-a-time lock as every live call. While another run
  holds it, such as a deploy that restarts Spectra, the next look tries again.
  Nobody is asked: crew access, the testing switch and the sleeping switch
  gate a take, not its end. Global dry-run mode does hold it back.
- **A run that is really active** adds ten minutes at a time, with a NOTE
  each time: a night run (`GET /api/engine/status`), a capture
  queue (`GET /api/rooms/capture-queue`), and a capture run or a preview
  (`GET /api/test-session`, kinds `run` and `auto`). A *declared* test is not
  a run; it outlives the work it names. What cannot be read is not counted.
- **Four hours past the first deadline** (`take.LONGEST`) nothing more is
  added. The run that still says it is active is named in a NOTE every hour,
  and the room is released when it ends, or by `room release`. It is not
  released under the run: the run may be real, and the lights would change
  under it.
- **A release may fall in the night.** The deadline is kept at any hour, and
  a release puts the lights back as they were before the take. For a take
  begun in the evening that can mean lights that come on at night.
- **Anybody else's take** is reported once, as one NOTE that says who asked
  for it out of Spectra's own caller line in the journal (Home Assistant, a
  browser, a program), and is never touched. While a run is active it is
  that run's take and nothing is written; it is looked at again after.
- **A room that will not be released** (Spectra does not answer, refuses, or
  has a handover part way through) is said 3 minutes past the deadline and
  every hour after that, and tried again until it is. The same goes for a take
  whose `handover_commit` the record no longer shows: it keeps its last fifty
  rows.

Spectra answers a release 207 when the room was given back and a device did
not confirm it. `room release` and the deadline both count that as released,
and name the devices in the answer (`verified: false`) and in RELEASE.
`status` shows the take on file as `room_take`.

## What it writes down

- `/var/tmp/spectra-service/requests.log` — one line per call, public.
- `/var/tmp/spectra-service/steps.log` — one JSON line per restart, deploy,
  rollback, room take or release (at its deadline included), script, music
  action, kiosk update, emergency window, stand-down and come-back.
- `/var/tmp/spectra-service/emergency-commands.log` — append-only, every
  command of an emergency window.
- `~/.local/state/spectra-service/runs/` — a run record per change, with its
  undo.
- `~/.local/state/spectra-service/last-stand-down.json` — the report of the
  last live stand-down, mode 600, which `switch_state` reads back.
- `~/.local/state/spectra-service/room-take.json` — the take this service
  holds and its deadline, and the last hold of somebody else's it reported.
- `/home/javi/fleet-spotfx/state/parent-replies.status` — BEFORE / START /
  END / RELEASE for anything that touches his physical room, and NOTE for
  what the deadline found without being asked, in the same
  shape a crewmate writes, so firstmate reads a crew action the same way
  (fleet `AGENTS.md` section 9). `room release` and a come-back that lands
  write RELEASE, each when the room is back under its own owner.

Everything is redacted through `redact.scrub` before a byte is written.
`records.log` is the one record that **raises** when it cannot be written: a
yes nobody recorded is not a yes.

## Emergency mode

Report section 4, option A with option C's `emergency run` as the first
resort, on the defaults he took: **2 hours default, 8 maximum, his phone tap
only, self-closing, a closing message with the command count and the storage
diff.**

Four independent closers, because a window he forgot is the whole risk:

1. `RuntimeMaxSec=` set on the runner unit **before it starts** — systemd
   enforces it whatever this service or the agent does. A cap that cannot be
   set means no window at all.
2. a `systemd-run --on-active=` backstop that stops the unit at the
   deadline even if this service is not running then;
3. this service closes a lapsed window on the next call of any kind;
4. a minute-by-minute thread in the server does the same when nobody calls.

`emergency run` is the smaller hammer and is honest about it: the deny-list
(`config.EMERGENCY_DENIED`) catches the **plain forms** of what must not
happen and nothing more. A crewmate that writes a Python one-liner is not
stopped, exactly as DJ is not stopped today. It is the same trust he already
gives DJ, time-boxed and written down — not a wall, and it is not described
as one anywhere in the code.

## Secrets

Nothing in `ops/` holds a secret and a test enforces it:
`tests/test_spectra_service_no_secrets.py` walks `ops/`, the unit and the
installer and refuses any literal that `redact.looks_like_key` calls a key —
**the same predicate the service hides values with**, so the check and the
redactor cannot drift apart. Known-public constants (RFC 6455's websocket
GUID) are allow-listed by value with the reason. One test plants a real
GitHub-shaped token and asserts the check fails on it, so a predicate that
quietly stopped working would not pass silently.

The Home Assistant token is read at call time from
`~/.config/spectra-service/ha_token` (mode 600, outside this repository). It
is never an `Environment=` line in the unit, because the unit is checked into
a public repository. Absent, empty, or not this account's own file at mode
600 means every switch reads as unreadable, which every gate treats as
closed — the service degrades to **refusing**.
The switch's shared secret follows the same rule from its own file (see the
engine switch's calls above).

`redact.SECRET_NAME` holds the Hue sign-in names `clientkey` and
`application_id`/`application_key` beside `username`, because a client key
is 32 hex characters, which `PLAIN` passes as if it were a commit: only its
name can hide it, in `files` as in the export. A secret name's value is
kept when it is true, false or null, which cannot hold a secret — Disco
Lights' stand-down report says `no_hue_session_open: true`.

In text, which is all `files show` and `files find` hand over,
`redact.scrub_text` hides three things:

- **A `name = value` or `name: value` line whose name starts the line and is
  a secret name:** the rest of that line.
- **A quoted JSON member (`"clientkey": ...`) with a secret name, anywhere in
  a line:** its whole value, an object or a list included, over as many lines
  as it covers. Each of those lines stays, as `[hidden]`, so line numbers are
  the file's own. A string left open is hidden to the end of its line, and an
  object or a list left open, as at `show`'s size limit, to the end of the
  text. In text a true, false or null value is hidden as well.
- **A key-shaped word (`looks_like_key`), and the same word inside a JSON
  string's value:** the value is decoded and scrubbed as the text it stands
  for, so the layout of the file, an escape or JSON inside the string makes no
  difference. A member's name is left as it is. The rule is as blunt in JSON
  as in prose: a UUID or a long relative path is hidden too.

`files find` matches its words against the raw line and shows that line out of
the whole scrubbed text, cut at 300 characters afterwards. Scrubbing the line
alone would show a member below a secret name, and cutting first would show
the start of a key. It counts lines at line feeds only, as `grep -n` does,
because scrubbing never adds or drops one.

## Testing

`tests/spectra_service_fakes.py` swaps in `FakeSystem` (every command and
HTTP call recorded, answers canned), `FakeHA` (the two switches) and
`FakeTap` (his phone). Those three are the **only** path to systemd, Home
Assistant, the live apps, the kiosk and the network, which is why no test
can reach any of them; `build_service` additionally points the repo, state,
public, testing and channel paths at a `tmp_path`, and sets
`files_absolute: []` so `files` cannot walk his real home folder.

A verb that builds its own `subprocess` call, or reads
`config.FILES_ABSOLUTE` directly, defeats that isolation. Don't; go through
`System` and `files_view.absolute_roots`.

## The handbook `files` serves

`config.HANDBOOK_DIR` (`~/.local/share/spectra-service/handbook`, one entry
in `FILES_ABSOLUTE`) is a **published copy**, never the live DJ ->
Infinitary handbook source folder itself. `files` (`READ`, no gate) can
list and show whatever is in `HANDBOOK_DIR`; it never reaches the source
folder, which this repository does not name.

`scripts/publish_spectra_handbook.py` is how a copy gets there — javi-run
only, dry run by default, `--apply` to actually write:

```
python3 scripts/publish_spectra_handbook.py <source-folder> --apply
```

It copies only `.md`/`.txt` files, and only after a secrets scan of each one
(predicates `redact.py` also hides values with: a secret-named assignment
that starts its line, or a value shaped like a real key — JWT,
GitHub/Anthropic/Slack token, AWS key id, PEM private-key header, or a long
opaque mixed-character run). It does not read JSON as the redactor does: a
secret-named member later in a line, the lines below one, or a key-shaped
value that touches a comma or a bracket passes, and `files` hides it when it
shows the page. A file that fails the scan is **refused** outright —
not copied, not redacted — because a handbook page is meant to be read
whole; the fix is to edit the source, never to publish a partial page.
`--apply` replaces `HANDBOOK_DIR`'s contents with exactly what this run
found, so a page removed from the source does not linger in the published
copy. Nothing in this repository calls this script; nothing here installs,
restarts, or otherwise treats a merge as a publish (the same "merging is not
deploying" rule as everywhere else).

`FILES_CLOSED` and `redact.scrub` still apply to everything under
`HANDBOOK_DIR` exactly as to every other served folder — the publish
script's scan is an extra gate in front of it, not a replacement for it.

## Install

The installer is a dry run by default and **never** starts anything, creates
the Home Assistant helper, writes a token or changes a permission. The exact
owner commands, how to verify the read-only verbs from the `infinitary`
account, and what House must create are in the install runbook at the end of
`/home/javi/fleet-spotfx/data/dj-infinitary-transition/report.md`. The
switch's shared secret file is one more thing it never writes: its
"NOT DONE" list names it, and `stand_down` and `come_back` refuse until it
is there.

The starting config it writes names no Home Assistant address and no user id:
put `ha_url` and `owner_user_id` in it before starting. Without the address
every switch reads as unreadable, which counts as off.
