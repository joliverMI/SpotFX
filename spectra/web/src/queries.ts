/** Data hooks for the SPECTRA app (react-query). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { apiDel, apiGet, apiPost, apiPostForm, apiPut, spotfxDel, spotfxGet, spotfxPost } from './api/client';
import { onSpectraMessage } from './api/spectraWs';
import { seedShowClockFromStatus } from './lib/showClock';
import type { HousePlanData, Spot } from './live/housePlan';
import type { LiveLayout } from './live/positions';
import type { RoomPlacement, RoomPose, RoomView } from './live/roomMap';
import type { CurvePoint } from './components/CurveEditor';
import type { HouseProgram, LightingStatus } from './house/types';
import type { HaScenesResult } from './lightshow/types';
import type { PreviewProgram } from './scenes/tabs/programStages';
import type { DropTimingInfo } from './scenes/tabs/dropMarkDrag';
import type {
  AmbientHueGroup, ColorWheelPosition, DeviceListing, DevicePreviewFavorites, DevicePreviewStatus,
  DeviceWriteResult, DriftProfile,
  EnergyTimeline, EngineStatus, FeedbackCapture, FeedbackEntry, FireResult, IntensityScaleMark,
  PreDropLooks, PreDropWindow, Registry,
  ReviewSession, ReviewTimeline, RoomColorState, RoomControlState, RoomControlsSaveResult,
  SceneSaveResult, SceneV2, SecondAccountState, SettingChangeEntry, SettingsMessageResult, SettingsRegistry, SonicAppliedChange,
  Liveness, SonicUsageSummary, SpectraTrigger, SpotColorSetCard, TestSessionStatus,
  LyricEventSettings, LyricEvents, LyricMatches, SungLabelEdit, SungLabelsPageData,
  TestbedEngineMarks, TestbedLyrics, TestbedMarks, TestbedPromoteRequest, TestbedPromoteResult,
  TestbedPromotionLogEntry, TestbedReferenceSet, TestbedSong, TestbedWaveform,
  TranscribeResult, UndoResult, WordShapePreview,
} from './types';

/* ── scenes ── */

export function useScenes() {
  return useQuery({
    queryKey: ['spectra-scenes'],
    queryFn: () => apiGet<SceneV2[]>('/scenes'),
  });
}

export function useSaveScene() {
  const qc = useQueryClient();
  return useMutation({
    // Typed because the answer CARRIES something the editor shows: the
    // save's advisory `warnings` (types.ts SceneSaveResult) — legal,
    // stored, and inert, never a refusal.
    mutationFn: (scene: SceneV2) => apiPost<SceneSaveResult>('/scenes', scene),
    onSuccess: (_d, scene) => {
      qc.setQueryData<SceneV2[]>(['spectra-scenes'], (old) => {
        if (!old) return old;
        return old.some((s) => s.id === scene.id)
          ? old.map((s) => (s.id === scene.id ? scene : s))
          : [...old, scene];
      });
      void qc.invalidateQueries({ queryKey: ['spectra-scenes'] });
    },
  });
}

export function useDeleteScene() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiDel(`/scenes/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['spectra-scenes'] }),
  });
}

export const fireScene = (id: string, intensity: number, dryRun = true) =>
  apiPost<FireResult>(`/scenes/${id}/fire`, { dry_run: dryRun, intensity });

/* ── registry / colour sets ── */

export function useRegistry() {
  return useQuery({
    queryKey: ['spectra-registry'],
    queryFn: () => apiGet<Registry>('/registry'),
    staleTime: 60_000,
  });
}

export function useWheelPositions() {
  return useQuery({
    queryKey: ['spectra-wheel-positions'],
    queryFn: () => apiGet<Record<string, ColorWheelPosition>>('/scenes/wheel-positions'),
    staleTime: 60_000,
  });
}

/** Full cards from the spot-effects surface (read + the one supported
 * opt-out toggle) — the S2 bridge formalizes this feed. */
export function useSpotColorSets() {
  return useQuery({
    queryKey: ['spot-color-sets'],
    queryFn: () => spotfxGet<SpotColorSetCard[]>('/color-sets'),
  });
}

export function useToggleSetOptOut() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (card: SpotColorSetCard) =>
      spotfxPost('/color-sets', { ...card, scene_v2_opt_out: !card.scene_v2_opt_out }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spot-color-sets'] }),
  });
}

/** Create/update a Set or a Group (§10) — spot-effects' own upsert-by-id
 * POST, the same endpoint useToggleSetOptOut already uses. */
export function useSaveColorSet() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (card: SpotColorSetCard) => spotfxPost('/color-sets', card),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spot-color-sets'] }),
  });
}

export function useDeleteColorSet() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => spotfxDel(`/color-sets/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spot-color-sets'] }),
  });
}

/** Gradient library (read-only) for fixed-colour pickers. */
export function useGradients() {
  return useQuery({
    queryKey: ['spot-gradients'],
    queryFn: () => spotfxGet<{ id: string; name: string; value: string }[]>('/gradients'),
    staleTime: 60_000,
  });
}

/* ── room-colour Preview (owner ask 2026-08-17) ──
 * Plain async functions, not mutations — ColorSetsPage.tsx drives these
 * directly off its own press/drag/unmount timing, not a click-triggered
 * mutation lifecycle. */

export interface PreviewStartResult {
  applied: boolean;
  virtuals: string[];
  hold: boolean;
  expires_in_s: number;
  /** True when the previewed card is marked Disabled — the preview still
   * ran (an explicit press always wins), and the contradiction is named
   * rather than silent. Same shape as Force Scene's own overrode_disabled. */
  overrode_disabled?: boolean;
}
export interface PreviewUpdateResult { applied: boolean; virtuals: string[]; }
export interface PreviewReleaseResult { reverted: boolean; }

export const startPreview = (card: SpotColorSetCard, hold: boolean) =>
  apiPost<PreviewStartResult>('/room-preview/start', { card, hold });

export const updatePreview = (card: SpotColorSetCard) =>
  apiPost<PreviewUpdateResult>('/room-preview/update', { card });

export const releasePreview = () =>
  apiPost<PreviewReleaseResult>('/room-preview/release', {});

/** Tab-close/reload release: `fetch` isn't reliably delivered from a
 * beforeunload handler, so this uses sendBeacon instead — fire-and-forget,
 * best-effort. The server-side auto-revert timer (5s tap / 60s hold) is
 * the backstop if even this never lands (a killed process, not just a
 * closed tab). */
export const releasePreviewBeacon = (): void => {
  try {
    navigator.sendBeacon('/spectra/api/room-preview/release',
      new Blob(['{}'], { type: 'application/json' }));
  } catch {
    // best-effort only
  }
};

/* ── flare scrubbing preview (owner ask, flares first — data/
   timeline-preview-scrub-flares-and-drop-sequences) ──
 * Plain async functions, not mutations — FlarePreviewOverlay.tsx drives
 * these off its own open/heartbeat/close lifecycle, the same shape the
 * room-colour Preview above uses. */

export interface FlarePreviewWrite {
  seq: number;
  at_s: number;
  kind: 'jump' | 'glide';
  virtual_id: string;
  effect_type: string;
  params: Record<string, unknown>;
  duration_ms: number;
}

export interface FlarePreviewTimeline {
  kind_name: string;
  kind_type: string;
  intensity: number;
  result: string;
  /** Both relative to the EARLIEST write (== the fire instant) — null
   * when the kind produced no writes at this intensity (an unregistered
   * param, or a colour-jump kind with no eligible sets). */
  animation_start_s: number | null;
  animation_end_s: number | null;
  duration_s: number;
  /** Where "the animation starts" is DRAWN — a fixed ruler-layout
   * position, computed server-side (spectra/services/flare_preview.
   * animation_anchor_s). trigger_mark_s is derived from it via the kind's
   * own trigger_offset_ms (HIS sign convention — see FlareKind.
   * trigger_offset_ms's docstring, spectra/models/scene.py): negative
   * offset fires earlier (mark to the right of anchor), positive fires
   * later (mark to the left), 0 = coincident. */
  animation_anchor_s: number;
  trigger_mark_s: number;
  /** The AUTOMATIC lead (ms) a real trigger fire would compute for this
   * exact kind — scene_response.kind_lead_ms, the fixed DICE_REROLL_GLIDE_MS
   * for a registry-smooth momentary param glide, or the intensity-scaled
   * color_rotate ramp, never a hardcoded number. 0 for a kind with neither. */
  lead_ms: number;
  /** Which of the three settled anchor families governs this kind's fire
   * (scene_response.kind_anchor_rule): 'switch_end' — the momentary flare
   * rule, the first switch's END lands on the mark, lead_ms > 0 possible;
   * 'drop_start' — the kind is attached ONLY to drop bands, so its fire
   * BEGINS on the mark and lead_ms is always 0. Decided by the classes the
   * kind's bands attach it to, never by the kind's own type. */
  anchor_rule: 'switch_end' | 'drop_start';
  /** The response classes whose bands attach this kind — empty when it is
   * declared but attached nowhere yet. Shown so the anchor rule above is
   * explainable by looking rather than a mystery. */
  attached_classes: string[];
  /** Where the live-fire loop actually issues its /fire call each cycle —
   * NOT animation_anchor_s. fire_at_s = animation_anchor_s - lead_ms/1000
   * (spectra/services/flare_preview.fire_at_s): his authored offset is
   * already baked into animation_anchor_s by construction of
   * trigger_mark_s's own formula, so this is the SAME target-then-lead
   * composition #172 established for SpectraTrigger.trigger_offset_ms,
   * with nothing left to add on top. Can be negative or exceed duration_s
   * — the loop's own modular real-time wraparound handles both, never
   * clamp this before scheduling against it. */
  fire_at_s: number;
  /** True when this kind is switched OFF (FlareKind.enabled === false) and
   * the preview ran it anyway — an explicit press always wins, and the
   * contradiction is NAMED rather than silently honoured (the Force-Scene
   * / colour-set Preview precedent). The overlay shows a banner. */
  overrode_disabled?: boolean;
  /** The fixtures this kind's writes reach (`lights`) and, by name, those a
   * Light Show "Flares off" step keeps the live fire from (`off`) — the
   * ruler draws every write, the room skips these (show_mods.
   * flares_off_among). Absent from an older backend. */
  flares_off?: { lights: number; off: string[] };
  /** How long the EFFECT's own animation lasts past the write, in ms, for
   * the kinds whose write is one instant poke (a Pulse flash's fade, a big
   * fish's crossing, a Sauron surge's burn-back) — and, for `word_shape`,
   * the whole form + hold + release envelope. null when the kind has no
   * animation of its own beyond its writes. Already folded into
   * animation_end_s whenever the kind produced writes; a `word_shape`
   * carries it even with NO writes, because the shape's timing is the
   * room's and not the fixture's (spectra/services/flare_preview.
   * word_shape_effect_ms). */
  effect_animation_ms?: number | null;
  /** THE SHAPE AND ITS ENVELOPE — set only for a `word_shape` kind (Word
   * Shapes row W2.1). The overlay's ruler draws "forms" from
   * fire_at_s to the trigger mark, then "holds" and "releases" from these
   * three times, and the shape picker sends the chosen one back as
   * openFlarePreview's `shape`. */
  word_shape?: WordShapePreview | null;
  writes: FlarePreviewWrite[];
}

