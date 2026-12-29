/** House lighting's words (spectra/web/src/house/houseSummary.ts) — the
 * Mode chip and the House page's Now panel both read them, so one table of
 * inputs drives both. No DOM harness exists in this repo (AGENTS.md
 * "Tests"), so this follows the established precedent: transpile the REAL
 * module with esbuild and drive it directly.
 *
 * Run: node scripts/check_house_summary.mjs
 */
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const TS = path.join(REPO, 'spectra/web/src/house/houseSummary.ts');
let failures = 0;
const ok = (cond, msg) => {
  if (cond) console.log(`  ✓ ${msg}`);
  else { console.log(`  ✗ ${msg}`); failures += 1; }
};
const out = mkdtempSync(path.join(tmpdir(), 'house-summary-'));
const js = path.join(out, 'houseSummary.mjs');
execFileSync('npx', ['esbuild', TS, '--format=esm', `--outfile=${js}`], {
  cwd: path.join(REPO, 'spectra/web'), stdio: ['ignore', 'ignore', 'inherit'],
});
const hs = await import(js);
const pageJs = path.join(out, 'houseProgramPage.mjs');
execFileSync('npx', ['esbuild', path.join(REPO, 'spectra/web/src/house/houseProgramPage.ts'),
  '--format=esm', `--outfile=${pageJs}`], {
  cwd: path.join(REPO, 'spectra/web'), stdio: ['ignore', 'ignore', 'inherit'],
});
const page = await import(pageJs);

const base = {
  mode: { id: 'm1', name: 'Evening' }, source: 'ha', since_ms: 1, manual: false,
  ha_value: 'Evening', ha_value_ms: 1, ha_mapped_mode: 'Evening', active: true,
  phase: 'resting', reason: 'mode change', problems: [], recent: [],
};

console.log('§1 the chip says which mode, who set it, and whether it is on the room');
{
  const c = hs.chipLine(base);
  ok(c.text === 'Mode: Evening · HA' && c.tone === 'on', `resting from HA: "${c.text}"`);
  const m = hs.chipLine({ ...base, source: 'spectra', manual: true });
  ok(m.text === 'Mode: Evening · manual', `a person's pick says manual: "${m.text}"`);
  const music = hs.chipLine({ ...base, phase: 'music' });
  ok(music.tone === 'music' && music.text.endsWith('♪'), `music: "${music.text}"`);
  const off = hs.chipLine({ ...base, phase: 'inactive', active: false, reason: 'the room is released' });
  ok(off.tone === 'idle' && off.text.includes('not applied'), `inactive: "${off.text}"`);
  ok(off.title.includes('the room is released'), 'the title carries the reason');
  const none = hs.chipLine({ ...base, mode: null, ha_value: 'Party', ha_mapped_mode: null });
  ok(none.text === 'Mode: none' && none.title.includes('no mode answers to it'),
    'no mode: says so, and names an unmapped HA word');
  ok(hs.chipLine(undefined).text === 'Mode: …', 'no status yet: never a guess');
}

console.log('§2 the phase sentence never claims more than the status says');
{
  ok(hs.phaseLine({ ...base, mode: null }).startsWith('No house mode'), 'no mode');
  ok(hs.phaseLine(base).startsWith('Resting'), 'resting');
  const back = hs.phaseLine({ ...base, phase: 'music', music: { playing: false, policy: 'show', hue: 'hold', returns_in_s: 41.2 } });
  ok(back.startsWith('Music stopped') && back.includes('in 42 s'), `music stopped counts down: "${back}"`);
  ok(hs.phaseLine({ ...base, phase: 'music', music: { playing: true, policy: 'show', hue: 'hold', returns_in_s: null } })
    .startsWith('Music is playing'), 'music playing says so');
  ok(hs.phaseLine({ ...base, phase: 'standby', reason: 'a preview is holding the room' })
    .includes('a preview is holding the room'), 'standby names what holds the room');
  ok(hs.phaseLine({ ...base, phase: 'inactive', reason: 'the room is released' })
    .includes('applies when Disco Lights holds the room'), 'inactive says when it will apply');
  ok(hs.manualLine(base) === null, 'an HA-set mode has no manual line');
  ok(hs.manualLine({ ...base, manual: true }).startsWith('Picked by hand'), 'a manual one does');
}

