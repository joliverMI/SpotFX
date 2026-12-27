/** RECORD (/record, Engine ▾ Record, beside AV Sync) — press Start, film
 * with the phone's ordinary camera app, press Stop, drop the video here,
 * and get it back with the house's own clean stereo sound lined up to the
 * picture (wave 2, rows W2.1-W2.2 of
 * `data/spectra-video-recorder-plan/report.md`, §2.2).
 *
 * NOT AN EXTENSION OF /avsync, and the reason is worth keeping (the plan's
 * §2.1): AV Sync is a live instrument whose session closes on navigation
 * and whose privacy statement promises never to write media to disk. This
 * page writes media on purpose, and a recording must survive him putting
 * the phone in his pocket. One page, one promise each.
 *
 * FOUR CARDS, top to bottom, phone-first and single column:
 *   House recording   what the recorder is doing, whether the house is
 *                     making a sound, the two-hour cap, the disk line, and
 *                     the one big Start/Stop.
 *   The clip          the recording a clip will be matched against, the
 *                     drop zone with byte progress, and each uploaded
 *                     clip's job (JobCard.tsx).
 *   Recordings        every past recording: when, how long, how big, which
 *                     songs played inside it, its clips, the house sound
 *                     itself, Delete.
 *   Where the files go  his own disk, the budget, and nowhere else.
 *
 * EVERY SENTENCE IS DECIDED ELSEWHERE. The server writes every refusal and
 * every job outcome (`recorder_jobs.REASONS`, the plan's §6) and this page
 * renders those verbatim — never `detail`, which is the job's log and
 * VLAD's. The page's own wording lives in `recordWords.ts` so it can be
 * proven by `scripts/check_record_page.mjs`. No visible help circle: each
 * control explains itself on hover / long-press and carries its own help
 * topic, and the menu row's one "?" opens `record-page`. */
import { useEffect, useMemo, useRef, useState } from 'react';
import Icon from '../components/Icon';
import InfoTip from '../components/InfoTip';
import { useToast } from '../components/Toast';
import { ApiError } from '../api/client';
import JobCard from './JobCard';
import {
  audioHref, useDeleteRecording, useDeleteVideo, useRecorderStatus, useRecordings,
  useRunJob, useStartRecording, useStopRecording,
} from './queries';
import {
  ACCEPTED_EXTENSIONS, EMPTY_RECORDINGS, EMPTY_VIDEOS, FILMING_INSTRUCTION,
  WHERE_THE_FILES_GO, bytesWord, canUpload, capFraction, capLine, clockWord, diskLine,
  diskWarning, houseAudioLine, recordingLine, recordingWhen, songsLine, startRefusal,
  statusHeadline, toolProblems, uploadRefusal,
} from './recordWords';
import type { Recording } from './types';
import { UploadError, uploadVideo } from './upload';

/** The server's sentence alone when it sent one; otherwise whatever we
 * have. A refusal here is written for a person to act on, so the method
 * and the status code never belong in front of it. */
function sentenceOf(err: unknown): string {
  if (err instanceof ApiError && err.detail) return err.detail;
  if (err instanceof UploadError) return err.message;
  if (err instanceof Error) return err.message;
  return String(err);
}