export interface FlarePreviewFireResult {
  held: boolean;
  first_open?: boolean;
  fire_record?: Record<string, unknown>;
  /** True once the server's absolute MAX_HOLD_DURATION_S ceiling has fired
   * (spectra/services/flare_preview_hold.py — heartbeats can never push
   * this back out) and released the room on its own, reason
   * "max_duration"; or once the new engine ended the preview's hold
   * (another preview or a camera run took the lights), reason
   * "engine_ended" with `detail` saying why. FlarePreviewOverlay surfaces this rather than
   * silently letting the loop keep calling a no-op /fire. */
  expired?: boolean;
  reason?: string;
  detail?: string;
}

/** Computes the timeline ONLY — no live fire. Call on mount and whenever
 * intensity changes; the live fire is a separate call (fireFlarePreview),
 * timed by the frontend's own playhead loop to land on animation_anchor_s
 * each cycle, never here (see spectra/api/flare_preview.py's module
 * docstring for why open/fire split apart).
 *
 * `shape` (Word Shapes row W2.1) names which shape a `word_shape` kind
 * previews — the overlay's heart/star/diamond picker, read from the shape
 * library itself (GET /api/sung-labels' `shapes`). Omitted/undefined
 * previews the server's own default (scene_response.PREVIEW_SHAPE, heart);
 * every other kind type ignores it (spectra/api/flare_preview.
 * OpenRequest.shape). */
export const openFlarePreview = (sceneId: string, kindName: string, intensity: number,
                                 shape?: string | null) =>
  apiPost<FlarePreviewTimeline>('/flare-preview/open',
    { scene_id: sceneId, kind_name: kindName, intensity, shape: shape ?? null });

/** The live half — fires scene+kind for real and holds it. Called once
 * per loop cycle by FlarePreviewOverlay's playhead effect, not on open.
 * `shape` carries the Words picker's current choice (Word Shapes row W2.1)
 * so the room draws the shape the ruler is drawing, not the server's
 * default; ignored by every other kind type. */
export const fireFlarePreview = (sceneId: string, kindName: string, intensity: number,
                                 shape?: string | null) =>
  apiPost<FlarePreviewFireResult>('/flare-preview/fire',
    { scene_id: sceneId, kind_name: kindName, intensity, shape: shape ?? null });

export const heartbeatFlarePreview = () =>
  apiPost<{ active: boolean; remaining_s: number; expired?: boolean; reason?: string;
             detail?: string }>(
    '/flare-preview/heartbeat', {});

export const closeFlarePreview = () =>
  apiPost<{ active: boolean }>('/flare-preview/close', {});

/** Tab-close/reload release — same sendBeacon-over-fetch rationale as
 * releasePreviewBeacon above. */
/* ── transition + drop-sequence previews (2026-08-27) ──
 *
 * Same shape as the flare preview above, deliberately: /open computes a
 * timeline and arms the pause (no light changes), /fire runs ONE named
 * STEP live. Every time in these responses is computed server-side — the
 * overlay schedules against `cues[].at_s` and draws against the marker
 * fields; it never derives a moment of its own. heartbeat/close are the
 * SHARED ones (the hold is shared: one room, one hold at a time), so the
 * flare preview's heartbeatFlarePreview/closeFlarePreview keep working
 * unchanged for every preview.
 */

export interface PreviewCue {
  /** The step name to POST back to /fire when the playhead crosses at_s. */
  step: string;
  at_s: number;
  label: string;
}

export interface TransitionPreviewTimeline {
  from_scene_id: string;
  from_scene_name: string;
  to_scene_id: string;
  to_scene_name: string;
  intensity: number;
  duration_s: number;
  /** The transition's REAL, intensity-scaled crossfade — the same
   * entry_ramp_ms / global_transition_ms / scene_transition_ms chain
   * scene_compiler.fire_scene resolves. */
  crossfade_ms: number;
  /** WHERE in that crossfade the payoff lands: 0.5 for an ordinary pair
   * (his own midpoint generalization), a registered phased pair's own
   * 0.45 where one applies. When a thematic TRANSITION PROGRAM runs
   * instead of the crossfade (anchor_source 'program'), crossfade_ms is
   * the program's own length and anchor_frac its payoff (the infall's
   * ignition, the eruption's bloom). */
  anchor_frac: number;
  anchor_source: 'midpoint' | 'phased_pair' | 'program';
  /** A scene transition anchors its MIDDLE — the settled family. */
  anchor_rule: 'transition_middle';
  /** LEAD family: positive = EARLIER. anchor_frac x crossfade_ms. */
  lead_ms: number;
  animation_anchor_s: number;
  trigger_mark_s: number;
  fire_at_s: number;
  animation_start_s: number;
  animation_end_s: number;
  cues: PreviewCue[];
  target_writes: { virtual_id: string; effect_type: string }[];
  /** The thematic transition program's named stages on this ruler, or
   * null for an ordinary crossfade. */
  program?: PreviewProgram | null;
}

export interface PhasePreviewMark {
  event_class: 'charge' | 'lull' | 'drop';
  mark_s: number;
  fire_at_s: number;
  ramp_start_s: number;
  ramp_end_s: number;
  hang_end_s: number;
  ramp_ms: number;
  /** What is left of the gap once the ramp finishes — his own spec, "hang
   * for just a moment, maybe 10% of the lull time". Always 0 for a drop. */
  hang_ms: number;
  gap_ms: number | null;
  stretched: boolean;
  /** The band's authored FlareKind.trigger_offset_ms, aggregated (min over
   * every enabled kind's offset, zero included). Read-only here — a
   * band's offset is an aggregate over however many kinds it attaches, so
   * dragging would have to pick one to write to; a kind's own offset is authored per-kind in the flare
   * preview's own marker. */
  trigger_offset_ms: number;
  /** The DROP TIMING OFFSET applied to this mark (spectra/services/
   * drop_timing.py): negative = earlier. Non-zero only on the drop. */
  drop_timing_offset_ms: number;
  /** Where the mark would sit WITHOUT the drop timing offset — the music's
   * own drop moment, which the drop mark's drag measures its offset from.
   * Equal to mark_s on the charge and lull. */
  music_mark_s?: number;
  lead_ms: number;
  anchor_rule: 'switch_end' | 'drop_start';
}

export interface PhasePreviewTimeline {
  scene_id: string;
  scene_name: string;
  intensity: number;
  duration_s: number;
  gaps: { charge: number; lull: number };
  hang_fraction: number;
  /** THE DROP TIMING OFFSET in force for this scene (drop_timing.py):
   * `offset_ms` as set (the scene's own, else the room's), `applied_ms` as
   * actually moved on this ruler (never closer than 100 ms to its lull). */
  drop_timing: DropTimingInfo;
  marks: PhasePreviewMark[];
  cues: PreviewCue[];
  /** Virtuals the vendored phase machinery will actually reach. Empty
   * means this scene has no phase-capable effect live and the sequence
   * would drive nothing — say so rather than loop an invisible preview. */
  phase_targets: string[];
  /** THE DROP-LED SCENE SWITCH the resolver would make here, for a scene
   * that has grown stale (spectra/services/drop_switch.py): target,
   * moment, hand-off, what the lull is told, and where on this ruler the
   * cut lands (cut_s). Null when the preview was asked not to show it. */
  drop_switch: SequencePreviewSwitch | null;
  /** THE PRE-DROP this preview was asked to try (predrop plan step 5) —
   * null when its kind switch is off, absent from an older server. */
  pre_drop?: SequencePreviewPreDrop | null;
}

