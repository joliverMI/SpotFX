/** EVERY SENTENCE THE RECORD PAGE DECIDES FOR ITSELF (wave 2, row W2.1 of
 * `data/spectra-video-recorder-plan/report.md`, §2.2 and §5.4).
 *
 * The page's own words live here, pure and without React, for the same
 * reason `absorb/absorbSummary.ts` exists: a sentence is the product, and
 * a sentence is only provable if something can call the function that
 * decides it. `RecordPage.tsx` lays these out and adds no wording of its
 * own beyond static labels.
 *
 * WHAT IS NOT HERE, DELIBERATELY: every sentence the SERVER writes. A
 * refusal's `detail`, a job's `reason`, the confidence and strength lines,
 * "this recording stopped early…" and "the house was silent for most of
 * this recording…" are all written once, server-side
 * (`recorder_jobs.REASONS` and friends), and this module never restates
 * one. The failure card reads `video.result.reason`; it never reads
 * `detail`, which is the job's log and VLAD's.
 *
 * The three numbers mirrored from the server are mirrored because the page
 * must say something BEFORE a round trip (what the file picker accepts,
 * whether a clip is short enough to need the provisional-pass-mark line).
 * Each names its owner so a change there is findable from here. */
import type {
  DiskState, HouseAudio, JobStep, Recording, RecordedVideo, RecorderStatus,
  RecorderTools, RecordingSong, RecordingsResponse,
} from './types';

/** `video_recorder.SILENT_RECORDING_FRACTION` — above this the recording
 * is called silent, and the server sends `silent_sentence`. */
export const SILENT_FRACTION_GATE = 0.8;

/** The plan's §5.4: under this, the pass mark on the match's strength is
 * provisional and the page says so. */
export const SHORT_CLIP_SECONDS = 20;

/** `spectra/api/video_recorder.MIN_VIDEO_SECONDS` — the upload's own gate,
 * stated here only so the drop zone can say it up front. */
export const MIN_CLIP_SECONDS = 10;

/** `spectra/api/video_recorder.ALLOWED_EXTENSIONS` — the cheap gate before
 * `ffprobe`'s real one. Mirrored for the file picker's `accept`; the
 * server is still the authority and refuses with its own sentence. */
export const ACCEPTED_EXTENSIONS = ['.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.3gp'];

export type Tone = 'live' | 'ok' | 'warn' | 'bad' | 'idle';

/** Wall-clock seconds as mm:ss, or h:mm:ss past an hour. */
export function clockWord(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !isFinite(seconds) || seconds < 0) return '—';
  const whole = Math.floor(seconds);
  const s = whole % 60;
  const m = Math.floor(whole / 60) % 60;
  const h = Math.floor(whole / 3600);
  const two = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${two(m)}:${two(s)}`;
}

/** A length in words rather than a clock — for a list row. */
export function lengthWord(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !isFinite(seconds) || seconds <= 0) return 'length unknown';
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole} s`;
  const m = Math.floor(whole / 60);
  const s = whole % 60;
  if (m < 60) return s ? `${m} min ${s} s` : `${m} min`;
  const h = Math.floor(m / 60);
  return `${h} h ${m % 60} min`;
}

const KB = 1024;
const MB = KB * 1024;
const GB = MB * 1024;

/** One decimal, and never a trailing ".0" — "20 GB", not "20.0 GB". */
const trim = (n: number) => n.toFixed(1).replace(/\.0$/, '');

/** BYTES IN THE SAME UNITS THE SERVER COUNTS THEM IN. `recordings_store.GB`
 * is 1024³, so a 20 GB budget is 21474836480 bytes — divide that by 10⁹
 * and the page would tell him his own setting is 21.47 GB, which is the
 * kind of small lie that costs an afternoon. Binary maths, the labels
 * everyone actually uses. */
export function bytesWord(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !isFinite(bytes) || bytes < 0) return '—';
  if (bytes < KB) return `${Math.round(bytes)} bytes`;
  if (bytes < MB) return `${Math.round(bytes / KB)} kB`;
  if (bytes < GB) return `${trim(bytes / MB)} MB`;
  return `${trim(bytes / GB)} GB`;
}

