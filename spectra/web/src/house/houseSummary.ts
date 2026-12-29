/** House lighting's words — the Mode chip and the House page's "Now" panel
 * read the SAME sentences from here (no DOM, so
 * scripts/check_house_summary.mjs can drive it directly). */
import type {
  DateAnchor, HouseMode, HouseProgram, LightingStatus, ModeOverlay, Season, SeamFixture,
} from './types';

export function sourceWord(source: string | null | undefined): string {
  switch (source) {
    case 'ha': return 'Home Assistant';
    case 'ha_manual': return 'the Home Assistant dashboard';
    case 'sonic': return 'Sonic';
    case 'spectra': return 'you';
    case null: case undefined: case '': return 'nobody yet';
    default: return source;
  }
}

export type ChipTone = 'on' | 'music' | 'idle' | 'off';

/** Whose house lighting a status is: today's (Disco Lights' own, which
 * applies only while Disco Lights holds the room) or the house program's
 * on the new system. */
export type HouseRunner = 'today' | 'program';

/** The Mode chip, first in the top bar on every page. */
export function chipLine(
  l: LightingStatus | undefined, runner: HouseRunner = 'today',
): { text: string; tone: ChipTone; title: string } {
  if (!l || l.error) {
    return { text: 'Mode: …', tone: 'off', title: 'House lighting status unavailable' };
  }
  if (!l.mode) {
    const ha = l.ha_value ? ` Home Assistant says "${l.ha_value}"${l.ha_mapped_mode ? '' : ' (no mode answers to it)'}.` : '';
    return { text: 'Mode: none', tone: 'off', title: `No house mode is set.${ha}` };
  }
  const who = l.source === 'ha' ? ' · HA' : l.manual ? ' · manual' : '';
  // HOUSE SEASONS: name it beside the mode, but only when it actually
  // changes the mode that is showing — a season that overlays no live mode
  // would be a word on the chip for nothing.
  const season = l.season?.season && (l.season.overlaid_modes ?? []).some(
    (m) => m.toLowerCase() === l.mode?.name.toLowerCase())
    ? ` · ${l.season.season.name}` : '';
  const base = `Mode: ${l.mode.name}${season}${who}`;
  const title = `${l.mode.name}, set by ${sourceWord(l.source)}.${
    season ? ` ${l.season?.season?.name} is on.` : ''} ${phaseLine(l, runner)}`;
  if (l.enabled === false) return { text: `${base} · off`, tone: 'off', title };
  switch (l.phase) {
    case 'resting': return { text: base, tone: 'on', title };
    case 'music': return { text: `${base} · ♪`, tone: 'music', title };
    case 'standby': return { text: `${base} · paused`, tone: 'idle', title };
    default: return { text: `${base} · not applied`, tone: 'idle', title };
  }
}

/** The Mode chip on the new system: the house program's own status. */
export function programChipLine(p: HouseProgram | undefined): { text: string; tone: ChipTone; title: string } {
  if (!p) return chipLine(undefined);
  if (!p.reachable || !p.status) {
    return { text: 'Mode: …', tone: 'off',
             title: `The house program is not answering${p.error ? ` — ${p.error}` : ''}.` };
  }
  const line = chipLine(p.status, 'program');
  return { ...line, title: `House program: ${line.title}` };
}

/** One plain sentence: what the house layer is doing right now. */
export function phaseLine(l: LightingStatus | undefined, runner: HouseRunner = 'today'): string {
  if (!l) return '';
  if (l.enabled === false) {
    return l.mode
      ? `House lighting is switched off — ${l.mode.name} is recorded but nothing is applied; the room behaves as it always has.`
      : 'House lighting is switched off — the room behaves as it always has.';
  }
  if (!l.mode) return 'No house mode is set — the room behaves as it always has.';
  switch (l.phase) {
    case 'resting':
      return `Resting — ${l.mode.name}'s look is on the room.`;
    case 'music':
      if (l.music?.returns_in_s != null) {
        return `Music stopped — back to ${l.mode.name} in ${Math.ceil(l.music.returns_in_s)} s `
          + '(the show keeps the room until then, so a pause or a track gap never flaps).';
      }
      return `Music is playing — the show has the room. It returns to ${l.mode.name} after the music stops.`;
    case 'standby':
      return `Paused — ${l.reason}. ${l.mode.name} comes back when that ends.`;
    default:
      return runner === 'program'
        ? `Not applied — ${l.reason}.`
        : `Not applied — ${l.reason}. It applies when Disco Lights holds the room.`;
  }
}

export function manualLine(l: LightingStatus | undefined): string | null {
  if (!l?.mode || !l.manual) return null;
  return l.manual_until
    ? `Picked by hand — holds until ${l.manual_until}.`
    : 'Picked by hand — holds until Home Assistant\'s lighting mode next changes.';
}

