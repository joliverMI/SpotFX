/** Shared live engine state — one lazy WS subscription feeding a zustand
 * store. Used by Now Playing and Debug (the builder keeps its own slice).
 * Fast-changing playhead interpolation is exposed via getLiveProgressMs()
 * (module-level base, no re-renders); React text uses useLiveTick(). */
import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { onMessage } from '../api/ws';
import type { LockStateRecord } from '../components/lockBadge';

export interface LiveTrack {
  spotify_uri: string;
  title: string;
  artist: string;
  genres: string[];
  duration_ms: number;
  progress_ms: number;
  is_playing: boolean;
  device_name: string | null;
}

/** The snap the engine's in-song drift cap REFUSED this play — the engine's
 * own account of why its offset is not the one just written to disk
 * (services/trigger_engine.py's apply_save, published on state.timing as
 * `shape_offset_held`). Null/absent when nothing is being held. */
export interface HeldSnap {
  /** What the save measured. NOT necessarily on disk: some sources
   * (e.g. "sweep-window", "progressive") call apply_save directly with
   * no preceding sidecar write, so this can be an engine-only value. */
  measured_ms: number;
  /** Where the engine would have moved to had it taken the snap (the save
   * plus this song's perception trim). */
  offset_ms: number;
  quality: number;
  source: string;
  drift_ms: number;
  cap_ms: number;
  loaded_ms: number;
  bypass_q: number;
  reason: string;
}

export interface TimingInfo {
  buffer_ms?: number;
  ledfx_rtt_ms?: number;
  shape_offset_ms?: number;
  shape_offset_quality?: number;
  effective_offset_ms?: number;
  active_setlist_id?: string | null;
  shape_offset_held?: HeldSnap | null;
  [k: string]: unknown;
}

/** The offset last WRITTEN TO DISK for a song, as the `shape_offset_updated`
 * push reports it. Deliberately NOT folded into `timing.shape_offset_ms`:
 * that field is the engine's live value, and the two can legitimately
 * disagree (see the handler below). */
export interface SavedOffset {
  uri: string;
  offsetMs: number;
  quality: number | null;
}

export interface LastCapture {
  status: 'ok' | 'failed' | null;
  reason?: string;
  uri: string | null;
}

interface LiveState {
  track: LiveTrack | null;
  paused: boolean;
  onTargetDevice: boolean;
  recordingActive: boolean;
  lastCapture: LastCapture | null;
  dinnerParty: boolean;
  ambient: boolean;
  /** LedFX Hue device ids currently held in Ambient Mode */
  ambientGroups: string[];
  /** Global Dark/Light display mode (TopBar toggle, top of the cascade). */
  displayMode: 'default' | 'dark' | 'light';
  /** Mode the room actually resolved to on the last fire/toggle. */
  displayModeResolved: 'default' | 'dark' | 'light';
  useAnalyzed: boolean;
  analyzedOverride: boolean;
  lastScene: { name: string; color: string } | null;
  /** Scene Group currently driving the scene (Scene Morph's target), if any. */
  activeSceneGroup: { name: string } | null;
  lastColorSet: { name: string; color: string } | null;
  ledfxRttMs: number | null;
  timing: TimingInfo;
  /** The offset last written to disk for the song playing — shown beside
   * `timing.shape_offset_ms`, never merged into it. */
  savedOffset: SavedOffset | null;
  /** Per-play sync-lock lifecycle (services/lock_state.py). Written by BOTH
   * the `lock_state` push and every `state` poll — one field, so neither is a
   * second source of truth. Null when the server knows nothing about the song
   * playing now; always filter with lockForUri() before rendering it. */
  lockState: LockStateRecord | null;
  nextTrackUri: string | null;
  /** engine mode flags (AI Triggers page toggles) */
  analysisEnabled: boolean;
  autoGenEnabled: boolean;
  /** wall-clock (Date.now()) of the last state message — poll age. */
  lastPollAt: number;
}

