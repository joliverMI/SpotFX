/** Fetch wrappers. SPECTRA's own API lives under /spectra/api; the spotfx*
 * helpers reach the spot-effects app's own supported surface directly
 * while the apps share an origin — the S2 bridge formalizes that feed.
 * Colour Set + Group authoring (day-one bar item §10) goes through these:
 * spot-effects' /api/color-sets already accepts a full ColorSetCard
 * (kind="set" or "group") on POST, so SPECTRA's own backend never needs to
 * write that storage — see spectra/services/color_sets.py's docstring. */

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const opts: RequestInit = { method, headers: { 'Content-Type': 'application/json' } };
  if (body !== undefined) opts.body = JSON.stringify(body);
  const res = await fetch(url, opts);
  if (!res.ok) {
    const detail = await errorDetail(res);
    throw new ApiError(`${method} ${url} → ${res.status}${detail ? `: ${detail}` : ''}`,
                       res.status, detail);
  }
  return res.json() as Promise<T>;
}

/** An HTTP error with its status attached, so a caller can branch on the
 * status (a proxy 502/504) without parsing the message text, which is the
 * backend's own wording and not a contract.
 *
 * `detail` is the server's own sentence ALONE, with no method, URL or
 * status glued to the front — `message` keeps that prefix, because it is
 * what a developer reads in a console and what every existing caller
 * already shows. A surface whose refusals are written for a person to act
 * on renders `detail` instead (the synced video recorder's every refusal
 * is such a sentence: `spectra/api/video_recorder.py`). It is `''` when
 * the body carried no detail at all. */
export class ApiError extends Error {
  status: number;

  detail: string;

  constructor(message: string, status: number, detail = '') {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

/** A preview's failure as its panel shows it. A 409 is the server's
 * sentence for a person, such as who holds the lights while the new engine
 * is held (spectra/services/engine_hold.py), so it is shown alone. */
export function previewError(e: unknown): string {
  return e instanceof ApiError && e.status === 409 && e.detail ? e.detail : String(e);
}

async function errorDetail(res: Response): Promise<string> {
  const data = (await res.json().catch(() => null)) as
    { detail?: unknown; error?: unknown } | null;
  // FastAPI's default HTTPException body uses "detail"; the ownership/
  // handover route's own JSONResponse (HandoverRefused/HandoverFailed,
  // 412/502) uses "error" instead — without this fallback those named
  // refusals ("spot-effects activation not verified — 2 virtual(s)...")
  // were silently dropped and the toast showed only a bare status code.
  const detail = data?.detail ?? data?.error;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (typeof (d as { msg?: unknown })?.msg === 'string' ? (d as { msg: string }).msg : JSON.stringify(d)))
      .join('; ');
  }
  return '';
}

export const apiGet = <T = unknown>(path: string) => call<T>('GET', '/spectra/api' + path);
export const apiPost = <T = unknown>(path: string, body?: unknown) => call<T>('POST', '/spectra/api' + path, body);
export const apiPut = <T = unknown>(path: string, body?: unknown) => call<T>('PUT', '/spectra/api' + path, body);
export const apiDel = <T = unknown>(path: string) => call<T>('DELETE', '/spectra/api' + path);

/** Multipart upload — only the settings-console voice seam uses this today
 * (POST /settings-console/transcribe, an audio blob). */
export async function apiPostForm<T = unknown>(path: string, form: FormData): Promise<T> {
  const url = '/spectra/api' + path;
  const res = await fetch(url, { method: 'POST', body: form });
  if (!res.ok) {
    const detail = await errorDetail(res);
    throw new ApiError(`POST ${url} → ${res.status}${detail ? `: ${detail}` : ''}`,
                       res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const spotfxGet = <T = unknown>(path: string) => call<T>('GET', '/api' + path);
export const spotfxPost = <T = unknown>(path: string, body?: unknown) => call<T>('POST', '/api' + path, body);
export const spotfxPut = <T = unknown>(path: string, body?: unknown) => call<T>('PUT', '/api' + path, body);
export const spotfxDel = <T = unknown>(path: string) => call<T>('DELETE', '/api' + path);