/** The audio format in one phrase: "stereo 48 kHz". */
export function audioWord(channels: number | null | undefined,
                          rate: number | null | undefined): string {
  const voices = channels === 2 ? 'stereo' : channels === 1 ? 'mono' : channels ? `${channels} ch` : '';
  const hz = typeof rate === 'number' && rate > 0 ? `${(rate / 1000).toFixed(rate % 1000 ? 1 : 0)} kHz` : '';
  return [voices, hz].filter(Boolean).join(' ');
}

/** THE STATUS CARD'S HEADLINE (§2.2 item 1): "Not recording" / "Recording
 * · 03:12 · stereo 48 kHz · 12.4 MB" / "Stopped · 04:31". The stopped
 * form is read off the newest finished recording, because the status route
 * reports only what is RUNNING. */
export function statusHeadline(status: RecorderStatus | null,
                               newest: Recording | null): { word: string; tone: Tone; parts: string[] } {
  const live = status?.recording ?? null;
  if (live) {
    return {
      word: 'Recording',
      tone: 'live',
      parts: [
        clockWord(live.elapsed_s),
        audioWord(live.channels, live.rate),
        bytesWord(live.audio_bytes),
      ].filter(Boolean),
    };
  }
  if (newest) {
    const word = newest.state === 'interrupted' ? 'Stopped early' : 'Stopped';
    return { word, tone: newest.state === 'interrupted' ? 'warn' : 'idle',
             parts: [lengthWord(recordingLengthS(newest))] };
  }
  return { word: 'Not recording', tone: 'idle', parts: [] };
}

/** How close a running recording is to the two-hour cap, 0..1 — the cap is
 * a clean automatic stop, not a failure, and the bar says so before it
 * arrives rather than after. */
export function capFraction(status: RecorderStatus | null): number | null {
  const live = status?.recording ?? null;
  if (!live || typeof live.elapsed_s !== 'number' || !live.max_s) return null;
  return Math.max(0, Math.min(1, live.elapsed_s / live.max_s));
}

/** "the two-hour limit stops it on its own in 14 min" — shown only once
 * the cap is actually near. */
export function capLine(status: RecorderStatus | null): string | null {
  const live = status?.recording ?? null;
  const f = capFraction(status);
  if (!live || f === null || f < 0.8) return null;
  const left = Math.max(0, (live.max_s ?? 0) - (live.elapsed_s ?? 0));
  return `This recording reaches its ${lengthWord(live.max_s)} limit in ${lengthWord(left)}, `
    + 'and will stop itself cleanly then.';
}

/** WHETHER THE HOUSE IS MAKING A SOUND, IN WORDS (§2.2 item 1). Three
 * answers, never two: a fraction above the gate is silence; a fraction at
 * or below it is music; and NO fraction at all means SPECTRA was not
 * driving the room, which is a different fact and is never reported as
 * silence (`video_recorder.silent_sentence` keeps the same discipline). */
export function houseAudioLine(house: HouseAudio | null | undefined): { text: string; tone: Tone } {
  const fraction = house?.silent_fraction;
  if (typeof fraction === 'number') {
    if (fraction > SILENT_FRACTION_GATE) {
      return { text: 'House audio: silent — a silent recording cannot be synced.', tone: 'bad' };
    }
    return { text: 'House audio: music playing.', tone: 'ok' };
  }
  if (house?.hub_available) {
    return { text: 'House audio: listening — nothing measured yet.', tone: 'idle' };
  }
  return {
    text: 'House audio: cannot be checked — Disco Lights is not listening to the room right now'
      + (house?.reason ? ` (${house.reason})` : '')
      + '. The recording still reads the house output directly, so it is worth filming anyway.',
    tone: 'warn',
  };
}

/** What is missing on the host, in words. Both are the host's own
 * binaries, so neither is something he can fix from this page. */
export function toolProblems(tools: RecorderTools | null | undefined): string[] {
  if (!tools) return [];
  const out: string[] = [];
  if (!tools.capture_available) {
    out.push(`The house-audio recorder is not available on serenity: \`${tools.capture_binary}\` `
      + 'is not installed, so Start would refuse. Nothing is changed by looking.');
  }
  if (!tools.ffprobe_available) {
    out.push('The video tools (ffprobe) are not installed on serenity, so an uploaded clip '
      + 'cannot be read and the upload would be refused.');
  }
  return out;
}