export default function RecordPage() {
  const toast = useToast();
  const statusQ = useRecorderStatus();
  const listQ = useRecordings();
  const start = useStartRecording();
  const stop = useStopRecording();
  const delRecording = useDeleteRecording();
  const delVideo = useDeleteVideo();
  const runJob = useRunJob();

  const status = statusQ.data ?? null;
  const recordings = listQ.data?.recordings ?? [];
  const disk = listQ.data?.disk ?? status?.disk ?? null;
  const live = status?.recording ?? null;

  /** Which recording a dropped clip is matched against. Defaults to the
   * newest FINISHED one — the one he has just stopped — and follows that
   * as new recordings arrive, until he picks another himself. */
  const [pickedId, setPickedId] = useState<string | null>(null);
  const newestFinished = useMemo(
    () => recordings.find((r) => canUpload(r)) ?? null, [recordings]);
  const target: Recording | null = useMemo(() => {
    // A picked recording that is no longer there — he deleted it, or the
    // pruner did — falls back to the newest finished one rather than
    // leaving the card empty beside a list that plainly has recordings in it.
    if (pickedId) return recordings.find((r) => r.id === pickedId) ?? newestFinished;
    return newestFinished;
  }, [pickedId, recordings, newestFinished]);

  const [refusal, setRefusal] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ sent: number; total: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const cancelRef = useRef<(() => void) | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  // Nothing in flight when the page goes away: an abandoned XHR would keep
  // pushing bytes at the live process from a page nobody is looking at.
  useEffect(() => () => cancelRef.current?.(), []);

  const head = statusHeadline(status, live ? null : (recordings[0] ?? null));
  const houseLine = houseAudioLine(live ? live.house_audio : (recordings[0]?.house_audio ?? null));
  const problems = toolProblems(status?.tools);
  const cantStart = startRefusal(status);
  const cap = capFraction(status);
  const capWarning = capLine(status);
  const unreachable = statusQ.isError || listQ.isError;
  const pressing = start.isPending || stop.isPending;

  const press = async () => {
    setRefusal(null);
    try {
      if (live) {
        await stop.mutateAsync();
        toast('Recording stopped — now drop the video you filmed', 'success');
      } else {
        await start.mutateAsync();
        toast('Recording — film with the phone\'s camera app', 'success');
      }
    } catch (err) {
      const sentence = sentenceOf(err);
      setRefusal(sentence);
      toast(sentence, 'error');
    }
  };

  const send = async (file: File) => {
    if (!target) {
      setRefusal(uploadRefusal(target));
      return;
    }
    setRefusal(null);
    setProgress({ sent: 0, total: file.size });
    const handle = uploadVideo(target.id, file, (sent, total) =>
      setProgress({ sent, total: total || file.size }));
    cancelRef.current = handle.cancel;
    try {
      const res = await handle.done;
      // The job runs by itself on a finished upload, so this response
      // already carries its outcome — including wave 1's stated refusal.
      if (res.video.state === 'failed') {
        toast(res.video.result?.reason ?? 'That clip was not synced', 'error');
      } else {
        toast('Clip uploaded', 'success');
      }
    } catch (err) {
      const sentence = sentenceOf(err);
      setRefusal(sentence);
      toast(sentence, 'error');
    } finally {
      cancelRef.current = null;
      setProgress(null);
      void listQ.refetch();
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const removeRecording = async (rec: Recording) => {
    const when = recordingWhen(rec);
    const clips = rec.videos?.length ?? 0;
    const msg = `Delete the recording from ${when}?\n\nIts house sound`
      + (clips ? ` and ${clips === 1 ? 'its clip' : `its ${clips} clips`}` : '')
      + ' will be removed from serenity\'s disk. This cannot be undone.';
    if (!window.confirm(msg)) return;
    try {
      await delRecording.mutateAsync(rec.id);
      if (pickedId === rec.id) setPickedId(null);
      toast('Recording deleted', 'success');
    } catch (err) {
      toast(sentenceOf(err), 'error');
    }
  };

  const removeVideo = async (recId: string, videoId: string) => {
    if (!window.confirm('Delete this clip and anything the job made from it?\n\n'
      + 'The house recording itself is kept.')) return;
    try {
      await delVideo.mutateAsync({ recId, videoId });
      toast('Clip deleted', 'success');
    } catch (err) {
      toast(sentenceOf(err), 'error');
    }
  };

  const rerun = async (recId: string, videoId: string) => {
    try {
      const video = await runJob.mutateAsync({ recId, videoId });
      if (video.state === 'failed') toast(video.result?.reason ?? 'Still not synced', 'error');
      else toast('Running', 'info');
    } catch (err) {
      toast(sentenceOf(err), 'error');
    }
  };

  return (
    <div className="record-page">
      <header className="record-head">
        <h2>
          <InfoTip
            topic="record-page"
            text="Records the house's own clean stereo sound while you film with the phone's ordinary camera app, then gives the video that sound lined up to the picture."
          >
            <span className="record-title"><Icon name="video" size={20} /> Record</span>
          </InfoTip>
        </h2>
        <p className="record-sub">
          Press Start, film the room with your phone&apos;s own camera app, press Stop, then drop
          the video below. You get it back with the house&apos;s clean stereo sound lined up to the
          picture — and a figure saying how closely it matches. A clip that cannot be synced is
          never delivered; the page says why.
        </p>
      </header>

      {unreachable && (
        <div className="card record-error" role="alert" data-testid="record-error">
          Disco Lights didn&apos;t answer, so the recorder can&apos;t be read right now.{' '}
          {sentenceOf(statusQ.error ?? listQ.error)}
        </div>
      )}

      {/* ── 1 · the house recording ─────────────────────────────────── */}
      <section className="card record-status-card" aria-label="House recording" data-testid="record-status">
        <div className="record-card-head">
          <div className="card-title record-card-title">House recording</div>
          <span className={`record-state record-tone-${head.tone}`} data-testid="record-state">{head.word}</span>
          {head.parts.length > 0 && (
            <span className="record-status-parts" data-testid="record-status-parts">{head.parts.join(' · ')}</span>
          )}
        </div>

        {live && cap !== null && (
          <div className="record-cap">
            <div className="energy-meter">
              <div className="energy-meter-fill" style={{ width: `${cap * 100}%` }} />
            </div>
            <span className="record-dim">
              {clockWord(live.elapsed_s)} of {clockWord(live.max_s)}
            </span>
          </div>
        )}
        {capWarning && <p className="record-note record-warn">{capWarning}</p>}

        <InfoTip
          topic="record-house-audio"
          text="Whether Disco Lights could hear the house while this recording ran. A silent recording has nothing for the phone's microphone to match against. When Disco Lights is not driving the room it cannot check — which is not the same as silence."
        >
          <p className={`record-house record-tone-text-${houseLine.tone}`} data-testid="record-house">{houseLine.text}</p>
        </InfoTip>

        {problems.map((p) => (
          <p key={p} className="record-note record-warn" role="alert" data-testid="record-tool-problem">{p}</p>
        ))}

        <p className="record-instruction" data-testid="record-instruction">{FILMING_INSTRUCTION}</p>

        <div className="record-actions">
          <InfoTip
            topic="record-start-stop"
            text={live
              ? 'Stops the recording and finishes its sound file. The clip you filmed can then be matched against it.'
              : 'Starts one read-only stereo recording of the house output on serenity. It touches no light and changes nothing in the room.'}
          >
            <button
              className={live ? 'danger big' : 'primary big'}
              data-testid="record-start-stop"
              onClick={() => void press()}
              disabled={pressing || (!live && !!cantStart)}
            >
              {pressing ? 'Working…' : live ? '■ Stop recording' : '● Start recording'}
            </button>
          </InfoTip>
          {live && (
            <span className="record-dim">
              Recording {bytesWord(live.audio_bytes)} so far.
            </span>
          )}
        </div>

        {!live && cantStart && (
          <p className="record-note record-warn" data-testid="record-cant-start">{cantStart}</p>
        )}
        {refusal && (
          <p className="record-failure" role="alert" data-testid="record-refusal">{refusal}</p>
        )}

        <div className="record-disk" data-testid="record-disk">
          <InfoTip
            topic="record-where-files-go"
            text="Recordings are pruned oldest first, by age and then to stay inside the budget. A finished video you have never downloaded is pruned last of all, and never inside a week of its job."
          >
            <span>{diskLine(disk)}</span>
          </InfoTip>
          {diskWarning(disk) && <p className="record-note record-warn">{diskWarning(disk)}</p>}
        </div>
      </section>

      {/* ── 2 · the clip ────────────────────────────────────────────── */}
      <section className="card record-clip-card" aria-label="The video you filmed" data-testid="record-clip">
        <div className="record-card-head">
          <div className="card-title record-card-title">The video you filmed</div>
          {target && <span className="record-dim">matched against {recordingWhen(target)}</span>}
        </div>

        {!target && (
          <p className="empty-note" data-testid="record-no-recording">{uploadRefusal(null)}</p>
        )}

        {target && (
          <>
            {target.interrupted_sentence && (
              <p className="record-note record-warn">{target.interrupted_sentence}</p>
            )}
            {target.silent_sentence && (
              <p className="record-note record-warn">{target.silent_sentence}</p>
            )}

            <InfoTip
              topic="record-upload"
              text={`One video at a time, from the phone's own camera app, with its sound on. Use the usual https address — a very large upload addressed to port 8000 can time out in the proxy. Accepted: ${ACCEPTED_EXTENSIONS.join(' ')} — and the recorder reads the file itself to be sure it has a picture, sound, and ten seconds.`}
            >
              <label
                className={`record-drop${dragging ? ' record-drop-over' : ''}${progress ? ' record-drop-busy' : ''}`}
                data-testid="record-drop"
                onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragging(false);
                  const file = e.dataTransfer?.files?.[0];
                  if (file && !progress) void send(file);
                }}
              >
                <input
                  ref={fileRef}
                  type="file"
                  accept={`video/*,${ACCEPTED_EXTENSIONS.join(',')}`}
                  disabled={!!progress}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) void send(file);
                  }}
                />
                <Icon name="video" size={22} />
                <span className="record-drop-main">
                  {progress ? 'Uploading…' : 'Drop the video here, or tap to choose it'}
                </span>
                <span className="record-dim">
                  One clip at a time, sound on, filmed inside this recording.
                </span>
              </label>
            </InfoTip>

            {progress && (
              <div className="record-progress" data-testid="record-progress">
                <div className="energy-meter">
                  <div
                    className="energy-meter-fill"
                    style={{ width: `${progress.total ? (progress.sent / progress.total) * 100 : 0}%` }}
                  />
                </div>
                <span className="record-dim">
                  {bytesWord(progress.sent)} of {bytesWord(progress.total)} sent
                </span>
                <button onClick={() => cancelRef.current?.()}>Cancel</button>
              </div>
            )}

            {(target.videos ?? []).length === 0 && !progress && (
              <p className="empty-note" data-testid="record-no-clip">{EMPTY_VIDEOS}</p>
            )}
            {[...(target.videos ?? [])].reverse().map((video) => (
              <JobCard
                key={video.id}
                recId={target.id}
                video={video}
                busy={runJob.isPending || delVideo.isPending}
                onRun={() => void rerun(target.id, video.id)}
                onDelete={() => void removeVideo(target.id, video.id)}
              />
            ))}
          </>
        )}
      </section>

      {/* ── 3 · the recordings ──────────────────────────────────────── */}
      <section className="card record-list-card" aria-label="Recordings" data-testid="record-list">
        <div className="record-card-head">
          <div className="card-title record-card-title">Recordings</div>
          {listQ.isFetching && <span className="record-dim">reading…</span>}
        </div>

        {recordings.length === 0 && (
          <p className="empty-note" data-testid="record-no-recordings">{EMPTY_RECORDINGS}</p>
        )}

        <ul className="record-list">
          {recordings.map((rec) => {
            const isTarget = target?.id === rec.id;
            const running = rec.state === 'recording' || listQ.data?.running_id === rec.id;
            return (
              <li
                key={rec.id}
                className={`record-row${isTarget ? ' record-row-target' : ''}`}
                data-recording-id={rec.id}
                data-recording-state={rec.state}
              >
                <div className="record-row-head">
                  <span className="record-row-when">{recordingWhen(rec)}</span>
                  {running && <span className="record-state record-tone-live">Recording</span>}
                  {rec.state === 'interrupted' && (
                    <span className="record-state record-tone-warn">Stopped early</span>
                  )}
                  <span className="record-dim">{recordingLine(rec)}</span>
                </div>

                <p className="record-dim">{songsLine(rec)}</p>
                {rec.interrupted_sentence && (
                  <p className="record-note record-warn">{rec.interrupted_sentence}</p>
                )}
                {rec.silent_sentence && (
                  <p className="record-note record-warn">{rec.silent_sentence}</p>
                )}
                <p className="record-dim">
                  {(rec.videos ?? []).length === 0
                    ? 'No clips on this recording.'
                    : (rec.videos ?? []).map((v) => `${v.id}: ${v.state}`).join(' · ')}
                </p>

                <div className="record-row-actions">
                  {canUpload(rec) && !isTarget && (
                    <button onClick={() => setPickedId(rec.id)}>Drop a clip on this one</button>
                  )}
                  {canUpload(rec) && (
                    <InfoTip
                      topic="record-where-files-go"
                      text="The house's own stereo recording, as a FLAC file — for anything offline, and for VLAD."
                    >
                      <a className="record-download" href={audioHref(rec.id)} download>
                        Download the house sound
                      </a>
                    </InfoTip>
                  )}
                  <button
                    className="danger"
                    disabled={running || delRecording.isPending}
                    onClick={() => void removeRecording(rec)}
                  >
                    Delete
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      {/* ── 4 · where the files go ──────────────────────────────────── */}
      <section className="card record-where-card" aria-label="Where the files go">
        <div className="card-title">Where the files go</div>
        <p className="record-dim">{WHERE_THE_FILES_GO}</p>
        <p className="record-dim">
          The phone&apos;s own sound is kept as its own file beside the finished video, never mixed
          into it. The match itself is done by the sound: the phone&apos;s microphone against the
          whole house recording. The lights are not used.
        </p>
      </section>
    </div>
  );
}
