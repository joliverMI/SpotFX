// Executable spec for the RECORD page (/record — spectra/web/src/record/,
// wave 2 / rows W2.1-W2.2 of data/spectra-video-recorder-plan/report.md).
// The jsdom real-mount pattern of check_absorb_page.mjs: transpile the
// page's own words, then bundle the REAL page with esbuild, mount it under
// jsdom against a RECORDING fake of SPECTRA's /api/record routes (no
// network — every request lands in `world.requests` and nothing else) and
// drive real events.
//
// Five things proven:
//   1. The words (recordWords.ts) — the status card's three forms; the
//      house-audio line's THREE answers, so an unknown fraction is never
//      reported as silence; the disk line; why Start is refused; the job
//      steps, where a failure with no named step lights nothing rather
//      than claiming the job got somewhere; the confidence lines, where a
//      missing field is an absent line and never a zero.
//   2. THE SENTENCES ARE THE SERVER'S. A refused Start shows the server's
//      own `detail` sentence with no method or status code in front of it;
//      a failed job shows `result.reason` and NEVER `result.detail`.
//   3. The page, with a stopped recording: the four cards, Start/Stop
//      reaching their routes, the upload reaching POST .../videos with the
//      file, and wave 1's `package_missing` refusal rendering as a real
//      failure card — no synced download offered, the raw clip still
//      offered, Run again live.
//   4. The empty and live states are DRAWN, never `return null` (the
//      design-fidelity gate's own lesson): nothing recorded yet, a
//      recording with no clip, and a recording still RUNNING, where the
//      drop zone is withheld with the reason said.
//   5. The help topics each of the page's controls names are real
//      HELP_SECTIONS entries, the menu row's "?" maps /record to
//      `record-page`, and /record carries its own icon in the Engine group
//      and is in ALL_NAV_ROUTES.
//
// Run: node scripts/check_record_page.mjs
import { mkdtempSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const web = join(repo, 'spectra/web');
const require = createRequire(join(web, 'package.json'));
const esbuild = require('esbuild');

let failures = 0;
const ok = (cond, msg) => {
  if (cond) console.log(`  ✓ ${msg}`);
  else { console.log(`  ✗ ${msg}`); failures += 1; }
};
function report() {
  console.log(failures === 0 ? '\nPASS' : `\nFAIL — ${failures} check(s)`);
  process.exit(failures === 0 ? 0 : 1);
}

async function bundle(entrySrc, name) {
  const tmp = mkdtempSync(join(tmpdir(), `record-${name}-`));
  const entry = join(tmp, 'entry.mjs');
  writeFileSync(entry, entrySrc);
  const out = join(tmp, 'out.cjs');
  const r = await esbuild.build({
    entryPoints: [entry], bundle: true, format: 'cjs', platform: 'node', jsx: 'automatic',
    outfile: out, nodePaths: [join(web, 'node_modules')], logLevel: 'silent',
    loader: { '.css': 'empty' },
  });
  if (r.errors.length) throw new Error(r.errors.map((e) => e.text).join('; '));
  return require(out);
}

/** A pure-data TS module with no runtime imports needs no bundling, just
 * the transform + require shape check_nav_menu.mjs established. */
function loadData(file, name) {
  const code = esbuild.transformSync(readFileSync(file, 'utf8'), { loader: 'ts', format: 'cjs' }).code;
  const tmp = mkdtempSync(join(tmpdir(), `record-data-${name}-`));
  const outFile = join(tmp, 'out.cjs');
  writeFileSync(outFile, code);
  return require(outFile);
}

// ── fixtures, shaped exactly as spectra/api/video_recorder.py answers ────
// THE THREE WAVE-3 STEPS (`recorder_worker.outcome.JOB_STEPS`) — not the
// plan's original four. The manifest's own `state` NEVER becomes one of
// these keys; only `video.progress.step`, read live off the worker
// child's own `progress.json`, ever does (`recorder_jobs.video_view`).
const REC_ID = '20261207T201611Z-a1b2c3';
const STEPS = [
  { key: 'reading', label: 'Reading the video' },
  { key: 'producing', label: 'Matching the phone\'s sound, writing the video and checking it' },
  { key: 'finishing', label: 'Putting the finished video where you can download it' },
];
const PACKAGE_MISSING_SENTENCE =
  'The sync package is not installed on serenity. Nothing was changed; ask VLAD.';
const PACKAGE_MISSING_DETAIL =
  'the recorder\'s worker process is not built yet (wave 3 of the plan)';

const failedVideo = (id = 'v1') => ({
  id, file: `uploads/${id}.mp4`, bytes: 38_100_000, state: 'failed',
  uploaded_wall_s: 1_765_000_200, probe: { has_video: true, has_audio: true, duration_s: 42.5,
    width: 1920, height: 1080, creation_time: null, reason: null, bytes: 38_100_000 },
  job_finished_wall_s: 1_765_000_201, downloaded_at_wall_s: null,
  outputs: { raw: `uploads/${id}.mp4` },
  result: { ok: false, reason_code: 'package_missing', reason: PACKAGE_MISSING_SENTENCE,
    detail: PACKAGE_MISSING_DETAIL, step: null, finished_wall_s: 1_765_000_201 },
  steps: STEPS, progress: null, running: false,
  confidence_sentence: null, strength_sentence: null, recording_state: 'stopped',
});

const doneVideo = (id = 'v2') => ({
  id, file: `uploads/${id}.mp4`, bytes: 12_000_000, state: 'done',
  uploaded_wall_s: 1_765_000_300, probe: { has_video: true, has_audio: true, duration_s: 61.0,
    width: 1920, height: 1080, creation_time: null, reason: null, bytes: 12_000_000 },
  job_finished_wall_s: 1_765_000_380, downloaded_at_wall_s: null,
  outputs: { synced: `jobs/${id}/out.mp4`, share: `jobs/${id}/out_share.mp4`,
    phonemic: `jobs/${id}/out_phonemic.m4a`, raw: `uploads/${id}.mp4` },
  result: { ok: true, reason_code: null, reason: null, detail: null, step: null,
    finished_wall_s: 1_765_000_380, within_ms: 15, strength: 132.57, drift_ppm: 2.4 },
  steps: STEPS, progress: null, running: false,
  confidence_sentence: 'The clean sound matches your phone\'s own sound to within 15 ms, checked.',
  strength_sentence: 'The match was 132.6x stronger than its nearest rival.',
  recording_state: 'stopped',
});

// A job wave 3 has DISPATCHED: the manifest's own `state` is `queued` for
// the whole run, and the live step rides in `progress` alone. `running`
// is `true` — a worker process actually answers for it.
const runningVideo = (id = 'v3') => ({
  id, file: `uploads/${id}.mp4`, bytes: 20_000_000, state: 'queued',
  uploaded_wall_s: 1_765_000_400, probe: { has_video: true, has_audio: true, duration_s: 50.0,
    width: 1920, height: 1080, creation_time: null, reason: null, bytes: 20_000_000 },
  job_finished_wall_s: null, downloaded_at_wall_s: null,
  outputs: { raw: `uploads/${id}.mp4` },
  result: null, steps: STEPS,
  progress: { step: 'producing', label: STEPS[1].label, steps: STEPS, note: null,
    updated_wall_s: 1_765_000_410 },
  running: true,
  confidence_sentence: null, strength_sentence: null, recording_state: 'stopped',
});

// THE SAME `queued` state, but the worker that was running it is gone —
// SPECTRA restarted, or the child died — before `recover_jobs()` landed
// it. `state` alone cannot tell this from `runningVideo` above; `running`
// is the one field that can.
const stalledVideo = (id = 'v4') => ({ ...runningVideo(id), running: false });

const stoppedRecording = (videos = []) => ({
  id: REC_ID, state: 'stopped',
  started_wall_s: 1_765_000_000, started_mono_s: 1000, stopped_wall_s: 1_765_000_271,
  stopped_mono_s: 1271, stopped_by: 'press', clock_adjust_ms: 0.0,
  audio: { path: 'tap.flac', rate: 48000, channels: 2, format: 's16', bytes: 50_700_000, duration_s: 271.0 },
  songs: [{ uri: 'spotify:track:abc', first_wall_ms: 1_765_000_010_000, last_wall_ms: 1_765_000_200_000, events: 12 }],
  house_audio: { hub_available: true, hub_frames_seen: 8120, silent_fraction: 0.02, reason: null },
  videos, bytes: 50_700_000 + videos.reduce((n, v) => n + v.bytes, 0),
  interrupted_sentence: null, silent_sentence: null,
});

// 3.2 GiB used of a 20 GB budget — `recordings_store.GB` is 1024³, so these are the
// byte counts the server actually sends for the plan's own illustrative figures.
const DISK = { used_bytes: 3_435_974_000, budget_bytes: 21_474_836_480, over_budget: false,
  recordings: 4, keep_days: 30 };
const TOOLS = { capture_binary: 'pw-record', capture_available: true, ffprobe_available: true };
const SETTINGS = { recordings_budget_gb: 20, recordings_keep_days: 30, verify_tolerance_ms: 40,
  mic_pass_mark: 2.0, max_upload_gb: 4 };

// ── 1. the words ─────────────────────────────────────────────────────────
console.log('§1 recordWords.ts — the words the page decides');
const W = await bundle(
  `export * from ${JSON.stringify(join(web, 'src/record/recordWords.ts'))};`, 'words');
{
  // the status card's three forms
  const idle = W.statusHeadline({ recording: null, tools: TOOLS, disk: DISK, settings: SETTINGS }, null);
  ok(idle.word === 'Not recording' && idle.parts.length === 0, 'nothing running reads "Not recording"');
  const live = W.statusHeadline({
    recording: { id: REC_ID, state: 'recording', started_wall_s: 1, elapsed_s: 192, max_s: 7200,
      audio_bytes: 13_002_342, rate: 48000, channels: 2, format: 's16',
      house_audio: { hub_available: true, hub_frames_seen: 1, silent_fraction: 0.0, reason: null } },
    tools: TOOLS, disk: DISK, settings: SETTINGS }, null);
  ok(live.word === 'Recording' && live.parts.join(' · ') === '03:12 · stereo 48 kHz · 12.4 MB',
    `recording reads "Recording · 03:12 · stereo 48 kHz · 12.4 MB" (${live.parts.join(' · ')})`);
  const stopped = W.statusHeadline({ recording: null, tools: TOOLS, disk: DISK, settings: SETTINGS },
    stoppedRecording());
  ok(stopped.word === 'Stopped' && stopped.parts[0] === '4 min 31 s',
    `a finished recording reads "Stopped · 4 min 31 s" (${stopped.parts[0]})`);
  const early = W.statusHeadline({ recording: null, tools: TOOLS, disk: DISK, settings: SETTINGS },
    { ...stoppedRecording(), state: 'interrupted' });
  ok(early.word === 'Stopped early' && early.tone === 'warn', 'an interrupted recording says so, in warning tone');

  // the house-audio line — THREE answers, and the third is not silence
  ok(W.houseAudioLine({ hub_available: true, hub_frames_seen: 9, silent_fraction: 0.02, reason: null })
    .text === 'House audio: music playing.', 'a low silent fraction reads "music playing"');
  const silent = W.houseAudioLine({ hub_available: true, hub_frames_seen: 9, silent_fraction: 0.97, reason: null });
  ok(silent.tone === 'bad' && /silent/.test(silent.text) && /cannot be synced/.test(silent.text),
    'a fraction over the gate reads silent, and says a clip filmed then cannot be synced');
  const unknown = W.houseAudioLine({ hub_available: false, hub_frames_seen: 0, silent_fraction: null,
    reason: 'spectra does not own the room' });
  ok(unknown.tone !== 'bad' && !/: silent/.test(unknown.text) && /cannot be checked/.test(unknown.text),
    'NO fraction is "cannot be checked" and never reported as silence (the backend keeps the same rule)');
  ok(unknown.text.includes('spectra does not own the room'), 'and it gives the hub\'s own reason');

  // the two-hour cap
  const nearCap = { recording: { id: REC_ID, state: 'recording', started_wall_s: 1, elapsed_s: 7000,
    max_s: 7200, audio_bytes: 1, rate: 48000, channels: 2, format: 's16',
    house_audio: { hub_available: true, hub_frames_seen: 1, silent_fraction: 0, reason: null } },
    tools: TOOLS, disk: DISK, settings: SETTINGS };
  ok(Math.round(W.capFraction(nearCap) * 100) === 97, 'the cap bar reads 97% at 7000 s of 7200');
  ok(/stop itself cleanly/.test(W.capLine(nearCap) ?? ''), 'near the cap it warns that the stop is clean, not a failure');
  ok(W.capLine({ ...nearCap, recording: { ...nearCap.recording, elapsed_s: 60 } }) === null,
    'and says nothing at all a minute in');

  // the disk line and the standing warning
  ok(W.diskLine(DISK) === 'Recordings use 3.2 GB of the 20 GB budget · 4 recordings · kept 30 days',
    `the disk line reads as the plan draws it (${W.diskLine(DISK)})`);
  ok(W.diskWarning(DISK) === null, 'inside the budget there is no warning');
  ok(/never downloaded is kept back/.test(W.diskWarning({ ...DISK, over_budget: true }) ?? ''),
    'over the budget it names the protection that is holding a file back');

  // why Start is refused
  ok(W.startRefusal({ recording: null, tools: TOOLS, disk: DISK, settings: SETTINGS }) === null,
    'with a tool, room on disk and nothing running, Start is not refused');
  ok(/already running/.test(W.startRefusal({ recording: { id: REC_ID }, tools: TOOLS, disk: DISK,
    settings: SETTINGS }) ?? ''), 'a second Start is refused, naming the first');
  ok(/pw-record/.test(W.startRefusal({ recording: null, tools: { ...TOOLS, capture_available: false },
    disk: DISK, settings: SETTINGS }) ?? ''), 'a missing capture tool is refused BY NAME');
  ok(/disk budget/.test(W.startRefusal({ recording: null, tools: TOOLS,
    disk: { ...DISK, over_budget: true }, settings: SETTINGS }) ?? ''), 'an exhausted budget is refused');
  ok(/ffprobe/.test(W.toolProblems({ ...TOOLS, ffprobe_available: false }).join(' ')),
    'a missing ffprobe is reported on the card even though Start itself still works');

  // can a clip be dropped on it
  ok(W.canUpload(stoppedRecording()) === true, 'a stopped recording takes a clip');
  ok(W.canUpload({ ...stoppedRecording(), state: 'interrupted' }) === true,
    'an INTERRUPTED recording takes a clip too — the API contract says clips inside the recorded part still sync');
  ok(W.canUpload({ ...stoppedRecording(), state: 'recording' }) === false
    && /Press Stop first/.test(W.uploadRefusal({ ...stoppedRecording(), state: 'recording' }) ?? ''),
    'a running recording does not, and says to press Stop first');

  // the three steps — wave 3's shape: `state` stays `queued` for the
  // whole run, and the live step comes from `progress` alone
  const phases = (v) => W.stepPhases(v).map((s) => s.phase).join(',');
  ok(phases({ state: 'uploaded', steps: STEPS, result: null })
    === 'pending,pending,pending', 'an un-run job lights nothing');
  ok(phases({ state: 'queued', steps: STEPS, result: null, progress: null })
    === 'pending,pending,pending',
    'queued with no progress yet lights nothing — the honest gap before the child writes its first step');
  ok(phases(runningVideo()) === 'done,current,pending',
    'THE LIVE STEP COMES FROM `progress`, not `state` — which stays "queued" for the whole run');
  ok(phases(stalledVideo()) === 'done,current,pending',
    'and the same is true of a STALLED job — stepPhases reads the step it was last on either way');
  ok(phases(doneVideo()) === 'done,done,done', 'a finished job lights all three');
  ok(phases(failedVideo()) === 'pending,pending,pending',
    'a failure with NO named step lights nothing red — claiming a step would say the job got somewhere it did not');
  ok(phases({ ...failedVideo(), result: { ...failedVideo().result, step: 'finishing' } })
    === 'done,done,failed', 'a failure the worker named marks that step, and the ones before it done');

  // `progress`/`running` (wave 3) and the Stalled state they make possible
  ok(W.videoIsWorking({ state: 'queued' }) === true, 'queued counts as still working');
  ok(W.videoIsWorking({ state: 'uploaded' }) === false, 'an un-run upload does not');
  ok(W.videoIsWorking({ state: 'done' }) === false && W.videoIsWorking({ state: 'failed' }) === false,
    'done and failed are both terminal');
  ok(W.videoHasStalled(runningVideo()) === false, 'a job a worker actually answers for is not stalled');
  ok(W.videoHasStalled(stalledVideo()) === true,
    'the SAME non-terminal state with no live worker process has stalled — `running` is the honest tell');
  ok(W.videoHasStalled(doneVideo()) === false, 'a finished job is never "stalled", whatever `running` says');
  const workingHead = W.jobHeadline(runningVideo());
  ok(workingHead.word === 'Working' && workingHead.tone === 'live', 'a live worker reads Working');
  const stalledHead = W.jobHeadline(stalledVideo());
  ok(stalledHead.word === 'Stalled' && stalledHead.tone === 'warn',
    'and a dead one reads Stalled, in warning tone, from the very same `state`');
  ok(W.stalledLine(runningVideo()) === null, 'no stalled sentence while it is actually running');
  ok(/run the job again/.test(W.stalledLine(stalledVideo()) ?? ''),
    'the stalled sentence tells him to run it again');
  ok(W.stalledLine(doneVideo()) === null, 'nor for a finished job');

  // the recordings-list polling cadence (`useRecordings`, mirroring `useRecorderStatus`)
  ok(W.recordingsHaveRunningJob(null) === false, 'no data yet polls slowly rather than erroring');
  ok(W.recordingsHaveRunningJob({ recordings: [stoppedRecording([doneVideo(), failedVideo()])] }) === false,
    'a list with only finished jobs polls slowly');
  ok(W.recordingsHaveRunningJob({ recordings: [stoppedRecording([doneVideo(), runningVideo()])] }) === true,
    'ONE video still running anywhere in the list is enough to poll fast');
  ok(W.recordingsHaveRunningJob({ recordings: [stoppedRecording([stalledVideo()])] }) === true,
    'a stalled job is still non-terminal by `state`, so it keeps polling fast too — the stall must surface promptly');
  // `useRecordings` itself is wired to this same predicate — proven behaviorally
  // on the real mounted page, in §2c below, once the fetch-fake "world" exists.

  // the confidence lines
  const lines = W.resultLines(doneVideo());
  ok(lines[0] === doneVideo().confidence_sentence,
    'the first line is the SERVER\'s confidence sentence, unaltered');
  ok(lines[1] === doneVideo().strength_sentence, 'the second is the server\'s strength sentence');
  ok(lines.some((l) => /2.4 ppm/.test(l)), 'a fitted drift is reported and said to be corrected');
  ok(!lines.some((l) => /provisional/.test(l)), 'a 61 s clip gets no short-clip caveat');
  const shortClip = W.resultLines({ ...doneVideo(), probe: { ...doneVideo().probe, duration_s: 12 } });
  ok(shortClip.some((l) => /provisional/.test(l)), 'a 12 s clip does');
  const bare = W.resultLines({ ...doneVideo(), confidence_sentence: null, strength_sentence: null,
    result: { ...doneVideo().result, within_ms: null, strength: null, drift_ppm: 0 } });
  ok(bare.length === 0, 'and a result with no measured fields produces NO lines — never a zero');

  // the failure message is the sentence, and only the sentence
  ok(W.failureLine(failedVideo()) === PACKAGE_MISSING_SENTENCE,
    'the failure line is `result.reason` verbatim');
  ok(!W.failureLine(failedVideo()).includes(PACKAGE_MISSING_DETAIL),
    'and never carries `detail` — which is the job\'s log and VLAD\'s (the API contract\'s point 2)');
  ok(W.failureLine(doneVideo()) === null, 'a finished job has no failure line');
  ok(/log has the detail/.test(W.failureLine({ ...failedVideo(), result: { ...failedVideo().result,
    reason: null } })), 'a failure with no sentence at all still gets one, never a blank card');

  // the list rows
  ok(W.recordingLine(stoppedRecording()) === '4 min 31 s · 48.4 MB · stereo 48 kHz',
    `a list row reads length · size · format (${W.recordingLine(stoppedRecording())})`);
  ok(/1 song played/.test(W.songsLine(stoppedRecording())), 'the songs inside the window are counted and named');
  ok(/Disco Lights fired nothing/.test(W.songsLine({ ...stoppedRecording(), songs: [] })),
    'no songs says what that means rather than printing an empty list');
  ok(W.lengthWord(null) === 'length unknown' && W.bytesWord(undefined) === '—',
    'an unknown length and an unknown size each say so');
  ok(W.lengthWord(119.5) === '2 min',
    `a fractional remainder that rounds up to a minute carries into it (${W.lengthWord(119.5)})`);
  ok(W.lengthWord(59.6) === '1 min',
    `a fractional remainder that rounds up to 60 s carries into a minute (${W.lengthWord(59.6)})`);
  ok(W.lengthWord(3599.6) === '1 h 0 min',
    `a fractional remainder that rounds up to an hour carries into it (${W.lengthWord(3599.6)})`);
  ok(W.bytesWord(21_474_836_480) === '20 GB',
    'the budget he set comes back as the number he set — the server counts in 1024³ and so does this');
}

// ── 2-5. the page, mounted ───────────────────────────────────────────────
let jsdomMod;
try {
  jsdomMod = require('jsdom');
} catch {
  console.log('\njsdom not installed in spectra/web/node_modules (dev-only, not a declared '
    + 'dependency) — skipping §2-4. Install with `cd spectra/web && npm install --no-save jsdom`.');
  report();
}
const { JSDOM } = jsdomMod;
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/record' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true });
for (const k of ['HTMLElement', 'HTMLInputElement', 'HTMLAnchorElement', 'Node', 'Element',
                 'MouseEvent', 'KeyboardEvent', 'Event', 'File', 'FormData', 'getComputedStyle']) {
  globalThis[k] = dom.window[k];
}
globalThis.localStorage = dom.window.localStorage;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let confirmAnswer = true;
let confirmAsked = 0;
dom.window.confirm = () => { confirmAsked += 1; return confirmAnswer; };
globalThis.confirm = dom.window.confirm;

/** THE WORLD. Every request the page makes lands here and nowhere else —
 * no socket is opened, which is also AGENTS.md's rule for this suite: a
 * check must never reach a live SPECTRA. */
let world;
function newWorld(kind) {
  const recordings = kind === 'empty' ? []
    : kind === 'running'
      ? [{ ...stoppedRecording(), state: 'recording', stopped_wall_s: null, stopped_mono_s: null,
          stopped_by: null, audio: { ...stoppedRecording().audio, duration_s: null } }]
      : kind === 'with-clips'
        ? [stoppedRecording([failedVideo('v1'), doneVideo('v2')])]
        : [stoppedRecording()];
  return {
    recordings,
    running: kind === 'running' ? recordings[0] : null,
    tools: TOOLS,
    disk: DISK,
    requests: [],
    /** What the next POST /start or /stop answers with, so a refusal's own
     * sentence can be driven. */
    refuse: null,
    uploads: [],
  };
}

const statusBody = () => ({
  recording: world.running ? {
    id: world.running.id, state: 'recording', started_wall_s: world.running.started_wall_s,
    elapsed_s: 192, max_s: 7200, audio_bytes: 12_400_000, rate: 48000, channels: 2,
    format: 's16', house_audio: world.running.house_audio,
  } : null,
  tools: world.tools, disk: world.disk, settings: SETTINGS,
});

globalThis.Response = dom.window.Response ?? globalThis.Response;
globalThis.fetch = async (url, init = {}) => {
  const method = (init.method || 'GET').toUpperCase();
  const u = String(url);
  world.requests.push({ method, url: u, body: init.body ? JSON.parse(init.body) : undefined });
  const json = (b, status = 200) => new Response(JSON.stringify(b),
    { status, headers: { 'Content-Type': 'application/json' } });
  if (u === '/spectra/api/record/status') return json(statusBody());
  if (u === '/spectra/api/record/recordings') {
    return json({ recordings: world.recordings, disk: world.disk,
      running_id: world.running ? world.running.id : null });
  }
  if (u === '/spectra/api/record/start' && method === 'POST') {
    if (world.refuse) return json({ detail: world.refuse.detail }, world.refuse.status);
    const rec = { ...stoppedRecording(), state: 'recording', stopped_wall_s: null };
    world.recordings = [rec, ...world.recordings];
    world.running = rec;
    return json(rec);
  }
  if (u === '/spectra/api/record/stop' && method === 'POST') {
    if (world.refuse) return json({ detail: world.refuse.detail }, world.refuse.status);
    const rec = stoppedRecording();
    world.recordings = [rec, ...world.recordings.slice(1)];
    world.running = null;
    return json(rec);
  }
  if (method === 'DELETE' && /\/videos\//.test(u)) return json({ deleted: 'v1', disk: world.disk });
  if (method === 'DELETE') return json({ deleted: REC_ID, disk: world.disk });
  if (method === 'POST' && /\/run$/.test(u)) return json(failedVideo('v1'));
  return json({});
};

/** THE UPLOAD'S OWN TRANSPORT. The page uses XMLHttpRequest and not
 * `fetch`, because only XHR reports bytes sent (upload.ts says why), so
 * this fake stands in for it — recording the body it was given, reporting
 * progress, and answering with whatever the test asked for. */
let xhrPlan = { status: 200, body: null };
class FakeXHR {
  constructor() {
    this.upload = {};
    this.status = 0;
    this.responseText = '';
  }

  open(method, url) { this._method = method; this._url = url; }

  abort() { this.onabort?.(); }

  send(form) {
    const file = form.get('file');
    world.uploads.push({ url: this._url, method: this._method, name: file?.name,
      size: file?.size ?? 0 });
    world.requests.push({ method: this._method, url: this._url, body: undefined });
    setTimeout(() => {
      this.upload.onprogress?.({ loaded: 1_000_000, total: 38_100_000, lengthComputable: true });
      this.status = xhrPlan.status;
      this.responseText = JSON.stringify(xhrPlan.body ?? {});
      this.onload?.();
    }, 0);
  }
}
globalThis.XMLHttpRequest = FakeXHR;

const P = await bundle(`
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import RecordPage from ${JSON.stringify(join(web, 'src/record/RecordPage.tsx'))};
import { ToastProvider } from ${JSON.stringify(join(web, 'src/components/Toast.tsx'))};
let root = null;
const container = document.createElement('div');
document.body.appendChild(container);
export function mount() {
  if (root) act(() => { root.unmount(); });
  root = createRoot(container);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  act(() => {
    root.render(React.createElement(QueryClientProvider, { client: qc },
      React.createElement(ToastProvider, null,
        React.createElement(MemoryRouter, { initialEntries: ['/record'] },
          React.createElement(RecordPage)))));
  });
  return container;
}
export async function settle(ms = 20) {
  for (let i = 0; i < 8; i += 1) {
    await act(async () => { await new Promise((r) => setTimeout(r, ms)); });
  }
}
export function actSync(fn) { act(fn); }
export function unmount() { if (root) act(() => { root.unmount(); }); root = null; }
`, 'page');

const $ = (c, sel) => c.querySelector(sel);
const text = (el) => (el ? el.textContent : '');
const tid = (c, name) => c.querySelector(`[data-testid="${name}"]`);
const click = async (el) => {
  P.actSync(() => el.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true, cancelable: true })));
  await P.settle();
};
const writes = () => world.requests.filter((r) => r.method !== 'GET');
const lastWrite = () => writes().at(-1);