/** THE DISK LINE (§2.2 item 5): "Recordings use 3.2 GB of the 20 GB
 * budget · 4 recordings · kept 30 days". */
export function diskLine(disk: DiskState | null | undefined): string {
  if (!disk) return 'Disk use is not known yet.';
  const used = bytesWord(disk.used_bytes);
  const budget = bytesWord(disk.budget_bytes);
  const count = disk.recordings === 1 ? '1 recording' : `${disk.recordings} recordings`;
  const days = `kept ${disk.keep_days === 1 ? '1 day' : `${disk.keep_days} days`}`;
  return `Recordings use ${used} of the ${budget} budget · ${count} · ${days}`;
}

/** Said beside the disk line when the budget is already crossed. The
 * server's own §6 sentence is what a refusal carries; this is the
 * standing warning before he presses anything. */
export function diskWarning(disk: DiskState | null | undefined): string | null {
  if (!disk?.over_budget) return null;
  return 'Recordings are over their disk budget. The oldest are removed first, but a finished '
    + 'video you have never downloaded is kept back — download it, or delete a recording below, '
    + 'to make room.';
}

/** WHY START IS REFUSED, BEFORE HE PRESSES IT (§2.2 item 2). The server
 * refuses with its own sentence too; this is so a disabled button is
 * never silent about the reason. */
export function startRefusal(status: RecorderStatus | null): string | null {
  if (!status) return 'The recorder has not answered yet.';
  if (status.recording) {
    return 'A recording is already running. Press Stop before starting another.';
  }
  if (!status.tools.capture_available) {
    return `The house-audio recorder is not available on serenity: \`${status.tools.capture_binary}\` `
      + 'is not installed.';
  }
  if (status.disk.over_budget) {
    return 'Recordings are over their disk budget — delete one below, or download a finished '
      + 'video so the oldest recording can be removed.';
  }
  return null;
}

/** The standing instruction, shown BEFORE Start as well as after Stop —
 * he films DURING the recording, so telling him afterwards is too late
 * (the plan's §2.2 item 2 says this explicitly). */
export const FILMING_INSTRUCTION =
  'Press Start, then film with the phone\'s ordinary camera app with its sound ON — the phone\'s '
  + 'own microphone is what the match uses. Press Stop when you are done, then drop the video '
  + `below. Film at least ${MIN_CLIP_SECONDS} seconds, and ${SHORT_CLIP_SECONDS} is better.`;

/** When a recording was made, in his own locale. */
export function recordingWhen(rec: Recording | null | undefined): string {
  const started = rec?.started_wall_s;
  if (typeof started !== 'number') return 'time unknown';
  return new Date(started * 1000).toLocaleString([], {
    weekday: 'short', day: 'numeric', month: 'short',
    hour: '2-digit', minute: '2-digit',
  });
}

/** How long it ran: the two wall stamps when it stopped, else what the
 * audio file itself turned out to be. */
export function recordingLengthS(rec: Recording | null | undefined): number | null {
  if (!rec) return null;
  const { started_wall_s: a, stopped_wall_s: b } = rec;
  if (typeof a === 'number' && typeof b === 'number' && b > a) return b - a;
  const probed = rec.audio?.duration_s;
  return typeof probed === 'number' ? probed : null;
}

/** One list row's own line: "4 min 31 s · 52.1 MB · stereo 48 kHz". */
export function recordingLine(rec: Recording): string {
  const parts = [lengthWord(recordingLengthS(rec)), bytesWord(rec.bytes)];
  const format = audioWord(rec.audio?.channels, rec.audio?.rate);
  if (format) parts.push(format);
  return parts.join(' · ');
}

/** The songs heard inside the window, in words — the show log carries a
 * uri and nothing else, so a bare track id is the honest fallback. */
export function songWord(song: RecordingSong): string {
  return song.uri.replace(/^spotify:track:/, 'track ');
}

export function songsLine(rec: Recording): string {
  const songs = rec.songs ?? [];
  if (!songs.length) {
    return 'No songs were recorded against this window — Disco Lights fired nothing while it ran.';
  }
  const names = songs.slice(0, 3).map(songWord).join(', ');
  const rest = songs.length > 3 ? `, and ${songs.length - 3} more` : '';
  return `${songs.length === 1 ? '1 song' : `${songs.length} songs`} played: ${names}${rest}`;
}

