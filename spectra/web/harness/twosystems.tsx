/** TWO SYSTEMS HARNESS: the REAL chrome, the REAL ownership banner and the
 * REAL pages that change with which system holds the lights (Status,
 * Devices, AV Sync, House, Rooms, Room effects), against a MOCKED backend —
 * no network, no Disco Lights process, nothing a press here can reach.
 * Built into harness-dist with the other harness pages and served by a
 * plain static server (never the vite dev server, whose proxy would forward
 * an unmocked request to the live app on :8000).
 * `scripts/render_two_systems.py` drives it: it pictures each page, presses
 * the changed controls and reads back the requests they sent.
 *
 * Query flags:
 *   ?page=/status   the route to open (any route below).
 *   ?owner=spectra  (default) today's system drives the lights.
 *   ?owner=released today's system has released them to Home Assistant.
 *   ?owner=engine   the new system holds the lights.
 *   ?backend=master answers two reads as an earlier server did: the Hue
 *                   area list is empty while the lights are released, and
 *                   the new system's lights are listed with today's drivers'
 *                   settings. Default: this branch's server, which reads the
 *                   stored lights then, and lists the settings the new
 *                   system uses (tests/test_devices_two_systems.py proves
 *                   both answers).
 *   ?program=down   the house program does not answer.
 *   ?listed=today   the first read of the lights is today's list, as on a
 *                   Devices page opened before the switch to the new system.
 *   ?house_page=bad the house program page's address setting cannot be read.
 *
 * Every request the page sends is kept, in order, on `window.__requests`
 * as {method, path, body}; a path the mock does not know is answered `{}`
 * and also kept on `window.__unmocked`, so a render can fail on it. */
import '../src/styles/tokens.css';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import AppChrome, { showsSongStrip } from '../src/components/AppChrome';
import RoomOwnershipBar from '../src/components/RoomOwnershipBar';
import { ToastProvider } from '../src/components/Toast';
import AvSyncPage from '../src/avsync/AvSyncPage';
import DevicesPage from '../src/devices/DevicesPage';
import HousePage from '../src/house/HousePage';
import RoomEffectsPage from '../src/roomeffects/RoomEffectsPage';
import RoomsPage from '../src/rooms/RoomsPage';
import StatusPage from '../src/status/StatusPage';

const params = new URLSearchParams(window.location.search);
const PAGE = params.get('page') ?? '/status';
const OWNER = params.get('owner') ?? 'spectra';
const NEW = OWNER === 'engine';
const MASTER_BACKEND = params.get('backend') === 'master';
const PROGRAM_UP = params.get('program') !== 'down';
const BAD_HOUSE_PAGE = params.get('house_page') === 'bad';

type Sent = { method: string; path: string; body: unknown };
const sent: Sent[] = [];
const unmocked: string[] = [];
Object.assign(window, { __requests: sent, __unmocked: unmocked });

const NOW = Date.now();