console.log('§3 a new mode starts with the backend\'s own defaults');
{
  const b = hs.blankMode('X');
  ok(b.transitions.clock_glide_s === 90 && b.transitions.button_glide_s === 5
    && b.transitions.music_debounce_s === 60 && b.transitions.music_return_glide_s === 20,
    'glides 90 / 5 / 60 / 20 (spectra/models/house_mode.py HouseTransitions)');
  ok(b.flow.scene_every_min === 45 && b.flow.journey_deg_per_min === 15 && b.flow.intensity === 0.25,
    'flow 45 min / 15°/min / 0.25');
  ok(b.music === 'show' && b.music_hue === 'hold', 'music: full show, Hue held');
}

console.log('§4 the colour-temperature swatch is warm at 2000 K and neutral at 6500 K');
{
  const warm = hs.kelvinToHex(2000);
  const cool = hs.kelvinToHex(6500);
  ok(warm.startsWith('#ff') && parseInt(warm.slice(5, 7), 16) < 60, `2000 K → ${warm}`);
  ok(parseInt(cool.slice(5, 7), 16) > 230, `6500 K → ${cool}`);
}

console.log('§5 the Home Assistant card says what the seam is doing, and only that');
{
  ok(hs.seamLines(base).length === 0, 'nothing reported: no lines');
  const strip = { devices: ['tv-backlight'], owner: 'hyperion', why: 'TV Music is off — Hyperion drives the strip', streaming: [] };
  const lent = hs.seamLines({ ...base, seam_active: true, tv_music: false, tv_strip: strip });
  ok(lent.some((x) => x.startsWith('TV strip: hyperion — TV Music is off')), `lent: ${lent[0]}`);
  const ours = hs.seamLines({ ...base, seam_active: true, tv_music: true,
    tv_strip: { ...strip, owner: 'spectra', why: null, streaming: ['tv-backlight'] } });
  ok(ours[0] === 'TV strip: Disco Lights drives it (TV Music on).', `ours: ${ours[0]}`);
  const recorded = hs.seamLines({ ...base, seam_active: false, seam_reason: 'no house mode is set' });
  ok(recorded[0] === 'Recorded, not acted on — no house mode is set.', 'inert: says so first');
  const media = hs.seamLines({ ...base, clock_mode: { id: 'c', name: 'Evening' },
    media: { source: 'roku', state: 'playing', since_ms: 1, active: true, mode: null, words: ['TV (roku)', 'TV'] } });
  ok(media[0].includes('no mode answers to "TV (roku)" or "TV"') && media[0].includes('Evening stays'),
    `media with no TV mode names it: ${media[0]}`);
  const idle = hs.seamLines({ ...base, clock_mode: { id: 'c', name: 'Evening' },
    media: { source: 'roku', state: 'idle', since_ms: 1, active: false, mode: null, words: [] } });
  ok(idle[0] === 'Media: roku idle (no TV mode).', `idle is reported but never overlays a mode: ${idle[0]}`);
  const playing = { source: 'roku', state: 'playing', since_ms: 1, active: true, mode: null, words: ['TV (roku)', 'TV'] };
  const disarmed = hs.seamLines({ ...base, clock_mode: { id: 'c', name: 'Evening' },
    media: playing, media_lighting: { on: false, reported: true, since_ms: 1, source: 'ha' } });
  ok(disarmed[0].startsWith('Media lighting is off'), `the flag is named first: ${disarmed[0]}`);
  ok(disarmed[0].includes('Evening keeps the room') && disarmed[0].includes('TV strip still goes to Hyperion'),
    `and says what still happens: ${disarmed[0]}`);
  ok(disarmed[1] === 'Media: roku is playing — no TV mode while media lighting is off.',
    `media lighting off is never blamed on "no mode answers to": ${disarmed[1]}`);
  const armed = hs.seamLines({ ...base, clock_mode: { id: 'c', name: 'Evening' },
    media: playing, media_lighting: { on: true, reported: true, since_ms: 1, source: 'ha' } });
  ok(armed.length === 1 && armed[0].includes('no mode answers to'),
    `armed, the flag says nothing at all: ${JSON.stringify(armed)}`);
  const fx = (o) => ({ device: 'crystal', name: 'Crystal', target: null, why: null, in_flight: false,
    override: null, applied: null, ...o });
  ok(hs.fixtureLine(fx({ target: 'on', applied: { target: 'on', outcome: 'landed', detail: '', at_ms: 1 } })) === null,
    'a fixture held on as asked is the quiet normal case');
  ok(hs.fixtureLine(fx({ target: 'off' })) === 'Crystal: switched off — no stream', 'off');
  ok(hs.fixtureLine(fx({ target: 'on', applied: { target: 'on', outcome: 'failed', detail: 'no answer', at_ms: 1 } }))
    === 'Crystal: on — failed: no answer', 'a failed write is named');
  ok(hs.fixtureLine(fx({ override: { power: 'off', lent_to: null, source: 'ha', since_ms: 1 } }))
    === 'Crystal: switched off (recorded, not acted on)', 'recorded but inert');
  const voice = hs.seamLines({ ...base, voice: { state: 'listening', since_ms: 1, fixtures: ['crystal'],
    skipped: [{ fixture: 'sconce-kitchen-left', reason: 'busy — the Light Show holds it' }] } });
  ok(voice[0].startsWith('Voice: listening on crystal (skipped sconce-kitchen-left: busy'), `voice: ${voice[0]}`);
}