/** The pre-drop on the drop-sequence preview's ruler: its kind and gap,
 * where it sits (mark_s), the scene's window for that kind, whether this
 * scene plays it and why, and — for an effect that plays pre-drops — the
 * lull those effects build to it (null while none does). */
export interface SequencePreviewPreDrop {
  kind: 'spike' | 'intro';
  gap_ms: number;
  mark_s: number;
  /** null when the scene has no window for the kind */
  window: PreDropWindow | null;
  plays: boolean;
  /** pre_drop_play's reason word: plays, kind_off, gap_below_min,
   * gap_above_max, too_soon_after_lull, no_scene or unknown_kind */
  reason: string;
  sentence: string;
  told: string[];
  member_lull: { ramp_ms: number; breath_at_s: number; breath_s: number } | null;
}

/** What the drop-sequence preview sends about the pre-drop: which kind to
 * try (null = none) and how far before the drop, plus the scene DRAFT's own
 * windows and per-entry looks, so an unsaved Phase-tab edit plays at once —
 * the drop timing's own overlay rule. */
export interface SequencePreviewPreDropRequest {
  pre_drop_kind: 'spike' | 'intro' | null;
  pre_drop_gap_ms: number;
  pre_drop_spike: PreDropWindow;
  pre_drop_intro: PreDropWindow;
  pre_drop_looks: Record<string, PreDropLooks>;
}

export interface SequencePreviewSwitch {
  switch: boolean;
  reason: string;
  sentence: string;
  to_scene_name: string | null;
  to_effect: string | null;
  handoff: string | null;
  moment: 'drop' | 'charge_start' | 'charge_flare' | 'after_drop' | 'next_hit' | null;
  cut_s: number | null;
  lull_told?: { keep: number; next: Record<string, string> };
  /** A cut that runs a thematic transition program on the mark: its
   * named stages from the cut, in seconds on this ruler. */
  program?: PreviewProgram | null;
}

export interface PreviewFireResult extends FlarePreviewFireResult {
  step?: string;
}

export const openTransitionPreview = (
  toSceneId: string, fromSceneId: string | null, intensity: number) =>
  apiPost<TransitionPreviewTimeline>('/preview/transition/open',
    { to_scene_id: toSceneId, from_scene_id: fromSceneId, intensity });

export const fireTransitionPreview = (
  toSceneId: string, fromSceneId: string | null, intensity: number, step: string) =>
  apiPost<PreviewFireResult>('/preview/transition/fire',
    { to_scene_id: toSceneId, from_scene_id: fromSceneId, intensity, step });

/** `dropTimingMs`: the scene DRAFT's own drop timing offset (a number, or
 * null for the room's) — sent so the preview shows an unsaved drag of the
 * drop mark; `undefined` = the stored scene's value. `preDrop`: the
 * pre-drop to try and the draft's windows and looks (absent = none sent). */
export const openSequencePreview = (
  sceneId: string, intensity: number, chargeGapMs: number, lullGapMs: number,
  dropSwitch = true, dropTimingMs?: number | null, preDrop?: SequencePreviewPreDropRequest) =>
  apiPost<PhasePreviewTimeline>('/preview/sequence/open',
    { scene_id: sceneId, intensity, charge_gap_ms: chargeGapMs, lull_gap_ms: lullGapMs,
      drop_switch: dropSwitch,
      ...(dropTimingMs !== undefined ? { drop_timing_offset_ms: dropTimingMs } : {}),
      ...(preDrop ?? {}) });

export const fireSequencePreview = (
  sceneId: string, intensity: number, chargeGapMs: number, lullGapMs: number, step: string,
  dropSwitch = true, dropTimingMs?: number | null, preDrop?: SequencePreviewPreDropRequest) =>
  apiPost<PreviewFireResult>('/preview/sequence/fire',
    { scene_id: sceneId, intensity, charge_gap_ms: chargeGapMs,
      lull_gap_ms: lullGapMs, step, drop_switch: dropSwitch,
      ...(dropTimingMs !== undefined ? { drop_timing_offset_ms: dropTimingMs } : {}),
      ...(preDrop ?? {}) });

export const closeFlarePreviewBeacon = (): void => {
  try {
    navigator.sendBeacon('/spectra/api/flare-preview/close',
      new Blob(['{}'], { type: 'application/json' }));
  } catch {
    // best-effort only
  }
};

/* ── sequencer ── */

export interface CurveProfile { id: string; name: string; points: CurvePoint[]; }

export interface SelectorEntry {
  curve_ref: string | null;
  inline_points: CurvePoint[] | null;
  genre_mult: Record<string, number>;
}

export interface AffinityEdge { from_id: string; to_id: string; mult: number; }

export interface SequencerConfig {
  enabled: boolean;
  change_mode: 'transition' | 'timed' | 'both';
  base_dwell_s: number;
  entries: Record<string, SelectorEntry>;
  affinity: AffinityEdge[];
  flare_entries: Record<string, SelectorEntry>;
  color_set_entries: Record<string, SelectorEntry>;
  wheel_travel_curve: string | null;
}

export interface SequencerStatus {
  enabled: boolean;
  change_mode: string;
  next_change_source: string;
  deferred_by: string | null;
  bridge_connected: boolean;
  active_scene_id: string | null;
  active_scene_name: string | null;
  /** Minimum dwell (spectra/services/dwell.py, 2026-08-20) — process-global,
   * fed by EVERY real fire, not just this sequencer's own rolls. null
   * fields mean nothing is tracked yet (cold start, or a restart with no
   * fire since). */
  dwell: {
    active_scene_id: string | null;
    active_scene_name: string | null;
    dwell_seconds: number | null;
    remaining_s: number | null;
  };
  last_pick: {
    picked_id: string | null;
    picked_name: string | null;
    rung: string;
    intensity: number;
    factors: Record<string, { curve: number; genre: number; affinity: number; score: number }>;
    source: string;
    at: number;
  } | null;
  last_moment: { source: string; result: string; at: number } | null;
  color: {
    active_set_id: string | null;
    active_set_name: string | null;
    wheel_position_deg: number | null;
    last_pick: {
      picked_id: string | null;
      picked_name: string | null;
      kept_set_id: string | null;
      rung: string;
      /** curve/genre/wheel/group/score per candidate at the FULL rung —
       * "group" is the resolved product of every enclosing Colour Group's
       * own curve (1.0 when the set is in no group / every enclosing
       * group defaulted to flat) — the observability the compounding
       * multiply needs so a starved set is explainable, not a mystery. */
      factors: Record<string, { curve: number; genre: number; wheel: number; group: number; score: number }>;
      /** POOL EXHAUSTED (owner ask 2026-08-25's safety half): nothing was
       * eligible at all, so the room KEPT its colours. The outcome is
       * always safe (a room is never left with nothing to pick) but must
       * never be silent — `pool` names how many of his sets are currently
       * Disabled, the one cause he can act on. */
      pool_exhausted?: boolean;
      pool?: { sets: number; disabled: number; eligible: number };
    } | null;
  };
}

export function useSequencerCurves() {
  return useQuery({
    queryKey: ['spectra-seq-curves'],
    queryFn: () => apiGet<Record<string, CurveProfile>>('/sequencer/curves'),
  });
}

export function useSequencerConfig() {
  return useQuery({
    queryKey: ['spectra-seq-config'],
    queryFn: () => apiGet<SequencerConfig>('/sequencer/config'),
  });
}

export function useSequencerStatus() {
  return useQuery({
    queryKey: ['spectra-seq-status'],
    queryFn: () => apiGet<SequencerStatus>('/sequencer/status'),
    refetchInterval: 5000,
  });
}

export function useIntensityHistogram() {
  return useQuery({
    queryKey: ['spectra-intensity-histogram'],
    queryFn: () => apiGet<{ bins: number; counts: number[]; total: number }>('/sequencer/intensity-histogram'),
    staleTime: 300_000,
  });
}

export function useSaveCurves() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (curves: Record<string, CurveProfile>) => apiPut('/sequencer/curves', curves),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-seq-curves'] }),
  });
}

/* ── two-dimensional drift gradient (owner ask 2026-08-20) ── */

/** One saved 2D drift gradient — top/bottom are each the SAME "#rrggbb
 * solid or linear-gradient(...)" string every colour value in this app
 * already uses, so each edge reuses ColorGradientPicker verbatim (his ask:
 * "the UI should be very similar to the current gradient picker, just
 * make it a square"). x_mode is "part of the setting stored with the
 * gradient": bounce or loop along the x (time) axis. */
export interface DriftGradientProfile {
  id: string;
  name: string;
  top: string;
  bottom: string;
  x_mode: 'loop' | 'bounce';
}

export function useGradient2dProfiles() {
  return useQuery({
    queryKey: ['spectra-gradient2d'],
    queryFn: () => apiGet<Record<string, DriftGradientProfile>>('/gradients2d'),
  });
}

export function useSaveGradient2dProfiles() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (profiles: Record<string, DriftGradientProfile>) =>
      apiPut('/gradients2d', profiles),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-gradient2d'] }),
  });
}