// ── the lights: the same three fixtures on either system, each system
// keeping its own settings for them (offsets differ, so a picture says
// whose they are)
const field = (name: string, group: 'base' | 'type', kind: 'text' | 'integer', description: string) => ({
  name, group, kind, required: name === 'name', default: kind === 'integer' ? 0 : '', description,
});
const TODAY_FIELDS = {
  hue: [field('name', 'base', 'text', 'What the light is called everywhere.'),
        field('pixel_count', 'base', 'integer', 'How many pixels it has.'),
        field('group_name', 'type', 'text', 'The Hue entertainment area it streams to.')],
  wled: [field('name', 'base', 'text', 'What the light is called everywhere.'),
         field('pixel_count', 'base', 'integer', 'How many pixels it has.'),
         field('ip_address', 'type', 'text', 'Where the strip listens.')],
};
// The settings the new system's engine uses, as device_console.engine_fields
// lists them; `resting` is one it learns from the lights that hold it.
const newField = (name: string, group: 'base' | 'type', kind: 'text' | 'integer', description: string) => ({
  name, group, kind, required: name === 'name' || name === 'pixel_count', default: null, description,
});
const NEW_BASE = [
  newField('name', 'base', 'text', 'What the light is called.'),
  newField('pixel_count', 'base', 'integer', 'How many pixels the light has.'),
  newField('refresh_rate', 'base', 'integer', 'How many times a second the light is redrawn. Left empty '
    + 'on a new light, the new system uses its usual rate.'),
];
const NEW_FIELDS = {
  hue: [newField('area', 'type', 'text', "The Hue bridge's own ID for the entertainment area. It is not lit "
          + 'without one.'),
        newField('bridge', 'type', 'text', "The new system's name for the Hue bridge the area is on. It is "
          + 'not lit without one.'), ...NEW_BASE],
  wled: [newField('address', 'type', 'text', "The strip's IP address or hostname. It is not lit without one."),
         newField('hardware_id', 'type', 'text', "The strip's MAC address. It is not lit without one: nothing "
           + 'is sent to an address until the strip with this ID answers there.'), ...NEW_BASE,
         newField('resting', 'type', 'text', 'A setting the new system keeps for its wled lights. It sends no '
           + 'description of it.')],
  dummy: NEW_BASE,
};
const light = (id: string, name: string, type: 'hue' | 'wled', offset: number, extra: Record<string, unknown>) => ({
  id, name, type, config: { name, pixel_count: type === 'hue' ? 1 : 150, ...extra },
  online: true, active: true, virtuals: [id], categories: { [id]: [type === 'hue' ? 'Singles' : 'Strips'] },
  timing_offset_ms: offset, in_use: true, duplicate_of: null,
});
const TODAY_LIGHTS = [
  light('hue-area-one', 'Hue area one', 'hue', 0, { group_name: 'Area one' }),
  light('hue-area-two', 'Hue area two', 'hue', 0, { group_name: 'Area two' }),
  light('strip-one', 'Strip one', 'wled', 20, { ip_address: '192.0.2.20' }),
];
const NEW_LIGHTS = [
  light('hue-area-one', 'Hue area one', 'hue', -40, { refresh_rate: 50, bridge: 'bridge-1', area: 'area-1' }),
  light('hue-area-two', 'Hue area two', 'hue', 0, { refresh_rate: 50, bridge: 'bridge-1', area: 'area-2' }),
  light('strip-one', 'Strip one', 'wled', 0, { refresh_rate: 60, address: '192.0.2.20',
    hardware_id: '00005e005301', resting: { effect: 'Blends' } }),
];
const lights = NEW ? NEW_LIGHTS : TODAY_LIGHTS;
let listedToday = params.get('listed') === 'today';
const listing = (onNew: boolean) => ({
  system: onNew ? 'new' : 'today',
  source: OWNER === 'released' ? 'stored' : 'live',
  devices: onNew ? NEW_LIGHTS : TODAY_LIGHTS,
  usage: { in_use: lights.length, not_in_use: 0, rule: 'a device is in use when a scene can light it.' },
  types: onNew ? ['dummy', 'hue', 'wled'] : ['hue', 'wled'],
  fields: onNew && !MASTER_BACKEND ? NEW_FIELDS : { dummy: [], ...TODAY_FIELDS },
  category_names: ['Matrix', 'Singles', 'Strips'],
  timing: {
    offset_limit_ms: 1000,
    convention: 'Negative fires this device EARLIER than the rest of the room, positive later, 0 unchanged.',
    applied_delay_ms: onNew ? { 'hue-area-two': 40, 'strip-one': 40 } : { 'hue-area-one': 20, 'hue-area-two': 20 },
  },
});
const offsetWords = (name: string, v: number) => (v === 0
  ? `${name} now fires with the rest of the room`
  : `${name} now fires ${Math.abs(v)} ms ${v < 0 ? 'earlier' : 'later'} than the rest of the room`);

const PROPOSAL = () => {
  const row = (d: typeof lights[number], measured: number, proposed: number, isRef: boolean) => ({
    device_id: d.id, device_name: d.name, measured_av_offset_ms: measured,
    current_timing_offset_ms: d.timing_offset_ms, proposed_timing_offset_ms: proposed,
    delta_ms: proposed - d.timing_offset_ms, is_reference: isRef,
    sentence: isRef ? `${d.name} is the slowest, so it sets the pace.`
      : `${d.name} lands ${Math.abs(measured - 180)} ms before the slowest — wait ${Math.abs(proposed)} ms.`,
  });
  const measured = (d: typeof lights[number], ms: number) => ({
    device_id: d.id, device_name: d.name, av_offset_ms: ms, intrinsic_ms: ms, applied_delay_ms: 0,
    runs: 3, sigma_ms: 6, spread_ms: 12, at_iso: new Date(NOW - 3600_000).toISOString(),
    delay_source: 'recorded', ignored_runs: 0,
  });
  return {
    system: NEW ? 'new' : 'today',
    applicable: true, reason: '', reference_device_id: 'strip-one',
    measured: [measured(lights[0], 120), measured(lights[1], 160), measured(lights[2], 180)],
    proposals: [row(lights[0], 120, 60, false), row(lights[1], 160, 20, false), row(lights[2], 180, 0, true)],
    spread_ms: 60, out_of_range: [], after_note: 'Measure again after applying to confirm.',
    offset_limit_ms: 1000,
  };
};

