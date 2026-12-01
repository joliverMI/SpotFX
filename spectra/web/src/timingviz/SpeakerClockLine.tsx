/** THE PLAYER'S OWN CLOCK — one card on the timing page saying where the
 * Spotify player on this machine thinks the song is, every delay between
 * that and his ears, and which clock his lights are actually running on
 * right now.
 *
 * Reads GET /spectra/api/timing/speaker-clock — the SAME state block
 * GET /api/engine/status carries as `speaker_clock`, built by one function
 * server-side, so this card and the status surface cannot describe his
 * room differently (KnownBufferLine's own rule, beside which this sits).
 *
 * THREE THINGS THIS MUST NOT MISREPRESENT, all load-bearing:
 *  - THE SINK LATENCY IS SHOWN AND NOT USED. Measured on his own box it is
 *    a ~200 ms sawtooth (SD 57.7 ms) while the player's position does not
 *    move with it at all (correlation -0.021), which means his player
 *    already accounts for it. It is drawn with "not used" said out loud,
 *    never as one more term in the sum.
 *  - WHAT IS APPLIED IS A DIFFERENCE, never the whole delay. The absolute
 *    total is ~2.1-2.3 s and is shown as information; only its movement
 *    away from the reference reaches the show clock.
 *  - A REFUSAL IS NOT A FAULT. Every "reason" other than the applied one
 *    means the lights are running on exactly what they ran on before, so
 *    the card says which clock is live rather than painting a fallback
 *    as a problem. */
import { useQuery } from '@tanstack/react-query';
import { apiGet } from '../api/client';
import HelpLink from '../help/HelpLink';

interface Terms {
  river_ms: number | null;
  river_state: string;
  river_gate_open: boolean;
  snapserver_buffer_ms: number | null;
  effects_host_latency_ms: number | null;
  snapcast_age_s: number | null;
  sink_latency_ms: number | null;
  sink_applied: boolean;
  total_ms: number | null;
  missing: string[];
  documented: { snapserver_buffer_ms: number; effects_host_latency_ms: number };
}

interface Player {
  state: 'disabled' | 'down' | 'fresh' | 'stale';
  enabled: boolean;
  reader_up: boolean;
  reader_starts: number;
  player_device_name: string;
  samples_seen: number;
  position_ms: number | null;
  age_ms: number | null;
  status: string | null;
  track_id: string | null;
  read_us: number | null;
  stalled: boolean;
  at_end: boolean;
  sink_latency_ms: number | null;
  sink_configured_ms: number | null;
  max_mono_skew_ms: number;
  last_error: string;
  last_boundary: {
    age_ms: number; from_track_id: string | null; to_track_id: string | null;
    position_ms: number; stall_ms: number | null;
  } | null;
}

interface SpeakerClock {
  position_ms: number | null;
  reason: string;
  applied: boolean;
  player_position_ms: number | null;
  source_bias_ms: number | null;
  shape_offset_ms: number | null;
  delta_ms: number;
  delta_bounded: boolean;
  reference_ms: number | null;
  reference_kind: string;
  device_name: string | null;
  player_device_name: string;
  terms: Terms;
  player: Player;
  apply_enabled: boolean;
  calibration: {
    at_iso: string; source_bias_ms: number | null;
    reference_path_delay_ms: number | null; samples: number;
    statement: string;
  } | null;
  confirm: {
    observations: number; songs: number;
    lock_spread_ms: number | null; explained_spread_ms: number | null;
    same_song_lock_spread_ms: number | null;
    same_song_explained_spread_ms: number | null;
  };
  sentence: string;
  last_error: string;
}

const PLAYER_LABEL: Record<string, string> = {
  disabled: 'off',
  down: 'not reading',
  fresh: 'reading',
  stale: 'gone quiet',
};

function ms(value: number | null | undefined, suffix = ' ms'): string {
  return value == null ? '—' : `${Math.round(value)}${suffix}`;
}

