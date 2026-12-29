/** HOUSE LIGHTING's wire shapes (spectra/models/house_mode.py and
 * spectra/services/house.py status_dict — keep these in step). */

export type MusicPolicy = 'show' | 'calm' | 'ignore';
export type MusicHue = 'hold' | 'join' | 'room';
export type HueLookKind = 'hold' | 'off' | 'show';
export type TargetKind = 'fixture' | 'category' | 'everything';

export interface HouseTarget { kind: TargetKind; id: string | null }
export interface ScenePick { scene_id: string; weight: number }
export interface ColorPick { card_id: string; weight: number }

export interface FixtureHook {
  target: HouseTarget;
  level: number | null;      // percent, 100 = unchanged
  motion: number | null;     // 0..1 position in the effect's motion range
  fps: number | null;        // a cap — only ever lowers
  off: boolean;
  music_level?: number | null; // percent while the music show has the room
}

export interface HueLook {
  area: string;              // a Hue area id, or "*" for every area
  look: HueLookKind;
  kelvin: number | null;
  color: string | null;
  brightness: number;        // 1..100
}

/** `colour_change` picks WHICH of the two colour behaviours a resting
 * mode uses (spectra/models/house_mode.py's ColourChange): 'drift' is the
 * continuous colour journey at `journey_deg_per_min`; 'reroll' holds the
 * journey still and lands a different card from the mode's pool every
 * `reroll_every_min` over one `reroll_fade_s` fade. Both sets of numbers
 * are always stored, so switching back and forth loses no tuning. */
export type ColourChange = 'drift' | 'reroll';
export interface HouseFlow {
  scene_every_min: number;
  journey_deg_per_min: number;
  intensity: number;
  colour_change: ColourChange;
  reroll_every_min: number;
  reroll_fade_s: number;
}
export interface HouseTransitions {
  clock_glide_s: number; button_glide_s: number;
  music_debounce_s: number; music_return_glide_s: number;
}

export interface HouseMode {
  id?: string;
  name: string;
  ha_aliases: string[];
  scenes: ScenePick[];
  color_sets: ColorPick[];
  flow: HouseFlow;
  fixtures: FixtureHook[];
  hue: HueLook[];
  music: MusicPolicy;
  music_hue: MusicHue;
  transitions: HouseTransitions;
  notes: string;
}

export interface HouseModesResponse {
  modes: HouseMode[];
  aliases: Record<string, string>;
  current_mode_id: string | null;
}

export interface HouseTargets {
  live: boolean;
  fixtures: { id: string; name: string; type: string }[];
  categories: { name: string; fixtures: string[] }[];
  hue_areas: { id: string; name: string }[];
}

export type HousePhase = 'inactive' | 'standby' | 'resting' | 'music';

