/** Data hooks for the Record page — SPECTRA's own `/api/record/*` routes
 * (`spectra/api/video_recorder.py`), reached same-origin through
 * `api/client.ts`.
 *
 * POLLING, NOT A PUSH. A recording is a long-lived thing he walks away
 * from with the phone in his hand, so the page must be right when he comes
 * back to it rather than only while it is open. `GET /status` is one
 * manifest read and one `getsize`, so it is polled every second while a
 * recording runs and every ten otherwise.
 *
 * THE LIST MIRRORS THAT SAME CADENCE, for a reason wave 3 added: a job is
 * now DISPATCHED, not awaited (`recorder_jobs.start_job` answers `queued`
 * at once and runs the worker child in the background), so without this
 * the list's own 30 s poll could show a running job's card up to 30 s
 * behind its real step, or a finished video up to 30 s late. `useRecordings`
 * polls every second for as long as `recordingsHaveRunningJob` (below,
 * from `recordWords.ts`) finds any video still in flight, and every ten
 * otherwise — exactly `useRecorderStatus`'s own rule, off the list's own
 * data instead of the status route's.
 *
 * NOTHING HERE PRE-FETCHES A DOWNLOAD. Fetching the SYNCED video stamps
 * `downloaded_at_wall_s`, which is what releases the recording to the
 * pruner (the API contract's point 5) — so a download is only ever a real
 * press, never a thumbnail or a probe. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDel, apiGet, apiPost } from '../api/client';
import { recordingsHaveRunningJob } from './recordWords';
import type {
  DeleteResponse, RecordedVideo, Recording, RecorderStatus, RecordingsResponse,
} from './types';

export const RECORD_KEYS = {
  status: ['record-status'],
  recordings: ['record-recordings'],
} as const;

/** Every second while a recording runs — the elapsed clock is the one
 * number he watches — and every ten seconds otherwise, because a
 * recording can also stop itself (the two-hour cap, a vanished source). */
export function useRecorderStatus() {
  return useQuery({
    queryKey: RECORD_KEYS.status,
    queryFn: () => apiGet<RecorderStatus>('/record/status'),
    refetchInterval: (q) => (q.state.data?.recording ? 1000 : 10_000),
  });
}

/** The list and the disk line. Every second while any video across any
 * recording is still in flight (a background job wave 3 dispatches rather
 * than awaits), every ten otherwise — mirroring `useRecorderStatus`'s own
 * cadence. Every action below also invalidates it, for an immediate
 * refresh on top of the poll. */
export function useRecordings() {
  return useQuery({
    queryKey: RECORD_KEYS.recordings,
    queryFn: () => apiGet<RecordingsResponse>('/record/recordings'),
    refetchInterval: (q) => (recordingsHaveRunningJob(q.state.data) ? 1000 : 10_000),
  });
}

function useBothInvalidated() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: RECORD_KEYS.status });
    void qc.invalidateQueries({ queryKey: RECORD_KEYS.recordings });
  };
}

export function useStartRecording() {
  const refresh = useBothInvalidated();
  return useMutation({
    mutationFn: () => apiPost<Recording>('/record/start'),
    onSettled: refresh,
  });
}

export function useStopRecording() {
  const refresh = useBothInvalidated();
  return useMutation({
    mutationFn: () => apiPost<Recording>('/record/stop'),
    onSettled: refresh,
  });
}

export function useDeleteRecording() {
  const refresh = useBothInvalidated();
  return useMutation({
    mutationFn: (recId: string) => apiDel<DeleteResponse>(`/record/${recId}`),
    onSettled: refresh,
  });
}

export function useDeleteVideo() {
  const refresh = useBothInvalidated();
  return useMutation({
    mutationFn: ({ recId, videoId }: { recId: string; videoId: string }) =>
      apiDel<DeleteResponse>(`/record/${recId}/videos/${videoId}`),
    onSettled: refresh,
  });
}

/** Run, or run again. In wave 1 this answers 200 with the job FAILED and
 * `package_missing` — a real refusal, not an HTTP error — which is why
 * nothing here treats a 200 as success on its own. */
export function useRunJob() {
  const refresh = useBothInvalidated();
  return useMutation({
    mutationFn: ({ recId, videoId }: { recId: string; videoId: string }) =>
      apiPost<RecordedVideo>(`/record/${recId}/videos/${videoId}/run`),
    onSettled: refresh,
  });
}

/** The one place a download URL is spelled, so the side effect on
 * `synced` is spelled beside it (see the module docstring). */
export const downloadHref = (recId: string, videoId: string, kind: string) =>
  `/spectra/api/record/${recId}/videos/${videoId}/download/${kind}`;

export const audioHref = (recId: string) => `/spectra/api/record/${recId}/audio`;