/** Curve-attachment mutation: round-trips the STORED config and rewrites
 * only field[entryId]'s curve fields — relationships stay agent-owned.
 * field defaults to 'entries' (the scene selector, original behaviour);
 * pass 'color_set_entries' to attach a curve to a colour SET or GROUP card
 * instead — same dict, same reuse the owner asked for (a Group's curve is
 * just another entry here, keyed by the Group's own card id).
 *
 * 'dwell_curve' (2026-08-20, minimum dwell) is a THIRD, structurally
 * different path: not a SequencerConfig dict entry at all, but a single
 * nullable field directly on the SceneV2 named by entryId — round-trips
 * /scenes instead. 'none' here means "no override — his default 16s/4s
 * curve" (dwell_curve: null), never "not sequenced" (a per-scene minimum
 * always means something); 'flat' means an explicit flat 1.0-SECOND
 * minimum, authored as an inline one-point curve rather than the sentinel
 * null the default uses, so it stays a real, editable, distinct choice
 * from "no override" once picked. */
export function useAttachCurve(field: 'entries' | 'color_set_entries' | 'dwell_curve' = 'entries') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      entryId: string;
      attachment:
        | { kind: 'none' }
        | { kind: 'flat' }
        | { kind: 'profile'; profileId: string }
        | { kind: 'inline'; points: CurvePoint[] };
    }) => {
      if (field === 'dwell_curve') {
        const scenes = await apiGet<SceneV2[]>('/scenes');
        const scene = scenes.find((s) => s.id === args.entryId);
        if (!scene) throw new Error(`scene ${args.entryId} not found`);
        const dwell_curve =
          args.attachment.kind === 'none' ? null
          : args.attachment.kind === 'flat' ? { curve_ref: null, inline_points: [{ x: 0, y: 1 }] }
          : args.attachment.kind === 'profile' ? { curve_ref: args.attachment.profileId, inline_points: null }
          : { curve_ref: null, inline_points: args.attachment.points };
        return apiPost('/scenes', { ...scene, dwell_curve });
      }
      const config = await apiGet<SequencerConfig>('/sequencer/config');
      const map = config[field];
      const { [args.entryId]: existing, ...rest } = map;
      if (args.attachment.kind === 'none') {
        return apiPut('/sequencer/config', { ...config, [field]: rest });
      }
      const entry: SelectorEntry = existing ?? {
        curve_ref: null, inline_points: null, genre_mult: {},
      };
      const curve =
        args.attachment.kind === 'profile'
          ? { curve_ref: args.attachment.profileId, inline_points: null }
          : args.attachment.kind === 'inline'
            ? { curve_ref: null, inline_points: args.attachment.points }
            : { curve_ref: null, inline_points: null };
      return apiPut('/sequencer/config', {
        ...config,
        [field]: { ...rest, [args.entryId]: { ...entry, ...curve } },
      });
    },
    onSuccess: () => void qc.invalidateQueries({
      queryKey: field === 'dwell_curve' ? ['spectra-scenes'] : ['spectra-seq-config'],
    }),
  });
}

/* ── journey / drift profiles ── */

export function useRoomJourney() {
  return useQuery({
    queryKey: ['spectra-room-journey'],
    queryFn: () => apiGet<RoomColorState>('/room-journey'),
    staleTime: 30_000,
  });
}

export function useDriftProfiles() {
  return useQuery({
    queryKey: ['spectra-drift-profiles'],
    queryFn: () => apiGet<Record<string, DriftProfile>>('/drift-profiles'),
  });
}

export function useSaveDriftProfiles() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (profiles: Record<string, DriftProfile>) => apiPut('/drift-profiles', profiles),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-drift-profiles'] }),
  });
}

/* ── room controls (brightness multiplier / ambient / global transition) ── */

export function useRoomControls() {
  return useQuery({
    queryKey: ['spectra-room-controls'],
    queryFn: () => apiGet<RoomControlState>('/room-controls'),
    staleTime: 10_000,
  });
}

export function useSaveRoomControls() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (state: RoomControlState) =>
      apiPut<RoomControlsSaveResult>('/room-controls', state),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-room-controls'] }),
  });
}

/** The second Spotify account's switch (spectra/api/second_account.py).
 * Polled gently so a change made elsewhere (another tab, later Home
 * Assistant) reaches the Settings card without a reload. */
export function useSecondAccount() {
  return useQuery({
    queryKey: ['spectra-second-account'],
    queryFn: () => apiGet<SecondAccountState>('/second-account'),
    refetchInterval: 15_000,
  });
}

export function useSetSecondAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      apiPut<SecondAccountState>('/second-account', { enabled, source: 'settings-page' }),
    onSuccess: (st) => qc.setQueryData(['spectra-second-account'], st),
  });
}

/** Force Scene/Force Colour's own state can change without this browser
 * having made the PUT — the Light Show, Sonic, or another tab can all
 * flip the pin (every one of them goes through room_controls.apply_patch,
 * the one choke point that broadcasts this). useRoomControls() above has
 * no poll (only a staleTime, refetched on focus/invalidation), so without
 * this the top bar's lock icon kept showing a pin that had already been
 * turned off elsewhere — his 2026-10-08 report. Folds the pushed fields
 * straight into the SAME cache entry useRoomControls() reads, the
 * useAmbientStatusPush() precedent. Mount once, high in the tree. */
export function useRoomControlsForcePush() {
  const qc = useQueryClient();
  useEffect(() => onSpectraMessage((msg) => {
    if (msg.type !== 'room_controls_force') return;
    const { type: _type, ...force } = msg as Record<string, unknown>;
    qc.setQueryData<RoomControlState>(['spectra-room-controls'], (prev) => (
      prev ? { ...prev, ...force } as RoomControlState : prev));
  }), [qc]);
}

/** The ambient_hue_group_ids picker's data source — every live Hue area
 * Ambient can be scoped to (spectra/services/ambient.py's list_groups()).
 * Topology is stable once the room is up, so this doesn't need the 3s
 * poll useEngineStatus uses. */
export function useAmbientHueGroups() {
  return useQuery({
    queryKey: ['spectra-ambient-hue-groups'],
    queryFn: () => apiGet<{ groups: AmbientHueGroup[] }>('/room-controls/ambient-groups'),
    staleTime: 30_000,
  });
}

/** The Light Show's "Activate HA scene" step's picker — his live Home
 * Assistant scenes (GET /api/light-show/ha-scenes), never cached as long
 * as useAmbientHueGroups above: he can make or rename a scene in HA at
 * any time, and the whole point of fetching live is to see it without a
 * SPECTRA-side list to keep in sync. */
export function useHaScenes() {
  return useQuery({
    queryKey: ['spectra-light-show-ha-scenes'],
    queryFn: () => apiGet<HaScenesResult>('/light-show/ha-scenes'),
    staleTime: 10_000,
  });
}

/* ── device preview ── */

export function useDevicePreviewFavorites() {
  return useQuery({
    queryKey: ['spectra-device-preview-favorites'],
    queryFn: () => apiGet<DevicePreviewFavorites>('/device-preview/favorites'),
    staleTime: 10_000,
  });
}

export function useSaveDevicePreviewFavorites() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (favorite_virtual_ids: string[]) =>
      apiPut<DevicePreviewFavorites>('/device-preview/favorites', { favorite_virtual_ids }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-device-preview-favorites'] }),
  });
}

/** Every in-use fixture's shape and stream cells — the Live view's Layout,
 * and the top-bar strip's own stage (expanded mode draws it with the same
 * renderer; see live/useLiveStageCanvas.ts) — plus which ones are currently
 * HELD at a Hue Hold colour (`held`, per fixture and per virtual) so a
 * frozen Hue bulb draws its real colour instead of its driving virtual's
 * live render. Polled (shape rarely changes; `held` can, on a house mode
 * "Set" press) so that override shows up without a manual refetch. The
 * strip fetches this unconditionally, collapsed or expanded, since even a
 * collapsed swatch needs `held` to draw a frozen Hue bulb's real colour.
 * `enabled` is here for a future caller that genuinely wants to skip it. */
export function useDevicePreviewLayout(enabled = true) {
  return useQuery({
    queryKey: ['spectra-device-preview-layout'],
    queryFn: () => apiGet<LiveLayout>('/device-preview/layout'),
    refetchInterval: 5000,
    enabled,
  });
}

/** The Live view's Room map: the camera poses that have something to draw. */
export function useRoomViewPoses(enabled: boolean) {
  return useQuery({
    queryKey: ['spectra-room-view-poses'],
    queryFn: () => apiGet<{ poses: RoomPose[] }>('/room-view/poses'),
    enabled,
  });
}

/** One pose's view: glows, pieces and his hand placements. */
export function useRoomView(poseId: string | null) {
  return useQuery({
    queryKey: ['spectra-room-view', poseId],
    queryFn: () => apiGet<RoomView>(`/room-view?pose=${encodeURIComponent(poseId ?? '')}`),
    enabled: !!poseId,
  });
}

/** Merge hand placements into a pose's store (null removes one). */
export const putRoomViewPlacements = (poseId: string, placements: Record<string, RoomPlacement | null>) =>
  apiPut<{ pose_id: string; placements: Record<string, RoomPlacement> }>(
    `/room-view/placements/${encodeURIComponent(poseId)}`, { placements });

/** The Live view's House plan: the house map export and his changes to it. */
export function useHousePlan() {
  return useQuery({
    queryKey: ['spectra-house-plan'],
    queryFn: () => apiGet<HousePlanData>('/house-plan'),
  });
}

/** One press: every light given moves together and undoes together. */
export const putHousePlanChanges = (changes: Record<string, Spot>) =>
  apiPut<HousePlanData>('/house-plan/changes', { changes });
export const undoHousePlan = () => apiPost<HousePlanData>('/house-plan/undo');

export const pauseDevicePreview = () => apiPost<DevicePreviewStatus>('/device-preview/pause');
export const resumeDevicePreview = () => apiPost<DevicePreviewStatus>('/device-preview/resume');