console.log('§ phase 3: the Energy lines say what was sent, what is parked, whether it listens');
{
  const energy = (o) => ({ acting: true,
    settings: { resting_fps: { Matrix: 20 }, park_idle: true, send_on_change: true,
      keepalive_s: 1, audio_pause_after_s: 120 },
    parking: true, parked: [], send_on_change_s: null,
    audio: { state: 'listening', listeners: [], quiet_for_s: null },
    fixtures: {}, packets_per_s_estimate: null, mains_off: {}, recent: [], ...o });
  ok(hs.energyLines(base).length === 0, 'no energy block, no lines');
  ok(hs.energyLines({ ...base, energy: energy({}) }).length === 0, 'nothing in force says nothing');
  const paused = hs.energyLines({ ...base, energy: energy({
    audio: { state: 'paused', listeners: [], reason: 'no music for 120s', paused_for_s: 300, quiet_for_s: 420 } }) });
  ok(paused[0] === 'Audio: not listening for 5 min — no music for 120s. It listens again the moment music plays.',
    `paused: ${paused[0]}`);
  const err = hs.energyLines({ ...base, energy: energy({
    audio: { state: 'paused', listeners: [], reason: 'quiet', resume_error: 'OSError: busy', quiet_for_s: null } }) });
  ok(err.some((x) => x.startsWith('⚠ Audio could not restart: OSError: busy')), 'a failed resume is a warning');
  const quiet = hs.energyLines({ ...base, energy: energy({
    audio: { state: 'listening', listeners: [], quiet_for_s: 30 } }) });
  ok(quiet[0] === 'Audio: listening — no music for 30 s; stops listening after 2 min.', `quiet: ${quiet[0]}`);
  const sending = hs.energyLines({ ...base, energy: energy({
    parked: ['radial-dummy'], send_on_change_s: 1,
    fixtures: { Crystal: { id: 'crystal', sent_fps: 20, skipped_fps: 0, packets_per_s: 60 },
                'Porch Rail': { id: 'porch-rail', sent_fps: 1, skipped_fps: 9, packets_per_s: 1 },
                Idle: { id: 'x', sent_fps: 0, skipped_fps: 0, packets_per_s: 0 } },
    packets_per_s_estimate: 61 }) });
  ok(sending.includes('Parked at 2 frames/s (lighting nothing): radial-dummy.'), 'parked named');
  ok(sending.includes('Still pictures are sent only on change, with a keep-alive every 1 s.'), 'send on change named');
  ok(sending.includes('Sending ≈ 61 packets/s: Crystal 20 fps · Porch Rail 1 fps (+9 unchanged).'),
    `sending: ${sending.find((x) => x.startsWith('Sending'))}`);
  const mains = hs.energyLines({ ...base, energy: energy({ acting: false,
    mains_off: { 'sconce-kitchen-left': 1 } }) });
  ok(mains[0] === 'Mains off (Home Assistant): sconce-kitchen-left — recorded, not acted on.', `mains: ${mains[0]}`);
  const fx = { device: 'sconce-kitchen-left', name: 'Sconce L', target: 'unpowered', why: null,
    in_flight: false, override: null, applied: null };
  ok(hs.fixtureLine(fx) === 'Sconce L: mains off — no stream, not searched for', 'unpowered fixture line');
  const back = hs.seamLines({ ...base, fixtures_seam: { acting: false, reason: null,
    brightness_owner: 'home_assistant', tv_music: null, fixtures: [], withheld: {}, rechecks: {},
    handed_back: [{ at_ms: 1, device: 'dining-table', set: { on: false }, outcome: 'landed', detail: '' }] } });
  ok(back.includes('Handed back dining-table after the release: off — landed.'),
    `hand-back named (power only): ${back.join(' | ')}`);
  ok(hs.fixtureLine({ ...fx, target: 'on', applied: { target: 'on', outcome: 'kept', detail: 'left as it is', at_ms: 1 } }) === null,
    'a fixture left as it was (power switched only on a mode change) stays quiet');
}