export default function SpeakerClockLine() {
  const { data } = useQuery({
    queryKey: ['speaker-clock'],
    queryFn: () => apiGet<SpeakerClock>('/timing/speaker-clock'),
    refetchInterval: 2000,
    retry: false,
  });
  if (!data) return null;
  const player = data.player;
  const terms = data.terms;
  // The player's clock being off or quiet is a STATE, not a fault: the
  // lights are running on what they always ran on.
  const live = data.applied;
  const reading = player.state === 'fresh';
  return (
    <div className="card" style={{ marginBottom: 10 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <span style={{
          fontSize: 13, color: 'var(--text-muted)',
          textTransform: 'uppercase', letterSpacing: '0.5px',
        }}>
          The player&rsquo;s own clock
        </span>
        <HelpLink topic="player-own-clock" />
        <span style={{ fontFamily: 'monospace', fontSize: 18, fontWeight: 600 }}>
          {player.position_ms == null
            ? '—'
            : `${(player.position_ms / 1000).toFixed(2)} s`}
        </span>
        <span style={{
          display: 'inline-block', padding: '1px 6px', borderRadius: 10, fontSize: 11,
          background: reading ? 'rgba(76,175,80,0.08)' : 'rgba(158,158,158,0.08)',
          border: `1px solid ${reading ? '#4caf50' : 'var(--border)'}`,
          color: reading ? '#4caf50' : 'var(--text-muted)',
        }}>
          {PLAYER_LABEL[player.state] ?? player.state}
          {player.age_ms != null && reading ? ` · ${player.age_ms.toFixed(0)}ms old` : ''}
        </span>
        <span style={{
          display: 'inline-block', padding: '1px 6px', borderRadius: 10, fontSize: 11,
          border: '1px solid var(--border)', color: 'var(--text-muted)',
        }}>
          lights on: {live ? 'the player’s clock' : 'Spotify’s web position'}
        </span>
        {player.stalled ? (
          <span style={{
            fontSize: 11, fontFamily: 'monospace', color: 'var(--text-muted)',
            border: '1px solid var(--border)', borderRadius: 10, padding: '1px 6px',
          }}>holding still</span>
        ) : null}
      </div>

      <div style={{ fontSize: 12, marginTop: 6 }}>{data.sentence}</div>

      {/* EVERY DELAY, named, with the one that is not used said out loud. */}
      <div style={{
        fontSize: 11, color: 'var(--text-muted)', marginTop: 6,
        fontFamily: 'monospace', lineHeight: 1.7,
      }}>
        <div>
          sound behind the player: {ms(terms.total_ms)}
          {' = '}governor {ms(terms.river_ms)}
          {' + '}audio server buffer {ms(terms.snapserver_buffer_ms)}
          {' + '}effects listener {ms(terms.effects_host_latency_ms)}
          {terms.missing.length ? ` · unknown: ${terms.missing.join(', ')}` : ''}
        </div>
        <div>
          player output buffer {ms(terms.sink_latency_ms)}
          {terms.sink_applied ? '' : ' — shown, NOT used: his player already accounts for it'}
          {player.sink_configured_ms != null
            ? ` (configured ${Math.round(player.sink_configured_ms)} ms)` : ''}
        </div>
        <div>
          applied to the show clock: {data.delta_ms >= 0 ? '+' : ''}{data.delta_ms} ms
          {data.delta_ms === 0 ? ' (at its reference)' : data.delta_ms > 0 ? ' later' : ' earlier'}
          {data.delta_bounded ? ' — HELD AT THE BOUND, a term went wrong' : ''}
          {' · '}reference {ms(data.reference_ms)}
          {data.reference_kind ? ` (${data.reference_kind})` : ''}
          {data.shape_offset_ms != null ? ` · this song’s audio lock ${data.shape_offset_ms} ms` : ' · no audio lock on this song'}
        </div>
        <div>
          player: {player.player_device_name || '—'}
          {data.device_name ? ` · Spotify is playing on ${data.device_name}` : ''}
          {' · '}{player.samples_seen} samples
          {player.read_us != null ? ` · ${Math.round(player.read_us)} µs per read` : ''}
          {player.reader_starts > 1 ? ` · reader restarted ${player.reader_starts - 1}×` : ''}
          {player.last_boundary
            ? ` · last song change ${(player.last_boundary.age_ms / 1000).toFixed(0)}s ago`
            : ''}
          {player.last_boundary?.stall_ms != null
            ? ` (song began ${Math.round(player.last_boundary.stall_ms)} ms after it)` : ''}
        </div>
      </div>

      {/* THE CALIBRATION, and what the audio match still sees. */}
      <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>
        {data.calibration
          ? `Calibrated ${data.calibration.at_iso.slice(0, 16).replace('T', ' ')}: the player’s clock reads `
            + `${(data.calibration.source_bias_ms ?? 0) >= 0 ? '+' : ''}`
            + `${Math.round(data.calibration.source_bias_ms ?? 0)} ms against Spotify’s web position, `
            + `and the sound was ${Math.round(data.calibration.reference_path_delay_ms ?? 0)} ms behind it.`
          : 'Never calibrated. Nothing from the player’s clock reaches your lights until it is — '
            + 'applying it uncalibrated would move the whole room by an unmeasured amount.'}
      </div>
      {data.confirm.observations >= 2 ? (
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>
          What the audio match still sees over {data.confirm.observations} readings: the
          lock itself moved {ms(data.confirm.lock_spread_ms)}, and {ms(data.confirm.explained_spread_ms)}
          {' '}of that is left once the measured delays are accounted for.
        </div>
      ) : null}
      {player.last_error || data.last_error ? (
        <div style={{ fontSize: 11, color: '#ff9800', marginTop: 4, fontFamily: 'monospace' }}>
          {player.last_error || data.last_error}
        </div>
      ) : null}
      {!data.apply_enabled ? (
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>
          Switched off, so this is a reading only. Even switched on it stands down by
          itself whenever it cannot be sure &mdash; nothing fresh from the player, music
          playing on another speaker, or the player already on the next song while
          Spotify&rsquo;s web data is still on the previous one &mdash; and your lights then
          run on exactly what they ran on before.
        </div>
      ) : null}
    </div>
  );
}
