/** ONE UPLOADED CLIP AND ITS JOB (wave 2, §2.2 item 4 and §5.4).
 *
 * The three steps with the one it is on, then either the confidence
 * sentence and the downloads, or the stated reason it could not be
 * synced. Three things this component holds on purpose:
 *
 *   1. A FAILED JOB IS NOT AN ERROR CARD — it is a result. In wave 1
 *      every job comes back failed with `package_missing`, which is the
 *      same shape a real refusal takes in wave 3, so this is the real
 *      failure card and never a placeholder.
 *   2. A VIDEO THAT FAILED ITS CHECK IS NOT OFFERED (the plan's §5.3
 *      step 5). The server simply does not list a `synced` output for
 *      one, and this draws the buttons the server actually sent — so a
 *      file that failed verification can never be collected by mistake.
 *      The clip HE uploaded (`raw`) is always offered, because it is his.
 *   3. DOWNLOADING THE SYNCED VIDEO HAS A DELIBERATE SIDE EFFECT: it is
 *      what tells the pruner he has collected it. It is said beside the
 *      button, and nothing on this page pre-fetches it. */
import InfoTip from '../components/InfoTip';
import { downloadHref } from './queries';
import {
  OUTPUT_LABELS, PHONE_MIC_NOTE, SYNCED_DOWNLOAD_NOTE, clipLine, failureLine,
  jobHeadline, resultLines, stalledLine, stepPhases,
} from './recordWords';
import type { OutputKind, RecordedVideo } from './types';

/** The order the buttons read in: what he came for first, his own file
 * last. */
const KIND_ORDER: OutputKind[] = ['synced', 'share', 'phonemic', 'raw'];

const KIND_TIPS: Record<OutputKind, string> = {
  synced: 'The video you filmed, with the house\'s own clean stereo sound lined up to the picture.',
  share: 'The same video re-encoded small enough to send to someone.',
  phonemic: PHONE_MIC_NOTE,
  raw: 'Exactly the file you uploaded, untouched. It is kept until this recording is pruned.',
};

export default function JobCard({ recId, video, onRun, onDelete, busy }: {
  recId: string;
  video: RecordedVideo;
  onRun: () => void;
  onDelete: () => void;
  busy?: boolean;
}) {
  const head = jobHeadline(video);
  const steps = stepPhases(video);
  const lines = resultLines(video);
  const failure = failureLine(video);
  const stalled = stalledLine(video);
  const outputs = video.outputs ?? {};
  const kinds = KIND_ORDER.filter((k) => !!outputs[k]);
  // A worker process actually alive is what should block Run/Delete — not
  // merely a non-terminal `state`, which stays `queued` for a stalled job
  // too (`video.running`, the honest answer `state` alone cannot give).
  const jobRunning = video.running;

  return (
    <div className="record-job" data-testid="record-job"
         data-video-id={video.id} data-video-state={video.state}>
      <div className="record-job-head">
        <span className={`record-state record-tone-${head.tone}`} data-testid="record-job-state">{head.word}</span>
        <span className="record-job-clip">{clipLine(video)}</span>
      </div>

      <ol className="record-steps">
        {steps.map(({ step, phase }) => (
          <li key={step.key} className={`record-step record-step-${phase}`} data-step={step.key}>
            <span className="record-step-mark" aria-hidden="true" />
            <span className="record-step-label">{step.label}</span>
          </li>
        ))}
      </ol>

      {video.state === 'done' && lines.length === 0 && (
        <p className="record-note">
          This clip was synced, but the recorder did not send a confidence figure with it.
        </p>
      )}
      {lines.length > 0 && (
        <div className="record-job-lines">
          {lines.map((line, i) => (
            <p key={i} className={i === 0 ? 'record-confidence' : 'record-note'}
               data-testid={i === 0 ? 'record-confidence' : 'record-result-line'}>{line}</p>
          ))}
        </div>
      )}
      {lines.length > 0 && (
        <p className="record-dim record-job-caveat">
          The check compares sound with sound. It does not say the lights or the picture are in
          time — the phone&apos;s own picture-to-sound offset is not measured.
        </p>
      )}

      {failure && (
        <p className="record-failure" role="alert" data-testid="record-job-failure">{failure}</p>
      )}
      {stalled && (
        <p className="record-note record-warn" role="alert" data-testid="record-job-stalled">{stalled}</p>
      )}

      {kinds.length > 0 && (
        <div className="record-downloads" data-testid="record-downloads">
          {kinds.map((kind) => (
            <InfoTip key={kind} topic="record-downloads" text={KIND_TIPS[kind]}>
              <a
                className={`record-download${kind === 'synced' ? ' record-download-main' : ''}`}
                href={downloadHref(recId, video.id, kind)}
                data-kind={kind}
                download
              >
                {OUTPUT_LABELS[kind] ?? kind}
              </a>
            </InfoTip>
          ))}
        </div>
      )}
      {!!outputs.synced && (
        <p className="record-dim">
          {SYNCED_DOWNLOAD_NOTE}
          {video.downloaded_at_wall_s
            ? ' You have already downloaded this one.'
            : ''}
        </p>
      )}

      <div className="record-job-actions">
        <InfoTip
          topic="record-when-it-cannot-sync"
          text={video.state === 'failed'
            ? 'Runs the same clip again. Worth it when the reason was the sync package or the video tools being absent, and not when the clip itself could not be matched.'
            : 'Runs the match and the mux again from the clip you uploaded. Nothing already downloaded is changed.'}
        >
          <button onClick={onRun} disabled={!!busy || jobRunning}>
            {video.state === 'failed' ? 'Run again' : 'Run the job again'}
          </button>
        </InfoTip>
        <InfoTip
          topic="record-where-files-go"
          text="Removes this clip and anything the job made from it. The house recording itself is kept."
        >
          <button className="danger" onClick={onDelete} disabled={!!busy || jobRunning}>
            Delete this clip
          </button>
        </InfoTip>
      </div>
    </div>
  );
}