/* ── engine (S2) ── */

/** The evolution engine's live surface — display only (the strip on the
 * Scenes page and the Drift tab's live positions read this). */
export function useEngineStatus() {
  return useQuery({
    queryKey: ['spectra-engine-status'],
    queryFn: () => apiGet<EngineStatus>('/engine/status'),
    refetchInterval: 3000,
  });
}

/** THE ONE SHOW CLOCK's poll-side backstop (lib/showClock.ts): every time
 * this 3 s poll lands, feed its `bridge.track.show_clock_ms` into the
 * module-level clock anchor — same push-plus-poll-backstop shape as
 * useAmbientStatusPush, applied to the show clock instead of ambient
 * phase. Mount once, high in the tree, beside useAmbientStatusPush. */
export function useShowClockSeed() {
  const { data } = useEngineStatus();
  useEffect(() => {
    seedShowClockFromStatus(data?.bridge.track ?? null);
  }, [data]);
}

/** The merged "what will fire" list for one song (spectra/api/upcoming.py
 * — song-layout-plan §4/§7/§12), the single source for the global song
 * timeline / Home's editable copy's markers and next-event box. */
export function useUpcoming(uri: string | null, limit = 50) {
  return useQuery({
    queryKey: ['spectra-upcoming', uri, limit],
    queryFn: () => apiGet<import('./components/songStrip').UpcomingResponse>(
      `/upcoming?uri=${encodeURIComponent(uri!)}&limit=${limit}`),
    enabled: !!uri,
    refetchInterval: 15_000,
    retry: false,
  });
}

/** Ambient's PUSHED phase (spectra/services/ambient_music_gate.py's
 * contract: intent/phase must update within 1s of any change, which the 3s
 * poll above cannot promise). The gate broadcasts {type: "ambient_status",
 * ...} — the identical payload the poll's own `ambient` key carries — at
 * every transition start, end and cancel; this folds it straight into the
 * SAME query cache entry, so every existing reader of useEngineStatus()
 * sees the new phase immediately and there is no second source of truth to
 * keep in sync. Mount once, high in the tree. */
export function useAmbientStatusPush() {
  const qc = useQueryClient();
  useEffect(() => onSpectraMessage((msg) => {
    if (msg.type !== 'ambient_status') return;
    const { type: _type, ...ambient } = msg as Record<string, unknown>;
    qc.setQueryData<EngineStatus>(['spectra-engine-status'], (prev) => (
      prev ? { ...prev, ambient: ambient as unknown as EngineStatus['ambient'] } : prev));
  }), [qc]);
}

/** The Light Show bar slot's own live feed (LightShowStrip.tsx) — folds
 * the server's `{"type": "light_show", ...brief}` push (spectra/services/
 * show_arms.py, spectra/api/light_show.py) into `useEngineStatus()`'s own
 * `light_show` key, and `{"type": "light_show_sequence", "run": ...}`
 * into `useSequenceRunStatus()`'s cache entry (timeline/queries.ts) — the
 * same "one cache entry, pushed OR polled" shape `useAmbientStatusPush`
 * above already established. Mount once, high in the tree. */
export function useLightShowBriefPush() {
  const qc = useQueryClient();
  useEffect(() => onSpectraMessage((msg) => {
    if (msg.type !== 'light_show') return;
    const { type: _type, ...brief } = msg as Record<string, unknown>;
    qc.setQueryData(['spectra-engine-status'], (prev: unknown) => (
      prev ? { ...(prev as Record<string, unknown>), light_show: brief } : prev));
  }), [qc]);
}
export function useLightShowSequencePush() {
  const qc = useQueryClient();
  useEffect(() => onSpectraMessage((msg) => {
    if (msg.type !== 'light_show_sequence') return;
    const run = (msg as { run: unknown }).run;
    qc.setQueryData(['light-show-sequence-run'], (prev: unknown) => (
      prev ? { ...(prev as Record<string, unknown>), run } : prev));
  }), [qc]);
}

/* ── status ── */

export interface AppStatus {
  /** Why the House plan cannot be shown or saved; null when it can. */
  house_plan_problem?: string | null;
  app: string;
  increment: string;
  scenes: number;
  sequencer_enabled: boolean;
  bridge_connected: boolean;
  engine_dark: boolean;
  light_ownership: string;
  room_journey_degrees_per_min: number;
  room_wheel_position_deg: number | null;
}

export function useAppStatus() {
  return useQuery({
    queryKey: ['spectra-status'],
    queryFn: () => apiGet<AppStatus>('/status'),
    refetchInterval: 10_000,
  });
}

/* ── light ownership / the panic release ── */

/** One light the last take-back/resume could not bring up (spectra/
 * services/activation_report.py SkippedDevice.to_json). `why` is the
 * sentence he reads; `reason` the verifier's raw text; `still_dark`
 * flips false the moment a recheck confirms the light driving. */
export interface SkippedLight {
  device_id: string;
  name: string;
  kind: 'unresolved' | 'unreachable' | 'not-receiving' | string;
  why: string;
  reason: string;
  address: string | null;
  first_seen_wall: number;
  last_checked_wall: number;
  last_checked_age_s: number;
  recovered_wall: number | null;
  recovered_age_s: number | null;
  still_dark: boolean;
  retries: number;
}

/** The activation report (spectra/services/activation_report.py
 * ActivationReport.to_json): what the last activation of the live stack
 * brought up and what it had to skip. null while the stack is down or
 * nothing was recorded. Owner ruling 2026-08-21: a take-back from
 * `released` commits over an unreachable light instead of aborting to
 * darkness — and the skipped light must be VISIBLE, not only logged. */
export interface ActivationReport {
  source: 'take-back' | 'resume' | string;
  at_wall_ms: number;
  age_s: number;
  partial: boolean;
  expected_virtuals: number;
  up_virtuals: number;
  devices_total: number;
  devices_skipped: number;
  devices_still_dark: number;
  skipped: SkippedLight[];
  virtual_gaps: Record<string, string>;
  summary: string;
  recheck_interval_s: number;
}

/** GET /spectra/api/ownership → `dark_fixtures` (the server's own
 * `dark_fixture_watch.status()`): a fixture SPECTRA is STREAMING TO right
 * now that reads back dark or gone. Distinct from ActivationReport above,
 * which is a snapshot of one activation and by construction can never
 * notice a light that was fine and then went (his tv-backlight, twice). */
export interface DarkFixture {
  device_id: string;
  name: string;
  address: string | null;
  kind: 'unreachable' | 'not-receiving' | 'switched-off' | 'blacked-out' | string;
  why: string;
  reason: string;
  reads: number;
  dark_for_s: number;
  first_seen_age_s: number;
  last_checked_age_s: number;
  faulted: boolean;
  faulted_age_s: number | null;
}

export interface DarkFixtureStatus {
  faults: DarkFixture[];
  fault_count: number;
  watching: DarkFixture[];
  faults_total: number;
  last_sweep_age_s: number | null;
  sweep_interval_s: number;
  fault_after_s: number;
  summary: string;
}

/** GET /spectra/api/ownership → `second_writers` (the server's own
 * `ownership_reconciler.status()`, repaired HOUS-372-18): one of SPECTRA's
 * own WLEDs reporting that realtime data is arriving from an address that
 * is NOT this host, while the record says SPECTRA owns the room. It WARNS
 * and never changes a light — no release, no write, no restart. A lent or
 * voice-borrowed fixture is skipped, and a second program on SPECTRA's own
 * computer is still missed because it shares this host's address. */
export interface SecondWriter {
  device_id: string;
  name: string;
  address: string | null;
  /** The foreign address the fixture reported in `lip`. */
  lip: string;
  why: string;
  reason: string;
  passes: number;
  /** Consecutive passes that READ this fixture and found only this host. At
   * `clear_after_clean_passes` the finding is dropped; an unread pass is
   * neither clean nor a finding and does not touch it. */
  clean_passes: number;
  /** Since the last pass that READ this light, clean or found — the clock
   * the episode gap is measured from. */
  last_read_age_s: number;
  /** Episodes this fixture has had, counting the current one — a finding
   * older than `episode_gap_s` starts a fresh one, so `seen_for_s` never
   * counts hours in which nobody could read the light. */
  episodes: number;
  seen_for_s: number;
  first_seen_age_s: number;
  last_seen_age_s: number;
  warned: boolean;
  warned_age_s: number | null;
}

export interface SecondWriterStatus {
  warnings: SecondWriter[];
  warning_count: number;
  watching: SecondWriter[];
  warnings_total: number;
  recent: Record<string, unknown>[];
  last_pass: {
    gate: string | null;
    checked: number;
    found: string[];
    skipped: Record<string, string>;
    unchecked: string[];
    /** Standing findings that read clean this pass but have not yet had
     * enough clean passes in a row to be dropped: device id → how many. */
    clearing: Record<string, number>;
    /** What the read itself cost, so the real cadence can be read rather
     * than assumed: passes land `pass_sleep_s` + this apart. */
    took_s: number;
  } | null;
  last_pass_age_s: number | null;
  tick_s: number;
  warn_after_s: number;
  min_bad_passes: number;
  reads_per_pass: number;
  read_spacing_s: number;
  clear_after_clean_passes: number;
  episode_gap_s: number;
  /** The two times every surface quotes, derived from the rules above
   * rather than written down twice: worst case to NAME a second writer,
   * and to drop one after it stops. The PASS COUNTS are exact and
   * enforced; the time is a phrase, not a ceiling — passes land TICK_S plus
   * the pass's own cost apart (about 33 s in his room, not 30), so a
   * second-precise figure would be one the engine does not keep. */
  name_within_passes: number;
  clear_within_passes: number;
  pass_sleep_s: number;
  name_within: string;
  clear_within: string;
  summary: string;
}