/** The `lighting` key on GET /api/engine/status (and GET /api/house/mode). */
export interface LightingStatus {
  mode: { id: string; name: string } | null;
  /** Phase 4's cutover switch (HouseSettings.enabled) — off = nothing applied. */
  enabled?: boolean;
  source: string | null;
  since_ms: number | null;
  manual: boolean;
  manual_until?: string;
  ha_value: string | null;
  ha_value_ms: number | null;
  ha_mapped_mode: string | null;
  active: boolean;
  phase: HousePhase;
  reason: string;
  problems: string[];
  /** While the new engine holds the lights: where the music does what it
   * was built to do there but not what the same mode does here
   * (spectra/services/house_program.py's notes). Not problems. */
  notes?: string[];
  /** True while this mode is governing the room's own look right now —
   * the global Default/Dark/Light display mode does not apply to it
   * (spectra/services/house.py's house_overrides_display, 2026-10-06). */
  overrides_display_mode?: boolean;
  recent: { at_ms: number; kind: string; [k: string]: unknown }[];
  music?: { playing: boolean | null; policy: MusicPolicy; hue: MusicHue; returns_in_s: number | null };
  next_scene_in_s?: number | null;
  /** How this mode's colours move, and the re-roll clock
   * (spectra/services/house.py's status_dict). `paused_because` is why a
   * re-roll is being held back right now (music, a media source, a pinned
   * Force Colour, a gradient) — null when nothing is holding it. */
  colour?: {
    change: ColourChange;
    drift_deg_per_min: number;
    reroll_every_min: number;
    reroll_fade_s: number;
    paused_because: string | null;
    last_set: string | null;
    next_reroll_in_s: number | null;
  } | null;
  scene?: { id: string; name: string };
  fixtures?: { levels: Record<string, number>; off: string[]; caps: Record<string, number>;
    /** phase 3: WLEDs the mode switches off -> seconds until the switch-off */
    switching_off?: Record<string, number> };
  motion?: { virtual: string; param: string; value: number }[];
  hue?: { looks: { area: string; look: string; mirek: number | null; color: string | null; brightness: number }[] } | null;
  /** HOUSE SEASONS: which dated overlay is on and what the dates say. */
  season?: SeasonStatus;
  error?: string;
  // ── phase 2: the Home Assistant seam (spectra/services/house_fixtures.py,
  //    house_voice.py, house.py MEDIA) ──
  clock_mode?: { id: string; name: string } | null;
  media?: SeamMedia;
  /** THE MEDIA LIGHTING FLAG (Home Assistant's input_boolean.media_lighting).
   * Off disarms the TV modes and every mode's music policy; the TV strip's
   * loan to Hyperion is unaffected. */
  media_lighting?: MediaLighting;
  tv_music?: boolean | null;
  /** media_player.lg_webos_tv_oled83c4pua_3, normalised; null = never
   * reported. False overrides tv_music/media's own lend — Spectra keeps
   * the TV strip whenever the TV itself is off (fm/tv-off-spectra-owns). */
  tv_power?: boolean | null;
  seam_active?: boolean;
  seam_reason?: string | null;
  tv_strip?: SeamTvStrip;
  fixtures_seam?: SeamFixtures;
  voice?: SeamVoice;
  // ── phase 3: energy and network (spectra/services/house_energy.py) ──
  energy?: HouseEnergyStatus;
}

export interface HouseEnergySettings {
  resting_fps: Record<string, number>; park_idle: boolean; send_on_change: boolean;
  keepalive_s: number; audio_pause_after_s: number;
}

export interface HouseEnergyStatus {
  acting: boolean;
  settings: HouseEnergySettings;
  parking: boolean;
  parked: string[];
  send_on_change_s: number | null;
  audio: { state: 'listening' | 'paused' | 'off'; listeners: string[]; reason?: string;
    paused_for_s?: number; resume_error?: string; quiet_for_s: number | null };
  fixtures: Record<string, { id: string; sent_fps: number; skipped_fps: number; packets_per_s: number | null }>;
  packets_per_s_estimate: number | null;
  mains_off: Record<string, number>;
  recent: { at_ms: number; kind: string; [k: string]: unknown }[];
}

export interface SeamMedia {
  source: string | null; state: string | null; since_ms: number | null;
  active: boolean; mode: string | null; words: string[];
}

export interface MediaLighting {
  on: boolean; reported: boolean; since_ms: number | null; source: string | null;
}

export interface SeamTvStrip { devices: string[]; owner: string; why: string | null; streaming: string[] }

export interface SeamFixture {
  device: string; name: string; target: 'on' | 'off' | 'lent' | 'unpowered' | null; why: string | null;
  in_flight: boolean;
  override: { power: 'on' | 'off' | null; lent_to: string | null; source: string; since_ms: number | null } | null;
  applied: { target: string; outcome: string; detail: string; at_ms: number } | null;
}

export interface SeamFixtures {
  acting: boolean; reason: string | null;
  /** A WLED's master brightness is Home Assistant's — Spectra never writes it (2026-10-12). */
  brightness_owner?: 'home_assistant';
  tv_music: boolean | null; tv_power?: boolean | null; fixtures: SeamFixture[]; withheld: Record<string, string>;
  /** The last power Spectra switched each WLED to, and under which mode — re-sent only on a mode change. */
  power_applied?: Record<string, { mode: string; target: string; on: boolean | null; at_ms: number }>;
  rechecks: Record<string, { state: string; attempts?: number; after_s?: number; reason?: string; moved?: boolean }>;
  mains_off?: Record<string, number>;
  pre_take?: Record<string, { on: boolean; at_ms: number }>;
  handed_back?: { at_ms: number; device: string; set: { on: boolean }; outcome: string; detail: string }[];
}

/** `state` is `'idle'`, one of the three editable voice_looks states
 * (listening/processing/responding), or `'handed_off'` — a fixed solid red
 * (2026-12-13) Spectra times itself: it starts to let go ~1s after the
 * call and is gone by the next status read. */