export function blankMode(name: string): HouseMode {
  return {
    name, ha_aliases: [], scenes: [], color_sets: [],
    flow: { scene_every_min: 45, journey_deg_per_min: 15, intensity: 0.25,
      colour_change: 'drift', reroll_every_min: 3, reroll_fade_s: 3 },
    fixtures: [], hue: [], music: 'show', music_hue: 'hold',
    transitions: { clock_glide_s: 90, button_glide_s: 5, music_debounce_s: 60, music_return_glide_s: 20 },
    notes: '',
  };
}

/** THE SEASON LINE for the Now panel: which season, who put it on, and
 * either the window it is in or that it has no dates. Null when none is
 * on and the dates have nothing to say either. */
export function seasonLine(l: LightingStatus | undefined): string | null {
  const s = l?.season;
  if (!s) return null;
  if (!s.season) {
    if (!s.auto_enabled) {
      return s.count ? 'No season — the season dates are off.' : null;
    }
    if (s.next_change && s.next_change_season) {
      return `No season — ${s.next_change_season} starts ${s.next_change}.`;
    }
    return s.count ? 'No season right now.' : null;
  }
  const bits = [`Season: ${s.season.name}`];
  if (s.source) bits.push(`put on by ${sourceWord(s.source)}`);
  if (s.window) bits.push(s.window);
  if (s.manual && s.auto_enabled && s.clock_season !== s.season.name) {
    bits.push(`your pick holds — the dates say ${s.clock_season ?? 'no season'}`);
  }
  if (s.overlaid_modes?.length) bits.push(`changes ${s.overlaid_modes.join(', ')}`);
  return `${bits.join(' · ')}.`;
}

/** An anchor as a person would say it — the same sentence
 * spectra/models/season.py's DateAnchor.words() builds, so the editor and
 * the status cannot disagree. */
const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
  'Saturday', 'Sunday'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep',
  'Oct', 'Nov', 'Dec'];
/** An nth-weekday anchor spells its month in full, matching
 * spectra/models/season.py's DateAnchor.words() (calendar.month_name), so
 * the page and the status say the same sentence. A plain date uses the
 * abbreviation, as that one does too (calendar.month_abbr). */
const MONTHS_FULL = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December'];

export function anchorWords(a: DateAnchor): string {
  let base: string;
  if (a.kind === 'easter') {
    base = 'Easter';
  } else if (a.kind === 'nth_weekday' && a.weekday != null && a.n) {
    const n = Math.abs(a.n);
    const th = n === 1 ? 'st' : n === 2 ? 'nd' : n === 3 ? 'rd' : 'th';
    const where = a.n < 0 ? 'from the end of' : 'of';
    base = `the ${n}${th} ${WEEKDAYS[a.weekday]} ${where} ${MONTHS_FULL[(a.month ?? 1) - 1]}`;
  } else if (a.month != null && a.day != null) {
    base = `${a.day} ${MONTHS[a.month - 1]}`;
  } else {
    base = 'an unfinished date';
  }
  if (a.offset_days) {
    const n = Math.abs(a.offset_days);
    base += ` ${a.offset_days > 0 ? '+' : '-'} ${n} ${n === 1 ? 'day' : 'days'}`;
  }
  return base;
}

/** A `scenes`/`color_sets` pool's own bit of the summary, or null when it
 * is unset — matching ModeOverlay.is_empty's own `_pool_is_set`: an empty
 * list is a suppression under `mix: "replace"` but a no-op under "add"
 * (it appends nothing to his pool), so it only counts as set there. */
function poolBit(overlay: ModeOverlay, pool: unknown[] | null, singular: string,
                 none: string): string | null {
  if (pool == null) return null;
  if (pool.length) return `${pool.length} ${singular}${pool.length === 1 ? '' : 's'}`;
  return overlay.mix === 'replace' ? none : null;
}

/** One line per mode a season changes, for the season list. */
export function overlaySummary(overlay: ModeOverlay): string {
  const bits: string[] = [];
  const scenesBit = poolBit(overlay, overlay.scenes, 'scene', 'no scenes');
  if (scenesBit) bits.push(scenesBit);
  const coloursBit = poolBit(overlay, overlay.color_sets, 'colour', 'no colours');
  if (coloursBit) bits.push(coloursBit);
  if (overlay.fixtures.length) bits.push(`${overlay.fixtures.length} fixture setting${overlay.fixtures.length === 1 ? '' : 's'}`);
  if (overlay.hue.length) bits.push(`${overlay.hue.length} Hue look${overlay.hue.length === 1 ? '' : 's'}`);
  if (overlay.flow && Object.values(overlay.flow).some((v) => v != null)) bits.push('flow');
  return bits.join(' · ') || 'nothing set';
}

