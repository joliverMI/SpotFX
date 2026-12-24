/** ═══════════════════════════════════════════════════════════════════════
 *  SpotFX in-app Help content — the single source of truth for user docs.
 *
 *  NOTE FOR FUTURE AGENTS (Claude/Opus & friends):
 *  Whenever you add or change a user-facing feature — a page, a keyboard
 *  shortcut, a mouse/long-press gesture, a filter syntax, a mode, a
 *  setting — UPDATE THIS FILE in the same change. This is part of "done".
 *  Rules of the road:
 *    • Keep entries short, imperative, and concrete ("Right-click places
 *      the armed event"), not marketing prose.
 *    • Shortcuts/gestures go in `table` rows with `kbd: true`; filter
 *      syntax in `table` rows with `kbd: false` (renders as one chunk).
 *    • `keywords` holds hidden search synonyms (e.g. "hotkey keybinding");
 *      the search is already typo-tolerant, so don't add misspellings.
 *    • `id`s are deep-link targets used by <HelpLink topic="..."/> buttons
 *      around the app — don't rename an id without updating its callers
 *      (grep for `topic="<id>"`).
 *    • Structure: top-level section per page/area → subsections → entries.
 *  ═══════════════════════════════════════════════════════════════════════ */

export type HelpRow = [keys: string, description: string];

export type HelpEntry = {
  id: string;
  title: string;
  /** Paragraphs of body text. */
  body?: string[];
  /** Two-column rows: shortcut/syntax → what it does. */
  table?: HelpRow[];
  /** true → first column rendered as keyboard keys (split on "+" and " / "). */
  kbd?: boolean;
  /** Hidden search synonyms. */
  keywords?: string;
};

export type HelpSection = {
  id: string;
  title: string;
  intro?: string;
  keywords?: string;
  entries?: HelpEntry[];
  subsections?: HelpSection[];
};