export const useLiveStore = create<LiveState>(() => ({
  track: null,
  paused: false,
  onTargetDevice: false,
  recordingActive: false,
  lastCapture: null,
  dinnerParty: false,
  ambient: false,
  ambientGroups: [],
  displayMode: 'default',
  displayModeResolved: 'default',
  useAnalyzed: true,
  analyzedOverride: false,
  lastScene: null,
  activeSceneGroup: null,
  lastColorSet: null,
  ledfxRttMs: null,
  timing: {},
  savedOffset: null,
  lockState: null,
  nextTrackUri: null,
  analysisEnabled: false,
  autoGenEnabled: false,
  lastPollAt: 0,
}));

// ── Playhead interpolation base (module-level; no store churn) ──────────────
let progressBase: { ms: number; at: number; playing: boolean } | null = null;

export function getLiveProgressMs(): number | null {
  const s = useLiveStore.getState();
  if (!s.track) return null;
  if (!progressBase) return s.track.progress_ms;
  const elapsed = progressBase.playing ? performance.now() - progressBase.at : 0;
  return Math.min(progressBase.ms + elapsed, s.track.duration_ms);
}

let started = false;
export function ensureLiveState(): void {
  if (started) return;
  started = true;

  onMessage('state', (msg) => {
    const t = msg.track as Record<string, unknown> | null;
    const track: LiveTrack | null = t
      ? {
          spotify_uri: String(t.spotify_uri ?? ''),
          title: String(t.title ?? ''),
          artist: String(t.artist ?? ''),
          genres: (t.genres as string[]) ?? [],
          duration_ms: Number(t.duration_ms ?? 0),
          progress_ms: Number(t.progress_ms ?? 0),
          is_playing: Boolean(t.is_playing),
          device_name: (t.device_name as string) ?? null,
        }
      : null;
    progressBase = track
      ? { ms: track.progress_ms, at: performance.now(), playing: track.is_playing }
      : null;
    useLiveStore.setState({
      track,
      paused: Boolean(msg.paused),
      onTargetDevice: Boolean(msg.on_target_device ?? false),
      recordingActive: Boolean(msg.recording_active ?? false),
      lastCapture: (msg.last_capture as LastCapture) ?? null,
      dinnerParty: Boolean(msg.dinner_party_mode ?? false),
      ambient: Boolean(msg.ambient_mode_enabled ?? false),
      ambientGroups: (msg.ambient_groups as string[]) ?? [],
      displayMode: (msg.display_mode as LiveState['displayMode']) ?? 'default',
      displayModeResolved:
        (msg.display_mode_resolved as LiveState['displayModeResolved']) ?? 'default',
      useAnalyzed: Boolean(msg.use_analyzed_triggerless ?? true),
      analyzedOverride: Boolean(msg.analyzed_trigger_override ?? false),
      lastScene: msg.last_scene_name
        ? { name: String(msg.last_scene_name), color: String(msg.last_scene_color ?? '#888') }
        : null,
      activeSceneGroup: msg.active_scene_group_name
        ? { name: String(msg.active_scene_group_name) }
        : null,
      lastColorSet: msg.last_color_set_name
        ? { name: String(msg.last_color_set_name), color: String(msg.last_color_set_color ?? '#888') }
        : null,
      ledfxRttMs: msg.ledfx_rtt_ms != null ? Number(msg.ledfx_rtt_ms) : null,
      timing:
        msg.timing && Object.keys(msg.timing as object).length
          ? (msg.timing as TimingInfo)
          : useLiveStore.getState().timing,
      lockState: (msg.lock_state as LockStateRecord | null) ?? null,
      nextTrackUri: (msg.next_track_uri as string) ?? null,
      analysisEnabled: Boolean(msg.audio_analysis_enabled ?? false),
      autoGenEnabled: Boolean(msg.auto_generate_enabled ?? false),
      lastPollAt: Date.now(),
    });
  });

  // Sync-lock lifecycle push — the same record the `state` poll above carries,
  // arriving the instant it changes so a transition does not wait for a poll.
  onMessage('lock_state', (msg) => {
    useLiveStore.setState({ lockState: msg as LockStateRecord });
  });

  // The offset a sweep/anchor save just wrote to DISK, pushed between 1 Hz
  // state broadcasts. It is NOT the engine's live value: the engine's own
  // in-song drift cap can refuse a save it considers an implausible jump,
  // and then the two numbers differ for the rest of the play. This handler
  // used to overwrite `timing.shape_offset_ms` with it, so the page showed
  // the saved number for a moment and reverted to the engine's on the next
  // broadcast — which is exactly what "it looked like it recovered, and then
  // snapped back to being wrong" was (2026-12-04,
  // data/offset-snapback/report.md). The saved value now lands in its own
  // field so a page can show both, with the engine's `shape_offset_held`
  // block saying when the cap is what holds them apart.
  onMessage('shape_offset_updated', (msg) => {
    const s = useLiveStore.getState();
    const uri = String(msg.uri ?? '');
    if (uri !== s.track?.spotify_uri) return;
    useLiveStore.setState({
      savedOffset: {
        uri,
        offsetMs: Number(msg.offset_ms),
        quality: msg.quality != null ? Number(msg.quality) : null,
      },
    });
  });
}

