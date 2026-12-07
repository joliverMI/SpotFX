/** THE RECORD PAGE'S ONE MAPPING OF THE SERVER'S SHAPES (wave 2, row W2.1
 * of `data/spectra-video-recorder-plan/report.md`).
 *
 * The binding statement is `spectra/api/video_recorder.py`'s module
 * docstring — the contract this page is built on — with the service
 * modules behind it (`video_recorder.py`, `recordings_store.py`,
 * `recorder_jobs.py`). Everything the page reads off a response is named
 * HERE and nowhere else, so when wave 3's worker fills in the job result's
 * own fields there is exactly one file to widen.
 *
 * TWO RULES THIS FILE EXISTS TO HOLD:
 *
 *   1. THE SENTENCES ARE THE SERVER'S. `reason`, `confidence_sentence`,
 *      `strength_sentence`, `interrupted_sentence` and `silent_sentence`
 *      are written for a person by `recorder_jobs.REASONS` and friends
 *      (the plan's §6 table). The page renders them; it never composes a
 *      second copy, and it never shows `detail` as the failure message —
 *      that field is the job's log and VLAD's, deliberately kept apart
 *      (`recorder_jobs.failure_result`).
 *   2. A FAILED JOB IS A 200. Every job in wave 1 comes back
 *      `state: "failed"` with `reason_code: "package_missing"`, because
 *      the worker is wave 3; that is the same shape a real refusal takes
 *      later, so the failure card here is the real one, not a placeholder.
 */

/** `GET /api/record/status`'s `tools` — is the capture binary on the host,
 * and is `ffprobe` (the upload's own gate). */
export interface RecorderTools {
  capture_binary: string;
  capture_available: boolean;
  ffprobe_available: boolean;
}

/** Was the house actually making a sound. `silent_fraction` is `null`,
 * never `0.0`, when no hub was open — "SPECTRA was not driving the room"
 * is a different fact from "the room was silent"
 * (`video_recorder.HouseAudioWatch.summary`). */
export interface HouseAudio {
  hub_available: boolean;
  hub_frames_seen: number;
  silent_fraction: number | null;
  reason: string | null;
}

/** `recordings_store.disk_state()`. */
export interface DiskState {
  used_bytes: number;
  budget_bytes: number;
  over_budget: boolean;
  recordings: number;
  keep_days: number;
}

/** `recordings_store.RecorderSettings.as_dict()`. */
export interface RecorderSettings {
  recordings_budget_gb: number;
  recordings_keep_days: number;
  verify_tolerance_ms: number;
  mic_pass_mark: number;
  max_upload_gb: number;
}

/** The recording currently running, as the status card reads it. */
export interface RunningRecording {
  id: string;
  state: RecordingState | null;
  started_wall_s: number | null;
  elapsed_s: number | null;
  max_s: number;
  audio_bytes: number;
  rate: number;
  channels: number;
  format: string;
  house_audio: HouseAudio;
}

export interface RecorderStatus {
  recording: RunningRecording | null;
  tools: RecorderTools;
  disk: DiskState;
  settings: RecorderSettings;
}

/** `recordings_store.STATES`. `interrupted` means the capture stopped
 * before anyone asked it to — and an interrupted recording IS uploadable:
 * clips inside the recorded part can still be synced. */
export type RecordingState = 'recording' | 'stopped' | 'interrupted';

/** What `ffprobe` found in the file he uploaded (`probe_video`). */
export interface VideoProbe {
  has_video?: boolean;
  has_audio?: boolean;
  duration_s?: number | null;
  width?: number | null;
  height?: number | null;
  creation_time?: string | null;
  reason?: string | null;
  bytes?: number;
  video_codec?: string;
  audio_codec?: string;
}

/** What the recorded house audio itself turned out to be. */
export interface RecordedAudio {
  path: string;
  rate: number | null;
  channels: number | null;
  format: string | null;
  bytes: number;
  duration_s: number | null;
}

/** One of the three job steps, with the words the page shows — the server
 * sends the labels (`recorder_jobs.JOB_STEPS`) so they are stated once. */
export interface JobStep {
  key: string;
  label: string;
}

export type VideoState =
  'uploaded' | 'queued' | 'reading' | 'producing' | 'finishing' | 'done' | 'failed';