console.log('\n§2 a stopped recording — the four cards, and Start/Stop reach their routes');
{
  world = newWorld('stopped');
  const c = P.mount();
  await P.settle();
  for (const label of ['House recording', 'The video you filmed', 'Recordings', 'Where the files go']) {
    ok(!!c.querySelector(`section[aria-label="${label}"]`), `the "${label}" card renders`);
  }
  ok(text(tid(c, 'record-state')) === 'Stopped', 'the status chip reads Stopped');
  ok(text(tid(c, 'record-house')) === 'House audio: music playing.', 'the house-audio line reads music playing');
  ok(text(tid(c, 'record-disk')).includes('3.2 GB of the 20 GB budget'),
    'the disk line is on the card, and his 20 GB budget comes back as 20 GB');
  ok(/Press Start/.test(text(tid(c, 'record-instruction')))
    && /sound ON/.test(text(tid(c, 'record-instruction'))),
    'the filming instruction is shown BEFORE Start too, and says to keep the phone\'s sound on');
  ok(!tid(c, 'record-cant-start'), 'nothing refuses Start');

  await click(tid(c, 'record-start-stop'));
  ok(lastWrite()?.method === 'POST' && lastWrite().url === '/spectra/api/record/start',
    'the big button reaches POST /record/start');
  ok(text(tid(c, 'record-state')) === 'Recording', 'and the card flips to Recording');
  ok(!!tid(c, 'record-drop') && /matched against/.test(text(tid(c, 'record-clip'))),
    'a NEW recording running does not take the drop zone away from the finished one — a clip from '
    + 'earlier can still be dropped, and the card names which recording it goes against');

  await click(tid(c, 'record-start-stop'));
  ok(lastWrite()?.url === '/spectra/api/record/stop', 'pressing it again reaches POST /record/stop');
  P.unmount();
}