export const HELP_SECTIONS: HelpSection[] = [
  /* ── Getting started ─────────────────────────────────────────── */
  {
    id: 'overview',
    title: 'Overview & Concepts',
    keywords: 'getting started intro basics what is',
    intro:
      'SpotFX turns Spotify playback into music-synced lighting. It analyzes each track (beats, onsets, sections, energy) and fires lighting events on LedFX/Hue devices at exactly the right moments.',
    entries: [
      {
        id: 'concept-events',
        title: 'Events',
        keywords: 'composite sequence parallel random scene morph',
        body: [
          'An event is a reusable lighting action — a single effect, a sequence of steps, a beat-synced sequence, a morph, or a scene — stored as a nested tree (sequence / parallel / random groups containing actions). The page that AUTHORED them is gone (SPECTRA owns all authoring now — the Admiral, 2026-12-24); the stored events are still here and still readable, and SPECTRA\'s own Test Bed names them beside a song\'s triggers.',
        ],
      },
      {
        id: 'concept-triggers',
        title: 'Triggers & profiles',
        keywords: 'song profile timestamp intensity',
        body: [
          'A trigger fires an event at a specific timestamp in a specific song, with an intensity (0–1). The set of triggers for a song is its profile. Placing and tuning them is SPECTRA\'s Test Bed now; the Profile Builder page this app used to carry is gone.',
        ],
      },
      {
        id: 'concept-intensity',
        title: 'Intensity & section energy',
        keywords: 'energy brightness level 0-1',
        body: [
          'Every trigger has an intensity from 0 to 1 that scales the event (brightness, size, speed — whatever the event maps it to). Librosa analysis assigns each song section an energy level; new triggers default to the energy of the section they land in.',
        ],
      },
      {
        id: 'concept-labels',
        title: 'Labels & color sets',
        keywords: 'tag tags palette colors filter',
        body: [
          'Events and color sets carry lowercase labels (e.g. "chorus", "quiet"). Label filters pick which color sets an event may draw from — see Filter syntax below. Color sets are named palettes managed on the Color Sets page, which is still here.',
        ],
      },
      {
        id: 'concept-triggerless',
        title: 'Triggerless',
        keywords: 'automatic machine learning generated analyzed',
        body: [
          'Songs without a hand-built profile can still react: Triggerless mode maps analyzed features (bass, snare, sections) to event slots via the embedded pipeline and its training profiles.',
        ],
      },
    ],
  },

  /* ── Shared top bar ──────────────────────────────────────────── */
  {
    id: 'topbar',
    title: 'Top Bar (all pages)',
    keywords: 'status bar header play pause activate dinner party ambient scene color lock track time intensity',
    intro:
      'The slim bar under the navigation is shared by every page: the master controls plus live status, so you never have to switch to Now Playing to check or pause things.',
    entries: [
      {
        id: 'topbar-controls',
        title: 'Controls',
        keywords: 'play pause round button icon toggle dinner party ambient long press',
        table: [
          ['▶ / ⏸', 'Activate — master switch for trigger firing. Green ⏸ = active (click to pause), ▶ = paused (click to resume).'],
          ['🍽️', 'Dinner Party — ignore song triggers; use automatic ambient lighting.'],
          ['💡', 'Ambient Mode — hold the Hue groups at a static full-brightness color. Short press: all groups on/off. Long-press: pick individual groups (see "Ambient Hue groups").'],
          ['🌗', 'Display mode — cycles Default → 🌙 Dark → ☀️ Light. The icon flips immediately but the mode commits one second after the last click, so cycling past a mode never applies it. See "Dark / Light mode" under Settings.'],
        ],
        kbd: false,
      },
      {
        id: 'topbar-status',
        title: 'Status readouts',
        keywords: 'scene color set chip lock locked suspect recovering idle searching keep searching still searching low confidence failed unlocked give up not checked unknown song artist truncated progress duration intensity score color coded',
        body: [
          'Chips show the active Scene and Color Set (dot = marker color; hover the scene chip for the active Scene Group).',
          'The lock indicator says what the audio-sync matcher is doing with THIS song. While it is watching a locked song it reports live: green Locked, amber Suspect, red Recovering. Otherwise it says where the song got to — blue "Searching… 2/4" (still looking, and how many planned windows it has measured), blue "Searching…" with no count (its planned windows ran out without a confident lock, so it keeps searching the rest of the song and adopts a better lock the moment it finds one; hover for how many extra windows it has measured), red "Lock failed" (it genuinely gave up without a lock — the song reached its last 30 seconds, 45 seconds of song went by without one usable measurement, every window it measured over 45 seconds of song pointed further from the offset in use than that part of the song can safely confirm, or the offset is user-verified — so triggers are firing on whatever offset was already in use; hover for which), gray "Lock idle" (this song locked and the matcher has gone quiet — the only state that means all is well), gray "Not checked" (no sweep ran this play; hover for why, e.g. the Set List has xcorr turned off), gray "No lock" (nothing stored for this song at all) and gray "Lock unknown" (nothing has reported yet; it resolves on the next poll). Hover it for the detail, including the best offset it found.',
          'The right side shows the current track ("Title — Artist", truncated when long) and position / duration.',
          'The ⚡ score is the intensity of the last fired trigger (0–100), color-coded cool blue (low) → hot red (high). It clears on track change.',
        ],
      },
    ],
  },

  /* ── Search & filters ────────────────────────────────────────── */
  {
    id: 'search-filters',
    title: 'Search & Filter Syntax',
    keywords: 'find query special characters',
    intro:
      'Search boxes across the app (Color Sets, Devices, song pickers…) do live, case-insensitive substring matching over the listed fields — type any part of a name. Label-filter fields have extra syntax:',
    entries: [
      {
        id: 'filter-labels',
        title: 'Label filter syntax',
        keywords: 'exclude not minus comma separator negative',
        body: [
          'Used wherever you filter by labels — e.g. Triggerless event slots.',
        ],
        table: [
          ['chorus, big', 'Comma-separated labels: ALL listed labels must match.'],
          ['-quiet', 'Minus prefix excludes: matches anything NOT labeled "quiet".'],
          ['(blank)', 'No filtering — everything is eligible.'],
        ],
        kbd: false,
      },
      {
        id: 'filter-search-boxes',
        title: 'What each search box matches',
        body: ['Each page\'s search box matches these fields (case-insensitive, any substring):'],
        table: [
          ['Color Sets', 'Set name or any label.'],
          ['Devices', 'Category name; the import dialog filters by virtual id.'],
          ['Song pickers', 'Track title or artist.'],
          ['Comma lists', 'Label and genre inputs are comma-separated; whitespace is trimmed.'],
        ],
        kbd: false,
      },
    ],
  },

  /* ── Matrix dancers / GIF effects ────────────────────────────── */
  {
    id: 'matrix-gifs',
    title: 'Matrix Dancers, GIFs, Blackhole & Orbits',
    keywords: 'dancing stick figure gif keybeat animation matrix crystal dancer asset blackhole orbits particles',
    intro:
      'Animated GIFs (like the dancing stick figure) run on matrix devices via LedFX\'s keybeat2d effect: frames tagged as "beat frames" land on musical beats and LedFX interpolates between them, so the figure dances to the music with no per-beat traffic from SpotFX. Silence freezes the dance.',
    entries: [
      {
        id: 'gif-params',
        title: 'Dancer parameters',
        keywords: 'dance gif beat frames tint dancer color position stretch half beat',
        table: [
          ['Dance GIF', 'Which asset plays (dropdown lists the manifest; "(missing!)" = not uploaded to LedFX). Always change together with Beat Frames.'],
          ['Beat Frames', 'Frame indices that land on beats — comes from the asset manifest; never hand-edit for stock dances.'],
          ['Dancer Color', 'Runtime tint of the white master GIF (keybeat2d tint param). Ramps smoothly.'],
          ['Dancer X / Y', 'Position offset on the matrix (% of width/height).'],
          ['Dancer Width / Height', 'Stretch (100 = fit). Used by the flare stretch burst.'],
          ['Half Beat', 'Dance at half speed — nice for mellow sections.'],
        ],
        kbd: false,
      },
      {
        id: 'gif-dancer-event',
        title: 'The "Dancer" scene',
        keywords: 'scene update flare big move fallback burst style disco wave',
        body: [
          'The seeded "Dancer" Scene Update switches the Matrix to keybeat2d (First lane). Scene updates (Rest lane) randomly swap dance style (basic / disco / wave), shuffle position, toggle half-beat or flip, or recolor. Shape/Combo flares fire a BIG move — an exaggerated 4-beat GIF burst or a stretch burst — using a "Fallback (s)" burst: LedFX itself restores whatever was dancing before after the burst, so the normal dance always comes back. Color flares change the dancer tint.',
          'Re-seed or update with scripts/seed_dancer_event.py.',
        ],
      },
      {
        id: 'native-dancer',
        title: 'The Dancer effect & "Dancers" scene',
        keywords:
          'dancer effect native dance type tai chi ballet cowboy robot moonwalk floss worm hip hop salsa tango partner somersault stage angle burst threshold third color intensity bands',
        body: [
          'The native LedFX "dancer" effect (no GIFs) renders one or two procedural stick figures that dance to the beat engine: key poses land on beats, moves chain randomly from each dance\'s move set, and every change — dance type, partner, rotation, even effect switches — blends through choreography instead of cutting. Ten dances ship: tai chi (default — rebuilt as Avatar-style bending forms: big arm swirls, rooted fire strikes, low horizontal stretches), ballet (realistic vocabulary: port de bras, pirouettes, penchée, grand jeté, pas de deux), cowboy line dance, robot, moonwalk, flossing, the worm, hip hop, salsa, tango and k-pop (synchronized pop-and-lock formation). Big stretch poses that land inside a beat window HOLD as a synced flourish while an amplified flame burst fires from the stretched limb.',
          'The skeleton has a two-segment spine, a neck, and 3D yaw — chest pops and worm waves bend through the spine, heads nod and snap, and spins (pirouettes, chaîné turns, spin-freezes, underarm turns) really rotate the figure with foreshortening. In "together" dances (ballet, salsa, tango) the pair genuinely holds hands: both held arms re-solve to a shared clasp point, releasing only for turns, leaps and swaps.',
          'The dance runs on a surge clock: it progresses steadily at "Dance Speed" and lunges forward on every beat — harder on loud hits, so big flourishes accelerate straight into the flame bursts. A beat-locked groove layer (pendulum arm swing, shoulder and hip counter-sway, head bob, a lift into every beat) keeps the whole body moving BETWEEN key poses, scaled by each dance\'s energy and the music; fluid dances ease with follow-through so limbs overshoot and settle instead of parking. Colors: each dancer is one solid color — the foreground Gradient sampled 120° after its center (the partner sits 120° before it); "Third Color" shows in stunt flashes (near-black, the default, uses the gradient instead); BG Color stays a normal background layer.',
          'Flames are THROWN by the dance: on beats louder than "Burst Threshold", the flourishing limb — whichever extremity is actually moving fastest — fires a plume mid-swing along its own motion, inheriting its momentum (a still body radiates from the chest instead). Plumes are buoyant with minor vortices, grab one random third of the gradient, grow in size/brightness/life with loudness, and a hot ember trickle follows the moving limb between beats. Mirrored dancers\' plumes collide at the midline and flare upward like meeting flame fronts.',
          '"Partner" (the family\'s Reverse toggle: 2 dancers = reversed) adds the second dancer. Mirror dances (tai chi, robot, moonwalk, floss, worm, hip hop): the lead steps aside and the partner drops in Matrix-Neo style, and leaves with a superman takeoff + burst. Together dances (ballet, salsa, tango): the partner falls from the top into a catch, and leaves spun off screen. "Stage Angle" changes of 20°+ make the dancers somersault into the new orientation — in Shape morphs it rides the shared Twist sub-field (absolute or nudge, with lo/hi/wrap), so twist nudges literally flip the dancers; Dance Speed / Dance Intensity / Burst Threshold are per-param nudgeable under the Reactivity aspect. "Trail Length" is the shared particle-family trail.',
          'Transitions are choreographed: to/from the particle effects the dancers somersault-tuck and dissolve into (or assemble from) particles; radial sucks them in / blooms them out; when Pacman comes in they run away from it. The phased-transition lead fires these switches early so the payoff lands on the trigger.',
          'The seeded "Dancers" scene (member of Mid Group and Drop Group) picks the dance by trigger intensity — 0-4 calm (tai chi, ballet), 4-7 mid (cowboy, salsa, moonwalk, worm), 7-10 high (hip hop, robot, tango, floss, worm) — then randomly within the band; shape flares re-roll the dance, toggle the partner, or somersault the stage. Re-seed with scripts/seed_dancers_scene.py; author new dances via tools/dancesmith (see its README).',
        ],
      },
      {
        id: 'matrix-blackhole',
        title: 'Blackhole effect',
        keywords: 'swirl vortex spiral blobs gradient infall reverse trail comet',
        body: [
          'A custom LedFX matrix effect: gradient-colored blobs spawn at the perimeter, spiral into the center, speed up and stretch into comet trails as they fall, and blend where they overlap. Fully audio-reactive without SpotFX traffic.',
        ],
        table: [
          ['Swirl', 'Spiral amount; sign sets direction, 0 = straight infall.'],
          ['Reverse Flow', 'Blobs erupt from the center outward instead.'],
          ['Field Radius', 'Where blobs spawn, as a fraction of the panel edge.'],
          ['Trail Length', '0 = crisp dots, 1 = long comet smear.'],
          ['Spawn Rate / Beat Burst', 'Continuous blobs per second + extras on each beat.'],
          ['Max Blobs / Edge Speed', 'Density controls: hard cap on live blobs, and rim speed as a fraction of center speed (low = blobs linger and crowd the rim).'],
          ['Accel / Kill Radius / Horizon Hold', 'Speed-curve exponent (higher = slower rim, harder fall), the radius where blobs are consumed, and how long a blob orbits the horizon before fading.'],
          ['Audio Spawn / Audio Speed', 'How much the chosen Audio Band boosts spawning / infall speed. Audio Speed goes to 5, multiplying speed by up to 1 + 2×value on a full-power hit (11× at max) — above ~2 the swirl saturates at its 3 rev/s cap, so extra value goes into radial motion.'],
          ['Color Mode', 'wheel: gradient wraps the circle and rotates with Gradient Spin (direction follows the swirl); band: lows/mids/highs pick gradient positions; random: uniform (spin invisible).'],
          ['Horizon Size / Horizon Audio', 'Event horizon: blobs fall into orbit at this radius (grows with sound when Horizon Audio is positive), turn the Accent Color while circling, then fade. The disc inside shows the BG color. 0 = classic fall-to-center.'],
          ['X / Y Offset', 'Move the center point around the matrix — same sub-fields as radial and orbits, so one morph step can steer whichever of the three is running.'],
          ['Particle handoff', 'Switching between Blackhole and Orbits (either direction, or recreating the same effect) hands the on-screen particles, trails AND the live gradient to the incoming effect — blobs become orbiting particles and vice versa instead of vanishing, and colors stay continuous until the next SpotFX color action repaints. The spin direction and blob size carry over too: the incoming effect flips its swirl/reverse sign to keep rotating the same way, and eases from the old blob size to its own. Coming from Orbits, EVERY particle is kept and starts swirling in (or erupting out) like a native blob; Handoff Ease sets how many seconds they take to wind up to full speed.'],
          ['Radial handoff', 'Switching to Radial: over the first half of the crossfade every blob breaks orbit and spirals into the radial\'s center, pinching bright; the ring pattern then STRETCHES outward from that point like an explosion (a real zoom of the pattern — the background color just fades in separately), with Twist sign flipped so the spiral keeps rotating the same way. Switching FROM Radial: the pattern converges onto the handover point — with an event horizon everything INSIDE the ring stretches outward to it while everything OUTSIDE collapses onto it, the whole pattern compressing into a narrow band at the ring that dissolves as blobs burst from it; without a horizon it collapses to a point and the burst fires from the center — native outflow in Reverse mode; in infall mode the burst arcs outward, stalls, and falls back in. Longer effect-switch ramps (≥1.2 s) give the two phases room to read.'],
          ['Morph Steps', 'The Shape aspect sub-fields Swirl, Horizon size, Blob size, X/Y offset (absolute or nudge, bindable) and Reverse (tri-state) morph the vortex from scene lanes and flares like any other shape. The Reactivity aspect\'s per-param menu reaches everything else: Spawn Rate, Beat Burst, Infall Speed, Accel, Edge Speed, Max Blobs, Horizon Hold, Impulse Decay….'],
        ],
        kbd: false,
      },
      {
        id: 'matrix-eye',
        title: 'Eye effect & "Eye" scene',
        keywords:
          'eye iris pupil gaze flames blink eyelid snap stare drift search spin flicker charge lull drop',
        body: [
          'A custom LedFX matrix effect: a big eye — black pupil inside a gradient-wheel iris — that watches the room. The gaze drifts among 9 positions (center + 8 on a ring at Gaze Radius), wandering curvy, orbit-like paths when the music is calm and darting straight and angular when it\'s hot; energetic music also searches faster and homes in closer (the "close enough" boundary breathes, so it sometimes locks right onto a spot and sometimes gives up early). Beats louder than Snap Threshold make the gaze dart — fluidly, just very fast — to a new ring position and hold the stare (Snap Hold, longer on bigger hits). The iris rotates at Spin (Spin Audio adds music boost; 0 = constant) and Flames turns on flickering flame tongues growing from the iris rim — an extension of the iris in the same gradient, with flame intensity, randomness AND flicker speed all growing with the music via Flame Audio.',
        ],
        table: [
          ['Iris / Pupil Size', 'Radii as a fraction of the panel. The shared Field Radius shape sub-field lands on the iris, Blob Size on the pupil, so generic size morphs work.'],
          ['Gaze Radius', 'The ring the 8 look-at positions sit on.'],
          ['Gaze Depth', '3D eyeball illusion: as the eye looks away from center the iris foreshortens into an ellipse and the pupil leads into the gaze, so it reads as physically looking AT a spot. 0 = flat googly eye.'],
          ['Drift Speed / Audio Speed', 'Base search speed and how hard the Audio Band boosts it.'],
          ['Snap Threshold / Snap Hold', 'Impulse a beat needs to snap the gaze (0 = every beat), and the base stare length after a snap.'],
          ['Spin / Spin Audio', 'Iris rotation (rev/s, sign = direction) and its independent music boost.'],
          ['Flames / Flame Audio', 'Flame amount from the rim (0 = off) and how much music grows the tongues, their chaos and their flicker rate.'],
          ['Charge / Lull / Drop', 'Charge streams the flames inward to be absorbed while the iris swells and the pupil shrinks; Lull looks back to center and closes both eyelids from above and below (fast start, pause just overlapping the iris, then shut to a lash line); Drop snaps the eye open with a huge flame explosion.'],
          ['The "Eye" scene', 'Seeded member of Mid Group, Drop Group and Dark Hype: First fires the Eye Scene Setter (tuned matrix look with flames riding trigger intensity, Strips on Blackhole Strip, Singles power, scene-group color); Shape fires a temporary flame flare (LedFX restores it after a few seconds), a pupil dilation, a gaze widen or a spin flip; Color cycles the "Orbits" color group or an ambient flip. Re-seed with scripts/seed_eye_scene.py.'],
        ],
        kbd: false,
      },
      {
        id: 'matrix-orbits',
        title: 'Orbits effect',
        keywords: 'orbits particles tether ring jiggle trail spin color jump fly in off',
        body: [
          'A custom LedFX matrix effect, sibling of Blackhole: a fixed set of particles (default 6) stays on the matrix permanently. Each is tethered to a point on a ring around the center and orbits it with comet trails; the ring itself spins. Changing the particle count animates — a removed particle flies off in a random direction, a new one flies in and the rest re-space around the ring.',
        ],
        table: [
          ['Particles', 'How many particles live on the matrix (1–16). Morphable via the Shape aspect\'s "Edge / particle count" sub-field (shared with radial\'s polygon edges).'],
          ['X / Y Offset & Field Radius', 'Center point and overall scale — same params as radial/blackhole, so shape morphs steer all three.'],
          ['Tether Radius', 'Ring the tether points sit on (the Horizon size shape sub-field). 0 = everything orbits the center.'],
          ['Orbit Radius / Particle Size', 'Radius of each particle\'s path around its tether, and its drawn size in pixels.'],
          ['Ring Spin / Orbit Speed / Reverse Spin', 'Ring rotation (fraction of base speed), base orbit revolutions per second, and direction flip (the Reverse shape sub-field).'],
          ['Jiggle', '0 = clean synchronized orbits; 1 = each particle wanders smoothly and randomly within its orbit radius, and audio reactions fully decorrelate between particles.'],
          ['Tether Scatter', '0 = tether points perfectly equidistant around the ring; 1 = each tether sits at its own random ring position (no equidistance bias).'],
          ['Reactivity (master)', 'One knob, exposed to the Reactivity aspect spread: multiplies Speed Jump Max, Speed Jump Jog, Brightness Audio and Size Audio — balance those once, then scale the whole response with this.'],
          ['Speed Jump Max / Speed Jump Jog', 'Cap on the music-driven speed boost, and how hard onsets/beats knock particles off course (a decaying bounce).'],
          ['Brightness / Size Audio', 'Music pumps particle brightness and inflates particle size.'],
          ['Colors', 'Particles sample the gradient at evenly spaced points; Gradient Spin rolls the colors over time; trails are each particle\'s own color fading out, exactly like Blackhole.'],
          ['Particle handoff', 'Switching from Blackhole adopts its brightest blobs: they glide from where they are into tether orbits over Enter Time seconds, colors morphing from carried-over to slot colors, spin direction and blob size carrying over (Reverse flips to keep rotating the same way; size eases to its own). If Blackhole had fewer blobs than Particles, the deficit spawns in fast (~half a second) from the Blackhole\'s spawn zone — the center when it was erupting, the rim when infalling; the brightest surplus blobs (up to ~12) fly out along the Blackhole\'s flow (outward off-panel, or sucked into the center, fading exactly as they arrive), while horizon-captured blobs and the dim remainder simply fade out in place via the carried-over trails. Trails survive in both directions.'],
          ['Radial handoff', 'Switching to Radial: the particles spiral into the radial\'s center over the first half of the crossfade, then the ring pattern stretches outward from that point like an explosion (Twist sign flipped to keep rotating the same way; the background color fades in separately). Switching FROM Radial: the pattern zooms down into the center, then the full particle set spawns bright AT the center and visibly shoots out to its orbits, with Reverse adopted so the spin continues the radial\'s apparent rotation.'],
          ['Enter Time', 'Seconds a new or adopted particle takes to glide into its orbit — governs count-increase fly-ins and the Blackhole→Orbits handoff.'],
          ['Color Jump', 'Integer slot rotation of the particle→color assignment. Nudge it +1 from a morph step (Reactivity per-param menu) to make colors jump A,B,C → C,A,B on cue.'],
          ['Morph Steps', 'Shape aspect: X/Y offset, Horizon size (= tether radius), Field radius, Edge / particle count (= Particles), Blob size (= Particle Size) and Reverse apply directly. Reactivity per-param menu reaches Jiggle, Tether Scatter, Ring Spin, Orbit Speed, the jump/jog/brightness/size reactivities and Color Jump.'],
          ['The "Orbits" scene', 'Seeded scene mirroring Black Hole: First fires the Orbits Scene Setter (tuned matrix look, Strips on Orbits Strip, Singles power, and an "Orbits" color-group pick); Shape randomly reverses spin or adds/removes a particle — matrix and strips together; Color randomly color-jumps (matrix + strips) or cycles the "Orbits" color group. Chill Orbits follows the same pattern with its "Calm" color group. scripts/seed_orbits_scene.py is the original seed (pre-strips — re-running it reverts Strips to melt).'],
        ],
        kbd: false,
      },
      {
        id: 'matrix-fireworks',
        title: 'Fireworks effect',
        keywords: 'fireworks burst explode particles spawn center trail fade volume',
        body: [
          'A custom LedFX matrix effect, third sibling of Blackhole and Orbits: fireworks burst from random points (weighted toward the center), their particles flying apart, decelerating and fading with comet trails. All particles of one firework share a color; each firework picks its own at random from the gradient. Music volume drives brightness, burst size and launch speed; spawn pacing mirrors Blackhole (Spawn Rate + Beat Burst + Audio Spawn, capped by Max Particles).',
        ],
        table: [
          ['Burst Size / Speed / Life / Drag', 'Particles per firework, base explosion speed, particle lifetime, and how hard they decelerate after the burst. Audio Burst Size sets how much volume grows each firework\'s particle count (0 pins it at Burst Size).'],
          ['Reverse', 'Implode instead of explode: particles are born dim at their flight distance and BRIGHTEN as they converge onto the burst point — a near-perfect time reversal of the explosion. Same Reverse morph sub-field as Blackhole/Orbits, so shared shape morphs flip all siblings together. Works on the strip too — the pair races toward each other, brightening into the meet.'],
          ['Spawn Rate / Beat Burst / Audio Spawn', 'Continuous fireworks per second + extras on each beat + band-driven boost — the same pacing model as Blackhole.'],
          ['Audio Speed / Audio Brightness', 'How much volume boosts explosion speed and brightness.'],
          ['X / Y Offset & Field Radius / Blob Size / Trail Length', 'Shared shape sub-fields — one morph step steers whichever sibling is running.'],
          ['Particle handoff', 'Switching to Blackhole or Orbits hands the live firework particles over — they become infalling blobs / orbiting particles. Switching INTO Fireworks: from Blackhole the event horizon explodes (a safe number of captured blobs) and the stray blobs fly away too; from Orbits every particle explodes as its own firework in its own color; from Radial the pattern implodes and then goes up as one grand firework from the center. To Radial it shares the particle gather-then-bloom transition.'],
          ['The "Fireworks" scene', 'Seeded scene mirroring Black Hole (scripts/seed_fireworks_scene.py, re-runnable): First fires the Fireworks Scene Setter — Matrix→Fireworks and Strips→Fireworks Strip with the looks captured from the LedFX "default" presets (stored as the SpotFX catalog defaults, so every switch starts from the full tuned config), Singles→power, plus the same starter color picks as Black Hole; the Matrix burst size and Beat Burst ride the trigger intensity. Rest = palette morph + Color Flare; Shape randomly reverses (implosion fireworks, matrix + strips together) or nudges burst size ±2; Color cycles the "Orbits" group or fires Ambient Flip and Back.'],
        ],
        kbd: false,
      },
      {
        id: 'matrix-pacman',
        title: 'Pacman effect',
        keywords: 'pacman ms pac-man maze ghosts dots power pellet fright reverse chase wipe arcade game',
        body: [
          'A custom LedFX matrix effect: a mini Ms. Pac-Man game tuned for the crystal ball. She eats dots through a bold 18×18 single-lane maze with wrap-around tunnel openings; up to four classic-colored ghosts chase her. A lone ghost can never catch her — it stumbles (white blink) and scrambles away — but two ghosts cornering her at once DO catch her: she blinks out and respawns at the start while all ghosts return to the center house. Ghosts (re)spawn from the house doors with ~1s of can\'t-be-eaten invulnerability, so camping their spawn in fright mode doesn\'t pay. Eating one of the four power dots frightens the ghosts: they flash blue, flee, and she hunts them down. Clearing every dot flashes the maze white and refills it. Characters are soft glow blobs, not sprites — color and motion tell the story at LED resolution.',
          'Audio: she jumps forward on every beat (Beat Jump cells), her speed rides the selected Audio Band (Pacman Speed + Speed Audio), and the maze walls are one uniform color from the gradient that rolls through it over time — faster when the music is loud (Wall Color Roll + Wall Roll Audio).',
          'Switching effects on the matrix plays a transition gag: a big chomping Ms. Pac-Man sweeps across the panel, eating the old effect away (wipe out) or revealing the maze behind her (wipe in). It rides the LedFX crossfade, so the virtual\'s transition time sets the sweep duration.',
        ],
        table: [
          ['Reverse', 'Forces permanent power-dot mode: ghosts stay blue and flee, she hunts and eats them, and eaten ghosts respawn already frightened. Same Reverse morph sub-field name as the particle siblings.'],
          ['Fright Time', 'Seconds ghosts stay frightened after a power dot (blue/white flashing near the end). Ignored while Reverse is forced.'],
          ['Ghosts / Ghost Speed', 'How many ghosts (1–4, classic red/pink/cyan/orange) and their speed as a fraction of hers — capped below 1, and only a two-ghost pincer can catch her. Changing the count live despawns/respawns via the center house.'],
          ['Pacman Speed / Speed Audio / Beat Jump', 'Baseline speed in maze cells per second, how much music intensity boosts it, and how many cells she skips ahead on each beat (eating dots along the way).'],
          ['Wall Gradient / Wall Color Roll / Wall Roll Audio / Wall Brightness', 'All walls share one color sampled from the gradient; the sample point bounces back and forth through the gradient (no snap at the ends) at the base rate plus a music-level boost.'],
          ['Dot Brightness / Blob Size', 'Pellet brightness (power dots pulse on the beat) and the character glow radius in pixels. Blob Size shares the same shape morph sub-field as the particle effects\' blob size; Ghosts shares the Edge / Particle Count sub-field.'],
          ['Trail Length', 'Comet trails behind her and the ghosts, exactly like Orbits: 0 = crisp blobs, 1 = long smears. Walls and dots stay crisp.'],
          ['Smooth Motion', 'On (default): rendered positions ease toward the true game positions, so beat jumps and stumble recoils glide instead of teleporting. Purely cosmetic — collisions and eating use the real positions; tunnel wraps still snap across.'],
          ['Audio Band / Impulse Decay', 'Which frequency band drives speed and wall roll, and its smoothing decay — same reactivity plumbing as Blackhole/Orbits.'],
          ['Morph Steps', 'Shape aspect reaches Reverse, Ghosts, Blob Size, Wall Color Roll and Fright Time; the Reactivity per-param menu reaches Pacman Speed, Speed Audio, Beat Jump, Wall Roll Audio, Ghost Speed and Impulse Decay. Color morphs steer the wall gradient.'],
          ['Transitions', 'Switching to Blackhole, Orbits, Fireworks or Squiggles skips the wipe and plays in two phases: first the maze walls and dots fade to black while the characters keep playing, then — at ~45% of the crossfade — each character becomes a particle, its own exploding firework, or a wriggling squiggle, keeping its color (she flies off yellow, frightened ghosts blue) and comet trails. Every other switch into or out of Pacman plays the big-pacman wipe (except Pacman→Pacman config recreations).'],
          ['The "Pacman" scene', 'Seeded scene mirroring Fireworks (scripts/seed_pacman_scene.py, re-runnable): First fires the Pacman Scene Setter — Matrix→Pacman with the full Default-preset look asserted (ghost count rides trigger intensity 2–4, Beat Jump rides it 0.8–3.0), Strips→Orbits Strip, Singles→power, plus the same starter color picks as Fireworks. Rest = palette morph + Color Flare; Shape randomly toggles Fright! (reverse) or adds/removes a ghost; Color cycles the "Orbits" group or fires Ambient Flip and Back.'],
        ],
        kbd: false,
      },
      {
        id: 'phased-transition-lead',
        title: 'Phased transitions land on the beat',
        keywords: 'transition lead phase bloom erupt morph handoff early fire anchor payoff radial particles pacman crossfade timing',
        body: [
          'Some effect switches are two-phase choreographies riding the crossfade: particles→Radial gathers first and BLOOMS at ~45%, Radial→particles implodes first and ERUPTS at ~45%, and Pacman→particles fades the maze first before the characters morph at ~45%. Left alone, the switch instant would land on the trigger and the visual payoff would arrive noticeably late.',
          'The trigger engine compensates automatically: when a planned morph step switches between such a pair (registry: services/transition_phases.py), the whole fire is scheduled EARLY by that fraction of the crossfade — the bloom / eruption / character-morph lands on the trigger\'s timestamp instead of the switch. The crossfade length is the effect-switch ramp for scene-override fires, or the virtual\'s configured transition time otherwise; fire logs show the shift as "transition_lead=NNNms".',
          'Scene Groups get this too: the planner peeks which member the rotation will pick (weighted rolls and random-start seeds are locked in at plan time — rotation cursors still only advance when the fire actually happens), rolls its First/Rest lane, follows the lane\'s event_ref into the scene setter, and shifts the fire by the setter\'s switch lead. The Now Playing preview names the peeked member; if anything moves the rotation between planning and firing (another group fire, a Scene Morph, Force Scene, an edit), the fire safely re-rolls fresh instead of honoring the stale pick.',
          'Only switches firing at the event\'s anchor time shift the schedule — a switch buried in a delayed sequence step or a staggered lane never drags the rest of the event early. Editor previews fire immediately, so no lead applies there.',
        ],
        kbd: false,
      },
      {
        id: 'matrix-squiggles',
        title: 'Squiggles effect',
        keywords: 'squiggles chains hex zigzag wriggle collide bounce explode firework straight',
        body: [
          'A custom LedFX matrix effect, fourth member of the particle family, fitted to the crystal ball\'s real LED lattice: chains walk the device\'s live-LED grid (diagonal neighbors + two-row verticals — six directions, none horizontal), so every lit pixel of a chain is a physical LED and nothing is lost to the ball\'s mask. A step may turn only one slot (never straight through a vertex, never reverse) while error-diffusion steering keeps each chain\'s center of mass on a straight line; headings stay a configurable buffer away from horizontal.',
          'Spawn pacing mirrors Blackhole (Spawn Rate + Beat Burst + Audio Spawn, capped by Max Chains), but there is no attractor: chains are born ON the crystal\'s silhouette edge with a few segments already laid inward (visible immediately), aimed at the center ±30°; they fly straight through, leave the silhouette and delete. When two chains meet head-on (more than 90° between headings) both explode into a firework of sparks in their own colors; a shallower contact bounces them apart elastically.',
        ],
        table: [
          ['Step Size / Step Count', 'Hex edge length in pixels (the minimum step, default 2) and chain length in steps. Audio Length grows chains with the music.'],
          ['Blob Size', 'Chain thickness (0.5–6) — shares the family Blob Size morph sub-field, so one shape morph steers all the particle siblings.'],
          ['Jiggle', 'Like Orbits: 0 = uniform chains, 1 = each chain wanders its own step size and thickness.'],
          ['Horizontal Gap', 'Degrees the flight heading must stay away from horizontal (default 25) — the "distinctly not horizontal" rule.'],
          ['Speed / Audio Speed / Brightness Audio', 'Center-of-mass speed in px/s, its music boost, and audio-pumped brightness.'],
          ['Reverse', 'Every chain turns around and retraces its path back out; new chains keep entering from the edge.'],
          ['Particle handoff', 'Switching between Squiggles and Blackhole/Orbits/Fireworks hands the live chains over: each chain head becomes a blob / orbiting particle / its own exploding firework, and adopted particles become new chains flying across. From Pacman it inherits the two-phase morph: the maze fades, then her and the ghosts sprout squiggle tails in their own colors. Radial handoffs are choreographed both ways: FROM Radial, the pattern implodes and then bursts into one chain per radial edge/segment flying out of its center; TO Radial, two envoy chains race in from opposite edges, collide at the radial\'s center in a spark explosion, and the radial blooms out of it — retimed every frame so the blast lands on the payoff point the transition planner anchors to the trigger.'],
          ['The "Squiggles" scene', 'Seeded scene mirroring Black Hole (scripts/seed_squiggles_scene.py, re-runnable): First fires the Squiggles Scene Setter (full tuned look, beat bursts ride trigger intensity 1–5, Strips→Orbits Strip, Singles→power, same starter color picks); Rest = palette morph + Color Flare; Shape randomly reverses or flips chain length long/short; Color cycles the "Orbits" group. The scene is a member of every scene group that includes Black Hole (weight 1).'],
        ],
        kbd: false,
      },
      {
        id: 'strip-blackhole-orbits',
        title: 'Blackhole Strip & Orbits Strip (1D)',
        keywords: 'strip 1d linear blackhole orbits particles ring overlap blend explode split hue midpoint',
        body: [
          'Both matrix effects have 1D siblings for LED strips — best on circular strips with connected ends, since positions wrap around. They share the 2D effects\' parameter names, so the same SpotFX shape/reactivity morphs, color actions and scene sets steer them.',
          'Blackhole Strip is the 2D Blackhole seen through a 1-pixel ring stretched out to the strip: blobs keep their spiral physics, appear at their angle, brighten as they approach the sample ring, peak passing through and trail away (Approach Width tunes that envelope; Field Radius picks where along the fall the ring sits). Swirl slides blobs along the strip, Gradient Spin rotates the whole pattern at a baseline speed, and Reverse erupts blobs from the center outward. There is no event horizon in 1D.',
          'Orbits Strip flattens the particle system onto the strip: a fixed set of particles tethered to evenly-spaced points on a spinning ring, oscillating around their tethers with the same Jiggle wander as 2D Orbits. Jiggle stacks onto every random decision: near 0 all particles roll the same outcome together, at 1 each rolls independently.',
          'Fireworks Strip: each firework spawns TWO particles at a random strip position (no center weighting) that race away from each other, trailing and fading like a removed Orbits Strip particle. Both share one randomly-picked gradient color per firework; volume drives brightness and separation speed, and spawn pacing (Spawn Rate / Beat Burst / Audio Spawn / Max Particles) mirrors the 2D Fireworks.',
          'The scenes use them: Black Hole runs Blackhole Strip on the Strips category (its global swirl/reverse morphs steer strips and matrix together), and Orbits / Chill Orbits run Orbits Strip — each Scene Setter applies the effect\'s Default-preset tuning and the strips take their gradients from the scene\'s color group (the "Orbits" group for Black Hole and Orbits, "Calm" for Chill Orbits).',
        ],
        table: [
          ['Overlap Blend', 'What happens where blobs overlap: 1 = constructive interference (brightness fully adds), 0 = no brightness gain — colors meet at their hue midpoint instead. 0.5 adds half the extra brightness.'],
          ['Jog Reverse Chance', 'On each music spike/beat, the chance a particle\'s speed jump runs BACKWARD until the next spike (replaces the 2D jog kick, which reads poorly in 1D).'],
          ['Bounce Chance', 'On each spike/beat, the chance a particle bounces and travels backward along the strip — its tether drifts against the ring spin until a later bounce turns it forward again (default 0.2).'],
          ['Implode Fade / Implode Reach', 'Adding a particle implodes it into existence: two half-brightness fragments, hue-rotated ±120° from its color, start Implode Reach of the strip away on either side and converge over Implode Fade seconds, brightening as the particle fades in.'],
          ['X Offset', 'Rotates the whole pattern/ring around the strip (the same shape sub-field that moves the 2D center).'],
          ['Not carried over from 2D', 'Y Offset, particle handoff, the event horizon and (on Orbits Strip) Tether Radius / Enter Time don\'t exist in 1D; everything else morphs identically.'],
        ],
        kbd: false,
      },
      {
        id: 'gif-assets',
        title: 'Creating new dance GIFs (agents)',
        keywords: 'gifsmith toolkit render preview publish poses skill claude',
        body: [
          'Assets are authored procedurally with the gifsmith toolkit (tools/gifsmith; see .claude/skills/led-gif-assets/SKILL.md): compose poses → render → mask-aware preview → publish to LedFX\'s asset store + the manifest (storage/gif_assets.json). The hex matrix only lights ~1/3 of its grid cells, so the toolkit previews assets through the real-pixel mask — ask Claude to "add a new dance style" and it takes it from there.',
          'Fallback burst editing: on a ledfx_effect_param action, setting "Fallback (s)" makes it fire as a burst that auto-reverts.',
        ],
      },
    ],
  },

  /* ── Now Playing ─────────────────────────────────────────────── */
  {
    id: 'nowplaying',
    title: 'Now Playing',
    keywords: 'dashboard live playback countdown',
    intro: 'The listener dashboard: what\'s playing, what will fire next, and the master toggles.',
    entries: [
      {
        id: 'now-controls',
        title: 'Control toggles',
        keywords: 'activate pause dinner party ambient analyzed force scene',
        body: [
          'Activate (play/pause), Dinner Party and Ambient moved to the shared top bar — see "Top Bar (all pages)". The remaining page toggles:',
        ],
        table: [
          ['Analyzed', 'Use analyzed (auto-generated) triggers for songs without user triggers.'],
          ['Force Scene', 'Hold one scene: whenever a new scene would be picked, reassert the forced scene instead. See "Force Scene" below.'],
        ],
        kbd: false,
      },
      {
        id: 'ambient-groups',
        title: 'Ambient Hue groups',
        keywords: 'long press hold hue group room dining living picker per-group transition fade home assistant',
        body: [
          'Long-press the Ambient button to pick which Hue groups (one per Hue entertainment room) are held in ambient. Each checkbox applies immediately; the button shows a count (e.g. "1/2") when only some groups are held. A short press still toggles all groups at once.',
          'Turning a group off runs a two-stage handoff: a quick fade on the Hue bridge to the wake scene\'s look ("Fade to wake" in Settings → Ambient Mode), then a slow ease from that look back to the current music scene ("Catch-up to current scene") — no snap at the next trigger. Turning on ramps up over the fade time.',
          'Home Assistant: POST /api/control/ambient-mode?enabled=true&groups=dining-hues&transition_s=2&catchup_s=10 — `groups` is a comma-separated list of group ids (GET /api/control/ambient-groups lists them); omit it to affect all groups. enabled=true adds the groups to the held set, enabled=false removes them. `transition_s` / `catchup_s` optionally override the configured fade / catch-up for that call.',
        ],
      },
      {
        id: 'now-force-scene',
        title: 'Force Scene',
        keywords: 'force scene hold pin lock reset first lane override picker search group rotate',
        body: [
          'When enabled, every Scene Update fire — the moment SpotFX would pick a new scene — reasserts the scene chosen in the picker instead: its First lane when it isn\'t the active scene yet, then its Rest lane on repeats, exactly like a natural fire of that scene. The room stays on it for as long as the toggle is on; flares (Shape/Color/Combo) and Update/Reset Scene keep running against it, so the lights still move with the music.',
          'The picker lists Scene Update events AND Scene Groups ("(group)" suffix); type to filter by name or label. Holding a group rotates instead of pinning: every scene pick advances the group one member per its mode (cycle wrap/bounce or weighted), running that member\'s normal First/Rest lanes. Flares keep hitting the current member, and Scene Morph actions step the held group.',
          'Turning the toggle on (with a scene chosen) or picking a different entry asserts it immediately — for a group that means one advance right away. Manual fires of other Scene Updates are redirected too while the toggle is on. The setting persists across restarts and is OFF by default; with no scene chosen it does nothing.',
        ],
      },
      {
        id: 'intensity-scale',
        title: 'Intensity scale (per song)',
        keywords: 'intensity scale slider percent 200 boost quiet loud song profile genre auto normalize library rank',
        body: [
          'The ⚡ Intensity scale slider (Controls card) multiplies EVERY trigger\'s intensity for the current song — 0–200%, applied before energy gates, Intensity Chooser lanes and trigger_intensity bindings (the result stays clamped to 0–1). It saves to the song\'s profile immediately and takes effect on the next fire, no track change needed. The ⚡ readout in the top bar shows the scaled value.',
          'The chip shows where the value comes from: "user" = this slider (never overwritten automatically); "auto" = the computed starting value — the genre base nudged ±10% by how the song\'s bass (level, bass ratio, bass-onset density) ranks against the analyzed library; "genre" = the genre base alone (songs without captured audio). Automatic values never exceed 125% — only this slider can go higher. The × button clears a user value back to the automatic one.',
          'The genre slider on a Triggerless training profile is a RELATIVE energy dial, not the final percentage: it maps to a song starting value as 0.6 × slider + 0.1 (so 185% → ~121%, 70% → ~52%, capped 30–125%). scripts/backfill_intensity_scale.py re-stamps every non-user song from the current sliders (backs up first; run it after retuning genres).',
        ],
      },
      {
        id: 'now-next-changes',
        title: 'Next-changes board',
        keywords: 'next trigger preview flare combo shape color lane steps board upcoming',
        body: [
          'Below the control toggles, the board previews the next trigger down to the LEAF changes: event-ref chains and random branches are followed all the way, so each row shows the actual morph — which parameters change, to what values, and the ramp time (e.g. "effect → radial, star → 0.3, edges → 6 (1.5s)"). Intermediate event names (the route) are dropped; the row tag is the deepest lane/child/branch name. Named Morph Steps show their name; color swatches appear for color changes; hover a row for the untruncated description.',
          'Everything is locked in when the preview appears — lane picks AND every random branch inside referenced events — so the trigger fires exactly what the board shows. Flares (Shape/Color/Combo) resolve against the currently active Scene Update; if a different Scene Update fires in between, the engine re-rolls at fire time so stale picks never run.',
          'Devices receiving the identical change are merged into one row with combined tags. Color Group cycles deliberately show only the step count ("+2 steps in “Party”") — the destination Set stays a surprise. Rows firing off the trigger point show their offset ("+0.5s"); more rows than fit are summarized as "+N more" (hover for the full list).',
        ],
      },
      {
        id: 'now-source-badge',
        title: 'Trigger source badge',
        keywords: 'manual ai generated simple auto triggerless override guest',
        body: [
          'Shows where the current song\'s triggers come from: Manual (hand-built profile), AI Generated, Simple Triggerless (interval-based), Auto Triggerless (analyzed pipeline), or Analyzed Override.',
          'Guest playback (see "Guest source") always runs Simple Triggerless — a guest session has no saved profile, so the badge shows Simple Triggerless while a guest owns the speakers.',
        ],
      },
      {
        id: 'guest-source',
        title: 'Guest source (Snapcast / AirPlay)',
        keywords: 'guest snapcast airplay librespot connect visitor stream triggerless',
        body: [
          'When someone plays to the "Serenity Guest" Spotify Connect device or the AirPlay target, their session belongs to their account — the Spotify API shows nothing, so SpotFX watches the local snapserver instead. While a watched guest stream is playing, SpotFX synthesizes a track from the stream\'s metadata (title/artist when snapserver can read them) and runs simple triggerless lighting for it; a title change counts as a new song.',
          'The host\'s own Spotify always wins: an actively playing real track takes over immediately, and a paused or idle Spotify answer never interrupts a guest session. Guest tracks are never saved — no song profiles are created and no audio-shape capture runs for them.',
          'Settings (env/config): guest_source_enabled, snapcast_rpc_url, guest_streams (stream ids in priority order), guest_poll_interval_s.',
        ],
      },
      {
        id: 'now-shape',
        title: 'Audio shape & recapture',
        keywords: 'offset drift quality recapture badge realign self-correction triggers shift zoom follow pan playhead',
        body: [
          'The shape view follows the playhead. Drag to pan and inspect elsewhere in the song ("Follow playhead" snaps back); following always resumes when the song changes or the page reopens.',
          'The Audio Shape card shows the captured waveform with the live offset status ("start +Xms → now +Yms, Q=quality"). A "recapture suggested" badge appears when the stored offset keeps disagreeing with live audio; Recapture deletes the stored shape (audio + analysis) so the song re-records on its next play.',
          'Recapture self-corrects: when a song is force-recaptured, the new recording is cross-correlated against the old one and any timing shift between the two is applied automatically to the song\'s triggers (including per-Set-List overrides) and learned offsets — so existing triggers keep landing on the same musical moments. If the shift can\'t be measured confidently, triggers are left untouched and offsets relearn from scratch.',
        ],
      },
    ],
  },

  /* ── Color Sets ──────────────────────────────────────────────── */
  {
    id: 'colorsets',
    title: 'Color Sets',
    keywords: 'palette gradients colors groups',
    intro:
      'Named color palettes for events to draw from. A Set holds per-device/category entries (FG gradient or solid, BG color and mode, brightness, accent color, ramp). A Group plays Sets in a cycle (wrap/bounce) or weighted-random order, and can layer its own per-device overrides on top of whichever Set it picks.',
    entries: [
      {
        id: 'colorsets-workflow',
        title: 'Working with sets',
        keywords: 'import preview duplicate labels',
        table: [
          ['⤓ Import', 'Read the current FG/BG colors off selected LedFX devices into a new Set.'],
          ['▶ Preview', 'Apply the selected Set to LedFX right now.'],
          ['Labels', 'Comma-separated, applied when the field loses focus; label filters on triggers/actions pick which sets are eligible.'],
          ['Members', "A Group's member picker is a searchable dropdown — type to filter Sets by name."],
          ['Gradients', 'Live in a shared library — click the swatch to build one in the colour picker, then "Update current" or "Save as new".'],
        ],
        kbd: false,
      },
      {
        id: 'colour-gradient-picker',
        title: 'The colour picker',
        keywords: 'color picker gradient swatch solid hex stops angle ledfx',
        body: [
          'Every colour and gradient field in this app — Color Set entries, scene device colors, effect params, Settings\' Ambient color and gradient library — opens the same picker: LedFX\'s own colour-picker component, not a lookalike. Click a swatch to open it; click outside or press Esc to close.',
          'Two tabs where both apply (a solid-only field shows Solid only): Solid picks one colour off a board or by hex. Gradient builds a multi-stop CSS gradient — drag to add a stop on the bar, drag a stop to move it, pick each stop\'s colour, set the angle. Saved colours and gradients from the shared library show as quick-pick swatches at the top.',
          'The value it produces is the exact CSS this app already stores everywhere (e.g. `linear-gradient(90deg, rgb(255,0,0) 0%, rgb(0,0,255) 100%)`) — every colour and gradient you already had keeps working, nothing to redo.',
        ],
      },
      {
        id: 'colorsets-copy-entries',
        title: 'Copying entries between sets',
        keywords: 'copy paste clipboard multi-select shift click entries overrides',
        body: [
          'Entry boxes (and Group overrides) support multi-select: Shift+click a box to select it, Shift+click again to deselect, Esc to clear. Copied entries land on the same clipboard the event editor uses, so they survive reloads and work across tabs — open another Set or Group and paste to append them.',
        ],
        table: [
          ['Shift+click', 'Toggle an entry box in/out of the selection.'],
          ['Ctrl+C', 'Copy the selected entries to the clipboard.'],
          ['Ctrl+V', 'Append the copied entries to the open Set (or Group overrides) — same as the 📋 Paste button.'],
          ['Esc', 'Clear the selection.'],
        ],
        kbd: true,
      },
      {
        id: 'colorsets-group-overrides',
        title: 'Group overrides',
        keywords: 'override layer bg brightness nested category subset clamp merge',
        body: [
          'A Group can carry its own entries (the "Overrides" list). When the Group fires, one member Set is picked as usual, then every field an override defines — color, BG color, BG mode, brightness, BG brightness, third color, ramp — replaces the Set\'s value on the devices the override\'s scope resolves to. Unset fields keep the Set\'s values.',
          'Merging happens per device: an override scoped to a sub-category (or single device) inside a Set entry\'s scope only changes those nested devices, while the Set keeps applying to the rest. If the override\'s scope covers everything the Set touches, it simply wins everywhere. Devices in an override\'s scope that the picked Set doesn\'t cover still get the override\'s explicit fields — so a Group-level clamp (e.g. BG brightness on one category) behaves the same no matter which member is picked.',
          'Third color: a Set clears the accent to black on devices where it leaves it undefined; an override only touches the accent when set explicitly (set it to black to force-clear).',
        ],
      },
      {
        id: 'colorsets-mode-lanes',
        title: 'Mode Lanes (groups)',
        keywords: 'dark light mode lane variant 🌗 moon sun members overrides pool swap dim',
        body: [
          'A Group can carry a 🌙 Dark and/or ☀️ Light lane — what the group does while the room\'s resolved mode matches (see "Dark / Light mode" under Settings). Default mode always uses the base group exactly as authored.',
          'Each lane has two optional parts. Members: when non-empty, they REPLACE the base member pool for the pick (with their own cycle position — the base cursor doesn\'t move); empty keeps the base members. Overrides: layered on top of the group\'s own overrides — a lane override only needs the fields that should differ (e.g. a lower BG brightness for dark evenings).',
          'The mode is resolved from everything above the member set — TopBar, trigger, scene group, scene, the Set Color step, and this group card\'s own Mode — so the picked member set\'s card mode can\'t change which pool it was picked from.',
        ],
      },
      {
        id: 'colorsets-group-not-for-music',
        title: 'Ambient only (not for music) — a Group checkbox',
        keywords: 'ambient only not for music holiday christmas group checkbox opt out music reactivity house mode trigger sung word show',
        body: [
          'A Group-only checkbox in Group Settings, beside Palette Sync. Tick it and SPECTRA\'s music show never reaches this Group: a stored "select colour set" trigger naming it is skipped, a music- or trigger-driven scene fire naming it keeps the palette the room already wears, and a sung word whose match names it does not expand to its members. It is how the Holiday palettes stay out of the shows.',
          'Still works, deliberately: a house mode naming the Group (ambient lighting is the point of the checkbox), Force Colour, an apply to the room, and Preview — explicit actions, or the ambient layer itself.',
          'It is not the same as a Set\'s global scene opt-out, which filters the automatic pools a SET is picked from; a Group was never in one of those pools, so on a Group the flag gates the named reference instead. It says nothing about the members: each member set needs its own opt-out to leave the pools.',
        ],
      },
      {
        id: 'colorsets-palette-sync',
        title: 'Palette Sync (groups)',
        keywords: 'sync synced hue shared cursor position family disjointed devices categories together',
        body: [
          'Normally each Group cycles from its own private position — so when different Groups drive different devices or scenes (e.g. one for strips, one for Hue lamps, one per scene family), each fires from wherever ITS cycle last sat and the room\'s palettes drift apart.',
          'Palette Sync (Group Settings checkbox) makes a Group follow the room instead: every Set application publishes a room-wide "current palette" (the applied Set itself, plus a hue derived from its card swatch color, falling back to its FG colors). A synced Group starts its pick from the member matching that palette — the exact Set when it\'s a member, else the nearest member by hue — then advances from there as the fire requests. Enable it on all the Groups you want moving as one color family.',
          'The hue comes from the card\'s swatch color first, so give parallel families matching swatches (e.g. "Mid - Ice" and "Power - Ice" the same cyan) for exact correspondences. Sets with no usable hue — brightness-only cards, white/grey swatches with rainbow gradients — neither move nor disturb the shared palette.',
          'A Set Color step with Advance 0 stays put instead of moving: on a synced Group it repaints the scoped devices in the room\'s current family — handy in scene-set events so entering a scene re-themes without shifting the palette.',
        ],
      },
    ],
  },

  /* ── Scene Sequencer (SPECTRA) ───────────────────────────────── */
  {
    id: 'sequencer',
    title: 'Scene Sequencer',
    keywords: 'spectra sequencing likelihood curve genre affinity dwell transition weighted random pick color colour wheel',
    intro:
      'The SPECTRA sequencer picks the next SceneV2 — and the colour set it fires with — at song transitions from each candidate\'s likelihood curve, genre fit, and a third factor (scene affinity, or wheel travel for colours). It ships DARK: nothing runs until it is enabled (by telling the agent), and the legacy chooser events keep working either way.',
    entries: [
      {
        id: 'sequencer-model',
        title: 'How picks work',
        keywords: 'score multiply veto ladder stay nothing weighted draw dwell songs transition timer',
        body: [
          'At each change moment every candidate scene gets a score: its curve\'s height at the current intensity × its genre multiplier for what\'s playing × its affinity multiplier for the scene it would follow. One winner is drawn at random in proportion to those scores — likelier scenes come up more often, and a zero anywhere (curve at zero, genre ×0, affinity ×0) is a hard veto. The current scene never competes; staying put is the dwell gate\'s job.',
          'Change moments come ONLY from song transitions — no timer runs, so a scene never changes mid-song and a long DJ mix keeps one scene however hard it builds (that is by design, not a defect). Each scene\'s dwell weight is measured in songs: weight 2 holds about two songs, weight 1.5 holds one or two (resolved by chance so the average stays 1.5). A scene fired by a song trigger restarts its dwell count.',
          'When everything scores zero, a fallback ladder relaxes one constraint at a time: drop affinity → drop genre → re-admit the current scene → uniform among curve-eligible scenes. If nothing is eligible at all, scenes STAY (the room always shows something) and flares fire NOTHING.',
          'The sequencer holds while Force Scene, pause, Dinner Party, or Ambient Mode is active. Curves are drawn graphically; everything else — genre fit, affinity, dwell weights, enabling the sequencer — is adjusted by telling the agent.',
        ],
      },
      {
        id: 'sequencer-attachment',
        title: 'Sequencing panel (per scene)',
        keywords: 'attach curve profile picker inline one-off flat not sequenced shared retune',
        body: [
          'The Sequencing panel in the scene editor sets which likelihood curve the scene carries: "not sequenced" (the scene is invisible to the sequencer), "flat 1.0" (eligible everywhere, plain weight), a named curve profile from the shared library, or an inline one-off curve private to the scene.',
          'Editing a named profile\'s curve here retunes EVERY scene that references it — the panel says which scenes share it before you save. Use an inline one-off when the shape truly belongs to just this scene.',
          'The greyed relationships box (dwell weight, genre multipliers, affinity) is read-only on purpose: those are adjusted by telling the agent, never by a form.',
        ],
      },
      {
        id: 'sequencer-colors',
        title: 'Colour sequencing (wheel travel)',
        keywords: 'color set palette wheel travel rainbow keep churn hue rotation coherence',
        body: [
          'Colour sets ride the same machinery with one swap: instead of scene affinity, each candidate\'s score is its curve at the current intensity × its genre multiplier × a WHEEL-TRAVEL factor — a likelihood curve over how far around the colour wheel (0–180°) the pick would move the room. The seeded default is a downhill line ("prefer small steps"), which keeps the evening walking the wheel in small hops like today\'s palette sync did.',
          'Colours have no dwell and no clock of their own: a colour set is rolled exactly when the sequencer fires a scene, among the sets that scene accepts (the two-way scene/set filter), and the pick fires WITH the scene. The room\'s wheel position then follows the fired set.',
          'Rainbow sets (chromatic span over 180°) are everywhere and nowhere on the wheel: they take a neutral ×1.0 wheel factor, and firing one leaves the room\'s wheel position where the last chromatic set put it. They stay eligible through their intensity curves and the scene/set filter like any other set.',
          'When nothing else is eligible the fallback ladder relaxes wheel travel, then genre, then goes uniform among curve-eligible sets — and if that still leaves nothing, the room KEEPS its current colours. Colours are never forced to churn.',
          'Curves (including the wheel-travel curve) are drawn graphically; which sets are sequenced, their genre multipliers, and which profile is the wheel-travel curve are adjusted by telling the agent (PUT /api/sequencer/config). POST /api/sequencer/simulate with kind "color_set" answers what-ifs without touching the room.',
        ],
      },
      {
        id: 'curve-editor',
        title: 'Curve editor & profile library',
        keywords: 'sequencer likelihood curve intensity draggable points histogram weight profiles library shared',
        body: [
          'A likelihood curve is points on a line over intensity (0–1); its height at the current intensity IS how likely the thing is to be picked. A flat line at 0.7 is exactly a weight of 0.7; a region drawn at zero is a hard "never here".',
          'Click empty space to add a point, drag a point to move it (a point can\'t cross its neighbors; two points at the same intensity make a step), double-click a point to remove it. Straight lines connect the points; outside the outermost points the curve continues flat.',
          'The faint grey bars are the honesty underlay: a histogram of every trigger intensity in your profile library. Most of the library fires in the top half of the axis, so shape your curves where the bars are — a carefully drawn region where nothing ever fires does nothing.',
          'The collapsed "Curve profiles" card at the bottom of the Scenes page manages the shared library: create, edit, and delete named shapes ("High-energy ramp", "Quiet-only"). Deleting a profile a scene still references is refused. scripts/seed_sequencer_from_legacy.py seeds the five intensity-band profiles from the legacy chooser (dry-run by default, --apply to write).',
        ],
      },
      {
        id: 'sequencer-status',
        title: 'Status strip',
        keywords: 'active scene dwell progress songs last pick factor breakdown deferred dark next change',
        body: [
          'The strip at the top of the Scenes page shows what the sequencer is doing: dark (not enabled) or, when live, the active scene, dwell progress in songs (e.g. 1/2), the next change source (always "song transition" — the only clock that ships), and any hold (Force Scene, paused, Dinner Party, Ambient).',
          '"Last pick" expands into the full factor breakdown — every candidate\'s curve height, genre multiplier, affinity multiplier, and final score at the moment of the roll, with the winner in bold and the ladder rung that produced it. The same numbers arrive live on the sequencer_pick WebSocket event and from POST /api/sequencer/simulate for dry what-if rolls.',
        ],
      },
    ],
  },

  /* ── Devices ─────────────────────────────────────────────────── */
  {
    id: 'devices',
    title: 'Devices',
    keywords: 'categories virtuals ledfx tree',
    intro:
      'Organizes LedFX virtuals into a category tree that events and color sets target. A category has a name, optional parent, a role (e.g. ambient), its LedFX virtual IDs, and a list of supported effects. Targeting a parent category includes every descendant category\'s devices.',
    entries: [
      {
        id: 'devices-import',
        title: 'Importing virtuals',
        body: [
          'Use "Import from LedFX" to list live virtuals with pixel count, current effect, and any existing category assignment; the filter box matches the virtual id.',
        ],
      },
      {
        id: 'shape-maps',
        title: 'Shape maps (shaped matrices)',
        keywords: 'geometry silhouette crystal hex resample kernel parity serpentine bootstrap',
        body: [
          'A shape map tells LedFX which cells of a matrix virtual\'s render grid are real LEDs (and in what strip order), so effects render across the full silhouette and get kernel-resampled onto just the physical LEDs. Without one, effects are point-sampled. Click the ⬡ on a virtual chip in the category editor to open the map for that virtual.',
          'The map is plain text in the `shape v1` format. Validate runs a dry-run compile on LedFX — errors come back with line numbers; on success the canvas preview shows real LEDs as dots, each LED\'s resample catchment as a tinted patch, and orphan cells dark. Apply pushes the map: LedFX regenerates the virtual\'s segments from it and turns resampling on. The line above the editor shows the current state (LED count, grid, whether the map is in sync with the live segments).',
        ],
        table: [
          ['shape v1', 'Required header line.'],
          ['grid 72 x 37', 'Render grid size, width × height.'],
          ['device crystal', 'Physical output device id.'],
          ['gap gap-crystal-mapper', 'Dummy device id used for dead cells.'],
          ['parity odd', 'Live iff (col+row)%2==1 (even: ==0; none: every cell).'],
          ['row 0: 17-51 holes 21,23', 'Row 0: parity-matching cols in [17,51], minus the holes.'],
          ['rows 5-7: 12-58', 'Same extent applied to a row range.'],
          ['cell +10,3', 'Escape hatch: force one cell live (+) or dead (-).'],
          ['order: … explicit 1,16 0,17', 'Strip-order block: exact row,col walk for irregular sections.'],
          ['serpentine rows 2-34 first desc', 'Order complete rows, alternating direction. No order block = serpentine over all rows, row 0 ascending.'],
        ],
      },
      {
        id: 'shape-maps-bootstrap',
        title: 'Bootstrapping a map from live segments',
        keywords: 'decode round-trip verify apply crystal-mapper',
        body: [
          'scripts/bootstrap_shape_map.py decodes an already-hand-mapped virtual\'s live gap/LED segments back into shape v1 text — pole holes and interleaved strip order included — so you don\'t re-author an existing device. --verify recompiles the text and asserts the regenerated segments equal the live ones exactly, then dry-runs it through LedFX; --apply pushes the map (idempotent when in sync).',
        ],
      },
    ],
  },

  /* ── Timing & Debug ──────────────────────────────────────────── */
  {
    id: 'timing-debug',
    title: 'Timing & Debug',
    keywords: 'sync diagnostics xcorr offset latency',
    intro:
      'Advanced diagnostics. Timing (nav-gated by "Show advanced") is a read-only xcorr/anchor dump; Debug shows the live sync state.',
    entries: [
      {
        id: 'player-own-clock-spotfx',
        title: 'The player\'s own clock (read by SPECTRA, not by this page)',
        keywords: 'player clock mpris position speaker clock spotify desktop client web api poll 5 seconds boundary blended playlist crossfade end of song burst spectra wake play pause resume idle faster detection hand back rate limit',
        body: [
          'WHAT CHANGED, and why it is mentioned here even though this page does not show it: SPECTRA now reads where the song is straight off the Spotify player running on this machine, twenty times a second, instead of relying only on this process\'s 5-second Spotify poll and extrapolating in between. Spotify\'s web data — which song, which playlist, what is next — still comes from here and is still the authority for all of it. Only the POSITION has a second, better source, and only inside SPECTRA.',
          'THE SPOTIFY SCHEDULE IS UNCHANGED: 5 seconds while playing, 10 paused, 30 idle, and the 500 ms burst through the last 8 seconds of a song. No new Spotify request was added anywhere.',
          'WHAT DID CHANGE: THE WAIT CAN NOW BE CUT SHORT. SPECTRA sees the player start, stop or change song within about a twentieth of a second, and tells this process, which then does its NEXT scheduled Spotify check straight away instead of sitting out the rest of the wait. A resume from a quiet evening used to go unnoticed for up to 30 seconds and now takes about as long as the player takes to notice itself; a pause hands the room back to the house look right away instead of up to 10 seconds later.',
          'WHY THAT IS NOT MORE REQUESTS. The early check REPLACES the one that was coming — the clock restarts from it, exactly as it does after any other check — and nothing the player does can ever put two Spotify requests closer together than the 5 seconds this process already uses while a song plays. During the end-of-song burst, where checks are already half a second apart, it does nothing at all. Hammering pause and play cannot speed it up: at worst it holds the ordinary playing rate, which is still a tenth of the burst rate.',
          'WHEN IT QUIETLY GOES BACK TO THE OLD TIMING: music cast to another device, the player\'s clock switched off, the reader quiet, or the two halves unable to reach each other. In every one of those the schedule above is all there is, which is exactly how it behaved before.',
          'IF IT EVER SEEMS NOT TO BE WORKING: GET /api/debug/player-wake says so in one read — whether the link to SPECTRA is up, how long since the last Spotify check, and a count of every reason an early check was turned down (the clock off, nothing fresh from the player, a different player, music playing elsewhere, news that arrived too late).',
          'THE ONE THING WORTH KNOWING FOR LATER: the end-of-song burst exists to catch a song change early, and it is now redundant for that — the player\'s own song-change signal arrives 1.6 to 2.9 seconds ahead of the web data on a blended playlist (measured). Turning that burst down would mean FEWER Spotify requests, but it is a setting in this process and only takes effect when this process is restarted, so it has deliberately been left exactly as it is.',
          'The full picture, including every delay between the player and your ears and the calibration that makes it safe to switch on, is in SPECTRA\'s own help under "The player\'s own clock".',
        ],
      },
      {
        id: 'timing-lock-history',
        title: 'Lock history',
        keywords: 'last 10 songs grade time to lock offset delta search recent plays first play repeat 1st frame suspect mismatch',
        body: [
          'The panel at the top of the Timing page lists the last 10 distinct songs\' lock outcomes: how long into the song the hard lock landed ("time to lock"), the final offset, how far it had to move from the previous baseline (Δ needed), the lock quality Q, and a letter grade. Click any row to load that song\'s full timing dump below; type in the search box to switch to a full-history search (every stored play matching title, artist, or uri).',
          'Grades: the base comes from the play\'s best Q (A ≥ 0.9, B ≥ 0.8, C ≥ 0.7, D ≥ 0.6, F below). A play that finished its windows without a hard lock drops one notch, and so does a hard lock that landed more than 30 s into the song (the song ran that long on the cold-start baseline).',
          'First plays are graded separately: a "1st" chip marks a song\'s first-ever recorded play, and the summary line above the table splits the grade counts into repeats vs first plays. A first play starts cold — no offset history — so its grade says how hard the song was to lock from nothing, not how well the room is doing; an album of brand-new songs will grade low without anything being wrong.',
          'An amber "frame?" chip is a frame-mismatch ADVISORY: this hard lock landed far (more than 2s) from the room\'s own recent band, on a song with hand-placed marks. It never refuses or changes the lock — the offset that fires is exactly the one the sweep measured — it only flags that the song\'s captured audio shape and the marks placed on it may have been authored in two different timelines, so the marks could be firing early or late even though the lock is a correct, confident measurement of the shape itself. Worth checking that song by ear; the hover text gives the measured distance and the band it was judged against.',
        ],
      },
      {
        id: 'timing-whole-song-check',
        title: 'Whole-song check (offset watchdog)',
        keywords: 'whole song check watchdog correct offset stale twin lookalike vote corrected el efecto ponle dembow sonic withhold resave dopamine blend crossfade mix skipped never locked capture clock start stall player clock provenance',
        body: [
          'Every play re-measures a song only within about ±3 s of its saved offset, so a saved offset that is further off than that — stale after an audio-pipeline change, or stuck on a repeating-phrase lookalike ("twin") — could never be found wrong, and was saved again every play. The whole-song check closes that gap. After a play that did not lock (and every 4th play that did), it scores the play\'s own captured audio against the whole song, 5 seconds at a time, over ±15 s of offsets, and votes.',
          'It corrects the saved offset only when one offset wins a clear majority of the scored stretches (70 %), matches strongly (median r 0.80 or more), scores clearly better than the saved offset (by 0.15), and is at least 0.75 s away from it — the next play then starts there. A song already right agrees with itself and is never moved; a song whose vote is split between lookalikes is left alone; a play skipped before about 75 s of song is too short to judge; a user-verified offset is reported, never changed.',
          'A STRONG VOTE IS NOT ENOUGH ON ITS OWN, because the vote only ever measures how far the play\'s own recording sat from the song — which is the song\'s offset only if the recording really started where the song\'s audio did. On 1 December 2026 it did not: Dopamine was skipped mid-blend in the mix playlist and never locked, and the whole song voted -5850 ms over 18 of 19 stretches at a near-perfect match. That 5.85 s was the player holding at position 0 after switching track while the previous song\'s tail still played — the saved -71 ms had been right all along, and the next play started almost six seconds out. So three checks now ask whether the PLAY could testify, and each one names itself in the card: “clock was off” (the player\'s own clock puts the song\'s start more than 0.75 s from where the recording assumed it, so the vote is measuring the clock), “play too short” (the play covered less than three quarters of the song — it was skipped and never heard the rest), and “blend, never locked” (in a tracked mix Set List a song starts where that play cut in, so a correction there needs the play to have locked, or the player\'s own clock to have vouched for its start — otherwise it is left to the ordinary per-play search, which is what re-locked Dopamine on its next play). Hovering a row says which kind of play it was. The three limits are editable beside the others, and where the player\'s clock knows when the songs changed, only the overlapping seconds of a blend are dropped from the vote rather than the whole play.',
          'The card on the Timing page lists the corrections (tick "every check" to see every outcome and why): when, the song, the saved offset → what the whole song voted for, how many stretches it won, and the match strength at the vote and at the saved offset. Click a row to open that song below. "Settings" edits the thresholds; Sonic can read and change them too ("turn the whole-song check off", "only check every 2nd locked play").',
          'Related: a play no longer re-saves its offset when, several times over, it measured one other offset that matched better and its own safety gates kept it from moving there — the saved offset is left for the whole-song check instead ("Withhold a re-save after N stronger finds", 0 = off).',
        ],
      },
      {
        id: 'timing-pipeline-drift',
        title: 'Pipeline drift line & alarm',
        keywords: 'drift alarm audio chain latency session offset moved snapclient common shift level step ramp stable reversal anchor reanchor re-anchor',
        body: [
          'The drift line above the lock table watches for the whole audio pipeline moving — an audio-chain latency change (a snapclient fault, an audio-routing shuffle) shifts EVERY song\'s timing by a similar amount, and the per-song offsets quietly re-learn it one play at a time, so nothing else makes it visible. Every play counted here is locked and at/above the same quality floor a disk save requires — an unlocked or near-zero-Q play is not evidence of a song\'s normal state, so it never enters the reading.',
          'The number shown is a LEVEL: each gated play\'s winning offset minus that same song\'s own FIXED anchor, never a difference against a rolling window. A song\'s anchor is the median of its gated plays from the anchor era — the oldest four days of lock history on record when anchors were first taken; those plays are kept in their own small store as they arrive, so the lock history dropping old plays never moves an anchor, and a song first heard after those four days has no anchor and never moves this number. The anchor era never moves on its own: adopting a new normal (say, after a real audio-chain change you have decided to keep) is a deliberate re-anchor — preview it with GET /api/lock-history/drift/reanchor-preview?start_at=…, then POST /api/lock-history/drift/reanchor with start_at, who (by), why (reason) and confirm: true. Every re-anchor is logged and kept with the whole era it replaced, and the latest one shows in the reading\'s tooltip. The chip beside it compares the level with the previous session that had one: RAMP (moved 0.2–2.5 s the same way as the last move, or with no earlier move to compare), REVERSAL (moved 0.2–2.5 s the opposite way — several reversals in a row is scatter, not a trend), STEP (jumped 2.5 s or more, faster than 1 s a day — about twice the fastest ramp measured), STEP OR RAMP? (a jump that size across a gap long enough that a ramp could also explain it — two readings days apart cannot tell the two apart), or STABLE (within 0.2 s) — so a real one-time step reads as a step, not as scatter with the sign flipped. A muted "legacy" figure (a sliding 1.5–21-day-old baseline) is kept in the tooltip for continuity, but it lags a real change by design and is no longer what drives the alarm.',
          'It alarms when the session level passes ±1.5 s — deliberately before the ±3 s stale-offset error where the lock search starts failing outright, so there is real headroom to fix the audio chain while locks still land. The small trail on the right shows recent sessions\' levels oldest → newest (⚡ marks one tagged as a step). A session needs at least 3 gated plays before it can drive the alarm; first-ever plays have no anchor and never move this number.',
        ],
      },
      {
        id: 'timing-pipeline',
        title: 'Trigger fire-time pipeline',
        keywords: 'shape offset buffer rtt effective audio latency',
        body: [
          'A trigger\'s actual fire time = Spotify song position + shape_offset (from xcorr) + LedFX trigger buffer + LedFX RTT; audio latency shifts where the playhead is drawn, not when triggers fire. The Timing page shows each measured term for the playing song — xcorr only controls the shape_offset term.',
        ],
      },
      {
        id: 'debug-analyzed-override',
        title: 'Analyzed override',
        keywords: 'force analyzed triggerless test training profile stored manual triggers',
        body: [
          'The "Analyzed override" toggle (track header) makes the current song ignore its stored triggers and run the analyzed-triggerless pipeline instead — useful for testing a tuned training profile against songs that already have hand-built profiles. Now Playing shows the source as "Analyzed Override" while it\'s on. The song needs librosa data and a genre-matching training profile; already-passed triggers re-evaluate from the current position when toggled.',
        ],
      },
      {
        id: 'debug-lock',
        title: 'Lock badge & live nudge',
        keywords: 'locked suspect recovering pearson confidence buffer nudge frame suspect mismatch snap held drift cap saved engine offset',
        body: [
          'The lock badge shows the matcher\'s state (LOCKED / SUSPECT / RECOVERING / IDLE / NO LOCK) with the rolling Pearson r — its live confidence in the current alignment.',
          'A "Lock idle" badge tinted amber instead of grey is a frame-mismatch advisory: this song hard-locked far from the room\'s own recent band, and it has hand-placed marks. The lock itself is unaffected — the offset firing is exactly what was measured — the tint and its tooltip just flag that this song\'s captured audio shape and the marks on it may not share a timing frame. Same as the "frame?" chip on the Timing page\'s lock history.',
          'SNAP HELD: the matcher measured a new offset, but the engine refused to jump to it mid-song — its drift cap treats a big jump away from the offset loaded at song start as a likely false match. The badge\'s own offset is the one the room is actually firing on; the held number is just what was measured, not necessarily what\'s on disk — check the Saved row for that. Sync state\'s Shape row spells the same disagreement out in full ("measured +7750 → engine held at +4903 by the drift cap"). Nothing is shown there while the two agree.',
        ],
        table: [
          ['[ / ]', 'Nudge the LedFX trigger buffer −50 / +50 ms live.'],
        ],
        kbd: true,
      },
      {
        id: 'debug-shape-canvas',
        title: 'Reading the shape canvas',
        keywords: 'saved live capture mismatch magenta centerline legend',
        body: [
          'The saved shape draws upward from the centerline; live capture (25 ms bins) draws downward, so a good lock looks like a mirror image. Brackets mark the xcorr windows; magenta spikes are confirmed mismatches — or, on a song that never locked, the windows the matcher placed while it kept searching (the spike list names which). Middle-drag pans; the timeline handles zoom. Follow resumes automatically when the page opens or the song changes.',
          'Perception trim is a per-track manual offset layered on top of the xcorr result — negative fires lighting earlier, positive later.',
        ],
      },
      {
        id: 'debug-diff-canvas',
        title: 'Reading the diff / rolling-R canvas',
        keywords: 'z-score matcher view correlator gain volume blue orange',
        body: [
          'This is the matcher\'s view: both signals squared, binned to 25 ms, and z-scored, so gain/volume differences cancel. Blue above center = live louder than expected; orange below = saved louder. The colored line is the rolling r (lock confidence): green ≥ 0.5, amber ≥ 0.2, red below — gaps mean the span was too quiet to testify. Sustained excursions or time-skewed mirror pairs indicate misalignment.',
        ],
      },
    ],
  },

  /* ── Settings ────────────────────────────────────────────────── */
  {
    id: 'settings',
    title: 'Settings',
    keywords: 'config global options',
    intro:
      'Global configuration. "Show AI Triggers" and "Show advanced" gate extra nav pages and advanced cards. The Restart SpotFX button needs a 500 ms hold.',
    entries: [
      {
        id: 'settings-timing',
        title: 'Latency & display',
        keywords: 'audio latency buffer ramp graph scales averaging',
        body: [
          'Audio latency shifts the drawn playhead to the audible moment; the LedFX trigger buffer delays fires to absorb network jitter (nudgeable live on Debug with [ and ]). Graph layer scales and averaging widths set defaults for the builder canvas — both are also adjustable live via the builder\'s layer-button gestures.',
        ],
      },
      {
        id: 'legacy-trigger-engine',
        title: 'Legacy Trigger Engine (retired)',
        keywords: 'retire retired old engine profile builder doubling double fire trigger_fired storage/profiles bring back rollback',
        body: [
          'Off by default (retired 2026-08-20). The legacy engine used to fire lighting straight out of storage/profiles/ data — the Profile Builder\'s per-song trigger timelines — on every play. Its trigger_fired broadcast was also being picked up by SPECTRA as a second, unwanted flare on top of your own SPECTRA triggers, which is what caused marks to double-fire.',
          'Turning this back on restores exactly the old behavior — Profile Builder triggers fire again, and the doubling comes back with them. Nothing else changes: the engine still loads each song\'s profile and still feeds SpotFX\'s own automatic latency calibration either way, on or off.',
        ],
      },
      {
        id: 'hue-blend-transitions',
        title: 'Hue-rotation color blending',
        keywords: 'color wheel rotate gradient transition gray desaturate rgb hsv blend tween ramp',
        body: [
          'Controls how color and gradient transitions travel between two colors. On (default), colors rotate around the hue wheel (HSV, shortest arc) — red→cyan sweeps through magenta/blue or yellow/green at full saturation. Off, colors take the straight RGB path, which desaturates through gray/muddy midpoints on distant hues (the classic washed-out mid-transition).',
          'Applies everywhere SpotFX ramps a color: morph steps, Set Color actions, gradient params on any effect, both the LedFX server-side tween and the legacy client-side ramp loop. Grays, black, and white have no hue, so blends into or out of them fade saturation in place instead of picking an arbitrary rotation.',
        ],
      },
      {
        id: 'settings-lastfm',
        title: 'Song source & Last.fm API key',
        keywords: 'spotify api credentials genres lastfm how to target device name multiple comma',
        body: [
          'Song info comes from the Spotify API (needs client credentials from the Spotify Developer Dashboard). Last.fm is the genre fallback when Spotify has no genres for an artist.',
          'Target Device Name(s) lists the Spotify Connect devices SpotFX reacts to — comma-separate multiple names (e.g. "Serenity, Living Room"). Playback on any listed device counts; anything else shows the Wrong Device badge on Now Playing and triggers stay quiet.',
          'Getting a Last.fm API key: sign in at last.fm/api/account/create, enter any application name and description, leave callback and homepage blank, submit, then copy the API key into the field here. The key is free and rate-limited to 5 requests/second — well within SpotFX\'s usage. Your username is optional; SpotFX only uses it for future scrobbling features.',
        ],
      },
      {
        id: 'display-modes',
        title: 'Dark / Light mode',
        keywords: 'dark mode light mode display background black force shield singles cascade override topbar moon sun ledfx lock',
        body: [
          'One room-wide mode — Dark, Light, or Default — decided by a cascade where the FIRST level that isn\'t "Default" wins: 1) the 🌗 TopBar toggle, 2) the firing trigger, 3) the active Scene Group, 4) the current Scene, 5) the Set Color step, 6) the Color Group card, 7) the Color Set card. "Default" at a level just defers to the next one down; if every level defers, backgrounds behave exactly as authored.',
          'Dark forces every background black on affected devices. This is hard-locked inside LedFX itself (a per-virtual "dark_lock"), so no write path — ramps, scenes, morphs — can relight a background while dark. Light keeps authored backgrounds and fills in the default light background (color + brightness set here in Settings) on devices whose Color Set entry doesn\'t define one.',
          'Shielded devices are exempt from both: they always keep their authored backgrounds. Shield whole categories with the checkboxes (default: Singles — single-color lamps should usually stay lit) or individual virtual ids in the text field.',
          'Scene Groups can additionally designate a 🌙 Dark and ☀️ Light variant Color Group — see "Scene Groups" on the Events page help. To BRANCH on the mode, use a Light Mode Chooser action (Events help) — it fires a different lane per mode; Color Groups can also carry per-mode Mode Lanes (Color Sets help).',
        ],
      },
      {
        id: 'settings-ambient',
        title: 'Ambient mode',
        keywords: 'hue full brightness white temp category dinner transition fade wake scene',
        body: [
          'When the Now Playing (or Home Assistant) Ambient toggle is on, the chosen device category\'s Hue groups are held at the configured color at full brightness via the Hue REST API while the music stream is muted for them. Long-press the Now Playing Ambient button to hold only some groups.',
          'Turning off runs in two stages. "Fade to wake" quickly fades the bulbs toward the wake scene\'s color on the bridge before the music stream takes back over ("Fade-out brightness" is the level it lands on); then "Catch-up to current scene" slowly eases the bulbs from the wake look back to the music scene that\'s currently playing, instead of snapping at the next trigger. Set either to 0 for the old instant behavior.',
        ],
      },
    ],
  },

  /* ── UI conventions ──────────────────────────────────────────── */
  {
    id: 'conventions',
    title: 'UI Conventions',
    keywords: 'patterns hold long press sticky',
    intro: 'Patterns that repeat across the app.',
    entries: [
      {
        id: 'conv-hold',
        title: 'Hold-to-confirm buttons',
        keywords: 'long press 500ms destructive train restart delete generate',
        body: [
          'Destructive or costly actions require holding the button (usually 500 ms, with a fill animation): Restart SpotFX, Train / Cancel training, the Haiku/Sonnet generate buttons, palette edit, and the 2-second "delete all triggers" hold.',
        ],
      },
      {
        id: 'conv-sticky',
        title: 'Sticky UI state',
        keywords: 'localstorage persist collapse remember',
        body: [
          'Collapsed cards, active palettes, layer toggles, and similar view state persist per browser via localStorage — they\'ll be as you left them.',
        ],
      },
      {
        id: 'conv-autosave',
        title: 'Saving models',
        keywords: 'draft dirty autosave undo',
        body: [
          'The Builder auto-saves profiles (debounced, with undo history). Everything else — events, color sets, set lists, settings, training profiles — is draft-based: edit, then Save; a ● dot marks unsaved changes.',
        ],
      },
    ],
  },
];