export function blankOverlay(): ModeOverlay {
  return { scenes: null, color_sets: null, mix: 'replace', fixtures: [], hue: [],
    flow: null, notes: '' };
}

export function blankSeason(name: string): Season {
  return { name, notes: '', auto: false, windows: [], priority: 0, modes: {} };
}

/** An sRGB approximation of a colour temperature, for a swatch only
 * (Tanner Helland's fit). Never sent to a bulb — the bulb gets mirek. */
export function kelvinToHex(kelvin: number): string {
  const t = Math.max(1000, Math.min(40000, kelvin)) / 100;
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  const r = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
  const g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661
    : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return `#${[r, g, b].map((v) => clamp(v).toString(16).padStart(2, '0')).join('')}`;
}

type HueLookWire = { area: string; look: string; mirek: number | null; color: string | null; brightness: number };

/** The Now panel's Hue line. A "skip" look (area "every-area/bulb") is a bulb the house
 * leaves alone — named as Home Assistant's, never as a look. */
export function hueLookLine(looks: HueLookWire[], areaName: (id: string) => string): string {
  const held = looks.filter((l) => l.look !== 'skip').map((l) => {
    const what = l.look === 'hold'
      ? (l.mirek ? `${Math.round(1e6 / l.mirek)} K` : l.color ?? '') + ` ${Math.round(l.brightness)}%`
      : l.look;
    return `${areaName(l.area)} ${what}`.trim();
  });
  const left = looks.filter((l) => l.look === 'skip').map((l) => l.area.split('/').slice(1).join('/'));
  return held.join(' · ') + (left.length ? ` · left to Home Assistant: ${left.join(', ')}` : '');
}

export const MUSIC_WORDS: Record<string, string> = {
  show: 'the full show',
  calm: 'keep this look (flares only)',
  ignore: 'no show at all',
};

/** `flow.colour_change` in his words (the Admiral, 2026-12-01: "I don't
 * want it to 'drift' because I don't want them to blend. I want them to
 * discretely change"). */
export const COLOUR_CHANGE_WORDS: Record<string, string> = {
  drift: 'drift — blend continuously',
  reroll: 're-roll — change to a different one',
};

export const MUSIC_HUE_WORDS: Record<string, string> = {
  hold: 'stay held at this look',
  join: 'join the show',
  room: 'follow the Hue Hold switch',
};

/** One line per fixture the seam is doing something to, in plain words —
 * the House page's Home Assistant card. Only fixtures that differ from
 * "streamed and on" are named; a fixture streamed and switched on (at Home
 * Assistant's own brightness — Spectra never writes it) is the normal case
 * and stays quiet. A fixture left as it was (`kept`: power is switched only
 * on a mode change) is quiet too. */
export function fixtureLine(f: SeamFixture): string | null {
  const name = f.name || f.device;
  const outcome = f.applied && f.applied.outcome !== 'landed' && f.applied.outcome !== 'sent'
    && f.applied.outcome !== 'withheld' && f.applied.outcome !== 'kept'
    ? ` — ${f.applied.outcome}${f.applied.detail ? `: ${f.applied.detail}` : ''}` : '';
  if (f.target === 'unpowered') return `${name}: mains off — no stream, not searched for`;
  if (f.target === 'lent') return `${name}: lent — ${f.why ?? 'no stream'}${outcome}`;
  if (f.target === 'off') return `${name}: switched off — no stream${outcome}`;
  if (f.target === 'on') return outcome ? `${name}: on${outcome}` : null;
  if (f.override?.power === 'off') return `${name}: switched off (recorded, not acted on)`;
  if (f.override?.lent_to) return `${name}: lent to ${f.override.lent_to} (recorded, not acted on)`;
  return null;
}

/** The Home Assistant card's lines: TV strip, media, voice, and anything
 * the seam is doing to a fixture. */