console.log('\n§2b with ONLY a running recording, the drop zone is withheld and says why');
{
  world = newWorld('empty');
  const c = P.mount();
  await P.settle();
  await click(tid(c, 'record-start-stop'));
  ok(text(tid(c, 'record-state')) === 'Recording', 'it is recording');
  ok(!tid(c, 'record-drop'),
    'no drop zone — the whole recording is what a clip is matched against, so it must be finished');
  ok(/Press Start/.test(text(tid(c, 'record-instruction'))), 'the filming instruction is still there');
  ok(c.querySelectorAll('.record-cap .energy-meter').length === 1,
    'and the two-hour cap is drawn with the app\'s own meter, so the clean automatic stop is visible '
    + 'coming rather than a surprise');
  await click(tid(c, 'record-start-stop'));
  ok(!!tid(c, 'record-drop'), 'and Stop brings the drop zone up');
  P.unmount();
}

console.log('\n§2c `useRecordings` is really wired to the fast/slow predicate — on the live, mounted page, not a string match');
{
  const recordingsGets = () =>
    world.requests.filter((r) => r.method === 'GET' && r.url === '/spectra/api/record/recordings').length;

  world = newWorld('with-clips');
  world.recordings = [stoppedRecording([runningVideo('v5')])];
  P.mount();
  await P.settle();
  const afterMountRunning = recordingsGets();
  await P.settle(150);
  ok(recordingsGets() > afterMountRunning,
    'a non-terminal job in the list makes the mounted page re-fetch /record/recordings inside ~1.2 s');
  P.unmount();

  world = newWorld('with-clips');
  world.recordings = [stoppedRecording([doneVideo('v6'), failedVideo('v7')])];
  P.mount();
  await P.settle();
  const afterMountDone = recordingsGets();
  await P.settle(150);
  ok(recordingsGets() === afterMountDone,
    'and with only finished jobs it does NOT re-fetch that fast — the slow 10 s cadence, proven by the '
    + 'absence of a re-fetch rather than by reading queries.ts\'s source');
  P.unmount();
}