// ── house lighting: today's own (in the engine status) and the program's
const lighting = (enabled: boolean, name: string) => ({
  mode: { id: 'mode-evening', name }, enabled, source: 'ha', since_ms: NOW - 3600_000, manual: false,
  ha_value: 'evening', ha_value_ms: NOW - 3600_000, ha_mapped_mode: name, active: enabled,
  phase: enabled ? 'resting' : 'inactive', reason: enabled ? '' : 'house lighting is switched off',
  problems: [], recent: [], overrides_display_mode: false,
  season: { season: null, manual: false, auto_enabled: true, clock_season: null, count: 0 },
  music: { playing: false, policy: 'show', hue: 'hold', returns_in_s: null },
});
let programEnabled = true;
// Another mode than today's, so a page showing it says whose it is.
const programStatus = () => lighting(programEnabled, 'Night light');
// As spectra/api/house_program.py answers: the program is asked only on the
// new system.
const houseProgram = () => ({
  system: NEW ? 'new' : 'today', address: '127.0.0.1:8738', port: 8738, page_url: null,
  reachable: NEW ? PROGRAM_UP : null, status: NEW && PROGRAM_UP ? programStatus() : null,
  error: BAD_HOUSE_PAGE ? "house_page is a web address, not 'house.example'"
    : NEW && !PROGRAM_UP ? 'the house program did not answer: connection refused' : null,
});

const MODE = {
  id: 'mode-evening', name: 'Evening', ha_aliases: ['evening'], scenes: [], color_sets: [],
  flow: { scene_every_min: 45, journey_deg_per_min: 15, intensity: 0.25, colour_change: 'drift', reroll_every_min: 3, reroll_fade_s: 3 },
  fixtures: [], hue: [], music: 'show', music_hue: 'hold',
  transitions: { clock_glide_s: 90, button_glide_s: 5, music_debounce_s: 60, music_return_glide_s: 20 },
  notes: '', created_ms: 1, updated_ms: 1,
};

const STATUS = {
  dark: false,
  bridge: { connected: true, ws_url: 'ws://127.0.0.1:9/ws', intensity: null, track: null, next_track: null, last_event: null, counts: { responses: 0 } },
  conductor: { active_scene: null, leg_s: 30, journey: { active_set_id: null, custody: 'room', degrees_per_min: 2 }, virtuals: [], mechanisms: [], last_leg: null },
  ambient: { intent: 'off', phase: 'off', mode: 'off', groups: [], held: false },
  lighting: lighting(true, 'Evening'),
  light_show: { active: false },
  executor: { recent_writes: [] },
};
const ROOM_CONTROLS = {
  brightness_multiplier: 1, global_transition_ms: 0, ambient_enabled: false, ambient_on_music_pause: true,
  ambient_color: '#ffe392', ambient_color_dark: '#ffe392', ambient_hue_group_ids: [], display_mode: 'dark',
  display_light_bg_color: '#201830', display_light_bg_brightness: 0.3, background_fade_s: 1,
  scene_change_mode: 'full', force_scene_enabled: false, force_scene_scene_id: null,
  force_color_enabled: false, force_color_target_id: null, music_device_allowlist: [],
};
const hueGroups = () => {
  if (OWNER === 'released' && MASTER_BACKEND) return [];
  return lights.filter((d) => d.type === 'hue').map((d) => ({ id: d.id, name: d.name }));
};