export function seamLines(l: LightingStatus | undefined): string[] {
  if (!l) return [];
  const out: string[] = [];
  if (l.seam_active === false && l.seam_reason) {
    out.push(`Recorded, not acted on — ${l.seam_reason}.`);
  }
  const strip = l.tv_strip;
  if (strip && strip.devices.length) {
    out.push(strip.owner === 'spectra'
      ? `TV strip: Disco Lights drives it${l.tv_power === false ? ' (TV is off)'
        : l.tv_music === true ? ' (TV Music on)' : ''}.`
      : `TV strip: ${strip.owner} — ${strip.why ?? 'lent'}.`);
  }
  const ml = l.media_lighting;
  if (ml && !ml.on) {
    out.push('Media lighting is off — the TV modes and the music show are both disarmed;'
      + ` ${l.clock_mode?.name ?? 'the clock\'s mode'} keeps the room. The TV strip still goes to Hyperion.`);
  }
  const m = l.media;
  if (m?.active) {
    // Media lighting off is its OWN reason the TV mode is not showing: never
    // blame it on "no mode answers to" (one does — it is simply disarmed).
    out.push(`Media: ${m.source ?? 'a source'} is ${m.state}`
      + (m.mode ? ` → ${m.mode}.` : ml && !ml.on
        ? ' — no TV mode while media lighting is off.'
        : ` — no mode answers to ${m.words.map((w) => `"${w}"`).join(' or ')}, so ${l.clock_mode?.name ?? 'the clock\'s mode'} stays.`));
  } else if (m?.source && m.state) {
    // Reported but not active (e.g. idle — a home screen, not paused):
    // never selects a mode, so there is nothing to overlay or clear.
    out.push(`Media: ${m.source} ${m.state} (no TV mode).`);
  }
  const v = l.voice;
  if (v && v.state !== 'idle') {
    out.push(`Voice: ${v.state} on ${v.fixtures.join(', ') || 'nothing'}`
      + (v.skipped.length ? ` (skipped ${v.skipped.map((s) => `${s.fixture}: ${s.reason}`).join('; ')})` : '') + '.');
  }
  for (const f of l.fixtures_seam?.fixtures ?? []) {
    const line = fixtureLine(f);
    if (line) out.push(line);
  }
  for (const h of l.fixtures_seam?.handed_back ?? []) {
    out.push(`Handed back ${h.device} after the release: ${h.set.on ? 'on' : 'off'}`
      + ` — ${h.outcome}${h.detail ? ` (${h.detail})` : ''}.`);
  }
  for (const [d, r] of Object.entries(l.fixtures_seam?.rechecks ?? {})) {
    if (r.state === 'found') out.push(`Recheck: ${d} answered after ${r.after_s ?? '?'} s${r.moved ? ' (it had moved)' : ''}.`);
    else if (r.state === 'not_found') out.push(`Recheck: ${d} did not answer — ${r.reason ?? 'no answer'}.`);
    else if (r.state === 'rechecking') out.push(`Recheck: looking for ${d}…`);
  }
  return out;
}

function secondsWord(s: number): string {
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

/** Phase 3's Energy lines on the Now panel: what the room is sending, what
 * is parked, whether SPECTRA is listening. Empty when nothing is in force
 * (no mode driving and nothing to report). The packet number is an
 * ESTIMATE from the frames actually handed to each transport. */
export function energyLines(l: LightingStatus | undefined): string[] {
  const e = l?.energy;
  if (!e) return [];
  const out: string[] = [];
  const a = e.audio;
  if (a.state === 'paused') {
    out.push(`Audio: not listening${a.paused_for_s != null ? ` for ${secondsWord(a.paused_for_s)}` : ''}`
      + ` — ${a.reason ?? 'no music'}. It listens again the moment music plays.`);
    if (a.resume_error) out.push(`⚠ Audio could not restart: ${a.resume_error} — retrying every second.`);
  } else if (a.state === 'listening' && e.acting) {
    const wait = e.settings.audio_pause_after_s;
    if (wait > 0 && a.quiet_for_s != null && a.listeners.length === 0) {
      out.push(`Audio: listening — no music for ${secondsWord(a.quiet_for_s)}; stops listening after ${secondsWord(wait)}.`);
    } else if (a.listeners.length) {
      out.push(`Audio: listening — ${a.listeners.join(', ')} needs it.`);
    }
  }
  if (e.parked.length) {
    out.push(`Parked at 2 frames/s (lighting nothing): ${e.parked.join(', ')}.`);
  }
  if (e.send_on_change_s != null) {
    out.push(`Still pictures are sent only on change, with a keep-alive every ${e.send_on_change_s} s.`);
  }
  const fx = Object.entries(e.fixtures).filter(([, r]) => r.sent_fps > 0 || r.skipped_fps > 0);
  if (fx.length) {
    const parts = fx.map(([name, r]) => `${name} ${r.sent_fps} fps${r.skipped_fps > 0 ? ` (+${r.skipped_fps} unchanged)` : ''}`);
    out.push(`Sending${e.packets_per_s_estimate != null ? ` ≈ ${Math.round(e.packets_per_s_estimate)} packets/s` : ''}: ${parts.join(' · ')}.`);
  }
  const mains = Object.keys(e.mains_off);
  if (mains.length) {
    out.push(`Mains off (Home Assistant): ${mains.join(', ')} — ${e.acting ? 'no stream, not searched for' : 'recorded, not acted on'}.`);
  }
  return out;
}