console.log('\n§3 a refusal shows the SERVER\'s own sentence, with nothing in front of it');
{
  world = newWorld('stopped');
  world.refuse = { status: 409, detail: 'A recording is already running since 20:16; stop it first.' };
  const c = P.mount();
  await P.settle();
  await click(tid(c, 'record-start-stop'));
  const shown = text(tid(c, 'record-refusal'));
  ok(shown === 'A recording is already running since 20:16; stop it first.',
    `the refusal is the server's sentence alone (${JSON.stringify(shown)})`);
  ok(!/409/.test(shown) && !/POST/.test(shown) && !/spectra\/api/.test(shown),
    'no status code, method or URL is glued to the front of it');
}

console.log('\n§4 the upload, and wave 1\'s package_missing as a REAL failure card');
{
  world = newWorld('stopped');
  xhrPlan = { status: 200, body: { video: failedVideo('v1'), disk: DISK } };
  const c = P.mount();
  await P.settle();
  ok(!!tid(c, 'record-no-clip'), 'a recording with no clip draws an empty state, not nothing');

  const input = $(c, '[data-testid="record-drop"] input[type="file"]');
  ok(!!input, 'the drop zone wraps a real file input, so a phone tap opens the picker');
  ok(/video\//.test(input.getAttribute('accept')) && /\.mp4/.test(input.getAttribute('accept')),
    'and it accepts the extensions the server accepts');
  const file = new dom.window.File([new Uint8Array(1024)], 'VID_20261207.mp4', { type: 'video/mp4' });
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  P.actSync(() => input.dispatchEvent(new dom.window.Event('change', { bubbles: true })));
  await P.settle();
  const up = world.uploads.at(-1);
  ok(up?.url === `/spectra/api/record/${REC_ID}/videos` && up.method === 'POST',
    'the file reaches POST /record/{rec}/videos');
  ok(up?.name === 'VID_20261207.mp4', 'with the file itself, under the field the server reads');

  world.recordings = [stoppedRecording([failedVideo('v1')])];
  P.unmount();
  const c2 = P.mount();
  await P.settle();
  ok(text(tid(c2, 'record-job-state')) === 'Not synced', 'a failed job reads "Not synced"');
  const failure = text(tid(c2, 'record-job-failure'));
  ok(failure === PACKAGE_MISSING_SENTENCE, 'the card shows the server\'s own §6 sentence');
  ok(!failure.includes('wave 3'), 'and never the technical `detail` behind it');
  ok(!tid(c2, 'record-confidence'), 'a failed job shows no confidence figure');
  const kinds = [...c2.querySelectorAll('[data-testid="record-downloads"] a')]
    .map((a) => a.getAttribute('data-kind'));
  ok(!kinds.includes('synced') && !kinds.includes('share'),
    'NO synced or share download is offered for a clip that was not synced');
  ok(kinds.includes('raw'), 'but the clip he uploaded is still his to take back');
  const run = [...c2.querySelectorAll('button')].find((b) => /Run again/.test(b.textContent));
  ok(!!run && !run.disabled, '"Run again" is offered and live');
  await click(run);
  ok(lastWrite()?.url === `/spectra/api/record/${REC_ID}/videos/v1/run`,
    'and it reaches POST .../videos/v1/run');
}