const ROOM = {
  id: 'room-one', name: 'Room one', carrier_ids: ['strip-one', 'hue-area-one'], deselected_carrier_ids: [],
  selected_carrier_ids: ['strip-one', 'hue-area-one'],
  axis: { kind: 'vertical', floor: null, ceiling: null }, granularity: 'auto', block_pixels: 30,
  footprints: [], mapped_ids: [], mapped_carriers: [], unmapped_ids: ['strip-one', 'hue-area-one'],
};
const EFFECT = { id: 'fx-one', room_id: 'room-one', name: 'Dim Wave', kind: 'dim_wave', wavelength: 1, speed: 0.2, depth: 0.5, carrier_ids: [] };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json' },
});

window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(typeof input === 'string' ? input : (input as Request).url ?? input);
  const method = (init?.method ?? 'GET').toUpperCase();
  const body = init?.body ? JSON.parse(String(init.body)) : undefined;
  // Disco Lights' own API is under /spectra/api; a few shared reads (the
  // colour sets) go to the SpotFX API under /api.
  const path = url.replace(/^.*?\/spectra\/api/, '').replace(/^https?:\/\/[^/]+/, '').replace(/^\/api\//, '/');
  sent.push({ method, path, body });

  if (path === '/house-program' && method === 'GET') return json(houseProgram());
  if (path === '/house-program/settings' && method === 'PUT') {
    if (!NEW) return json({ detail: "today's system holds the lights" }, 409);
    programEnabled = Boolean(body?.enabled);
    return json({ settings: { enabled: programEnabled }, lighting: programStatus() });
  }
  if (path === '/ownership') return json({ owner: OWNER, activation: null, dark_fixtures: null, second_writers: null, hue_stream_refusals: {} });
  if (path === '/status') {
    return json({ app: 'spectra', increment: 'S2', scenes: 12, sequencer_enabled: false, bridge_connected: true,
      engine_dark: false, light_ownership: OWNER, room_journey_degrees_per_min: 2, room_wheel_position_deg: 140,
      house_plan_problem: null });
  }
  if (path === '/devices' && method === 'GET') {
    const onNew = NEW && !listedToday;
    listedToday = false;
    return json(listing(onNew));
  }
  const timing = path.match(/^\/devices\/([^/]+)\/timing$/);
  if (timing && method === 'PUT') {
    const d = lights.find((x) => x.id === decodeURIComponent(timing[1]))!;
    d.timing_offset_ms = Number(body.timing_offset_ms);
    return json({ status: 'applied', applied: 'live', system: NEW ? 'new' : 'today', device_id: d.id,
      timing_offset_ms: d.timing_offset_ms,
      summary: `${offsetWords(d.name, d.timing_offset_ms)}${NEW ? ', on the new system' : ''}` });
  }
  const device = path.match(/^\/devices\/([^/]+)$/);
  if (device && method === 'PUT' && NEW) {
    const d = lights.find((x) => x.id === decodeURIComponent(device[1]))!;
    const names = Object.keys(body.config).sort().join(', ');
    Object.assign(d.config, body.config);
    return json({ status: 'applied', applied: 'live', system: 'new', device: d,
      summary: `${d.id}: ${names} saved on the new system${names === 'address' && !MASTER_BACKEND
        ? '. If that light is already lit, the old address stays in use until the new system next takes the lights'
        : ''}` });
  }
  if (path === '/av-sync/device-proposal') return json(PROPOSAL());
  if (path.startsWith('/av-sync/measurements')) return json({ measurements: [] });
  if (path === '/av-sync/status') return json({ sessions: [] });
  if (path === '/room-controls/ambient-groups') return json({ groups: hueGroups() });
  if (path === '/room-controls') return json(ROOM_CONTROLS);
  if (path === '/engine/status') return json(STATUS);
  if (path === '/house/modes') return json({ modes: [MODE], aliases: { evening: 'mode-evening' }, current_mode_id: 'mode-evening' });
  if (path === '/house/targets') return json({ live: true, fixtures: [], categories: [], hue_areas: [] });
  if (path === '/house/settings' && method === 'PUT') {
    return json({ settings: { enabled: Boolean(body?.enabled) } });
  }
  if (path === '/house/settings') return json({ settings: { enabled: true } });
  if (path === '/rooms') return json({ rooms: [ROOM] });
  if (path === '/rooms/carriers') {
    return json({ carriers: [
      { id: 'strip-one', devices: ['strip-one'], device_names: ['Strip one'], device_types: ['wled'] },
      { id: 'hue-area-one', devices: ['hue-area-one'], device_names: ['Hue area one'], device_types: ['hue'] },
    ], hidden: [] });
  }
  if (path === '/rooms/map/status') {
    return json({ capture_source: { present: false, locked: false, source: 'none', calibration_grade: false,
      calibration_refusal: 'No camera is connected.', measured_by: '', aiming: false, pose_id: '', client: {} } });
  }
  if (path.startsWith('/rooms/room-one/plan')) {
    return json({ granularity: 'auto', block_pixels: 30, count: 2, estimated_seconds: 8, truncated: false,
      problems: [], per_carrier: {}, emitters: [], sub_device: false, spectra_owns: OWNER === 'spectra' });
  }
  if (path === '/rooms/capture-queue') {
    return json({ running: false, current: null, recent: [], session: { present: false, locked: false,
      session_id: '', pose_id: '', refusal: null, client: {}, host: { present: false, state: 'never',
      sentence: 'No camera host has connected yet.', absent_for_s: null, client: null } } });
  }
  if (path === '/room-effects') return json({ effects: [EFFECT] });
  if (path === '/room-effects/status') {
    return json({ running: false, live: OWNER === 'spectra', room_id: '', effect: null, emitters: [], gains: {},
      held_params: [], masks: {}, last_error: '', cost: { samples: 0, virtuals_per_tick: 0, ticks: 0, writes: 0,
        written_per_tick: 0, masked_per_tick: 0, per_tick_ms: { p50: 0, p95: 0, max: 0 }, target_tick_hz: 30,
        achieved_tick_hz: 0, writes_per_s: 0 } });
  }
  if (path === '/liveness') return json({ healthy: true });
  if (path === '/sequencer/status') return json({ last_moment: null });
  if (path === '/upcoming') return json({ uri: null, effective_mode: 'analysed', has_authored: false, events: [] });
  if (path === '/scenes' || path.startsWith('/scenes?')) return json([]);
  if (path.startsWith('/color-sets')) return json([]);
  if (/\/light-show\/arms/.test(path)) return json({ armed: [], song: { position_ms: null } });
  if (/\/light-show\/sequence-run/.test(path)) return json({ run: null });
  if (/\/light-show\/sequences\/recent/.test(path)) return json({ recent: [] });
  if (/\/light-show\/sequences/.test(path)) return json({ sequences: [] });
  if (/\/light-show\/sets/.test(path)) return json({ sets: [] });
  if (/\/device-preview\/favorites/.test(path)) return json({ effective_virtual_ids: [], virtual_ids: [] });
  if (/\/device-preview\/status/.test(path)) return json({ connected: false, paused: false, source: 'none', viewers: 0 });
  if (/\/device-preview\/layout/.test(path)) return json({ virtuals: [], width: 100, height: 50 });
  if (/\/intensity-scale\/mark/.test(path)) return json({ uri: null, mark: null, auto_factor: 1, effective_factor: 1, manual_min: 0, manual_max: 2 });
  if (/\/registry/.test(path)) return json({ categories: {} });
  if (/\/gradients2d/.test(path)) return json({});
  unmocked.push(`${method} ${path}`);
  return json({});
}) as typeof fetch;

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  close() {}
  send() {}
}
(window as unknown as { WebSocket: unknown }).WebSocket = FakeSocket;

/** The route the app is on, for a render to read after a tap: the House
 * chip's tap on today's system moves the app to /house. */
function Where() {
  const { pathname, hash } = useLocation();
  (window as unknown as { __where: string }).__where = pathname + hash;
  return null;
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ToastProvider>
      <MemoryRouter initialEntries={[PAGE]}>
        <AppChrome showSongStrip={showsSongStrip(PAGE)}>
          <RoomOwnershipBar />
          <main>
            <Routes>
              <Route path="/status" element={<StatusPage />} />
              <Route path="/devices" element={<DevicesPage />} />
              <Route path="/avsync" element={<AvSyncPage />} />
              <Route path="/house" element={<HousePage />} />
              <Route path="/rooms" element={<RoomsPage />} />
              <Route path="/room-effects" element={<RoomEffectsPage />} />
            </Routes>
            <Where />
          </main>
        </AppChrome>
      </MemoryRouter>
    </ToastProvider>
  </QueryClientProvider>,
);