export interface OwnershipRecord {
  owner: string;
  handover: {
    from: string; to: string; step: string; started_at: number;
    token: string; age_s?: number;
  } | null;
  updated_at: number;
  armed: boolean;
  live_stack_active: boolean;
  history: { at: number; event: string; detail: string }[];
  activation: ActivationReport | null;
  dark_fixtures: DarkFixtureStatus;
  /** Optional so an older server (or a harness mock) simply shows nothing
   * here, rather than the page failing over a missing key. */
  second_writers?: SecondWriterStatus;
  /** A Hue area whose entertainment session is NOT started because it holds
   * a bulb Spectra may not light (fx/hue_scope.py) — device id → sentence. */
  hue_stream_refusals?: Record<string, string>;
}

/** Polls fast enough that the banner/button reflect a press from another
 * tab or device within a beat — this is a panic surface, staleness reads
 * as "did it work?". */
export function useOwnership() {
  return useQuery({
    queryKey: ['spectra-ownership'],
    queryFn: () => apiGet<OwnershipRecord>('/ownership'),
    refetchInterval: 4_000,
  });
}

/** THE PANIC HANDLE. No body, no confirmation — the press is the consent. */
export function useReleaseRoom() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiPost<{ result: string; owner: string; problems?: string[] }>('/ownership/release'),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-ownership'] }),
  });
}

/** The way back from released: the normal guarded handover to SPECTRA,
 * readiness-gated and SPECTRA_HANDOVER_ARMED-gated same as any handover. */
/** The way back from released. result "committed" (every light up) or
 * "committed-partial" (the room came up minus the lights named in
 * `activation` — the owner's 2026-08-21 ruling: never abort to darkness
 * over one unreachable light; never hide which one it was). */
export function useTakeBackToSpectra() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiPost<{ result: string; owner: string; activation?: ActivationReport }>(
        '/ownership/handover', { to: 'spectra' }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-ownership'] }),
  });
}

/* ── house lighting's cutover switch (the Mode chip's long-press, ModeChip.tsx) ── */

/** The Mode chip's long-press toggle (his ask, 2026-10-06: "pressing and
 * holding the house mode button on the top bars should turn it on and
 * off" — read as HouseSettings.enabled, the same cutover switch
 * HousePage.tsx's own toggle already writes). Reads the CURRENT switch
 * fresh (never trusts the possibly-stale 3s-polled engine status) right
 * before flipping it, then folds `PUT /house/settings`'s own returned
 * `lighting` key (present whenever `enabled` actually changed — see
 * spectra/api/house.py's `put_settings`) straight into the SAME
 * engine-status cache entry `useEngineStatus()` reads, so the chip shows
 * the confirmed new state at once rather than waiting out the next poll —
 * the same fold-the-push-into-the-poll-cache shape `useAmbientStatusPush`
 * already uses above. A PUT that for any reason comes back with no
 * `lighting` key (enabled read back unchanged — e.g. a race with another
 * writer) falls back to invalidating the query so the next real read
 * settles it, rather than asserting a state nobody confirmed. */
export function useToggleHouseEnabled() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const before = await apiGet<{ settings: { enabled: boolean } }>('/house/settings');
      return apiPut<{ settings: { enabled: boolean }; lighting?: LightingStatus }>(
        '/house/settings', { enabled: !before.settings.enabled });
    },
    onSuccess: (res) => {
      if (res.lighting) {
        qc.setQueryData<EngineStatus>(['spectra-engine-status'], (prev) => (
          prev ? { ...prev, lighting: res.lighting } as EngineStatus : prev));
      } else {
        void qc.invalidateQueries({ queryKey: ['spectra-engine-status'] });
      }
    },
  });
}

/* ── the two systems (spectra/services/light_system.py) ── */

/** Which system holds the lights, from the ownership record the app
 * already polls: 'new' while it names the other engine, else 'today'.
 * Undefined until the first read, so no page says either before it knows. */
export function useLightSystem(): 'today' | 'new' | undefined {
  const { data } = useOwnership();
  if (!data) return undefined;
  return data.owner === 'engine' ? 'new' : 'today';
}

/** The house program and its page (GET /api/house-program): the House
 * chip's status on the new system and the Status page's link to the
 * switch. Polled like the engine status, and only where it is shown. */
export function useHouseProgram(enabled = true) {
  return useQuery({
    queryKey: ['spectra-house-program'],
    queryFn: () => apiGet<HouseProgram>('/house-program'),
    refetchInterval: 3000,
    enabled,
  });
}

/** The House chip's hold and double tap on the new system: the house
 * program's own on/off switch, read fresh right before it is flipped (as
 * useToggleHouseEnabled reads today's), with the program's answer folded
 * into the house-program cache so the chip shows the confirmed state. */
export function useToggleHouseProgram() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const before = await apiGet<HouseProgram>('/house-program');
      if (!before.status) throw new Error(before.error ?? 'the house program did not answer');
      return apiPut<{ settings: { enabled: boolean }; lighting?: LightingStatus }>(
        '/house-program/settings', { enabled: before.status.enabled === false });
    },
    onSuccess: (res) => {
      if (res.lighting) {
        qc.setQueryData<HouseProgram>(['spectra-house-program'], (prev) => (
          prev ? { ...prev, reachable: true, status: res.lighting ?? null, error: null } : prev));
      } else {
        void qc.invalidateQueries({ queryKey: ['spectra-house-program'] });
      }
    },
  });
}

/* ── per-song triggers (THE KEYSTONE — spectra/api/triggers.py) ── */

const enc = encodeURIComponent;

export function useSpectraTriggers(uri: string | null) {
  return useQuery({
    queryKey: ['spectra-triggers', uri],
    queryFn: () => apiGet<SpectraTrigger[]>(`/triggers?uri=${enc(uri!)}`),
    enabled: !!uri,
  });
}

/** Place/move/edit all persist as one upsert — the store replaces by id. */
export function useSaveSpectraTrigger(uri: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (trigger: SpectraTrigger) =>
      apiPost(`/triggers?uri=${enc(uri!)}`, trigger),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-triggers', uri] }),
  });
}