console.log('\n§5 a finished job — the confidence sentence and the downloads');
{
  world = newWorld('with-clips');
  const c = P.mount();
  await P.settle();
  const jobs = [...c.querySelectorAll('[data-testid="record-job"]')];
  ok(jobs.length === 2, 'both clips on the recording have a job card');
  ok(jobs[0].getAttribute('data-video-id') === 'v2', 'newest first');
  const done = jobs[0];
  ok(text(done.querySelector('[data-testid="record-job-state"]')) === 'Synced', 'the finished one reads Synced');
  ok(text(done.querySelector('[data-testid="record-confidence"]'))
    === 'The clean sound matches your phone\'s own sound to within 15 ms, checked.',
    'the confidence sentence is the server\'s, worded as VLAD asked');
  ok(/132.6x stronger/.test(text(done)), 'the strength is shown beside it');
  ok(/sound with sound/.test(text(done)),
    'and the caveat that this does not say the lights or the picture are in time');
  const hrefs = [...done.querySelectorAll('[data-testid="record-downloads"] a')]
    .map((a) => `${a.getAttribute('data-kind')}:${a.getAttribute('href')}`);
  ok(hrefs[0] === `synced:/spectra/api/record/${REC_ID}/videos/v2/download/synced`,
    'the synced video is the first download and points at its own route');
  ok(hrefs.some((h) => h.startsWith('phonemic:')),
    'the phone\'s own sound is offered as a download of its own');
  ok(/never mixed into it/.test(text($(c, 'section[aria-label="Where the files go"]'))),
    'and the page states it is kept as its own file and never mixed into the finished video');
  ok(/last one pruned/.test(text(done)),
    'and downloading the synced video is said to be what releases the recording to the pruner');
  const steps = [...done.querySelectorAll('.record-step')].map((s) => s.className);
  ok(steps.length === 3 && steps.every((cl) => /record-step-done/.test(cl)),
    'all three of the server\'s steps are drawn, all done');

  // the list row and its destructive action
  const row = $(c, `[data-recording-id="${REC_ID}"]`);
  ok(/1 song played/.test(text(row)), 'the list row names the songs that played inside the window');
  ok(/4 min 31 s/.test(text(row)) && /96.1 MB/.test(text(row)),
    'with its length and the size of everything it holds — the house sound and both clips');
  const audio = [...row.querySelectorAll('a')].find((a) => /house sound/.test(a.textContent));
  ok(audio?.getAttribute('href') === `/spectra/api/record/${REC_ID}/audio`,
    'the house recording itself can be downloaded');
  confirmAsked = 0;
  confirmAnswer = false;
  const del = [...row.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Delete');
  const before = writes().length;
  await click(del);
  ok(confirmAsked === 1 && writes().length === before,
    'Delete asks first, and a declined ask writes nothing');
  confirmAnswer = true;
  await click(del);
  ok(lastWrite()?.method === 'DELETE' && lastWrite().url === `/spectra/api/record/${REC_ID}`,
    'and a confirmed one reaches DELETE /record/{rec}');
}

console.log('\n§5b wave 3\'s background job shape — the live step from `progress`, and a stalled job');
{
  world = newWorld('with-clips');
  world.recordings = [stoppedRecording([runningVideo('v3')])];
  const c = P.mount();
  await P.settle();
  const job = c.querySelector('[data-testid="record-job"]');
  ok(text(job.querySelector('[data-testid="record-job-state"]')) === 'Working',
    'a queued-with-progress job reads Working, not Stalled, while a worker is alive');
  const steps = [...job.querySelectorAll('.record-step')].map((s) => s.className);
  ok(steps.length === 3, 'the three wave-3 steps are drawn, not the plan\'s original four');
  ok(/record-step-done/.test(steps[0]) && /record-step-current/.test(steps[1])
    && /record-step-pending/.test(steps[2]),
    'THE LIVE STEP COMES FROM `progress`, not the manifest `state` — which stays "queued" the whole run');
  ok(!job.querySelector('[data-testid="record-job-stalled"]'), 'and no stalled note while it is really running');
  const runBtn = [...job.querySelectorAll('button')].find((b) => /Run the job again/.test(b.textContent));
  ok(runBtn?.disabled === true, 'Run again is disabled while a worker is actually running');

  world.recordings = [stoppedRecording([stalledVideo('v4')])];
  P.unmount();
  const c2 = P.mount();
  await P.settle();
  const job2 = c2.querySelector('[data-testid="record-job"]');
  ok(text(job2.querySelector('[data-testid="record-job-state"]')) === 'Stalled',
    'the SAME manifest state (queued) with no live worker process reads Stalled — `running` tells the two apart');
  ok(/run the job again/.test(text(job2.querySelector('[data-testid="record-job-stalled"]')) ?? ''),
    'and the stalled note says to run it again');
  const runBtn2 = [...job2.querySelectorAll('button')].find((b) => /Run the job again/.test(b.textContent));
  ok(runBtn2?.disabled === false,
    'and the button is live — nothing is actually running to collide with, so a retry is not blocked');
  P.unmount();
}

console.log('\n§6 empty and interrupted states are DRAWN, never nothing');
{
  world = newWorld('empty');
  const c = P.mount();
  await P.settle();
  ok(!!tid(c, 'record-no-recordings') && /No recordings yet/.test(text(tid(c, 'record-no-recordings'))),
    'nothing recorded yet draws its own empty state in the list');
  ok(!!tid(c, 'record-no-recording'), 'and the clip card says a recording has to come first');
  ok(!tid(c, 'record-drop'), 'with no recording there is nothing to drop a clip on');
  ok(text(tid(c, 'record-state')) === 'Not recording', 'the status chip still reads');
  ok(!!tid(c, 'record-instruction'), 'and the instruction is already there, before anything exists');

  world = newWorld('stopped');
  world.recordings = [{ ...stoppedRecording(), state: 'interrupted',
    interrupted_reason: 'capture_stopped',
    interrupted_sentence: 'This recording stopped early: the house audio source went away, and '
      + 'the recorder is set never to follow it onto a different source. Clips filmed inside the '
      + 'recorded part can still be synced.',
    silent_sentence: 'The house was silent for most of this recording; a clip filmed then cannot '
      + 'be synced.' }];
  P.unmount();
  const c2 = P.mount();
  await P.settle();
  ok(/never to follow it onto a different source/.test(text(c2)),
    'an interrupted recording shows the server\'s own sentence for why');
  ok(/silent for most of this recording/.test(text(c2)), 'and the silence sentence when it applies');
  ok(!!tid(c2, 'record-drop'),
    'and it STILL takes a clip — the API contract says clips inside the recorded part sync');

  world = newWorld('stopped');
  world.tools = { capture_binary: 'pw-record', capture_available: false, ffprobe_available: false };
  P.unmount();
  const c3 = P.mount();
  await P.settle();
  const problems = [...c3.querySelectorAll('[data-testid="record-tool-problem"]')].map(text);
  ok(problems.length === 2 && /pw-record/.test(problems[0]) && /ffprobe/.test(problems[1]),
    'a host missing both tools says so, naming each');
  ok(tid(c3, 'record-start-stop').disabled && /pw-record/.test(text(tid(c3, 'record-cant-start'))),
    'and Start is disabled with the reason in words, not a dead button');
  P.unmount();
}

console.log('\n§7 help, nav and the route');
{
  const { HELP_SECTIONS } = loadData(join(web, 'src/help/helpContent.ts'), 'help');
  const ids = new Set();
  const walk = (list) => {
    for (const s of list ?? []) {
      if (s.id) ids.add(s.id);
      walk(s.subsections);
      for (const e of s.entries ?? []) ids.add(e.id);
    }
  };
  walk(HELP_SECTIONS);
  // Every topic the page and its job card actually name.
  const named = new Set();
  for (const file of ['src/record/RecordPage.tsx', 'src/record/JobCard.tsx']) {
    const src = readFileSync(join(web, file), 'utf8');
    for (const m of src.matchAll(/topic=(?:"([^"]+)"|\{'([^']+)'\})/g)) named.add(m[1] ?? m[2]);
  }
  ok(named.size >= 6, `the page names ${named.size} help topics on its own controls`);
  for (const topic of [...named].sort()) {
    ok(ids.has(topic), `the topic "${topic}" is a real HELP_SECTIONS entry, not a dead link`);
  }
  ok(ids.has('record-page'), 'the page-level topic `record-page` exists');
  // The plan's §8.1 sections, by subject rather than by title.
  const section = HELP_SECTIONS.find((s) => s.id === 'record-page');
  const all = JSON.stringify(section);
  for (const [subject, re] of [
    ['what this does', /press Start/i],
    ['before you start', /https/i],
    ['where the files go and how long they are kept', /20 GB|30 days/],
    ['what the number means', /within N ms|to within/i],
    ['when it cannot sync', /cannot be placed|could not be matched|did not match clearly/i],
    ['the 150 ms ear', /150 ms/],
    ['no light matching, no marker flash', /marker flash/i],
  ]) ok(re.test(all), `the help topic covers ${subject}`);

  const { topicForPath } = loadData(join(web, 'src/help/routeTopics.ts'), 'routes');
  ok(topicForPath('/record') === 'record-page', 'the menu row\'s "?" on /record opens `record-page`');

  const { NAV_GROUPS, ALL_NAV_ROUTES, activeGroupId } =
    loadData(join(web, 'src/nav/navGroups.ts'), 'nav');
  const engine = NAV_GROUPS.find((g) => g.id === 'engine');
  const item = engine.items.find((i) => i.to === '/record');
  ok(!!item && item.label === 'Record', '/record is an Engine group item labelled "Record"');
  ok(item.icon === 'video', 'and carries its own icon');
  const avsyncAt = engine.items.findIndex((i) => i.to === '/avsync');
  ok(engine.items.findIndex((i) => i.to === '/record') === avsyncAt + 1,
    'filed BESIDE AV Sync, as the plan\'s §2.1 decided');
  ok(ALL_NAV_ROUTES.includes('/record'), '/record is in ALL_NAV_ROUTES (the reachability proof)');
  ok(activeGroupId('/record') === 'engine', 'and the Engine group highlights on it');

  const { ICONS } = loadData(join(web, 'src/components/iconRegistry.ts'), 'icons');
  ok(typeof ICONS.video === 'string' && ICONS.video.startsWith('M'),
    'the `video` icon is a real registered SVG path, not a font glyph');

  const app = readFileSync(join(web, 'src/App.tsx'), 'utf8');
  ok(/path="\/record" element=\{<RecordPage \/>\}/.test(app), 'App.tsx routes /record to RecordPage');
  ok(/\['\/record', 'Record'\]/.test(app), 'and gives the tab its own title');
}

// ── 8. THE DESIGN-FIDELITY PASS for a brand-new page ─────────────────────
// The approved artifact (data/ui-layout-plan/explainer-final.html, and its
// mechanical copy docs/design/spectra-ui-mockups.html) has NO Record frame
// — it predates this feature — so `scripts/check_ui_fidelity.py` has no
// pair to render for this page, and hand-adding a frame to the frozen
// reference would both claim an approval he never gave and be erased by
// the next `scripts/regenerate_ui_mockups.py` run. What IS checkable is
// the set of rules that audit produced, and they are checked here:
//   * the page is drawn in the approved design's own vocabulary (`.card`,
//     `.card-title`, `.empty-note`, `.badge`-shaped state chips, the
//     primary/danger buttons, `.energy-meter`) rather than a second
//     private visual language;
//   * ONE help affordance per page — the menu row's "?" — and no circle of
//     the page's own, which is the exact defect audit item S3 found and
//     check_ui_fidelity.py asserts for the chrome and Settings;
//   * every hover tip actually opens the topic it names (a dead InfoTip
//     renders nothing and would go unnoticed);
//   * an empty state is DRAWN, never `return null` (proven in §6).
console.log('\n§8 the design-fidelity pass (the audit\'s rules, this page)');
{
  const css = readFileSync(join(web, 'src/styles/tokens.css'), 'utf8');
  ok(/\.record-page \{[^}]*flex-direction: column/.test(css),
    'the page is ONE column at every width — the phone is where he reads it');
  ok(/\.record-page button:disabled \{[^}]*opacity/.test(css),
    'a disabled button looks disabled (the global button styles carry no such look)');

  world = newWorld('with-clips');
  const c = P.mount();
  await P.settle();
  ok(c.querySelectorAll('.card').length >= 4,
    'the cards are the app\'s own `.card`, not a private box');
  ok(c.querySelectorAll('.card-title').length >= 4, 'with the app\'s own card titles');
  ok(c.querySelectorAll('.record-state').length >= 2,
    'and the state chips share the Absorb page\'s chip vocabulary');

  ok(c.querySelectorAll('a.help-link').length === 0,
    'NO help circle is drawn on the page itself (audit S3 — one "?" per page, in the menu row)');
  ok(c.querySelectorAll('.record-download').length >= 4,
    'and the downloads are drawn as real links, so a long-press can copy or save one');

  const tips = [...c.querySelectorAll('.info-tip')];
  ok(tips.length >= 6, `the page wraps ${tips.length} of its own controls in a hover tip`);
  for (const tip of tips) {
    P.actSync(() => tip.dispatchEvent(
      new dom.window.MouseEvent('mouseover', { bubbles: true, cancelable: true })));
  }
  const reached = new Set(
    [...document.querySelectorAll('.info-tip-panel a.help-link')]
      .map((a) => new URLSearchParams((a.getAttribute('href') || '').split('?')[1] || '').get('topic'))
      .filter(Boolean),
  );
  for (const topic of ['record-page', 'record-start-stop', 'record-house-audio', 'record-upload',
                       'record-downloads', 'record-where-files-go', 'record-when-it-cannot-sync']) {
    ok(reached.has(topic), `hovering a real control opens "${topic}" — the InfoTip is live, not dead`);
  }
  P.unmount();
}

report();