/** Can a clip be dropped on this recording? Only a FINISHED one: the
 * package cuts out to the shorter of the two files and needs the whole
 * recording. An `interrupted` recording IS uploadable — clips inside the
 * recorded part can still be synced (the API's own contract, point 4). */
export function canUpload(rec: Recording | null | undefined): boolean {
  return !!rec && rec.state !== 'recording';
}

export function uploadRefusal(rec: Recording | null | undefined): string | null {
  if (!rec) return 'Make a recording first — a clip is matched against the house recording it was filmed inside.';
  if (rec.state === 'recording') {
    return 'This recording is still running. Press Stop first — the whole recording is what the clip is matched against.';
  }
  return null;
}

/** Whether the STATE MACHINE still counts this video's job as in flight —
 * uploaded but never run, and the two terminal states, are excluded. The
 * manifest's own `state` only ever walks `uploaded -> queued -> done |
 * failed` (`recorder_jobs.VIDEO_STATES`); it never becomes `reading`,
 * `producing` or `finishing` — those are the worker CHILD's own steps,
 * reported live through `progress` and never written back here. Used to
 * poll the recordings list fast while a job is dispatched in the
 * background (wave 3's `recorder_jobs.start_job`) rather than awaited —
 * `recordingsHaveRunningJob` below is what `queries.ts`'s `useRecordings`
 * actually calls. */
export function videoIsWorking(video: RecordedVideo): boolean {
  return video.state !== 'done' && video.state !== 'failed' && video.state !== 'uploaded';
}

/** Any video, across any recording in the list just read, whose job the
 * state machine still calls in flight — what decides whether the list
 * polls fast (1 s) or slowly (10 s), the same way `useRecorderStatus`
 * polls fast only while a recording is actually running. */
export function recordingsHaveRunningJob(data: RecordingsResponse | null | undefined): boolean {
  return (data?.recordings ?? []).some((r) => (r.videos ?? []).some(videoIsWorking));
}

/** The state machine still calls the job in flight, but no worker process
 * answers for it (`video.running`, `recorder_jobs.is_running`) — the
 * process died, or SPECTRA restarted before `recorder_runner.recover_jobs`
 * landed it. `state` alone cannot say this; `running` is the honest
 * answer the server sends. */
export function videoHasStalled(video: RecordedVideo): boolean {
  return videoIsWorking(video) && !video.running;
}

/** HOW FAR THROUGH A JOB EACH OF THE SERVER'S THREE STEPS IS. The
 * manifest's own `state` stays `queued` for a job's ENTIRE run (see
 * `videoIsWorking` above), so the live step comes from `video.progress`,
 * read straight off the worker child's own `progress.json`
 * (`recorder_jobs.video_view`) — falling back to `state` only so an
 * un-run `uploaded` video and a freshly `queued` one with no `progress`
 * yet both light nothing, honestly, rather than guessing a step.
 *
 * A FAILED JOB MARKS ONLY A STEP THE WORKER NAMED. With no `result.step`
 * — which is the truth for wave 1's `package_missing`, where the job
 * never read anything at all — no step is marked failed and the headline
 * and the sentence carry the outcome. Lighting an arbitrary step red
 * would claim the job got somewhere it did not. */
export type StepPhase = 'done' | 'current' | 'pending' | 'failed';

export function stepPhases(video: RecordedVideo): { step: JobStep; phase: StepPhase }[] {
  const steps = video.steps ?? [];
  const currentIndex = steps.findIndex((s) => s.key === (video.progress?.step ?? video.state));
  const failedIndex = video.state === 'failed' && video.result?.step
    ? steps.findIndex((s) => s.key === video.result?.step)
    : -1;
  return steps.map((step, i) => {
    let phase: StepPhase = 'pending';
    if (video.state === 'done') phase = 'done';
    else if (video.state === 'failed') {
      if (failedIndex >= 0) phase = i < failedIndex ? 'done' : i === failedIndex ? 'failed' : 'pending';
    } else if (currentIndex >= 0) {
      phase = i < currentIndex ? 'done' : i === currentIndex ? 'current' : 'pending';
    }
    return { step, phase };
  });
}

/** The job card's own headline. `Stalled` is told apart from `Working` by
 * `video.running` alone — the state machine says the same thing (still in
 * flight) for both. */