console.log('§6 phase 4: switched off never claims a look, and left-alone bulbs are Home Assistant\'s');
{
  const off = { ...base, enabled: false, phase: 'inactive', active: false,
    reason: 'house lighting is switched off — Home Assistant\'s mode is recorded, nothing is applied' };
  const c = hs.chipLine(off);
  ok(c.text === 'Mode: Evening · HA · off' && c.tone === 'off', `switched off: "${c.text}"`);
  const line = hs.phaseLine(off);
  ok(line.startsWith('House lighting is switched off') && line.includes('Evening is recorded'),
    `the phase line says nothing is applied: "${line}"`);
  ok(hs.phaseLine({ ...off, mode: null }).startsWith('House lighting is switched off'),
    'switched off with no mode');
  ok(hs.chipLine(base).text === 'Mode: Evening · HA', 'switched on (or an older server): unchanged');
  // Generic rendering test for a FUTURE excluded bulb (hue_excluded_lights
  // ships empty by default — no real bulb of his is excluded today).
  const looks = [
    { area: 'hue-lights', look: 'hold', mirek: 284, color: null, brightness: 100 },
    { area: 'dining-hues', look: 'off', mirek: null, color: null, brightness: 100 },
    { area: '*/Guest Room Lamp', look: 'skip', mirek: null, color: null, brightness: 0 },
    { area: '*/Attic Sconce', look: 'skip', mirek: null, color: null, brightness: 0 },
  ];
  const hue = hs.hueLookLine(looks, (id) => ({ 'hue-lights': 'Hue Lights', 'dining-hues': 'Dining Hues' }[id] ?? id));
  ok(hue === 'Hue Lights 3521 K 100% · Dining Hues off · left to Home Assistant: Guest Room Lamp, Attic Sconce',
    `hue line: "${hue}"`);
}

console.log('§7 house seasons: the chip and the Now line name the season only when it is changing the mode that is showing');
{
  const xmas = {
    season: { id: 's1', name: 'Christmas' }, source: 'spectra', since_ms: 1,
    manual: true, auto_enabled: true, clock_season: 'Christmas',
    window: '27 Nov → 6 Jan', next_change: '2027-01-07',
    next_change_season: null, overlaid_modes: ['Standard', 'Evening', 'Dim'],
    count: 10,
  };
  const on = hs.chipLine({ ...base, season: xmas });
  ok(on.text === 'Mode: Evening · Christmas · HA', `the chip names it: "${on.text}"`);
  ok(on.title.includes('Christmas is on'), 'and says so in the tooltip');

  // A season that overlays no mode that is showing is not a word on the chip.
  const elsewhere = hs.chipLine({ ...base, season: { ...xmas, overlaid_modes: ['Standard'] } });
  ok(elsewhere.text === 'Mode: Evening · HA',
    `a season that does not change Evening is not named: "${elsewhere.text}"`);
  ok(hs.chipLine(base).text === 'Mode: Evening · HA', 'no season key at all: unchanged');

  const line = hs.seasonLine({ ...base, season: xmas });
  ok(line === 'Season: Christmas · put on by you · 27 Nov → 6 Jan · changes Standard, Evening, Dim.',
    `the Now line: "${line}"`);

  // His pick holding against the calendar is the one thing that could read
  // as a bug if it were silent.
  const held = hs.seasonLine({ ...base, season: { ...xmas, clock_season: 'New Year\'s Eve' } });
  ok(held.includes("your pick holds — the dates say New Year's Eve"),
    `a manual pick against the dates says so: "${held}"`);

  // No season on, and nothing the dates have to say about it.
  const none = { ...xmas, season: null, source: null, window: null, manual: false };
  ok(hs.seasonLine({ ...base, season: { ...none, next_change: '2027-10-01', next_change_season: 'Halloween' } })
    === 'No season — Halloween starts 2027-10-01.', 'it names what is next');
  ok(hs.seasonLine({ ...base, season: { ...none, auto_enabled: false, next_change: null, next_change_season: null } })
    === 'No season — the season dates are off.', 'and says when the dates are off');
  ok(hs.seasonLine({ ...base, season: { ...none, count: 0, next_change: null, next_change_season: null } }) === null,
    'with no seasons at all it says nothing');
  ok(hs.seasonLine(base) === null, 'no season key at all: nothing');

  // The date language, spelled the same way the model spells it.
  ok(hs.anchorWords({ kind: 'fixed', month: 10, day: 1, weekday: null, n: null, offset_days: 0 })
    === '1 Oct', 'a plain date');
  ok(hs.anchorWords({ kind: 'nth_weekday', month: 11, day: null, weekday: 3, n: 4, offset_days: 1 })
    === 'the 4th Thursday of November + 1 day', 'the day after Thanksgiving');
  ok(hs.anchorWords({ kind: 'easter', month: null, day: null, weekday: null, n: null, offset_days: -7 })
    === 'Easter - 7 days', 'the week before Easter');

  // A pool left alone reads as nothing set, not as an empty imposition.
  ok(hs.overlaySummary(hs.blankOverlay()) === 'nothing set', 'an empty overlay');
  ok(hs.overlaySummary({ ...hs.blankOverlay(), color_sets: [{ card_id: 'c', weight: 1 }] })
    === '1 colour', 'one colour');

  // An explicitly-emptied pool means something different per `mix`: under
  // "replace" it suppresses the mode's own pool (so it reads as set);
  // under "add" it appends nothing, the same no-op as leaving it unset.
  ok(hs.overlaySummary({ ...hs.blankOverlay(), scenes: [], mix: 'replace' }) === 'no scenes',
    'an emptied pool under replace reads as set');
  ok(hs.overlaySummary({ ...hs.blankOverlay(), color_sets: [], mix: 'replace' }) === 'no colours',
    'the same for an emptied colour pool under replace');
  ok(hs.overlaySummary({ ...hs.blankOverlay(), scenes: [], mix: 'add' }) === 'nothing set',
    'an emptied pool under add is the same no-op as unset');
  ok(hs.overlaySummary({ ...hs.blankOverlay(), color_sets: [], mix: 'add' }) === 'nothing set',
    'the same for an emptied colour pool under add');
}