/** The live step, straight from the worker CHILD's own `progress.json`
 * (`recorder_jobs.video_view`) — never from the manifest, whose own
 * `state` stays `queued` for a job's entire run and never becomes
 * `reading`/`producing`/`finishing`. `null` before a job has written one.
 * `steps` is carried here too, the same list `RecordedVideo.steps` has,
 * because the worker writes it fresh into its own file. */
export interface JobProgress {
  step: string;
  label: string;
  steps: JobStep[];
  note: string | null;
  updated_wall_s: number;
}

/** `OUTPUT_KINDS` — what a finished job offers for download. `raw` is the
 * file he uploaded and exists from the upload onward, so it is offered
 * even on a failure. */
export type OutputKind = 'synced' | 'share' | 'phonemic' | 'raw';

/** THE JOB'S OUTCOME. `ok`, `reason_code`, `reason`, `detail`, `step` and
 * `finished_wall_s` are wave 1's `recorder_jobs.failure_result()`; the
 * measured fields below are the worker's (wave 3), named after
 * `~/vlad-capture-wheels/interface-0.2.0.md` and normalised by the worker
 * — `within_ms` is `|worst_residual_ms|` rounded UP to 5 ms
 * (`spectra/recorder_worker/outcome.within_ms`); the measurement's own
 * spread is reported BESIDE it and deliberately never folded in.
 * `strength` is the package's `peak_over_rival`. Every one is optional,
 * because wave 1 sends none of them, and the page must render an honest
 * card either way. */
export interface JobResult {
  ok: boolean;
  reason_code: string | null;
  /** THE SENTENCE. Shown as the failure message, on its own. */
  reason: string | null;
  /** The technical detail — the job's log and VLAD's. NEVER the message. */
  detail: string | null;
  step: string | null;
  finished_wall_s: number | null;
  within_ms?: number | null;
  strength?: number | null;
  drift_ppm?: number | null;
  offset_s?: number | null;
  worst_residual_ms?: number | null;
}

/** One entry of a recording's `videos`, as `recorder_jobs.video_view()`
 * hands it over: the stored entry plus the worded result. */
export interface RecordedVideo {
  id: string;
  file: string;
  bytes: number;
  state: VideoState;
  uploaded_wall_s: number | null;
  probe: VideoProbe;
  job_finished_wall_s: number | null;
  /** Stamped by the first download of the SYNCED video — which is what
   * releases this recording to the pruner. Do not pre-fetch it. */
  downloaded_at_wall_s: number | null;
  outputs: Partial<Record<OutputKind, string>>;
  result: JobResult | null;
  steps: JobStep[];
  /** The live step while the job runs — see `JobProgress`. `null` once no
   * job has ever reported one. */
  progress: JobProgress | null;
  /** Whether a worker process is actually alive for this video right now
   * (`recorder_jobs.is_running`) — the honest answer to "is this still
   * going, or did the process die", which `state` alone cannot give after
   * a restart. */
  running: boolean;
  /** "The clean sound matches your phone's own sound to within N ms,
   * checked." — the server's own wording (plan §5.4), or `null`. */
  confidence_sentence: string | null;
  strength_sentence: string | null;
  recording_state: RecordingState | null;
}

/** One song heard inside the recording's window, from the show log. */
export interface RecordingSong {
  uri: string;
  first_wall_ms: number;
  last_wall_ms: number;
  events: number;
}

/** A recording as `_recording_view()` hands it over: the manifest, its own
 * size on disk, and the two sentences only that layer can word. */
export interface Recording {
  id: string;
  state: RecordingState;
  started_wall_s: number | null;
  started_mono_s?: number | null;
  stopped_wall_s: number | null;
  stopped_mono_s?: number | null;
  stopped_by?: string | null;
  clock_adjust_ms?: number;
  interrupted_reason?: string | null;
  audio: RecordedAudio;
  songs: RecordingSong[];
  house_audio: HouseAudio;
  videos: RecordedVideo[];
  bytes: number;
  /** Why it ended early, in words — `null` when it ended as he asked. */
  interrupted_sentence: string | null;
  /** The plan's §6 silence sentence, or `null` (including when the
   * fraction is unknown, which is NOT the same as silent). */
  silent_sentence: string | null;
}

export interface RecordingsResponse {
  /** Newest first — the API reverses the store's own prune order. */
  recordings: Recording[];
  disk: DiskState;
  running_id: string | null;
}

export interface UploadResponse {
  video: RecordedVideo;
  disk: DiskState;
}

export interface DeleteResponse {
  deleted: string;
  disk: DiskState;
}