export function useDeleteSpectraTrigger(uri: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (triggerId: string) =>
      apiDel(`/triggers/${triggerId}?uri=${enc(uri!)}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-triggers', uri] }),
  });
}

/** Front 3's mid-song generation pass (spectra/services/midsong_generator.py) —
 * idempotent, edit-preserving. Returns a {moments,added,updated,deleted,
 * skipped_authored} summary. */
export function useGenerateMidsongTriggers(uri: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiPost<{ moments: number; added: number; updated: number;
               deleted: number; skipped_authored: number }>(
        `/triggers/generate?uri=${enc(uri!)}`, {}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['spectra-triggers', uri] }),
  });
}

/* ── feedback sessions (Stage 2 — mark-then-nudge, batch send) ── */

/** MARK button's server half — a fresh wall_ms/uri/position_ms triple read
 * from the live S2 bridge state. Never a cached query: every call must be
 * a genuinely fresh capture. */
export const captureFeedbackMark = () => apiGet<FeedbackCapture>('/feedback/mark');

/** POST /api/feedback/batch — the ONE round-trip a whole show's queue
 * makes. Callers strip the client-only `touched`/`nudge_offset_ms` fields
 * before sending (position_ms is already the combined anchor+offset by
 * the time it reaches here — see FeedbackPage.tsx's handleSend). */
export function useSendFeedbackBatch() {
  return useMutation({
    mutationFn: (entries: Omit<FeedbackEntry, 'touched' | 'nudge_offset_ms'>[]) =>
      apiPost<{ status: string; session_id: string; received_ms: number; count: number }>(
        '/feedback/batch', { entries }),
  });
}

/* ── show review (Stage 3 — his notes pinned against the reconstructed show) ── */

/** GET /api/review/sessions — one row per sent feedback batch, newest
 * first, naming the songs it has notes for (the session/song picker). */
export function useReviewSessions() {
  return useQuery({
    queryKey: ['review-sessions'],
    queryFn: () => apiGet<ReviewSession[]>('/review/sessions'),
  });
}

/** GET /api/review/timeline — one song's merged, ordered timeline within
 * one session (see spectra/services/show_reconstruction.py). */
export function useReviewTimeline(sessionId: string | null, uri: string | null) {
  return useQuery({
    queryKey: ['review-timeline', sessionId, uri],
    queryFn: () => apiGet<ReviewTimeline>(
      `/review/timeline?session_id=${enc(sessionId!)}&uri=${enc(uri!)}`),
    enabled: !!sessionId && !!uri,
  });
}

/* ── Sonic token usage (review page — spectra/services/sonic_usage.py) ── */

/** GET /api/sonic-usage — last query / this fixed day / this fixed week
 * (Monday 22:00 America/New_York anchored, not rolling — see the service
 * module's docstring). Polled: Sonic can be called from other tabs/pages
 * (Settings, or the Scenes-page chat popover) while this one is open. */
export function useSonicUsage() {
  return useQuery({
    queryKey: ['sonic-usage'],
    queryFn: () => apiGet<SonicUsageSummary>('/sonic-usage'),
    refetchInterval: 60_000,
  });
}

/* ── settings console (standing order 5 — spectra/services/settings_console.py) ── */

/** Every declared setting + its live value/range — the read-only summary
 * strip. Polled, not a form: the chat is the only thing that writes. */
export function useSettingsRegistry() {
  return useQuery({
    queryKey: ['spectra-settings-registry'],
    queryFn: () => apiGet<SettingsRegistry>('/settings-console/registry'),
    refetchInterval: 5000,
  });
}

/** Recent change-log entries, newest first — the visible "what changed"
 * record a mis-transcribed voice command needs to be caught by. */
export function useSettingsLog(limit = 20) {
  return useQuery({
    queryKey: ['spectra-settings-log', limit],
    queryFn: () => apiGet<SettingChangeEntry[]>(`/settings-console/log?limit=${limit}`),
    refetchInterval: 5000,
  });
}

function invalidateSettingsConsole(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: ['spectra-settings-registry'] });
  void qc.invalidateQueries({ queryKey: ['spectra-settings-log'] });
  void qc.invalidateQueries({ queryKey: ['spectra-room-controls'] });
}

export function useUndoLastSetting() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<UndoResult>('/settings-console/undo'),
    onSuccess: () => invalidateSettingsConsole(qc),
  });
}

/** POST /settings-console/scene-undo — the plain, model-free "undo last
 * agent change" button (his own words) for the SCENE domain. Deliberately
 * NOT routed through Sonic's chat — undo is a deterministic restore from
 * an already-verified backup, so it needs no live model call. */
export function useUndoLastSceneChange() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<SonicAppliedChange>('/settings-console/scene-undo'),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['spectra-scenes'] }); },
  });
}

/** POST /settings-console/message — Sonic's one chat endpoint, shared by
 * both the Settings page's embedded chat and the Scenes page's popover
 * (SonicChatPopover.tsx). `changes` can be settings- or scene-domain (see
 * SonicAppliedChange), so a successful reply invalidates both worlds
 * rather than trying to sniff which one changed from the result shape. */
export function useSendSettingsMessage() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { session_id: string | null; text: string }) =>
      apiPost<SettingsMessageResult>('/settings-console/message', body),
    onSuccess: (result) => {
      if (result.changes.length === 0) return;
      invalidateSettingsConsole(qc);
      void qc.invalidateQueries({ queryKey: ['spectra-scenes'] });
    },
  });
}

/** POST /settings-console/transcribe — the voice seam. Unimplemented
 * server-side tonight (spectra/services/transcription.py); the request is
 * real and fails with a clear 503 the caller surfaces, never a silent
 * no-op. */
export function useTranscribeSettingsAudio() {
  return useMutation({
    mutationFn: (audio: Blob) => {
      const form = new FormData();
      form.append('audio', audio, 'clip.webm');
      return apiPostForm<TranscribeResult>('/settings-console/transcribe', form);
    },
  });
}

/* ── ENERGY (spectra/services/energy.py): one timeline per song, drawn by the
   top bar, Home's audio shape, the Timeline page and the song strip ── */

export function useEnergyTimeline(uri: string | null) {
  return useQuery({
    queryKey: ['spectra-energy-timeline', uri],
    queryFn: () => apiGet<EnergyTimeline>(`/energy/timeline?uri=${encodeURIComponent(uri!)}`),
    enabled: uri != null,
    staleTime: 5000,
    // a Mark set from another tab or by Sonic reaches this screen within 10 s;
    // one set here invalidates it at once (the Mark mutations below)
    refetchInterval: 10000,
  });
}

/* ── intensity-scale mark (2026-08-15 ruling: the one way past the
   automatic 0.75 ceiling — "he marks the track; automatic never does") ── */

export function useIntensityScaleMark(uri: string | null) {
  return useQuery({
    queryKey: ['spectra-intensity-mark', uri],
    queryFn: () => apiGet<IntensityScaleMark>(`/intensity-scale/mark?uri=${encodeURIComponent(uri!)}`),
    enabled: uri != null,
    refetchInterval: 5000,
  });
}

export function useSetIntensityScaleMark(uri: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (factor: number) =>
      apiPut<{ uri: string; mark: number }>(
        `/intensity-scale/mark?uri=${encodeURIComponent(uri!)}`, { factor }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['spectra-intensity-mark', uri] });
      void qc.invalidateQueries({ queryKey: ['spectra-energy-timeline', uri] });
    },
  });
}

export function useClearIntensityScaleMark(uri: string | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiDel<{ uri: string; cleared: boolean }>(
        `/intensity-scale/mark?uri=${encodeURIComponent(uri!)}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['spectra-intensity-mark', uri] });
      void qc.invalidateQueries({ queryKey: ['spectra-energy-timeline', uri] });
    },
  });
}

/* ── TESTING IN PROGRESS bar (his ask 2026-08-24) ── */

/** The room-visibility surface. `retry: false` on purpose: the bar's own
 * failure handling counts CONSECUTIVE failures to debounce a transient
 * blip (TestingBar.tsx), and react-query's internal retries would hide
 * those transitions from it. 3s to match useEngineStatus. */
export function useTestSession() {
  return useQuery({
    queryKey: ['spectra-test-session'],
    queryFn: () => apiGet<TestSessionStatus>('/test-session'),
    refetchInterval: 3000,
    retry: false,
  });
}

/** Liveness — already published, no new plumbing. The bar uses it to say
 * WHICH kind of busy the room is: driving frames, or holding and not
 * painting (which is a fault, not a test). */
export function useLiveness() {
  return useQuery({
    queryKey: ['spectra-liveness'],
    queryFn: () => apiGet<Liveness>('/liveness'),
    refetchInterval: 3000,
    retry: false,
  });
}

/* ── devices (the device edit/create page) ── */

/** The lights and settings of the system that holds the lights. Read again
 * while it is the other system's, so a page left open across a switch does
 * not go on offering the settings of the system that let the lights go. */
export function useDevices() {
  const system = useLightSystem();
  return useQuery({
    queryKey: ['spectra-devices'],
    queryFn: () => apiGet<DeviceListing>('/devices'),
    refetchInterval: ({ state }) => (
      system && state.data?.system && state.data.system !== system ? 2_000 : false),
  });
}

function useDeviceMutation<V>(fn: (v: V) => Promise<DeviceWriteResult>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['spectra-devices'] }); },
  });
}

export function useCreateDevice() {
  return useDeviceMutation<{ type: string; config: Record<string, unknown> }>(
    (v) => apiPost<DeviceWriteResult>('/devices', v));
}

export function useUpdateDevice() {
  return useDeviceMutation<{ deviceId: string; config: Record<string, unknown> }>(
    (v) => apiPut<DeviceWriteResult>(`/devices/${encodeURIComponent(v.deviceId)}`,
                                     { config: v.config }));
}

export function useSetDeviceTiming() {
  return useDeviceMutation<{ deviceId: string; timingOffsetMs: number }>(
    (v) => apiPut<DeviceWriteResult>(`/devices/${encodeURIComponent(v.deviceId)}/timing`,
                                     { timing_offset_ms: v.timingOffsetMs }));
}

export function useSetDeviceCategories() {
  return useDeviceMutation<{ virtualId: string; categories: string[] }>(
    (v) => apiPut<DeviceWriteResult>(
      `/devices/virtuals/${encodeURIComponent(v.virtualId)}/categories`,
      { categories: v.categories }));
}

/* ── music-analysis test bed (spectra/api/testbed.py,
 * data/spotfx-music-analysis-plan/report.md Part 3) ── */

export function useTestbedSongs() {
  return useQuery({
    queryKey: ['testbed-songs'],
    queryFn: () => apiGet<TestbedSong[]>('/testbed/songs'),
  });
}

export function useTestbedMarks(uri: string | null) {
  return useQuery({
    queryKey: ['testbed-marks', uri],
    queryFn: () => apiGet<TestbedMarks>(`/testbed/marks?uri=${enc(uri!)}`),
    enabled: !!uri,
  });
}

export function useTestbedWaveform(uri: string | null) {
  return useQuery({
    queryKey: ['testbed-waveform', uri],
    queryFn: () => apiGet<TestbedWaveform>(`/testbed/waveform?uri=${enc(uri!)}`),
    enabled: !!uri,
  });
}

/** One engine's detected marks for a song, fetched ONCE per (song, engine,
 * kind) — deliberately keyed WITHOUT the tolerance or reference set. The
 * page recomputes P/R/F1 and every tint client-side with
 * testbed/metrics.ts's matchMarks (the byte-for-byte port of the server's
 * matcher) on every slider step, so a drag never round-trips. This hits
 * /engine-marks, which reads only the engine's own output — never the
 * trigger store or the profile directory — since the server-side match
 * /compare would carry is computed and discarded here anyway. */
/** `windowBeats`/`sensitivity`/`direction` are the `edges` engine's own
 * three knobs (spectra/services/rhythmic_edges.py) — every other engine
 * ignores them, so they are always included in the key/query rather than
 * only when the `edges` engine is selected; harmless, and it means
 * switching an A/B slot INTO `edges` never needs a separate refetch
 * trigger. `transitionsPerMinute` is the density RATE knob (2026-09-25) —
 * read only by the `generator` engine's own `preview` kind; `null`/
 * `undefined` omits it from the query entirely, which the server reads as
 * "use the room's own setting" (spectra/api/testbed.py's `_estimate_for`). */
