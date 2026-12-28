# Protocol: adding a new light effect

The repeatable checklist for taking a new visual from idea to "member of the
scene rotation". Model code on an existing effect of the same kind: a Matrix
(crystal) effect on `fish` or `blackhole`, a 1-D strip effect on `twinkle` or
`blackhole1d`.

Effects run only inside SPECTRA's render process (`fx/`), reached through the
ownership-gated write path (AGENTS.md's safety rules). The separate LedFX
program is retired: there is no LedFX web UI, no `ledfx` unit and no port
8888 to tune against, and nothing in this repo starts one.

## Workflow gate (IMPORTANT)

The work splits around a **manual tuning gate**:

1. **Phase 1 — the effect module.** Write it, register it by file, prove it
   offline. Then **tell Javi it is ready to tune and stop**.
2. **Phase 2 — backend prep** (safe to do while waiting): the registry entry,
   phase wiring, and the scene seeder *written but not run*.
3. **Gate:** Javi tunes the defaults live, in his room, and says done.
4. **Phase 3 — finish:** copy the tuned values into the defaults, run the
   seeder, update the Help page and the effect/scene skills, verify.

Scenes must NOT be seeded before the gate: the seeder bakes shape and
reactivity presets, and pre-gate values would fix untuned guesses into the
scene.

## Phase 1 — the effect module (`fx/effects/<name>.py`)

Effects are auto-discovered: `fx/device_model.py` imports every
`fx.effects.<module>` in turn, so there is no registration table to edit.

- A Matrix effect (the crystal) is `class <Name>2d(Twod, GradientEffect)`
  with `NAME` and `CATEGORY = "Matrix"`. See `fx/effects/fish.py`.
- A 1-D strip effect is `class <Name>(GradientEffect)`, with
  `CATEGORY = "Atmospheric"` or `"Classic"`, plus `AudioReactiveEffect` when
  it should hear the music. See `fx/effects/twinkle.py`.
- Each effect declares a `CONFIG_SCHEMA` (a voluptuous schema). Its keys are
  the live config the effect reads, and its defaults are the starting look.

**The strip phase layer.** A 1-D effect either joins the strip phase layer
(`fx/device_model.py`'s `STRIP_PHASE_EFFECTS`), which hands it charge, lull and
drop, the drop shockwave and the flare punch, or it is named in
`STRIP_PHASE_EXCEPTIONS` with its reason. `tests/test_strip_phase.py` holds
that partition, so an effect cannot be added without deciding whether the music
show drives it.

**Classify it in the skill manifest in the same change.** Add the module path
to `acknowledged_effect_gaps.files` in `.claude/skills/EFFECT_SCENE_MAP.json`.
`scripts/check_effect_scene_skills_current.py`, which runs in the test suite,
fails any registered effect listed in neither `effects` nor
`acknowledged_effect_gaps`. Phase 3 moves it out of the gap list.

Conventions (see `fx/effects/blackhole.py` and `fx/effects/fish.py`):

- **State that must survive config patches goes in `__init__`, not
  `do_once`.** `do_once` re-runs on every config change, so a per-frame ramp
  would reset mid-song. `config_updated` runs during `super().__init__`, so
  lazily created state there needs a `hasattr` guard.
- Audio: `frequency_range` (`POWER_FUNCS_MAPPING`) and an `impulse_decay`
  filter; `data.bpm_beat_now()` sets a `_beat_pending` flag consumed in `draw()`.
- `HIDDEN_KEYS`: `gradient_roll` (superseded by the effect's own spin) and
  `color_blend` (colours must update in place, since recreating the effect
  kills live state). `ADVANCED_KEYS`: `phase` and `phase_progress`, which stay
  visible so the arc can be scrubbed by hand.
- Prefer float params over `integer`, which sidesteps the int-tween coercion.
- Shared shape-param names where they fit (`x_offset`, `y_offset`,
  `blob_size`, `radius_scale`, `reverse`), because morphs address them as
  cross-effect sub-fields (see Phase 2).

**Charge/Lull/Drop** (the `phase` and `phase_progress` config pair). The
engine writes `{"phase": X, "phase_progress": 0.0}` instantly, then ramps
`phase_progress` from 0 to 1 over the event's ramp. In the effect:

- Edge-detect the phase key in `config_updated` (a pending flag consumed in
  `draw`). A fresh instance must baseline to `"none"`, so a stale persisted
  key cannot edge-fire.
- Orphan watchdog: `particle_handoff.phase_release_due()`. A charge or lull
  whose drop never arrives releases itself as a silent drop.
- The drop payoff resets itself with
  `self._apply_config({"phase": "none", "phase_progress": 0.0},
  validate=False, fire_event=False)`, so an identical later write edges again.
- Add the type to `PHASE_EFFECTS` in `fx/device_model.py` if it implements
  `phase`/`phase_progress`, so the events reach it.

**Optional — particle handoff.** Only if the effect should adopt or donate
on-screen particles across effect switches (`_handoff_snapshot`,
`_adopt_handoff`, `deactivate`; see `fx/effects/blackhole.py`). An effect that
does not need it leaves these out.

## Phase 2 — backend prep (while waiting for the gate)

- **`config/effect_params.json`** is the registry that drives morph aspects,
  label resolution, UI ranges and the scene setter's defaults. Under
  `effects.<type>`:
  - `params`: each user-facing param with `label` (reuse the shared labels such
    as "X Offset" or "Audio Band"), `type`, `min`/`max`, `aspect`
    (`shape`, `reactivity`, `color`, `bg_color` or `brightness`), and where
    needed `aspect_scale`, `distribute`, `flip_sign`, `scale_offset`, `accent`
    and `note`.
  - `defaults`: mirror the module's `CONFIG_SCHEMA` for now. Phase 3 replaces
    them with the tuned values.
  - Add the type to `morph.supported_effects`, unless the effect is
    deliberately outside the music show (the holiday looks are; see
    `STRIP_PHASE_EXCEPTIONS`).
  - **A `"motion": true` param's `min`/`max` is the house motion scale.** House
    lighting maps a fixture's `motion` hook linearly across the registered range
    (`spectra/services/house.py`'s `_apply_motion`: `lo + motion * (hi - lo)`),
    so the range decides what an existing house mode does to the effect as soon
    as it lands on a hooked fixture. Pick the range so the hook lands on the look
    you tuned, and assert that arithmetic in the effect's test. Widening a
    `max` later silently speeds up the live room.
- **Shape sub-field aliases.** Generic shape morphs speak in shared sub-fields
  (`edges`, `twist`, `blob_size`, `radius_scale`, `swirl`). If the effect's raw
  name differs, extend `_SHAPE_SUBFIELD_ALIASES` in `services/morph_compiler.py`
  (for example `blob_size` maps to `pupil_size` for `eye`).
- `GET /api/morph/aspects` on the SpotFX app (port 8000) should list the effect
  and its params once SpotFX has the change. DJ restarts SpotFX; the crew does
  not, until the takeover (see AGENTS.md's deploy recipe).
- **Write `scripts/seed_<name>_scene.py`**, modelled on
  `scripts/seed_dancers_scene.py`: deterministic `uuid5` ids, so re-running it
  upserts. **Do not run it yet.**

## Phase 3 — after Javi tunes

1. Copy the tuned values into the module's defaults, into the `defaults` in
   `config/effect_params.json`, and into the seeder's setter presets. Javi tunes
   in SPECTRA's own scene editor (the effect's device row on the scene) and
   previews the result on the room, so the values to copy are the ones he
   settled on there.
2. Run the seeder. It creates:
   - a "<Name> Scene Setter" composite with parallel nodes: the Matrix effect
     (an effect switch plus its shape and reactivity presets), the Strips
     sibling or designated 1-D effect, the Singles, and a colour-group node.
     Intensity-adaptive presets use `trigger_intensity` bindings.
   - a "<Name>" scene. Leave the Charge, Lull and Drop lanes empty: the phase
     events drive the effect's own choreography through `PHASE_EFFECTS`.
   - group membership, by the exact live names of the scene groups. A wrong
     name silently does nothing.
   - flares that briefly change a param: the flare reverts its own change, and
     the param orphan watchdog (`spectra/services/param_watchdog.py`) restores
     any change that was left behind.
3. **Help page** (part of the definition of done). Add the effect and the scene
   to `spectra/web/src/help/helpContent.ts` (AGENTS.md's help-content rule),
   then build the web app.
4. **Effect and scene skills** (part of the definition of done). Write
   `.claude/skills/<name>-effect/SKILL.md` and `.claude/skills/<scene>-scene/SKILL.md`,
   register both in `.claude/skills/EFFECT_SCENE_MAP.json` (the effect module
   and its instruments under `effects`, the scene's seeder under `scenes`; never
   one file under both), and remove the effect from `acknowledged_effect_gaps`.
   Then `python -m pytest tests/test_effect_scene_skills_current.py` must be clean.
5. Verify. Until the takeover, DJ restarts SPECTRA. Set the scene on the room,
   fire Charge, Lull and Drop, and watch SPECTRA's log for errors. Then ask Javi
   for his eye-check.

## Testing

1. **Offline, in the test suite.** Start a headless host with
   `fx.headless.start_headless_host`, attach the effect with
   `fx.headless.attach_effect`, and drive `draw()` through idle, beats and the
   full charge, lull and drop arc. Assert lit-pixel expectations, the phase
   self-reset, and that no value is NaN. `tests/test_fx_headless.py` and the
   existing per-effect files (for example `tests/test_fish.py`) show the pattern.
   Nothing in the suite touches a real light (AGENTS.md's safety rules).
2. **Registry and skills.** `tests/test_strip_phase.py` and
   `tests/test_effect_scene_skills_current.py` must pass.
3. **In the room.** Only after the gate, and only through SPECTRA's own write
   path. Phase 3, step 5 has the steps.
