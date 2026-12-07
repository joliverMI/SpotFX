/** Live engine timing feed for the ported Timing/Debug pages — a trimmed
 * port of spot-effects' shared live/liveStore.ts (its Now Playing + Debug
 * feed), kept to just the fields these two pages read: track basics,
 * timing (the xcorr shape_offset_ms family), ledfx_rtt_ms, poll age, and
 * the analyzed-triggerless override flag. SPECTRA's ported timeline
 * (spectra/web/src/timeline/) already has its own separate, lighter
 * position tracker (hooks/usePlayhead.ts) for the trigger-authoring
 * canvas — this isn't a merge of the two, it's the same pattern spot-
 * effects itself uses (Now Playing, Builder, and Debug each read the
 * same same-origin WS "state" broadcast independently) applied to this
 * page pair. Fast-changing playhead interpolation is exposed via
 * getLiveProgressMs() (module-level base, no re-renders), matching
 * spot-effects' own getLiveProgressMs(). */
import { create } from 'zustand';
import { onMessage } from '../api/ws';

export interface LiveTrack {
  spotify_uri: string;
  title: string;
  artist: string;
  duration_ms: number;
  progress_ms: number;
  is_playing: boolean;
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

interface LiveState {
  track: LiveTrack | null;
  analyzedOverride: boolean;
  ledfxRttMs: number | null;
  timing: TimingInfo;
  savedOffset: SavedOffset | null;
  /** wall-clock (Date.now()) of the last state message — poll age. */
  lastPollAt: number;
}

export const useLiveStore = create<LiveState>(() => ({
  track: null,
  analyzedOverride: false,
  ledfxRttMs: null,
  timing: {},
  savedOffset: null,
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
          duration_ms: Number(t.duration_ms ?? 0),
          progress_ms: Number(t.progress_ms ?? 0),
          is_playing: Boolean(t.is_playing),
        }
      : null;
    progressBase = track
      ? { ms: track.progress_ms, at: performance.now(), playing: track.is_playing }
      : null;
    useLiveStore.setState({
      track,
      analyzedOverride: Boolean(msg.analyzed_trigger_override ?? false),
      ledfxRttMs: msg.ledfx_rtt_ms != null ? Number(msg.ledfx_rtt_ms) : null,
      timing:
        msg.timing && Object.keys(msg.timing as object).length
          ? (msg.timing as TimingInfo)
          : useLiveStore.getState().timing,
      lastPollAt: Date.now(),
    });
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
  // field so the page can show both, with the engine's `shape_offset_held`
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