export function useTestbedEngineMarks(
  uri: string | null, engine: string | null, markKind: string | null,
  windowBeats = 8, sensitivity = 0.5, direction = 'both', transitionsPerMinute?: number | null,
  confidentScore?: number | null, suggestedScore?: number | null, floorScore?: number | null,
  emphasisSensitivity?: number | null,
) {
  return useQuery({
    queryKey: ['testbed-engine-marks', uri, engine, markKind, windowBeats, sensitivity, direction,
      transitionsPerMinute ?? null, confidentScore ?? null, suggestedScore ?? null, floorScore ?? null,
      emphasisSensitivity ?? null],
    queryFn: () => apiGet<TestbedEngineMarks>(
      `/testbed/engine-marks?uri=${enc(uri!)}&engine=${enc(engine!)}&mark_kind=${enc(markKind!)}`
      + `&window_beats=${windowBeats}&sensitivity=${sensitivity}&direction=${enc(direction)}`
      + (transitionsPerMinute != null ? `&transitions_per_minute=${transitionsPerMinute}` : '')
      + (confidentScore != null ? `&confident_score=${confidentScore}` : '')
      + (suggestedScore != null ? `&suggested_score=${suggestedScore}` : '')
      + (floorScore != null ? `&floor_score=${floorScore}` : '')
      + (emphasisSensitivity != null ? `&emphasis_sensitivity=${emphasisSensitivity}` : '')),
    enabled: !!uri && !!engine && !!markKind,
    // A slider drag re-asks for the SAME song and engine: keep the marks
    // on screen until the answer lands, rather than flashing the lane empty.
    placeholderData: (previous, previousQuery) => {
      const key = previousQuery?.queryKey;
      return key && key[1] === uri && key[2] === engine && key[3] === markKind ? previous : undefined;
    },
  });
}

/** The Sung words lane's words, once per song: every word with its score,
 * the clock it is on and whether the song is flagged. Which words are
 * emphasized at the slider is /engine-marks' answer, so the slider never
 * refetches this. */
export function useTestbedLyrics(uri: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ['testbed-lyrics', uri],
    queryFn: () => apiGet<TestbedLyrics>(`/testbed/lyrics?uri=${enc(uri!)}`),
    enabled: !!uri && enabled,
  });
}

/** The sung labels (lyrics plan step 3): what each colour set and effect
 * answers to when it is sung. spectra/services/sung_labels.py. */
export function useSungLabels(enabled = true) {
  return useQuery({
    queryKey: ['sung-labels'],
    queryFn: () => apiGet<SungLabelsPageData>('/sung-labels'),
    enabled,
  });
}

function useSungLabelsMutation<V>(fn: (v: V) => Promise<SungLabelsPageData>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (page) => {
      qc.setQueryData(['sung-labels'], page);
      // Readings are stale the moment the words on the list change.
      void qc.invalidateQueries({ queryKey: ['lyric-matches'] });
    },
  });
}

export function useSungLabelEdit() {
  return useSungLabelsMutation((body: SungLabelEdit) =>
    apiPost<SungLabelsPageData>('/sung-labels/edit', body));
}

export function useSungLabelSettings() {
  // A true partial update (spectra/api/sung_labels.py's own contract):
  // an omitted field is left exactly as it was.
  return useSungLabelsMutation((body: { auto_read?: boolean }) =>
    apiPut<SungLabelsPageData>('/sung-labels/settings', body));
}

export function useDraftMeanings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => apiPost<{ drafted: number; ids: string[]; skipped: string[] }>(
      '/sung-labels/draft', { ids }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['sung-labels'] });
      void qc.invalidateQueries({ queryKey: ['lyric-matches'] });
    },
  });
}

/** One song's matched words and how fresh the reading is
 * (spectra/services/lyric_matches.py). */
export function useLyricMatches(uri: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ['lyric-matches', uri],
    queryFn: () => apiGet<LyricMatches>(`/testbed/lyric-matches?uri=${enc(uri!)}`),
    enabled: !!uri && enabled,
  });
}

function useLyricMatchesMutation<V>(fn: (v: V) => Promise<LyricMatches>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      qc.setQueryData(['lyric-matches', data.uri], data);
      // A word's chip on the emphasized mark comes from these, and what each
      // word would do.
      void qc.invalidateQueries({ queryKey: ['testbed-engine-marks'] });
      void qc.invalidateQueries({ queryKey: ['lyric-events', data.uri] });
    },
  });
}

export function useReadLyrics() {
  return useLyricMatchesMutation((uri: string) =>
    apiPost<LyricMatches>(`/testbed/lyric-matches/read?uri=${enc(uri)}`));
}

export function useAddLyricMatch() {
  return useLyricMatchesMutation((body: {
    uri: string; first_word: number; last_word: number;
    target: { kind: 'color_set' | 'effect'; id: string };
  }) => apiPost<LyricMatches>('/testbed/lyric-matches/add', body));
}

export function useDeleteLyricMatch() {
  return useLyricMatchesMutation((body: { uri: string; id: string }) =>
    apiPost<LyricMatches>('/testbed/lyric-matches/delete', body));
}

/** Always / Chance / Never on one match: how often it plays (its own
 * confidence, unless pinned). Kept on the match's words through a re-read. */
export function useSetLyricMatchPin() {
  return useLyricMatchesMutation((body: { uri: string; id: string; pin: 'always' | 'chance' | 'never' }) =>
    apiPut<LyricMatches>('/testbed/lyric-matches/pin', body));
}

export function useRestoreDeletedLyricMatches() {
  return useLyricMatchesMutation((uri: string) =>
    apiPost<LyricMatches>(`/testbed/lyric-matches/restore-deleted?uri=${enc(uri)}`));
}

/** Word colours on a show (spectra/services/lyric_events.py): what each word
 * would do, the per-show switch and the three tuning settings. `sample` is a
 * throwaway play number for a song not playing (the page's "Sample a play"):
 * the server rolls it for the page only. */
export function useLyricEvents(uri: string | null, enabled: boolean, sample: number | null = null) {
  return useQuery({
    queryKey: ['lyric-events', uri, sample],
    queryFn: () => apiGet<LyricEvents>(
      `/testbed/lyric-events?uri=${enc(uri!)}${sample == null ? '' : `&sample=${sample}`}`),
    enabled: !!uri && enabled,
  });
}

/** "Keep this roll": a play number kept as the song's plan, or null to let
 * every play roll again. */
export function useKeepLyricRoll() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { uri: string; seed: number | null }) =>
      apiPut<{ uri: string; kept_seed: number | null }>('/testbed/lyric-events/keep', body),
    onSuccess: (data) => { void qc.invalidateQueries({ queryKey: ['lyric-events', data.uri] }); },
  });
}

export function useSetLyricEventsShow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { uri: string; enabled: boolean }) =>
      apiPut<{ uri: string; enabled: boolean }>('/testbed/lyric-events/show', body),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['lyric-events'] }); },
  });
}

export function useSetLyricEventSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<LyricEventSettings>) =>
      apiPut<LyricEventSettings>('/testbed/lyric-events/settings', body),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ['lyric-events'] }); },
  });
}


/** The plan's own four-song acceptance table, live (data/transition-
 * alignment-plan/report.md section 4/5 task 4) — the `generator:preview`
 * lane's one-beat recall/precision/F1 for the four pinned reference songs
 * at the page's current knobs, recomputed server-side on every drag so
 * the whole set moves together rather than one song at a time. */
export function useTestbedReferenceSet(
  windowBeats: number, sensitivity: number, direction: string, transitionsPerMinute?: number | null,
) {
  return useQuery({
    queryKey: ['testbed-reference-set', windowBeats, sensitivity, direction, transitionsPerMinute ?? null],
    queryFn: () => apiGet<TestbedReferenceSet>(
      `/testbed/reference-set?window_beats=${windowBeats}&sensitivity=${sensitivity}`
      + `&direction=${enc(direction)}`
      + (transitionsPerMinute != null ? `&transitions_per_minute=${transitionsPerMinute}` : '')),
  });
}

export function useTestbedAudioPin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (uri: string) => apiPost<{ status: string }>(
      `/testbed/audio/pin?uri=${enc(uri)}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['testbed-songs'] });
      void qc.invalidateQueries({ queryKey: ['testbed-waveform'] });
    },
  });
}

export function useTestbedAudioUnpin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (uri: string) => apiDel<{ status: string }>(
      `/testbed/audio/pin?uri=${enc(uri)}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['testbed-songs'] });
      void qc.invalidateQueries({ queryKey: ['testbed-waveform'] });
    },
  });
}

/** POST /api/testbed/promote — the ONE write this whole page can make, and
 * only when `confirmed: true` arrives on the call itself (see
 * spectra/services/testbed_promote.py's module docstring for the full
 * gate). PromotionReviewDialog.tsx is the only component wired to this. */
export function usePromoteToReal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TestbedPromoteRequest) =>
      apiPost<TestbedPromoteResult>('/testbed/promote', body),
    onSettled: (_data, _error, variables) => {
      void qc.invalidateQueries({ queryKey: ['testbed-marks', variables.uri] });
      void qc.invalidateQueries({ queryKey: ['testbed-promotions', variables.uri] });
      void qc.invalidateQueries({ queryKey: ['testbed-songs'] });
    },
  });
}

export function useTestbedPromotions(uri: string | null) {
  return useQuery({
    queryKey: ['testbed-promotions', uri],
    queryFn: () => apiGet<TestbedPromotionLogEntry[]>(
      `/testbed/promotions${uri ? `?uri=${enc(uri)}` : ''}`),
    enabled: !!uri,
  });
}