export interface SeamVoice {
  state: string; since_ms: number | null; fixtures: string[];
  skipped: { fixture: string; reason: string }[];
}

/** HOUSE SEASONS (spectra/models/season.py, spectra/services/seasons.py) —
 * a dated OVERLAY on his modes. A season changes what a mode LOOKS like;
 * it never changes which mode is set, and it never writes the mode, so
 * turning one off restores his authored look exactly. */
export type AnchorKind = 'fixed' | 'nth_weekday' | 'easter';
export type PoolMix = 'replace' | 'add';

export interface DateAnchor {
  kind: AnchorKind;
  month: number | null;
  day: number | null;
  /** Monday = 0 … Sunday = 6 */
  weekday: number | null;
  /** 1..5 from the start of the month, -1..-5 from its end */
  n: number | null;
  /** what expresses "the day AFTER Thanksgiving" (+1) */
  offset_days: number;
}

export interface SeasonWindow { start: DateAnchor; end: DateAnchor }

/** Only the six HouseFlow numbers, each optional — an absent field means
 * HIS value stands. There is no season default. */
export interface FlowOverlay {
  scene_every_min: number | null;
  journey_deg_per_min: number | null;
  intensity: number | null;
  colour_change: ColourChange | null;
  reroll_every_min: number | null;
  reroll_fade_s: number | null;
}

/** What a season lays over ONE mode. `scenes`/`color_sets` null = his pool
 * stands; `fixtures` and `hue` MERGE into his by target and by area, so a
 * season can give one fixture a setting the mode does not have without
 * restating the ones it does. */
export interface ModeOverlay {
  scenes: ScenePick[] | null;
  color_sets: ColorPick[] | null;
  mix: PoolMix;
  fixtures: FixtureHook[];
  hue: HueLook[];
  flow: FlowOverlay | null;
  notes: string;
}

export interface Season {
  id?: string;
  name: string;
  notes: string;
  /** is this season a candidate for the date clock at all */
  auto: boolean;
  windows: SeasonWindow[];
  /** overrides the narrower-window tie-break; every seeded season is 0 */
  priority: number;
  /** mode NAME -> overlay */
  modes: Record<string, ModeOverlay>;
  created_ms?: number;
  updated_ms?: number;
}

/** One row of GET /api/house/seasons' `summary`, with each window already
 * resolved to this year's dates. */
export interface SeasonRow {
  id: string;
  name: string;
  notes: string;
  auto: boolean;
  priority: number;
  active: boolean;
  in_window: boolean;
  windows: string[];
  modes: string[];
}

export interface SeasonsResponse {
  seasons: Season[];
  summary: SeasonRow[];
  auto_enabled: boolean;
  active_season_id: string | null;
}

/** The `season` key on the house status — what the Mode chip, the Now
 * panel and Home Assistant all read. */
export interface SeasonStatus {
  season: { id: string; name: string } | null;
  source: string | null;
  since_ms: number | null;
  manual: boolean;
  /** THE DATE CLOCK's switch (the Admiral: "On by default. Toggleable in settings.") */
  auto_enabled: boolean;
  /** what the dates say today, which can differ from what is on */
  clock_season: string | null;
  window: string | null;
  next_change: string | null;
  next_change_season: string | null;
  overlaid_modes: string[];
  count: number;
  /** why a season flip is not being painted right now — the sleep clause */
  deferred?: string;
}

export interface SetSeasonResponse {
  status: 'applied' | 'unchanged' | 'unknown_season';
  reason?: string;
  season?: string | null;
  known_seasons?: string[];
  auto_enabled?: boolean;
  seasons?: SeasonStatus;
}

export interface SetModeResponse {
  status: 'applied' | 'unchanged' | 'held_manual' | 'unmapped' | 'unknown_mode' | 'cleared';
  reason?: string;
  lighting: LightingStatus;
}

/** GET /api/house-program (spectra/api/house_program.py): which system
 * holds the lights, where the house program and its page are, and the
 * program's own status (the LightingStatus shape) when it answers. */
export interface HouseProgram {
  system: 'today' | 'new';
  address: string;
  port: number | null;
  /** The page's address when one is set; otherwise it is the app's own
   * host name at `port` (housePageUrl). */
  page_url: string | null;
  /** null while today's system holds the lights: the program is not asked
   * then. */
  reachable: boolean | null;
  status: LightingStatus | null;
  error: string | null;
}