/** Coarse re-render tick for interpolated progress text/bars. */
export function useLiveTick(intervalMs = 250): number | null {
  const [ms, setMs] = useState<number | null>(getLiveProgressMs());
  useEffect(() => {
    const t = setInterval(() => setMs(getLiveProgressMs()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return ms;
}

// ── Engine-vs-disk offset disagreement ─────────────────────────────────────

function sign(ms: number): string {
  return `${ms >= 0 ? '+' : ''}${Math.round(ms)}`;
}

/** `timing.shape_offset_held`, but null while `timing` itself is stale for
 * `trackUri` (between songs, or for a song with no profile at all —
 * services/trigger_engine.py's own comment on `state.timing`). Every reader
 * of `shape_offset_held` must go through this, not the raw field, so a
 * stale block can't surface the PREVIOUS song's refused snap as the one
 * playing now. */
export function heldSnapFor(
  timing: TimingInfo,
  trackUri: string | null | undefined,
): HeldSnap | null {
  const timingUri = typeof timing.uri === 'string' ? timing.uri : null;
  const timingIsThisSong = !timingUri || !trackUri || timingUri === trackUri;
  return timingIsThisSong ? timing.shape_offset_held ?? null : null;
}

/** One line describing a disagreement between the offset on disk and the one
 * the engine is actually firing on, or null when there is nothing to say.
 *
 * The engine's own `shape_offset_held` record is the only authority here: it
 * names the value its in-song drift cap refused, and why. The Sync state
 * card shows the saved value on its own row regardless — the two numbers
 * differing is not by itself a fault, since a per-song perception trim also
 * separates them. Before 2026-12-04 neither was shown: the saved value
 * simply overwrote the engine's in the store, and the page appeared to
 * recover and then snap back (data/offset-snapback/report.md). */
export function offsetDisagreementNote(
  timing: TimingInfo,
  trackUri: string | null | undefined,
): string | null {
  const engine = timing.shape_offset_ms != null ? Number(timing.shape_offset_ms) : null;
  const held = heldSnapFor(timing, trackUri);
  if (!held) return null;
  return `measured ${sign(held.measured_ms)} → engine held at `
    + `${engine != null ? sign(engine) : sign(held.loaded_ms)} by the ${held.reason} `
    + `(${sign(held.drift_ms)} ms from the loaded ${sign(held.loaded_ms)}, `
    + `cap ${held.cap_ms} ms, Q ${held.quality.toFixed(2)} < ${held.bypass_q.toFixed(2)})`;
}