export function jobHeadline(video: RecordedVideo): { word: string; tone: Tone } {
  switch (video.state) {
    case 'done': return { word: 'Synced', tone: 'ok' };
    case 'failed': return { word: 'Not synced', tone: 'bad' };
    case 'uploaded': return { word: 'Waiting to run', tone: 'idle' };
    default:
      return videoHasStalled(video) ? { word: 'Stalled', tone: 'warn' } : { word: 'Working', tone: 'live' };
  }
}

/** THE CONFIDENCE FIGURE AS THE PAGE SHOWS IT (§5.4). The first two lines
 * are the SERVER's own wording; the drift line and the short-clip caveat
 * are the page's, because they are facts about this clip rather than about
 * the match. Nothing here invents a number: a missing field means the
 * line is absent, never a zero. */
export function resultLines(video: RecordedVideo): string[] {
  const out: string[] = [];
  if (video.confidence_sentence) out.push(video.confidence_sentence);
  if (video.strength_sentence) out.push(video.strength_sentence);
  const drift = video.result?.drift_ppm;
  if (typeof drift === 'number' && drift !== 0) {
    out.push(`The two clocks drifted ${Math.abs(drift).toFixed(1)} ppm apart, and that was corrected.`);
  }
  const duration = video.probe?.duration_s;
  if (video.state === 'done' && typeof duration === 'number' && duration < SHORT_CLIP_SECONDS) {
    out.push(`Short clip — under ${SHORT_CLIP_SECONDS} seconds the pass mark on the match is provisional.`);
  }
  return out;
}

/** THE FAILURE MESSAGE: the server's sentence, alone. `detail` is
 * deliberately not here (the API contract's point 2). */
export function failureLine(video: RecordedVideo): string | null {
  if (video.state !== 'failed') return null;
  return video.result?.reason
    ?? 'This clip was not synced, and the recorder has no sentence for the reason yet — the '
      + "job's own log has the detail.";
}

/** THE STALLED MESSAGE: told only when `videoHasStalled` is true, so a
 * card never claims a dead process is still working. The uploaded clip is
 * always kept, so running the job again is the honest next step. */
export function stalledLine(video: RecordedVideo): string | null {
  if (!videoHasStalled(video)) return null;
  return 'This job is not actually running any more — Disco Lights may have restarted while it was '
    + 'mid-way. The uploaded clip is kept; run the job again.';
}

/** What the uploaded clip itself turned out to be, for the job card's
 * second line: "0:42 · 1920x1080 · 38.1 MB". */
export function clipLine(video: RecordedVideo): string {
  const probe = video.probe ?? {};
  const parts: string[] = [];
  if (typeof probe.duration_s === 'number') parts.push(clockWord(probe.duration_s));
  if (probe.width && probe.height) parts.push(`${probe.width}x${probe.height}`);
  parts.push(bytesWord(video.bytes));
  return parts.join(' · ');
}

/** The download buttons' own labels, in his terms rather than the
 * package's file names. */
export const OUTPUT_LABELS: Record<string, string> = {
  synced: 'Download the synced video',
  share: 'Download a share copy',
  phonemic: "Download the phone's own sound",
  raw: 'Download the clip you uploaded',
};

/** Said beside the synced download, because that press has a deliberate
 * side effect: it is what releases the recording to the pruner. */
export const SYNCED_DOWNLOAD_NOTE =
  'Downloading the synced video is also how the recorder knows you have collected it: until '
  + 'then this recording is the last one pruned, and it is never pruned inside a week of its job.';

/** Said beside the phone-mic download. His stated default: the phone's own
 * sound is kept as its OWN file and never mixed into the finished video. */
export const PHONE_MIC_NOTE =
  "The phone's own sound is kept as a separate file and never mixed into the finished video.";

export const EMPTY_RECORDINGS =
  'No recordings yet. Press Start above, film with the phone\'s camera app, and press Stop — the '
  + 'recording will list here with the songs that played inside it.';

export const EMPTY_VIDEOS =
  'No clip dropped on this recording yet.';

/** The one line that states where the files are and where they are not —
 * his own disk, never the repository, never a cloud. */
export const WHERE_THE_FILES_GO =
  'Recordings live on serenity\'s own disk, in Disco Lights\' storage folder. Nothing is uploaded '
  + 'anywhere else, and nothing reaches this repository.';
