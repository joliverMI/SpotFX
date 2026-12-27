/** THE UPLOAD, WITH BYTE PROGRESS (wave 2, §2.2 item 3 and §5.2).
 *
 * WHY XMLHttpRequest AND NOT `fetch`. A phone clip is hundreds of
 * megabytes and a 4 K one is gigabytes; `fetch` gives no upload progress
 * event in any shipping browser, so a `fetch` upload is a page that sits
 * still for two minutes with no way to tell a slow network from a wedged
 * one. `XMLHttpRequest.upload.onprogress` is the only portable byte
 * counter there is, which is why this one call does not go through
 * `api/client.ts`'s wrappers. Everything else about it matches them: the
 * same `/spectra/api` prefix, and the server's own `detail` sentence
 * surfaced as the error.
 *
 * THE SENTENCE IS THE SERVER'S. Every refusal here
 * (`409` still recording, `415` not a video, `507` over the disk budget,
 * `413` over the upload ceiling with nothing partial kept, `503` ffprobe
 * missing, `422` no picture / no sound / too short) carries a sentence
 * written for a person in `recorder_jobs.REASONS`. This throws an
 * `UploadError` holding that sentence ALONE, so a card can render it with
 * no status code or method glued to the front.
 *
 * THE JOB STARTS BY ITSELF on a finished upload, so the response already
 * carries the video with its job's outcome — in wave 1 a stated
 * `package_missing` refusal rather than a card that will never move. */
import type { UploadResponse } from './types';

export class UploadError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'UploadError';
    this.status = status;
  }
}

/** Pull FastAPI's `detail` out of an error body, falling back to
 * something readable rather than a bare status. */
function detailOf(raw: string, status: number): string {
  try {
    const body = JSON.parse(raw) as { detail?: unknown };
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail;
    if (Array.isArray(body.detail)) {
      const msgs = body.detail
        .map((d) => (typeof (d as { msg?: unknown })?.msg === 'string' ? (d as { msg: string }).msg : null))
        .filter((m): m is string => !!m);
      if (msgs.length) return msgs.join('; ');
    }
  } catch {
    /* not JSON — fall through to the generic sentence */
  }
  if (status === 0) {
    return 'The upload did not reach Disco Lights. Check you are on the usual https address and try again.';
  }
  return `The upload was refused (${status}), and the recorder sent no sentence with it.`;
}

export interface UploadHandle {
  /** Resolves with the uploaded video and the new disk state. */
  done: Promise<UploadResponse>;
  /** Abort it — the server deletes the partial file. */
  cancel: () => void;
}

/** POST one filmed video to `POST /api/record/{rec}/videos`, reporting
 * bytes sent as it goes. `onProgress` is called with sent/total bytes;
 * `total` is 0 while the browser has not reported a length yet. */
export function uploadVideo(
  recId: string,
  file: File,
  onProgress: (sent: number, total: number) => void,
): UploadHandle {
  const xhr = new XMLHttpRequest();
  const done = new Promise<UploadResponse>((resolve, reject) => {
    xhr.open('POST', `/spectra/api/record/${recId}/videos`);
    xhr.upload.onprogress = (e) => {
      onProgress(e.loaded, e.lengthComputable ? e.total : 0);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as UploadResponse);
        } catch {
          reject(new UploadError(
            'The upload finished but Disco Lights\' answer could not be read. Reload the page to see '
            + 'whether the clip arrived.', xhr.status));
        }
        return;
      }
      reject(new UploadError(detailOf(xhr.responseText, xhr.status), xhr.status));
    };
    xhr.onerror = () => reject(new UploadError(detailOf('', 0), 0));
    xhr.onabort = () => reject(new UploadError('The upload was cancelled, so nothing was kept.', 0));
    const form = new FormData();
    form.append('file', file, file.name);
    xhr.send(form);
  });
  return { done, cancel: () => xhr.abort() };
}