console.log('§8 on the new system the chip is the house program\'s, and its page is one link away');
{
  // The goal for the two systems: the House chip shows the house program's
  // mode, a tap opens its page, and the Status page links to its switch.
  const program = { system: 'new', address: '127.0.0.1:8738', port: 8738, page_url: null,
    reachable: true, status: base, error: null };
  const c = hs.programChipLine(program);
  ok(c.text === 'Mode: Evening · HA' && c.tone === 'on', `the program's own mode: "${c.text}"`);
  ok(c.title.startsWith('House program: Evening, set by Home Assistant.'), `the title says whose: "${c.title}"`);
  const idle = hs.programChipLine({ ...program,
    status: { ...base, phase: 'inactive', active: false, reason: 'music is playing' } });
  ok(idle.title.includes('Not applied — music is playing.')
    && !idle.title.includes('Disco Lights holds the room'),
    'not applied never says it waits for Disco Lights to hold the room');
  const down = hs.programChipLine({ ...program, reachable: false, status: null,
    error: 'connection refused' });
  ok(down.text === 'Mode: …' && down.tone === 'off'
    && down.title === 'The house program is not answering — connection refused.',
    `not answering says so, never a guess: "${down.title}"`);
  ok(hs.programChipLine(undefined).text === 'Mode: …', 'no answer yet: never a guess');

  const here = { protocol: 'http:', hostname: '192.0.2.5' };
  ok(page.housePageUrl(program, undefined, here) === 'http://192.0.2.5:8738/',
    'with no page set, the program\'s port on the computer the app is served from');
  ok(page.housePageUrl(program, 'switch', here) === 'http://192.0.2.5:8738/#switch',
    'the switch is the page\'s #switch tab');
  ok(page.housePageUrl(program, 'switch', { protocol: 'http:', hostname: 'fd00::5' })
    === 'http://[fd00::5]:8738/#switch', 'an IPv6 host is bracketed');
  ok(page.housePageUrl({ ...program, page_url: 'http://192.0.2.9:9000/#modes' }, 'switch', here)
    === 'http://192.0.2.9:9000/#switch', 'a page set in the file wins, its own tab replaced');
  ok(page.housePageUrl({ ...program, port: null }, 'switch', here) === null,
    'no page and no port: no link, never a guessed address');
  ok(page.housePageUrl(undefined, 'switch', here) === null, 'nothing read yet: no link');
}

if (failures) {
  console.log(`\n${failures} failure(s)`);
  process.exit(1);
}
console.log('\nall house summary checks passed');
